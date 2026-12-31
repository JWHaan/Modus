/* node site/tests/lockstep.js FOLDER NAME ...
 *
 * Runs the page's chip, host link and devices on what site/tests/reference.py wrote, in the same cycles, and compares with the model:
 * every bit of ui, uio, uo, uio_out and uio_oe in every cycle, and every record of ARCH "Trace" (each instruction with its first and
 * last slot, D, register and faults, and every answer to the host). uo[5] is left out here: the model has no serial port.
 * It writes NAME.pins for the oracle: 4 bytes a cycle, ui, uo with HMISO, uio at the pads, uio_oe, and one more with the pins that a device pulls.
 */
const fs = require("fs");
const path = require("path");
const Modus = require("./load.js");

const [folder, ...names] = process.argv.slice(2);
let cycles = 0, records = 0, failed = 0;
for (const name of names) {
  const file = (ending) => path.join(folder, name + ending);
  const given = JSON.parse(fs.readFileSync(file(".json"), "utf8"));
  const result = given.open ? openLoop(given) : closedLoop(given);
  const wrong = compare(result, fs.readFileSync(file(".bin")), fs.readFileSync(file(".trace"), "utf8").split("\n").slice(0, -1));
  if (wrong) {
    failed++;
    console.log(`DIFFERS ${name}: ${wrong}`);
  }
  if (result.pins) fs.writeFileSync(file(".pins"), result.pins);
  cycles += given.cycles;
  records += result.lines.length;
}
console.log(JSON.stringify({ runs: names.length, failed, cycles, records }));
process.exitCode = failed ? 1 : 0;

/** The levels of the host's pins go in; the devices and the serial port are those of the page. */
function closedLoop(given) {
  const records = new Modus.Records();
  const bench = new Modus.Bench({ sink: records.sink() });
  for (const [cycle, bit, level] of given.host) bench.move(cycle, bit, level);
  for (const { kind, pins, config } of given.peers) {
    const { device, out } = bench.plug(kind, pins, config || {});
    const entry = bench.devices[bench.devices.length - 1];
    for (let n = 0; n < 2; n++) { // the 2 cycles before cycle 0, with everything at rest
      for (const p of entry.pins) entry.levels[p.role] = p.role in out && out[p.role] !== null ? out[p.role] : 1;
      device.now = n - 1;
      entry.out = device.step(entry.levels);
    }
  }
  const pins = Buffer.alloc(5 * given.cycles);
  while (bench.cycle < given.cycles) {
    const c = bench.cycle;
    let pulled = 0;
    for (const { pins: used, out } of bench.devices) for (const p of used) if (p.port === "uio" && out[p.role] != null) pulled |= 1 << p.bit;
    bench.step();
    pins.writeUInt32LE(bench.trace.last, 5 * c);
    pins[5 * c + 4] = pulled;
  }
  return { chip: bench.chip, lines: records.lines, pins };
}

/** Random cases: fixed levels at the pins and the host's actions in the model's own form. */
function openLoop(given) {
  const records = new Modus.Records();
  const chip = new Modus.Chip(given.program, records.sink());
  for (const [cycle, kind, values] of given.actions) chip.host.set(cycle, { kind, values });
  const pins = new Map(given.pins.map(([c, ui, uio]) => [c, [ui, uio]]));
  let now = [0xff, 0xff];
  for (let c = 0; c < given.cycles; c++) {
    now = pins.get(c) || now;
    chip.cycle(...now);
  }
  return { chip, lines: records.lines };
}

function compare({ chip, lines, pins }, expected, trace) {
  for (let c = 0; c < expected.length / 6; c++) {
    const inputs = chip.levels.data[c], outs = chip.outs.data[c];
    const got = [inputs & 255, inputs >> 8, outs & 255, (outs >> 8) & 255, (outs >> 16) & 255];
    // Check the displayed trace too. A host stop can change next cycle's outputs
    // after this cycle has been recorded. Only the serial link supplies HMISO.
    if (pins) {
      const uo = pins[5 * c + 1], oe = pins[5 * c + 3];
      const wantUo = expected[6 * c + 2], wantOe = expected[6 * c + 4];
      if (((uo ^ wantUo) & 0xdf) || oe !== wantOe)
        return `cycle ${c}: displayed uo (except HMISO) and uio_oe are ${uo & 0xdf},${oe}, expected ${wantUo & 0xdf},${wantOe}`;
    }
    // The model writes uo[5] as 1 always, and so does the chip of this page; HMISO comes from the link.
    for (let i = 0; i < 5; i++) if (got[i] !== expected[6 * c + i]) return `cycle ${c}: ui uio uo uio_out uio_oe are ${got}, the model has ${[...expected.subarray(6 * c, 6 * c + 5)]}`;
  }
  if (chip.levels.length !== expected.length / 6) return `${chip.levels.length} cycles, the model has ${expected.length / 6}`;
  const first = lines.findIndex((line, i) => line !== trace[i]);
  if (first >= 0) return `record ${first}: "${lines[first]}", the model has "${trace[first]}"`;
  return lines.length === trace.length ? "" : `${lines.length} records, the model has ${trace.length}`;
}
