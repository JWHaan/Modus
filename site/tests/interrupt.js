/* Programs that are loaded while the load before them, or its run, is still under way. Called by run.py and plant.py.
 *
 *     node interrupt.js FOLDER PART PARTS [CASES]
 *
 * The next load comes in any cycle: soon after the one before, and just before, at and after each border of the frames that it sent.
 * After the last load all must be as if nothing had been interrupted:
 *   - the threads that run in the chip are those of the programs that the session calls present, and their words are in the memory
 *   - only the devices of these programs are connected
 *   - no instruction was late, and the last program has no fault
 *   - the pins and the host say of the last program what they say when it is loaded alone, and the UART still sends its text back
 * The first cases of each part are written to FOLDER in the form of session.js; run.py gives them to the golden model. */
const fs = require("fs");
const path = require("path");
const Modus = require("./load.js");
const watched = require("./watched.js");
const [folder, part, parts, cases = "360"] = process.argv.slice(2);
const { episodes: E, programs: P, Session, image } = Modus;
const FIXED = [["mil1553", "can_send", "swd"], ["can_send", "mil1553", "dali"], ["spi", "i2c", "can_send"], ["uart", "uart", "uart"], ["can_send", "uart", "nec"], ["uart", "spi", "uart"], ["fast", "can_send", "uart"], ["uart", "fast", "spi"]];
const UNDER = 1 << Modus.FAULTS.findIndex((f) => /UNDER/i.test(f)), OVER = 1 << Modus.FAULTS.findIndex((f) => /OVER/i.test(f));
const SOON = [0, 1, 50, 100, 150, 190, 199, 200, 201, 209, 400];

let seed = 20261229 + Number(part);
const random = (n) => { // mulberry32
  let t = (seed = (seed + 0x6d2b79f5) | 0);
  t = Math.imul(t ^ (t >>> 15), t | 1);
  t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
  return ((t ^ (t >>> 14)) >>> 0) % n;
};

/** What the last program does after it runs, in words. */
function told(session) {
  const stage = session.stages[session.stages.length - 1], label = stage.image.label;
  const others = [0, 1, 2, 3].filter((t) => !stage.image.entries.has(t)).map((t) => `asks for the state of thread ${t}:`); // they run or not: no matter
  return session.readings().filter((i) => i.begin >= stage.run && i.text && !i.minor && (i.about === "Host" || (label !== "UART" && i.about === label)))
    .map((i) => i.text).filter((text) => !others.some((o) => text.startsWith(o)));
}

(async () => {
  const assemble = await Modus.loadAssembler(), images = {}, alone = {};
  for (const key of E.order) images[key] = image(E.episodes[key].name, key, P[key].source, P[key].words.map((w) => (typeof w === "string" ? parseInt(w, 16) : w)), assemble(P[key].source, true).lines, P[key].certificate);
  const change = E.changes.find((c) => c.id === "uart_fast"), source = change.replace.reduce((text, [from, to]) => text.replace(from, () => to), P.uart.source), answer = assemble(source, false);
  images.fast = image("UART", "uart", source, answer.words, answer.lines, answer.certificate); // the same program at another rate
  const load = (session, name) => session.load(images[name], E.episodes[images[name].key], { uartBit: name === "fast" ? change.uart_bit : undefined });
  const all = Object.keys(images);
  for (const key of all) {
    const session = new Session();
    load(session, key);
    session.bench.runUntil(session.end);
    alone[key] = JSON.stringify(told(session));
  }

  /** The cycle of the next load: `choice` picks it from those that say most. */
  function moment(session) {
    const now = session.bench.cycle, borders = session.planned.flatMap((f) => [f.begin, f.end]).filter((c) => c > now);
    switch (random(5)) {
      case 0: case 1: return now + SOON[random(SOON.length)];
      case 2: return now + random(Math.max(1, session.end - now));
      default: return Math.max(now, borders[random(Math.min(borders.length, 14))] + random(12) - 2);
    }
  }

  function check(session, key) {
    const { bench } = session, present = session.present(), wrong = [];
    const mask = present.reduce((m, s) => [...s.image.entries.keys()].reduce((n, t) => n | (1 << t), m), 0);
    if (bench.chip.run !== mask) wrong.push(`threads ${bench.chip.run.toString(2)} run, the session says ${mask.toString(2)}`);
    for (const s of present) {
      if (s.changed) continue; // the host wrote other times into it
      const bad = s.image.words.findIndex((w, i) => bench.chip.program[s.image.base + i] !== w);
      if (bad >= 0) wrong.push(`word ${bad} of ${s.image.label} is not in the memory`);
    }
    const devices = new Set([...present.flatMap((s) => s.devices), ...(session.wire ? [session.wire] : [])]);
    if (bench.devices.length !== devices.size || bench.devices.some((d) => !devices.has(d))) wrong.push(`connected: ${bench.devices.map((d) => d.kind)}`);
    // A program that goes on while its host was called away may find RX full or TX empty. Any other fault, or one of the last program, is wrong.
    const last = session.stages[session.stages.length - 1];
    const fault = bench.late.find(([cycle, thread, , faults]) => faults & ~(UNDER | OVER) || (cycle >= last.run && last.image.entries.has(thread)));
    if (fault) wrong.push(`fault ${JSON.stringify(fault)}`);
    const now = JSON.stringify(told(session));
    if (now !== alone[key]) wrong.push(`${key} says ${now}, alone ${alone[key]}`);
    if (present.some((s) => s.image.key === "uart")) {
      const back = session.summary(session.readings()).filter((i) => i.about === "UART" && i.kind === "out").pop();
      if (!back || !back.text.endsWith(`${E.text}"`)) wrong.push(`the UART: ${back && back.text}`);
    }
    return wrong;
  }

  const names = [];
  let failed = 0, runs = 0, loads = 0;
  const fixed = FIXED.flatMap((order) => SOON.map((gap) => [order, gap])).filter((_, i) => i % parts === Number(part));
  const count = Math.ceil(cases / parts);
  for (let n = 0; n < fixed.length + count; n++) {
    const [order, gap] = fixed[n] || [Array.from({ length: 3 + random(3) }, () => all[random(all.length)]), null];
    const { session, save } = watched(), at = [];
    let problem = [];
    try {
      if (gap !== null || random(4)) {
        load(session, "uart");
        session.bench.runUntil(random(3) ? session.end : random(session.end));
      }
      order.forEach((key, i) => {
        if (i) session.bench.runUntil(gap === null ? moment(session) : session.bench.cycle + (i === 1 ? random(90000) : gap));
        at.push(session.bench.cycle);
        load(session, key);
      });
      session.bench.runUntil(session.end);
      problem = check(session, order[order.length - 1]);
    } catch (error) {
      problem = [`throws: ${error.message}`];
    }
    runs++;
    loads += order.length;
    if (problem.length) {
      failed++;
      if (failed <= 5) console.log(`INTERRUPT ${order.join(" > ")} in the cycles ${at.join(", ")}: ${problem.join("; ").slice(0, 600)}`);
    } else if (n < 2 || (n >= fixed.length && n < fixed.length + 2)) {
      names.push(`session_interrupt_${part}_${n}`);
      save(folder, names[names.length - 1]);
    }
  }
  console.log(JSON.stringify({ names, failed, runs, loads }));
  process.exitCode = failed ? 1 : 0;
})();
