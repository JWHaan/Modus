/* The sessions of the page, without the page: the tour, every episode beside the UART, and every prepared change. Called by run.py.
 *
 *     node session.js FOLDER
 *
 * For each it writes what went into the chip (levels, actions of the host, program) and what came out. run.py gives the same input to
 * the golden model. It also writes each source that it assembled, with the answer, for the comparison with the command line tool. */
const fs = require("fs");
const path = require("path");
const Modus = require("./load.js");
const watched = require("./watched.js");
const folder = process.argv[2];
const { episodes: E, programs: P, image } = Modus;
let failed = 0;
const fail = (text) => { failed++; console.log(`SESSION ${text}`); };

(async () => {
  const assemble = await Modus.loadAssembler(), sources = [], names = [];
  const stored = (key) => image(E.episodes[key].name, key, P[key].source, P[key].words.map((w) => (typeof w === "string" ? parseInt(w, 16) : w)), assemble(P[key].source, true).lines, P[key].certificate);
  const play = (name, loads, faults) => {
    const { session, save } = watched();
    for (const [made, episode, options] of loads) {
      session.load(made, episode, options);
      session.bench.runUntil(session.end);
    }
    const late = session.bench.late.length > 0;
    if (late !== faults) fail(`${name}: ${late ? "a fault" : "no fault"}, expected the opposite`);
    const said = session.summary(session.readings());
    for (const { image: { label } } of session.stages) if (label !== "own" && !said.some((i) => i.about === label || label.startsWith("UART"))) fail(`${name}: nothing of ${label} is read from the pins`);
    const text = said.filter((i) => i.about === "UART").map((i) => i.text);
    save(folder, name);
    names.push(name);
    return text;
  };
  const uart = () => [stored("uart"), E.episodes.uart];
  play("session_tour", E.tour.map((k) => [stored(k), E.episodes[k]]), false);
  for (const key of E.order) play(`session_${key}`, [uart(), [stored(key), E.episodes[key]]], false);

  const given = (source) => {
    const answer = assemble(source, false);
    sources.push({ source, answer });
    return answer;
  };
  const texts = { uart_fast: '"Hi Modus"', uart_case: '"hI\0mODUS"' };
  for (const change of E.changes) {
    let source = P[change.program].source;
    for (const [from, to] of change.replace) {
      if (source.split(from).length !== 2) fail(`${change.id}: ${from} is not in the program exactly once`);
      source = source.replace(from, () => to);
    }
    const answer = given(source);
    if (answer.kind !== change.result) fail(`${change.id}: the assembler says ${answer.kind} ${answer.message || ""}`);
    const made = image("own", change.program, source, answer.words, answer.lines, answer.certificate, answer.certificate ? null : answer);
    const bit = Number((/\.equ\s+BIT\s+(\d+)/.exec(source) || [])[1]);
    if (change.uart_bit && change.uart_bit !== bit) fail(`${change.id}: the rate is ${bit}`);
    const said = play(`session_change_${change.id}`, [uart(), [made, E.episodes[change.program], { uartBit: change.uart_bit }]], change.result === "late");
    if (texts[change.id] && !said.at(-1).endsWith(texts[change.id].replace("\0", "?"))) fail(`${change.id}: ${said.at(-1)}`);
  }
  const own = given(E.own.source);
  if (own.kind !== "ok") fail(`own: ${own.message}`);
  for (const p of Object.values(P)) {
    const answer = given(p.source);
    if (JSON.stringify(answer.certificate) !== JSON.stringify(p.certificate)) fail(`${p.file}: another certificate than the one in the repository`);
  }
  // every timed instruction of every program with one instruction more in front of it: mostly refusals, each with its message
  for (const p of Object.values(P)) for (const line of new Set(p.certificate.threads.flatMap((t) => t.events.map((e) => e.line)))) {
    const all = p.source.split("\n"), label = /^(\w+:)(\s*)/.exec(all[line - 1]);
    all[line - 1] = `${label ? label[1] : ""} NOP\n ${all[line - 1].slice(label ? label[0].length : 0)}`;
    given(all.join("\n"));
  }
  for (const wrong of ["        FOO  1\n", "", "\u00e4\n", "        .thread 0\n        SET  X=1\n", "        .thread 9\n", "        .thread 0\n        LDI r0, 999\n        HALT\n"]) given(wrong);
  fs.writeFileSync(path.join(folder, "sources.json"), JSON.stringify(sources));
  console.log(JSON.stringify({ names, failed }));
})();
