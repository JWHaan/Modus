/* One chip from power-on to the next: which programs are in it, what the host does, and what was connected when.
 *
 * Everything the chip gets to know goes through its pins: a program is loaded by frames of the host link, while the other threads run.
 */
(function () {
  "use strict";
  const Modus = globalThis.Modus;
  const { Bench, REGISTERS: R } = Modus;
  const LEAD = 200; // cycles of rest before the host begins
  const TAIL = 3000; // cycles shown after the last event
  const UART_PINS = { data: "ui_in[3]" };

  /** The number of an event of the UART sender: 10 bits for each byte, and the echo ends 12 bits later than it. */
  const echoEnd = (bytes, bit) => (10 * bytes + 12) * bit;

  /** What load() needs, from an entry of gen/programs.js or from an answer of the assembler. `lines` gives the source line of each word. */
  function image(label, key, source, words, lines, certificate, late) {
    const base = certificate ? certificate.base : late.base;
    const entries = new Map();
    for (const [thread, entry] of certificate ? certificate.threads.map((t) => [t.thread, t.entry]) : late.entries) if (!entries.has(thread)) entries.set(thread, entry);
    return { label, key, source, words, lines, certificate, base, entries };
  }

  class Session {
    constructor() {
      this.bench = new Bench();
      this.stages = [];
      this.sender = null; // the UART sender: {begin, end}
      this.uartBit = Modus.episodes.uart_bit;
      this.uartRates = []; // [cycle, cycles per bit], for reading the pins
      this.end = 0; // nothing more is planned after this cycle
      this.planned = []; // frames of the host that lie ahead or are under way
      this.undo = []; // [cycle, function]: how to take back what load() wrote down, if its frame is dropped before that cycle
    }

    /** The stage whose program holds this address in this cycle, or null. */
    stageAt(address, cycle) {
      for (let i = this.stages.length - 1; i >= 0; i--) {
        const s = this.stages[i];
        if (s.run <= cycle && cycle < s.gone && address >= s.image.base && address < s.image.base + s.image.words.length) return s;
      }
      return null;
    }
    /** The stage whose instruction executed at this address. The first ones execute a few cycles before the frame that starts the thread ends, so before `run`. */
    owner(address, cycle) {
      return this.stages.find((s) => s.load && s.load[1] <= cycle && cycle < s.gone && address >= s.image.base && address < s.image.base + s.image.words.length) || null;
    }
    /** The stages whose program is in the chip now or will be. */
    present() { return this.stages.filter((s) => s.gone === Infinity); }

    /** Plans `back` for the case that something from cycle `begin` on is dropped before it begins. */
    unless(begin, back) { this.undo.push([begin, back]); }

    /**
     * Drops what is planned, except a frame that has begun and what belongs to its end. load() writes down the state after its frames
     * before they are sent, so each change whose frame is dropped is taken back here: a program whose stop frame never came still runs.
     */
    interrupt() {
      const bench = this.bench, now = bench.cycle;
      const open = this.planned.find((f) => f.begin < now && f.end >= now);
      const last = open ? open.end : now - 1;
      for (const cycle of [...bench.moves.keys()]) if (cycle > last) bench.moves.delete(cycle);
      bench.plugs = bench.plugs.filter(([cycle]) => cycle <= last);
      bench.free = Math.max(now + 1, last + 8);
      for (const [begin, back] of this.undo.reverse()) if (begin >= now) back(now);
      this.undo = [];
      this.planned = open ? [open] : [];
      this.end = now;
    }

    frame(kind, ...rest) {
      const frame = this.bench[kind](...rest);
      this.planned.push(frame);
      return frame;
    }

    /**
     * Loads `image` and plays `episode`: {host, devices, origin, last, speed}. `uartBit` is the rate of the sender on the other side, if the program is an UART.
     * Programs whose words or threads it needs are stopped. All others go on.
     */
    load(image, episode, { uartBit, group } = {}) {
      const bench = this.bench;
      if (bench.cycle < this.end) this.interrupt();
      bench.until(Math.max(bench.cycle, bench.cycle ? this.end : 0) + LEAD);
      const last = image.base + image.words.length;
      const clash = this.present().filter((s) => (image.base < s.image.base + s.image.words.length && s.image.base < last) || [...image.entries.keys()].some((t) => s.image.entries.has(t)));
      const threads = (stages) => stages.reduce((mask, s) => [...s.image.entries.keys()].reduce((m, t) => m | (1 << t), mask), 0);
      const staying = threads(this.present().filter((s) => !clash.includes(s)));
      const stage = { image, episode, group, begin: bench.free, stopped: clash.map((s) => s.image.label), gone: Infinity, devices: [] };
      const isUart = image.key === "uart", bit = this.uartBit;
      if (isUart) this.uartBit = uartBit || Modus.episodes.uart_bit;
      this.planned = this.planned.filter((f) => f.end >= bench.cycle); // the open frame that interrupt() left
      this.undo = [];
      this.unless(stage.begin, () => { this.stages = this.stages.filter((s) => s !== stage); }); // nothing of it reached the chip

      if (clash.length) {
        const { begin, end: stop } = this.frame("write", R.RUN, [staying]);
        for (const s of clash) {
          const { gone, end } = s;
          this.unless(begin, () => Object.assign(s, { gone, end }));
          s.gone = stop;
          s.end = Math.min(s.end, stop);
        }
        bench.at(stop, () => clash.forEach((s) => s.devices.forEach((d) => bench.unplug(d))));
        if (clash.some((s) => s.image.key === "uart")) {
          this.send(begin, null);
          bench.at(stop, () => this.silence());
        }
      }
      // The UART goes on during the load, and so does the one that talks to it.
      const uart = isUart ? null : this.present().find((s) => s.image.key === "uart");
      if (uart) this.talk(Math.max(stage.begin, uart.run + 2000)); // it may have started just now

      let words = image.words;
      if (episode.speed > 1 && image.certificate) {
        stage.changed = 0;
        words = Modus.patched(words, image.certificate, (value, { low, high }) => {
          const faster = value / episode.speed;
          if (!Number.isInteger(faster) || faster < low || faster > high) return null;
          stage.changed++;
          return faster;
        });
      }
      this.frame("write", R.PPTR, [image.base]);
      const data = this.frame("write", R.PDATA, words);
      stage.load = [data.begin, data.end];
      this.unless(data.begin, () => { stage.load = null; });
      for (const [thread, entry] of image.entries) this.frame("write", R.ENTRY + thread, [entry]);
      const run = this.frame("write", R.RUN, [staying | threads([stage])]);
      stage.run = run.end;
      this.stages.push(stage);
      this.unless(run.begin, (now) => { // it never ran
        stage.gone = stage.end = now;
        this.uartBit = bit;
      });

      const start = Math.ceil((run.end + 100) / 4) * 4; // a multiple of 4: each event keeps its phase in the rotation of the threads
      bench.at(run.begin, () => {
        for (const { kind, pins, config } of episode.devices) stage.devices.push(bench.plug(kind, pins, config || {}, start - episode.origin - 2));
      });
      for (const action of episode.host) {
        if (action.at) bench.until(start + action.at);
        if (action.write !== undefined) this.frame("write", action.write, action.words);
        else this.frame("read", action.read, action.count);
      }
      if (isUart) {
        const rate = this.uartBit; // the next load may change it before this frame ends
        bench.at(run.end, () => this.uartRates.push([run.end, rate]));
        this.talk(start + 2000);
      }
      stage.end = Math.max(start + episode.last, bench.free) + TAIL;
      this.end = Math.max(stage.end, this.sender ? this.sender.end + TAIL : 0);
      stage.end = Math.max(stage.end, isUart ? this.end : 0);
      return stage;
    }

    /** The other side of the UART sends the text once, from cycle `begin` on, unless it is still sending. */
    talk(begin) {
      if (this.sender && this.sender.end > begin) return;
      const bytes = [...this.text].map((c) => c.charCodeAt(0) & 255), bit = this.uartBit;
      const sender = { begin, end: begin + echoEnd(bytes.length, bit) + bit };
      this.send(begin, sender);
      this.bench.at(begin, () => {
        if (this.sender !== sender) return; // interrupt() took it back
        if (this.wire) this.bench.unplug(this.wire);
        this.wire = this.bench.plug("uart_sender", UART_PINS, { cycles_per_bit: bit, bytes }, this.bench.cycle);
      });
    }
    /** From cycle `begin` on `sender` is the one that sends, or nobody. */
    send(begin, sender) {
      const before = this.sender;
      this.unless(begin, () => { this.sender = before; });
      this.sender = sender;
    }
    silence() {
      if (this.wire) this.bench.unplug(this.wire);
      this.wire = null;
    }
    get text() { return this.given || Modus.episodes.text; }
    set text(value) { this.given = value; }

    /** The instruction of a thread in this cycle: {thread, address, begin, end, stage, line}, `end` null while it waits. Null if it runs none. */
    instruction(thread, cycle) {
      const h = this.bench.history[thread], i = h.at(cycle), now = this.bench.chip.threads[thread].current;
      let found = null;
      if (i >= 0 && cycle <= h.epsilon.data[i] + 3) found = { address: h.pc.data[i], begin: h.sigma.data[i], end: h.epsilon.data[i], faults: h.faults.data[i] };
      else if (now && now.sigma <= cycle && cycle >= (i < 0 ? 0 : h.epsilon.data[i])) found = { address: now.pc, begin: now.sigma, end: null, faults: now.faults };
      if (!found) return null;
      const stage = this.stageAt(found.address, found.begin);
      return { thread, ...found, stage, line: stage ? stage.image.lines[found.address - stage.image.base] : null };
    }

    /** What the pins and the host link say, in plain words, from the beginning to now: {begin, end, text, ...} in the order of time. */
    readings() {
      const { trace, frames } = this.bench, now = trace.now, items = [];
      this.uartRates.forEach(([from, bit], i) => {
        const to = i + 1 < this.uartRates.length ? this.uartRates[i + 1][0] : now;
        for (const [pin, who] of [["ui_in[3]", "sent to the chip"], ["uo_out[4]", "the chip sent back"]]) {
          for (const item of Modus.readPins("uart", trace, { data: pin }, { bit, who }, from, to)) items.push({ ...item, pin, about: "UART", kind: pin === "ui_in[3]" ? "in" : "out" });
        }
      });
      for (const stage of this.stages) {
        if (stage.image.key === "uart" || stage.run > now || stage.run >= stage.gone) continue;
        for (const { kind, pins, settings } of stage.episode.decoders || []) {
          for (const item of Modus.readPins(kind, trace, pins, settings, stage.run, Math.min(stage.gone, now))) {
            items.push({ ...item, pin: pins[item.role] || null, about: stage.image.label, kind: "bus" });
          }
        }
      }
      items.push(...this.faults());
      for (const frame of frames) items.push({ begin: frame.begin, end: frame.end, about: "Host", kind: "host", ...this.host(frame) });
      return items.sort((a, b) => a.begin - b.begin);
    }

    /** Pins that a program did not get, and for a program from the editor, which no host asks for its state, the first of each other fault. */
    faults() {
      const { claims, late } = this.bench, items = [], seen = new Set();
      for (const { cycle, thread, address, pin, got } of claims) {
        const stage = got ? null : this.owner(address, cycle), name = `${pin < 8 ? "uo" : "uio"}${pin & 7}`;
        if (!stage || seen.has(`${stage.run} ${thread} ${pin}`)) continue;
        seen.add(`${stage.run} ${thread} ${pin}`);
        const holder = pin === 5 ? "which belongs to the host link" : "which another thread holds";
        items.push({ begin: cycle, end: cycle, about: stage.image.label, kind: "fault", pin: pin < 8 ? `uo_out[${pin}]` : `uio[${pin - 8}]`, short: "PIN", bad: true,
          text: `thread ${thread} does not get ${name}, ${holder}. The chip sets the fault PIN, and this thread cannot move the pin` });
      }
      for (const [cycle, thread, address, faults] of late) {
        const stage = this.owner(address, cycle);
        if (!stage || stage.image.key !== "own") continue;
        for (const [i, name] of Modus.FAULTS.entries()) {
          if (!((faults >> i) & 1) || name === "PIN" || seen.has(`${stage.run} ${thread} ${name}`)) continue;
          seen.add(`${stage.run} ${thread} ${name}`);
          items.push({ begin: cycle, end: cycle, about: stage.image.label, kind: "fault", pin: null, text: `thread ${thread} sets the fault ${name}`, bad: true });
        }
      }
      return items;
    }
    /** Whether `thread` holds output `pin` (uio from 8 on) in a cycle of `stage`: [[cycle, got], ...] for each time it asked. */
    asked(stage, thread, pin) {
      return this.bench.claims.filter((c) => c.thread === thread && c.pin === pin && this.owner(c.address, c.cycle) === stage).map((c) => [c.cycle, c.got]);
    }

    /** readings() for the list: the bytes of an UART line that follow each other are one entry, and short frames of the host are left out. */
    summary(items) {
      const out = [], open = {};
      for (const item of items) {
        if (!item.text || item.minor) continue;
        if (item.about !== "UART") {
          out.push(item);
          continue;
        }
        let entry = open[item.kind];
        if (!entry || item.begin - entry.end > 3 * this.uartBit || item.bad !== entry.bad) out.push((entry = open[item.kind] = { ...item, bytes: [] }));
        entry.bytes.push(item.value);
        entry.end = item.end;
        const text = entry.bytes.map((b) => (b > 31 && b < 127 ? String.fromCharCode(b) : "?")).join("");
        entry.text = `${item.kind === "in" ? "the other side sent" : "the chip sent back"} "${text}"${item.bad ? ", with a wrong stop bit" : ""}`;
      }
      return out;
    }

    /** A frame of the host link in plain words. */
    host({ begin, read, register, words }) {
      const thread = register & 3, group = register >> 2, hexes = words.map((w) => Modus.hex(w, 4)).join(" ");
      const runs = (mask) => [0, 1, 2, 3].filter((t) => (mask >> t) & 1).join(", ") || "none";
      if (register === R.PDATA && !read) {
        const stage = this.stages.find((s) => s.load && s.load[0] === begin);
        return { short: "load", text: `writes ${words.length} words to the program memory${stage ? ` from address ${stage.image.base} on: ${stage.image.label}` : ""}` };
      }
      if (register === R.RUN) return { short: "RUN", text: `threads that run now: ${runs(words[0])}`, minor: true };
      if (register === R.PPTR) return { short: "PPTR", text: `sets the address in the program memory to ${words[0]}`, minor: true };
      if (group === R.ENTRY >> 2) return { short: "ENTRY", text: `thread ${thread} is to start at address ${words[0]}`, minor: true };
      if (group === R.TX >> 2) return { short: "TX", text: `gives thread ${thread} ${hexes}` };
      if (group === R.RX >> 2) return { short: "RX", text: `gets ${hexes} from thread ${thread}`, result: true };
      if (group === R.STAT >> 2) {
        const faults = Modus.FAULTS.filter((_, i) => (words[0] >> i) & 1);
        const state = words[0] & 32 ? "has halted" : words[0] & 64 ? "runs" : "is stopped";
        return { short: "STAT", text: `asks for the state of thread ${thread}: it ${state}, ${faults.length ? `faults: ${faults.join(", ")}` : "no fault"}`, bad: faults.length > 0 };
      }
      return { short: read ? "read" : "write", text: `${read ? "reads" : "writes"} register ${Modus.hex(register)}: ${hexes}` };
    }
  }

  Modus.Session = Session;
  Modus.image = image;
})();
