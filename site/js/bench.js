/* The board around the chip: the host that drives the host link, the devices on the buses, and the record of every pin.
 *
 * Cycle numbers are those of spec/architecture.md section 3: cycle 0 is the first one after reset. A device counts from the
 * end of reset at the pad, 2 cycles earlier, as in the project's scenarios.
 */
(function () {
  "use strict";
  const Modus = globalThis.Modus;
  const { Chip, Link, Growing, DEVICES } = Modus;
  const HALF = 8; // cycles of a level of HSCK, and of each pause of HCS_N: the shortest that section 7 allows
  const REST = 0b11011101; // HCS_N and the free inputs are 1; HSCK and ui[1] are 0, as in test/tb/loader.py
  const UNWRITTEN = 0xffff; // program words that nobody has written; the chip promises no value
  const PORT = { ui_in: 0, uo_out: 1, uio: 2 };

  /** "uio[3]" is {port: "uio", bit: 3}. */
  function pin(name) {
    const [, port, bit] = /^(ui_in|uo_out|uio)\[([0-7])\]$/.exec(name);
    return { port, bit: Number(bit) };
  }

  /** Every change of the 32 lines: ui, uo, uio at the pad, and the enables of uio. */
  class Trace {
    constructor() {
      this.now = -1; // the last cycle in here
      this.last = null;
      this.edges = Array.from({ length: 32 }, () => []); // [cycle, level, cycle, level, ...], the first entry is the first cycle
    }
    static line(name) {
      const { port, bit } = pin(name);
      return PORT[port] * 8 + bit;
    }
    push(c, ui, uo, uio, oe) {
      const now = (ui | (uo << 8) | (uio << 16) | (oe << 24)) >>> 0;
      let changed = this.last === null ? 0xffffffff : (now ^ this.last) >>> 0;
      for (let line = 0; changed; line++, changed >>>= 1) if (changed & 1) this.edges[line].push(c, (now >>> line) & 1);
      this.last = now;
      this.now = c;
    }
    /** Index of the entry that holds in cycle c, or -1. */
    index(line, c) {
      const edges = this.edges[line];
      let low = 0, high = edges.length / 2; // the first entry behind c is in low..high
      while (low < high) {
        const middle = (low + high) >> 1;
        if (edges[2 * middle] <= c) low = middle + 1;
        else high = middle;
      }
      return low - 1;
    }
    level(line, c) {
      const i = this.index(line, c);
      return i < 0 ? 1 : this.edges[line][2 * i + 1];
    }
  }

  /** The instructions of one thread: first slot, last slot, address and faults of each. */
  class History {
    constructor() {
      this.sigma = new Growing(Uint32Array);
      this.epsilon = new Growing(Uint32Array);
      this.pc = new Growing(Uint8Array);
      this.faults = new Growing(Uint8Array);
    }
    push(r) {
      this.sigma.push(r.sigma);
      this.epsilon.push(r.epsilon);
      this.pc.push(r.pc);
      this.faults.push(r.faults);
    }
    /** Index of the last instruction that begins in or before cycle c, or -1. */
    at(c) {
      let low = 0, high = this.sigma.length;
      while (low < high) {
        const middle = (low + high) >> 1;
        if (this.sigma.data[middle] <= c) low = middle + 1;
        else high = middle;
      }
      return low - 1;
    }
  }

  class Bench {
    constructor({ program, sink } = {}) {
      this.trace = new Trace();
      this.history = [0, 1, 2, 3].map(() => new History());
      this.frames = []; // of the host link
      this.late = []; // [cycle, thread, address, faults] of each instruction that set a fault
      this.claims = []; // {cycle, thread, address, pin, got} of each CFG OUTn that names a pin
      this.link = new Link((frame) => this.frames.push(frame));
      const link = this.link.sink(), more = sink || {};
      this.chip = new Chip(program || new Array(256).fill(UNWRITTEN), {
        ...more,
        lost: link.lost,
        host: (c, action, result) => {
          link.host(c, action, result);
          if (more.host) more.host(c, action, result);
        },
        instruction: (record) => {
          this.history[record.thread].push(record);
          if (record.faults) this.late.push([record.epsilon, record.thread, record.pc, record.faults]);
          if (this.chip.claim) this.claims.push({ cycle: record.epsilon, address: record.pc, ...this.chip.claim });
          if (more.instruction) more.instruction(record);
        },
      });
      this.link.chip = this.chip;
      this.ui = REST; // what the host drives
      this.moves = new Map(); // cycle: [[bit of ui, level], ...]
      this.devices = [];
      this.plugs = []; // [cycle, function], in order
      this.free = 8; // first cycle in which the host can begin a frame
      this.cycle = 0;
    }

    // --- the host: test/tb/loader.py ----------------------------------------------------------

    move(cycle, bit, level) {
      if (!this.moves.has(cycle)) this.moves.set(cycle, []);
      this.moves.get(cycle).push([bit, level]);
    }
    /** Waits until cycle `cycle`, or goes on at once if that has passed. */
    until(cycle) { this.free = Math.max(this.free, cycle); }
    frame(parts) {
      this.until(this.cycle + 1);
      const begin = this.free;
      let at = begin;
      this.move(at, Link.CS, 0);
      for (const [value, count] of parts) {
        for (let i = count - 1; i >= 0; i--) {
          this.move(at, Link.MOSI, (value >> i) & 1); // with the falling edge, or with HCS_N
          at += HALF;
          this.move(at, Link.SCK, 1);
          at += HALF;
          this.move(at, Link.SCK, 0);
        }
      }
      at += HALF;
      this.move(at, Link.CS, 1);
      this.free = at + HALF;
      return { begin, end: at };
    }
    write(register, words) { return this.frame([[register, 8], ...words.map((word) => [word, 16])]); }
    read(register, count) { return this.frame([[0x80 | register, 8], ...new Array(count).fill([0, 24])]); }

    // --- the devices --------------------------------------------------------------------------

    /** Connects a device now. `clock` is the cycle in which its own count is 0. */
    plug(kind, pins, config, clock = -2) {
      const device = new DEVICES[kind](config);
      device.now = this.cycle - clock - 1;
      const entry = { kind, device, pins: Object.entries(pins).map(([role, name]) => ({ role, ...pin(name) })), out: device.rest(), levels: {} };
      this.devices.push(entry);
      return entry;
    }
    unplug(entry) { this.devices = this.devices.filter((other) => other !== entry); }
    /** Calls `action` at the beginning of cycle `cycle`. */
    at(cycle, action) {
      this.plugs.push([cycle, action]);
      this.plugs.sort((a, b) => a[0] - b[0]);
    }

    // --- time ---------------------------------------------------------------------------------

    step() {
      const c = this.cycle, chip = this.chip;
      while (this.plugs.length && this.plugs[0][0] <= c) this.plugs.shift()[1]();
      const moves = this.moves.get(c);
      if (moves) {
        for (const [bit, level] of moves) this.ui = (this.ui & ~(1 << bit)) | (level << bit);
        this.moves.delete(c);
      }
      let ui = this.ui, outside = 0xff; // a released line is 1: the board has pull-ups
      for (const { pins, out } of this.devices) {
        for (const { role, port, bit } of pins) {
          const level = out[role];
          if (level === undefined || port === "uo_out") continue;
          if (port === "ui_in") ui = level === 0 ? ui & ~(1 << bit) : ui | (1 << bit);
          else if (level === 0) outside &= ~(1 << bit);
        }
      }
      const miso = this.link.cycle(c, ui);
      chip.cycle(ui, outside);
      const { shown } = chip; // the pins in this cycle: after a stop, chip.uo and chip.oe hold those of the next one
      const uo = shown & (miso ? 0xff : 0xdf);
      const uio = chip.levels.data[c] >> 8;
      this.trace.push(c, ui, uo, uio, shown >> 16);
      for (const entry of this.devices) {
        for (const { role, port, bit } of entry.pins) entry.levels[role] = ((port === "ui_in" ? ui : port === "uo_out" ? uo : uio) >> bit) & 1;
        entry.out = entry.device.step(entry.levels);
      }
      this.cycle++;
    }
    /** The host's frames that lie ahead are over in this cycle. */
    runUntil(cycle) { while (this.cycle < cycle) this.step(); }
  }

  /** The program with `change(value)` in each LDW that the host may change; null leaves it alone. test/programs/w12_host.py. */
  function patched(words, certificate, change) {
    const out = [...words], seen = new Set();
    for (const { patches } of certificate.threads) {
      for (const p of patches) {
        if (p.low === p.high || seen.has(p.address)) continue;
        seen.add(p.address);
        const value = change(p.value, p);
        if (value === null) continue;
        const at = p.address - certificate.base;
        out[at] = (out[at] & 0xff00) | (value & 0xff);
        out[at + 1] = (out[at + 1] & 0xff00) | (value >> 8);
      }
    }
    return out;
  }

  Modus.Bench = Bench;
  Modus.Trace = Trace;
  Modus.patched = patched;
  Modus.CLOCK_HZ = 60000000; // spec/budgets.yaml, clock_hz
})();
