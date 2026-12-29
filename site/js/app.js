/* The page: buttons, the running session, and what is shown at the cursor. */
(function () {
  "use strict";
  const Modus = globalThis.Modus;
  const { Session, image, episodes: E, programs: P } = Modus;
  const { Waves, Memory, readColours, time } = Modus.view;
  const $ = (id) => document.getElementById(id);
  const make = (tag, props = {}, ...children) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  };
  const SPEEDS = [1000, 5000, 20000, 100000, 1000000]; // times slower than the chip
  const RANGE = 45000; // cycles in view while it plays: about nine bytes of UART
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  const waves = new Waves($("waves")), memory = new Memory($("memory"));
  const assemble = Modus.assemblerWorker();

  let session = new Session();
  let queue = []; // protocols that the tour has still to load
  let tour = null; // the stages of the tour, in its order
  let playing = false, follow = true, cursor = 0, rest = 0, then = 0;
  let range = { from: 0, span: RANGE };
  let shown = null; // the stage whose program is on the right, if someone chose it
  let drawn = null; // the image in #source
  let items = [], old = -1; // readings, and the cycle they belong to
  let dirty = true;
  let broken = false; // an error of this page stopped the session

  // --- programs ------------------------------------------------------------------------------

  /** The programs of the repository need no assembler: their words are in gen/. Only the line of each word is asked for once. */
  const lines = {};
  const local = Modus.loadAssembler().then((run) => {
    for (const key of Object.keys(P)) lines[key] = run(P[key].source, true).lines;
  });
  function stored(key) {
    const p = P[key];
    const made = image(E.episodes[key].name, key, p.source, p.words.map((w) => (typeof w === "string" ? parseInt(w, 16) : w)), lines[key], p.certificate);
    made.file = p.moved ? `${p.file}, placed behind the UART program` : p.file;
    return made;
  }

  /** What is connected to a program from the editor, and which pins to show. */
  function episodeFor(key, source, certificate) {
    if (key !== "own") return certificate ? E.episodes[key] : { ...E.episodes[key], speed: 1 };
    const rows = [];
    for (const [, way, , port, bit] of source.matchAll(/^[^;\n]*?\bCFG\s+(OUT|IN)(\d)\s*,\s*(ui|uo|uio)([0-7])\b/gim)) {
      const pin = `${{ ui: "ui_in", uo: "uo_out", uio: "uio" }[port.toLowerCase()]}[${bit}]`;
      if (!rows.some((r) => r[0] === pin)) rows.push([pin, `${port}${bit}`, way.toUpperCase() === "OUT" ? "from the chip" : "to the chip"]);
    }
    return { name: E.own.name, about: E.own.about, rows, speed: 1, origin: 0, last: E.own.cycles, host: [], devices: [], decoders: [] };
  }

  function load(made, episode, options = {}) {
    if (!options.tour) {
      tour = null;
      queue = [];
    }
    if (made.key === "uart") {
      const bit = /^\s*\.equ\s+BIT\s+(0x[\da-f]+|\d+)/im.exec(made.source); // the other side is set to the rate of the program
      options.uartBit = bit ? Number(bit[1]) : E.uart_bit;
    }
    if (!$("text").value) $("text").value = E.text; // the other side always sends something: show what
    session.text = $("text").value;
    const stage = session.load(made, episode, options);
    shown = null;
    follow = true;
    old = -1;
    const words = [];
    if (episode.speed > 1 && stage.changed) {
      words.push(`${made.label} is slow. For this run the host shortened ${stage.changed} times in the program, and the other side is faster too: everything runs ${episode.speed} times as fast as on a real bus. The certificate allows it.`);
    }
    if (episode.warning) words.push(episode.warning);
    if (stage.stopped.length) words.push(`It needs the place of ${stage.stopped.join(" and ")}, so that stops. The other programs go on.`);
    $("note").textContent = [episode.about, ...words].join(" ");
    return stage;
  }

  const show = (id) => $(id).scrollIntoView({ behavior: calm.matches ? "auto" : "smooth" });

  /** The chip after power-on. */
  function renew() {
    session = new Session();
    [queue, tour, shown, cursor, items, old, broken] = [[], null, null, 0, [], -1, false];
    range = { from: 0, span: RANGE };
    $("note").textContent = "";
    $("error").hidden = true;
    play(false);
  }
  /** An error of this page. It says so and stops; the next program goes into a new chip. */
  function failed(problem) {
    console.warn(problem);
    queue = [];
    playing = false;
    dirty = !broken; // once more, for the buttons
    broken = true;
    $("error").textContent = `The simulation stopped because of an error in this page, not in the chip: ${problem.message || problem}. The next program that you load goes into a new, empty chip.`;
    $("error").hidden = false;
  }
  const guarded = (action) => (...given) => {
    try {
      action(...given);
    } catch (problem) {
      failed(problem);
    }
  };

  function startTour() {
    renew();
    queue = [...E.tour];
    tour = E.tour.map((key) => ({ key, stage: null }));
    nextOfTour();
    show("h-memory");
    calm.matches ? finish() : play(true);
  }
  function nextOfTour() {
    const key = queue.shift();
    tour.find((t) => t.key === key).stage = load(stored(key), E.episodes[key], { tour: true });
  }

  // --- time ----------------------------------------------------------------------------------

  function play(on) {
    playing = on && (session.bench.cycle < session.end || queue.length > 0);
    if (playing) follow = true;
    then = 0;
    rest = 0;
    dirty = true;
    if (!playing) old = -1;
  }
  /** Runs up to `target`, and loads the next protocol of the tour when one is over. */
  function advance(target) {
    const bench = session.bench;
    while (bench.cycle < target) {
      if (bench.cycle >= session.end) {
        if (!queue.length) return play(false);
        nextOfTour();
      }
      bench.runUntil(Math.min(target, session.end));
    }
    if (bench.cycle >= session.end && !queue.length) play(false);
  }
  function finish() {
    do advance(session.end + 1);
    while (queue.length || session.bench.cycle < session.end);
    showAll();
  }
  function showAll() {
    follow = false;
    range = { from: 0, span: Math.max(session.bench.cycle, 1000) };
    cursor = Math.max(0, session.bench.cycle - 1);
    dirty = true;
  }

  function tick(now) {
    requestAnimationFrame(tick); // first: the page goes on after an error
    guarded(frame)(now);
  }
  function frame(now) {
    if (playing) {
      const dt = then ? Math.min(now - then, 100) / 1000 : 0;
      then = now;
      rest += (dt * Modus.CLOCK_HZ) / Number($("speed").value);
      const steps = Math.floor(rest);
      rest -= steps;
      const before = session.bench.cycle;
      if (steps) advance(before + steps);
      if (follow) {
        cursor = Math.max(0, session.bench.cycle - 1);
        const front = range.from + range.span * 0.85;
        if (cursor > front || cursor < range.from) range.from = Math.max(0, cursor - range.span * 0.85);
      }
      light(before);
      dirty = true;
    }
    if (dirty) {
      dirty = false;
      draw(now);
    }
  }

  // --- drawing -------------------------------------------------------------------------------

  /** The stages with a place in the picture: the last UART, and the last three others or the one at the cursor. */
  function groups() {
    const now = session.bench.cycle, out = [];
    const begun = session.stages.filter((s) => s.begin <= now);
    const uart = begun.filter((s) => s.image.key === "uart").pop(), others = begun.filter((s) => s.image.key !== "uart");
    const chosen = shown || session.stages.find((s) => s.run <= cursor && cursor < s.end && s.image.key !== "uart");
    const last = others.slice(-3);
    if (chosen && others.includes(chosen) && !last.includes(chosen)) last[0] = chosen;
    for (const stage of [uart, ...last]) {
      if (!stage) continue;
      const threads = [...stage.image.entries.keys()];
      const rows = stage.episode.rows.map(([pin, name, who]) => {
        const [, port, bit] = /^(\w+)\[(\d)\]$/.exec(pin), short = `${{ ui_in: "ui", uo_out: "uo", uio: "uio" }[port]}${bit}`;
        const owner = stage.image.certificate && stage.image.certificate.threads.find((t) => t.pins.includes(short));
        const from = who === "from the chip" || who === "both sides";
        const thread = from ? (owner ? owner.thread : threads[0]) : null;
        return {
          name, asked: thread === null ? [] : session.asked(stage, thread, Number(bit) + (port === "uio" ? 8 : 0)), pin: short, who, line: Modus.Trace.line(pin), both: port === "uio", thread,
          items: items.filter((i) => i.pin === pin && i.about === (stage.image.key === "uart" ? "UART" : stage.image.label) && i.begin >= stage.begin && i.begin < stage.gone),
        };
      });
      const list = threads.sort().join(" and ");
      out.push({ title: `${stage.image.label}, thread${threads.length > 1 ? "s" : ""} ${list}${stage.gone > now ? "" : stage.run >= stage.gone ? " (never ran)" : " (replaced)"}`, begin: stage.begin, end: stage.gone, rows });
    }
    if (begun.length) {
      const host = items.filter((i) => i.kind === "host");
      out.push({ title: "Host link: how programs and data get in", begin: 0, end: Infinity, rows: [{ name: "HCS_N", pin: "ui4", who: "to the chip", line: Modus.Trace.line("ui_in[4]"), both: false, thread: null, items: host }] });
    }
    return out;
  }

  let read = 0;
  function draw(now) {
    const bench = session.bench;
    if (old !== bench.cycle && (!playing || now - read > 200)) {
      read = now;
      old = bench.cycle;
      items = session.readings();
      words();
      steps();
    }
    waves.draw(bench.trace, groups(), range, cursor);
    memory.draw(session.stages, { from: 0, span: Math.max(bench.cycle, session.end, 1000) }, bench.cycle, range, cursor);
    const slow = Number($("speed").value).toLocaleString("en");
    $("where").textContent = bench.cycle ? `cursor: cycle ${cursor.toLocaleString("en")}, ${time(cursor)} after reset` : "";
    $("play").textContent = playing ? "Pause" : "Play";
    $("play").disabled = !playing && bench.cycle >= session.end && !queue.length;
    $("finish").disabled = $("play").disabled;
    const present = session.present().filter((s) => s.run <= bench.cycle).map((s) => s.image.label);
    $("state").textContent = !bench.cycle ? "The chip is empty." : `${present.length ? `In the chip: ${present.join(" and ")}. ` : ""}${playing ? `Shown ${slow} times slower than the chip.` : "Paused."}`;
    program();
  }

  function steps() {
    const now = session.bench.cycle;
    const all = tour ? tour.map((t) => ({ label: E.episodes[t.key].name, stage: t.stage })) : session.stages.map((s) => ({ label: s.image.label, stage: s }));
    $("steps").replaceChildren(...all.map(({ label, stage }) => {
      let text = "waits";
      if (stage) {
        const n = stage.image.words.length;
        if (now >= stage.gone) text = stage.run >= stage.gone ? "was interrupted before it ran" : "was replaced";
        else if (now > stage.run) text = `${n} words, runs since ${time(stage.run)}`;
        else text = `the host writes ${n} words`;
      }
      return make("li", { className: stage && now < stage.gone ? "" : "off" }, make("b", { textContent: label }), ` ${text}`);
    }));
  }

  function words() {
    const list = $("words"), all = session.summary(items).filter((i) => !(i.kind === "host" && i.short === "read")).slice(-400);
    const bottom = list.scrollHeight - list.scrollTop - list.clientHeight < 40;
    if (!all.length) return list.replaceChildren(make("li", { className: "none", textContent: "Nothing yet. Load a protocol above." }));
    list.replaceChildren(...all.map((item) => {
      const button = make("button", { type: "button", className: `${item.kind === "host" ? "host" : ""} ${item.bad ? "bad" : ""}` },
        make("span", { className: "when", textContent: time(item.begin) }), make("span", { className: "who", textContent: item.about }), make("span", { className: "say", textContent: item.text }));
      button.onclick = () => look(item);
      return make("li", {}, button);
    }));
    if (bottom && playing) list.scrollTop = list.scrollHeight;
  }

  function look(item) {
    play(false);
    follow = false;
    shown = null;
    const span = Math.max((item.end - item.begin) * 1.3, 200);
    range = { from: Math.max(0, item.begin - span * 0.12), span };
    cursor = item.begin;
    dirty = true;
  }

  // --- the program at the cursor ---------------------------------------------------------------

  function stageShown() {
    if (shown) return shown;
    const here = session.stages.filter((s) => s.run <= cursor && cursor < s.gone);
    return here[here.length - 1] || session.stages[session.stages.length - 1] || null;
  }

  function program() {
    const stage = stageShown();
    const tabs = session.stages.filter((s) => s === stage || (s.run <= cursor && cursor < s.gone));
    const sign = tabs.map((s) => session.stages.indexOf(s)).join() + "/" + session.stages.indexOf(stage) + session.stages.length;
    if ($("tabs").dataset.sign !== sign) {
      $("tabs").dataset.sign = sign;
      $("tabs").replaceChildren(...tabs.map((s) => {
        const button = make("button", { type: "button", textContent: s.image.label, onclick: () => { shown = s; dirty = true; } });
        button.setAttribute("aria-pressed", String(s === stage));
        return button;
      }));
    }
    if (!stage) {
      if (drawn !== null || !$("source").textContent) $("source").textContent = "  No program yet.";
      $("cert-about").textContent = "It appears here with the program.";
      $("cert").replaceChildren();
      $("file").textContent = "";
      $("threads").replaceChildren();
      drawn = null;
      return;
    }
    if (drawn !== stage.image) source(stage.image);
    const text = stage.image.source.split("\n"), marks = new Map(), rows = [];
    for (const thread of [...stage.image.entries.keys()].sort()) {
      const now = session.instruction(thread, cursor);
      const name = make("b", { className: `t${thread}`, textContent: `Thread ${thread}` });
      if (!now || now.stage !== stage || now.line === null) rows.push(make("li", {}, name, now ? " runs another program" : " does not run"));
      else {
        marks.set(now.line, [...(marks.get(now.line) || []), thread]);
        const waits = now.end === null || now.end - now.begin > 3 ? `, waits since ${time(now.begin)}` : "";
        const faults = Modus.FAULTS.filter((_, i) => (now.faults >> i) & 1);
        rows.push(make("li", {}, name, ` line ${now.line}: `, make("code", { textContent: text[now.line - 1].replace(/;.*/, "").replace(/^\w+:/, "").trim().replace(/\s+/g, " ") }), waits, faults.length ? `, fault ${faults.join(", ")}` : ""));
      }
    }
    $("threads").replaceChildren(...rows);
    for (const row of $("source").querySelectorAll(".now")) {
      row.classList.remove("now", "on", "t0", "t1", "t2", "t3");
      row.children[1].textContent = "";
    }
    let first = null;
    for (const [line, threads] of marks) {
      const row = $("source").children[line - 1];
      row.classList.add("now", "on", `t${threads[0]}`);
      row.children[1].textContent = threads.map((t) => `T${t}`).join("");
      first = first || row;
    }
    // While it runs fast the text stands still. Else the line of the first thread is kept in view.
    if (first && (!playing || Number($("speed").value) >= 1000000)) {
      const box = $("source"), top = first.offsetTop - box.offsetTop;
      if (top < box.scrollTop + 20 || top > box.scrollTop + box.clientHeight - 40) box.scrollTop = top - box.clientHeight / 2;
    }
  }

  /** While it plays: a glow on every line that ran since the last picture. */
  function light(before) {
    const stage = stageShown();
    if (!stage || drawn !== stage.image) return;
    for (const row of $("source").querySelectorAll(".on:not(.now)")) row.classList.remove("on");
    for (const thread of stage.image.entries.keys()) {
      const h = session.bench.history[thread], seen = new Set();
      for (let i = h.sigma.length - 1; i >= 0 && h.sigma.data[i] >= before && seen.size < 200; i--) seen.add(h.pc.data[i]);
      for (const address of seen) {
        const line = stage.image.lines[address - stage.image.base], row = line && $("source").children[line - 1];
        if (row && !row.classList.contains("now")) {
          row.classList.remove("t0", "t1", "t2", "t3");
          row.classList.add("on", `t${thread}`);
        }
      }
    }
  }

  function source(made) {
    drawn = made;
    const box = $("source");
    box.replaceChildren(...made.source.replace(/\n$/, "").split("\n").map((text, i) => {
      const cut = text.indexOf(";"), code = make("span", { textContent: cut < 0 ? text : text.slice(0, cut) });
      if (cut >= 0) code.append(make("span", { className: "c", textContent: text.slice(cut) }));
      return make("div", {}, make("span", { className: "n", textContent: i + 1 }), make("span", { className: "m" }), code);
    }));
    const start = made.lines[0] || 1;
    box.scrollTop = Math.max(0, (start - 2) * 18);
    $("file").replaceChildren(make("code", { textContent: made.file || "from the editor below" }), ` ${made.words.length} of 256 words. `, make("button", { type: "button", textContent: "Change it", onclick: () => edit(made.key, made.source, "", true) }));
    certificate(made);
  }

  function certificate(made) {
    const c = made.certificate;
    if (!c) {
      $("cert-about").textContent = "None: the assembler refused this program. It runs here only because you asked for it.";
      return $("cert").replaceChildren();
    }
    const events = c.threads.flatMap((t) => t.events.map((e) => ({ ...e, thread: t.thread })));
    const unique = [...new Map(events.map((e) => [`${e.thread} ${e.line}`, e])).values()];
    const least = Math.min(...events.map((e) => e.spare_cycles));
    $("cert-about").textContent = `Written by the assembler before the program ever runs. For each timed instruction: how many cycles later it could start and still act in the right cycle. The least here is ${least}. One more instruction costs 4 cycles.`;
    const head = make("tr", {}, ...["Line", "Instruction", "Thread", "Spare"].map((t, i) => make("th", { textContent: t, className: i === 0 || i === 3 ? "num" : "", scope: "col" })), make("th", { scope: "col", textContent: "Try" }));
    const text = made.source.split("\n");
    $("cert").replaceChildren(make("thead", {}, head), make("tbody", {}, ...unique.map((e) => {
      const button = make("button", { type: "button", textContent: "+ 1 instruction", onclick: () => slower(made, e.line) });
      button.setAttribute("aria-label", `Put one more instruction before line ${e.line}`);
      return make("tr", {}, make("td", { className: "num", textContent: e.line }), make("td", { textContent: text[e.line - 1].replace(/;.*/, "").replace(/^\w+:/, "").trim().replace(/\s+/g, " ") }),
        make("td", { textContent: e.thread }), make("td", { className: `num ${e.spare_cycles < 4 ? "zero" : ""}`, textContent: e.spare_cycles }), make("td", {}, button));
    })));
  }

  // --- the editor ------------------------------------------------------------------------------

  let editing = "own", result = null, request = 0;

  function edit(key, text, about, go) {
    editing = key;
    $("edit").value = text;
    $("change-about").textContent = about;
    stale();
    numbers();
    if (go) show("h-change");
  }
  function stale() {
    request++;
    result = null;
    $("answer").replaceChildren();
    $("answer").className = "answer";
    $("load").hidden = true;
    $("assemble").disabled = false;
    $("assemble").textContent = "Assemble";
  }
  function numbers() {
    $("numbers").textContent = Array.from({ length: $("edit").value.split("\n").length }, (_, i) => i + 1).join("\n");
    $("numbers").scrollTop = $("edit").scrollTop;
  }
  function mark(line) {
    const box = $("edit"), at = box.value.split("\n").slice(0, line - 1).join("\n").length + (line > 1 ? 1 : 0), end = box.value.indexOf("\n", at);
    box.setSelectionRange(at, end < 0 ? box.value.length : end);
    box.scrollTop = Math.max(0, (line - 8) * 19);
    box.scrollLeft = 0;
    numbers();
  }

  async function run() {
    const text = $("edit").value, number = ++request;
    $("assemble").disabled = true;
    $("assemble").textContent = "Assembling…";
    let answer;
    try {
      answer = await assemble(text);
    } catch (problem) {
      answer = { kind: "broken", message: String(problem.message || problem) };
    }
    if (number !== request) return;
    stale();
    result = { ...answer, source: text };
    const box = $("answer");
    if (answer.kind === "ok") {
      const events = answer.certificate.threads.flatMap((t) => t.events), least = events.length ? Math.min(...events.map((e) => e.spare_cycles)) : null;
      box.className = "answer ok";
      box.append(make("p", {}, make("strong", { textContent: "Accepted. " }), `${answer.words.length} words. ${least === null ? "It has no timed instruction." : `Each of its ${new Set(events.map((e) => e.line)).size} timed instructions acts in its exact cycle, as long as the host does not stop the program and it gets its pins. The least spare is ${least} cycles.`}`));
      $("load").textContent = "Load it into the running chip";
      $("load").hidden = false;
    } else if (answer.kind === "broken") {
      box.className = "answer no";
      box.append(make("p", { textContent: `The assembler did not run in this browser: ${answer.message}` }));
    } else {
      const tooLate = answer.kind === "late" && answer.message.includes("too late"); // the same check refuses other things too
      box.className = "answer no";
      box.append(make("p", {}, make("strong", { textContent: tooLate ? "Refused, because a timed instruction could come late. " : answer.kind === "late" ? "Refused by the timing check. " : "Refused. " }), "The assembler says:"), make("pre", { textContent: `${answer.line}: ${answer.message}` }));
      mark(answer.line);
      if (answer.kind === "late") {
        box.append(make("p", { textContent: `The command line tool writes no program in this case. This page can load it anyway, so that you can see what the chip would do${tooLate ? ": an instruction that is late sets a fault, LATE, that the host can read" : ""}.` }));
        $("load").textContent = "Load it anyway";
        $("load").hidden = false;
      }
    }
  }

  async function loadEdited() {
    if (!result) return;
    await local;
    const change = E.changes.find((c) => apply(c) === result.source), key = editing;
    const name = key === "own" ? E.own.name : `${E.episodes[key].name}, changed`;
    const made = image(name, key, result.source, result.words, result.lines, result.certificate || null, result.certificate ? null : result);
    made.file = change ? `${P[change.program].file}, changed: ${change.name}` : null;
    if (broken) renew();
    if (session.bench.cycle === 0 && key !== "uart") first();
    load(made, episodeFor(key, result.source, result.certificate));
    show("h-memory");
    calm.matches ? finish() : play(true);
  }

  function slower(made, line) {
    const all = made.source.split("\n"), text = all[line - 1], label = /^(\w+:)(\s*)/.exec(text);
    all[line - 1] = `${(label ? label[1] : "").padEnd(8)}NOP                             ; one more instruction\n        ${text.slice(label ? label[0].length : 0).trimStart()}`;
    edit(made.key, all.join("\n"), `One more instruction before line ${line}.`, true);
    run();
  }

  const apply = (change) => change.replace.reduce((text, [from, to]) => text.replace(from, () => to), P[change.program].source);

  // --- buttons ---------------------------------------------------------------------------------

  /** A chip that has just been switched on gets the UART first, so that something runs while the next program is loaded. */
  function first() {
    load(stored("uart"), E.episodes.uart);
    session.bench.runUntil(session.end);
  }
  function choose(key) {
    if (broken) renew();
    if (session.bench.cycle === 0 && key !== "uart") first();
    if (session.bench.cycle < session.end && !playing) session.bench.runUntil(session.end);
    load(stored(key), E.episodes[key]);
    range = { from: Math.max(0, session.bench.cycle - RANGE * 0.2), span: RANGE };
    show("h-memory");
    calm.matches ? finish() : play(true);
  }
  function zoom(factor, at = cursor) {
    const span = Math.min(Math.max(range.span * factor, 60), Math.max(session.bench.cycle * 1.2, RANGE));
    const inside = at >= range.from && at <= range.from + range.span ? at : range.from + range.span / 2;
    range = { from: Math.max(0, inside - ((inside - range.from) / range.span) * span), span };
    dirty = true;
  }
  function setCursor(cycle, stay) {
    if (!session.bench.cycle) return;
    play(false);
    follow = false;
    cursor = Math.min(Math.max(0, cycle), session.bench.cycle - 1);
    if (!stay && (cursor < range.from || cursor > range.from + range.span)) range.from = Math.max(0, cursor - range.span / 2);
    dirty = true;
  }

  function wire() {
    $("tour").onclick = guarded(startTour);
    $("finish").onclick = guarded(finish);
    $("play").onclick = () => play(!playing);
    $("in").onclick = () => zoom(1 / 2);
    $("out").onclick = () => zoom(2);
    $("all").onclick = () => { play(false); showAll(); };
    $("back").onclick = () => setCursor(cursor - 1);
    $("forth").onclick = () => setCursor(cursor + 1);
    $("reset").onclick = renew;
    $("speed").append(...SPEEDS.map((s) => make("option", { value: s, textContent: `1 / ${s.toLocaleString("en")}`, selected: s === 5000 })));
    $("text").value = $("text").placeholder = E.text;
    $("text").oninput = () => { $("text").value = $("text").value.replace(/[^ -~]/g, ""); };
    $("protocols").append(...E.order.map((key) => make("button", { type: "button", textContent: E.episodes[key].name, onclick: guarded(() => choose(key)) })));

    const starts = [["own", "Empty start", E.own.source, E.own.about], ...E.changes.map((c) => [c.program, `${E.episodes[c.program].name}: ${c.name}`, apply(c), c.about, true])];
    $("changes").append(...starts.map(([key, name, text, about, go]) => make("button", { type: "button", textContent: name, onclick: () => { edit(key, text, about); if (go) run(); } })));
    $("assemble").onclick = run;
    $("load").onclick = () => loadEdited().catch(failed);
    $("edit").oninput = () => { stale(); numbers(); };
    $("edit").onscroll = numbers;
    edit("own", E.own.source, E.own.about);

    const canvas = $("waves"), fingers = new Map();
    let moved = 0, pinch = 0;
    canvas.onpointerdown = (e) => {
      canvas.setPointerCapture(e.pointerId);
      fingers.set(e.pointerId, e);
      moved = 0;
    };
    canvas.onpointermove = (e) => {
      const last = fingers.get(e.pointerId);
      if (!last) return;
      const dx = e.offsetX - last.offsetX, width = canvas.clientWidth - waves.gutter;
      fingers.set(e.pointerId, e);
      moved += Math.abs(dx);
      if (fingers.size === 2) {
        const [a, b] = [...fingers.values()], apart = Math.abs(a.offsetX - b.offsetX);
        if (pinch && apart > 20) zoom(pinch / apart, waves.cycle((a.offsetX + b.offsetX) / 2, range));
        pinch = apart;
      } else if (moved > 4) {
        follow = false;
        range.from = Math.max(-range.span * 0.02, range.from - (dx / width) * range.span);
        dirty = true;
      }
    };
    canvas.onpointerup = canvas.onpointercancel = (e) => {
      if (e.type === "pointerup" && moved <= 4 && fingers.size === 1) setCursor(waves.cycle(e.offsetX, range), true);
      fingers.delete(e.pointerId);
      pinch = 0;
    };
    canvas.addEventListener("wheel", (e) => {
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        zoom(Math.exp(e.deltaY * 0.01), waves.cycle(e.offsetX, range));
      } else if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        e.preventDefault();
        follow = false;
        range.from = Math.max(0, range.from + (e.deltaX / canvas.clientWidth) * range.span);
        dirty = true;
      }
    }, { passive: false });
    canvas.onkeydown = (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const step = e.shiftKey ? 1 : Math.max(1, Math.round(range.span / 100));
      const keys = {
        ArrowLeft: () => setCursor(cursor - step), ArrowRight: () => setCursor(cursor + step), Home: () => setCursor(0), End: () => setCursor(Infinity),
        PageUp: () => { follow = false; range.from = Math.max(0, range.from - range.span * 0.8); dirty = true; }, PageDown: () => { follow = false; range.from += range.span * 0.8; dirty = true; },
        "+": () => zoom(1 / 2), "=": () => zoom(1 / 2), "-": () => zoom(2), " ": () => play(!playing),
      };
      if (!keys[e.key]) return;
      e.preventDefault();
      keys[e.key]();
    };
    const move = (e) => {
      if (!session.bench.cycle || !(e.buttons & 1)) return;
      const at = memory.cycle(e.offsetX, { from: 0, span: Math.max(session.bench.cycle, session.end, 1000) });
      setCursor(at);
      range.from = Math.max(0, cursor - range.span / 2);
    };
    $("memory").onpointerdown = $("memory").onpointermove = move;

    const redraw = () => { readColours(); dirty = true; };
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", redraw);
    addEventListener("resize", redraw);

    $("count").textContent = Modus.facts.find((f) => f.id === "count").text;
    $("facts").append(...Modus.facts.filter((f) => f.id !== "count").map((f) => make("li", {}, `${f.text} `, make("small", { textContent: f.file }))));
    const files = new Set(["model/chip.py", "spec/isa.yaml", "spec/architecture.md", "tools/asm/src/", ...Modus.facts.map((f) => f.file), ...Object.values(P).map((p) => p.file), ...Object.values(E.episodes).map((e) => e.scenario)]);
    $("sources").append(...[...files].sort().map((f) => make("li", { textContent: f })));
  }

  readColours();
  wire();
  const buttons = [...document.querySelectorAll("#tour, #protocols button")];
  buttons.forEach((b) => (b.disabled = true));
  local.then(() => buttons.forEach((b) => (b.disabled = false)), (problem) => {
    $("note").textContent = `This browser cannot run the page: ${problem.message}`;
  });
  Modus.page = { get session() { return session; }, get playing() { return playing; } }; // for the tests
  requestAnimationFrame(tick);
})();
