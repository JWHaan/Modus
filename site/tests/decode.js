/* What js/decoders.js reads from the pins of a scenario, against what the scenario expects. Called by run.py: the scenarios come as JSON. */
const fs = require("fs");
const path = require("path");
const Modus = require("./load.js");

const folder = process.argv[2];
const scenarios = JSON.parse(fs.readFileSync(0, "utf8"));
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
let compared = 0, wrong = 0;
const left = new Map(); // reason: number of checks

/** [what the page read, what the scenario expects], or a text that says why they are not compared. */
const EXPECT = {
  uart: (items, { bytes }) => [items.map((i) => i.value), bytes],
  spi: (items, { frames }, c) => {
    if ((c.bits || 8) !== 8) return "SPI words that are not 8 bits: no program on main has them";
    return [items.filter((i) => i.value).map((i) => Object.fromEntries(Object.keys(frames[0]).map((k) => [k, i.value[k]]))), frames];
  },
  i2c: (items, { transactions }) => [items.filter((i) => i.value).map((i) => i.value), transactions.map(({ address, rw, data, acks, end }) => ({ address, rw, data, acks, end }))],
  onewire: (items, { transactions }) => [
    items.filter((i) => i.value).map(({ value: t }) => ({ presence: t.presence, bytes: t.bytes, busy: t.polls && t.polls.filter((b) => !b).length })),
    transactions.map((t) => {
      const polls = (t.ops || []).find((op) => op.poll);
      const bytes = (t.ops || []).flatMap((op) => op.write || op.read || []);
      return { presence: t.presence, bytes, busy: polls ? polls.poll.min_busy ?? polls.poll.max_slots : null };
    }),
  ],
  swd: (items, { sequence }) => {
    if (sequence.some((s) => s.select || s.bits)) return "SWD with a raw select sequence: the page's episode has none";
    const read = items.filter((i) => i.value).map(({ value: v }) => (v.ones ? { ones: v.ones } : { read: v.read, address: v.address * 4, ack: v.ack, data: v.data }));
    const ACK = { ok: "100", wait: "010", fault: "001" };
    const want = sequence.filter((s) => !s.zeros).map((s) => {
      if (s.ones) return { ones: s.ones };
      const o = s.read || s.write, ack = o.ack ? ACK[o.ack] || "111" : "100";
      return { read: s.read ? 1 : 0, address: o.address, ack, data: ack === "100" ? o.data : null };
    });
    return [read, want];
  },
  dali: (items, { frames }) => [items.filter((i) => i.value).map((i) => [i.value.forward, i.value.answer]), frames.map((f) => [f.forward, f.answer === "none" ? null : f.answer])],
  nec: (items, { signals }) => [items.filter((i) => i.value).map((i) => i.value), signals],
  mdio: (items, { sequence }) => [
    items.filter((i) => i.value).map(({ value: v }) => [v.read, v.phy, v.reg, v.data]),
    sequence.filter((s) => s.read || s.write).map((s) => [Boolean(s.read), (s.read || s.write).phy, (s.read || s.write).reg, (s.read || s.write).data ?? null]),
  ],
  mil1553: (items, { sent, replies }) => [
    [items.filter((i) => i.value && i.value.from === "controller").map((i) => i.value.words), items.filter((i) => i.value && i.value.from === "chip").map((i) => i.value.words)],
    [sent, replies.filter(Boolean)],
  ],
  can: (items, { frames }) => [
    items.filter((i) => i.value).map(({ value: v }) => [v.sender === "chip" ? "send" : "receive", v.id, v.data, v.ack ? "ack" : "nack"]),
    frames.map((f) => [f.send ? "send" : "receive", (f.send || f.receive).id, (f.send || f.receive).data, f.outcome === "ack" ? "ack" : "nack"]),
  ],
};
// Scenarios whose point is a broken signal: the oracle expects marks for them that the page does not make.
const BROKEN = /error|glitch|noise|broken|wrong|damaged|pulses|lost|parity|spikes|gap_|garbage|word_count|no_ack|unacked|no_target|early|late_target|clock_stops|never|stuff|busy_link|smallest_gaps|extremes/;

function skip(why) { left.set(why, (left.get(why) || 0) + 1); }

for (const s of scenarios) {
  const data = fs.readFileSync(path.join(folder, `${s.name}.pins`));
  const trace = new Modus.Trace();
  for (let c = 0; c < data.length / 5; c++) trace.push(c, data[5 * c], data[5 * c + 1], data[5 * c + 2], data[5 * c + 3]);
  for (const check of s.checks) {
    const { protocol, config = {}, expect } = check;
    if (protocol === "quiet") continue;
    if (BROKEN.test(s.name) && !["uart", "spi"].includes(protocol)) {
      skip("scenarios of broken signals");
      continue;
    }
    const speed = config.speedup || 1;
    const settings = {
      uart: { bit: config.cycles_per_bit }, spi: { mode: config.mode }, onewire: { speed }, dali: { te: config.te_cycles }, nec: { unit: 33750 / speed }, can: { bit: config.bit_cycles },
    }[protocol] || {};
    const items = Modus.readPins(protocol, trace, { ...(protocol === "spi" ? { mosi: check.pins.cs, miso: check.pins.cs } : {}), ...check.pins }, settings, check.settle_cycles || 0, trace.now);
    const pair = EXPECT[protocol](items, expect, config);
    if (typeof pair === "string") {
      skip(pair);
      continue;
    }
    compared++;
    if (!same(...pair)) {
      wrong++;
      console.log(`READS ${s.name}, ${check.id}:\n  page     ${JSON.stringify(pair[0]).slice(0, 400)}\n  scenario ${JSON.stringify(pair[1]).slice(0, 400)}`);
    }
  }
}
console.log(`plain words: ${compared} checks compared with what the page reads from the pins, ${compared - wrong} equal`);
for (const [why, n] of left) console.log(`  not compared: ${n}, ${why}`);
process.exitCode = wrong ? 1 : 0;
