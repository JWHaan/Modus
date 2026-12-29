/* The chip, one cycle at a time: a port of model/chip.py, function by function and in the same order.
 *
 * "ISA" is spec/isa.md and "ARCH" is spec/architecture.md. As in the model, everything in a cycle sees the state at its
 * beginning, and endOfCycle does what takes effect at the clock edge. Cycles are true cycle numbers; only D and T count
 * modulo 65,536. site/tests/ compares this file with the model. If the two differ, this file is wrong.
 */
(function () {
  "use strict";
  const Modus = (globalThis.Modus = globalThis.Modus || {});
  const { INSTRUCTIONS, THREADS, THREAD_PERIOD_CLOCKS } = Modus.isa;

  const LATE = 1, ILL = 2, UNDER = 4, OVER = 8, PIN = 16; // STAT[4:0]
  const FIFO_WORDS = 4;
  const HOST_PIN = 5; // uo[5]
  const OLDEST = 13; // age of the oldest cycle in which WAIT can find an event
  const DATA_ACCESS_CYCLES = 32;
  const MEMORY_WORDS = 256;
  const STEP_REGISTER = [0, 5, 6, 7]; // none, A, B, C

  const RELEASE = 2; // levels are 0, 1 and this
  const TOGGLE = 3;
  const KEEP = -1;

  const decoded = new Map();

  /** Name and fields of an instruction. The name is empty if the word is illegal. */
  function decode(word) {
    let found = decoded.get(word);
    if (!found) decoded.set(word, (found = decodeNew(word)));
    return found;
  }

  function decodeNew(word) {
    for (const item of INSTRUCTIONS) {
      if ((word & item.mask) !== item.value) continue;
      const f = {};
      for (const [letter, mask] of item.fields) {
        let value = 0;
        for (let bit = 15; bit >= 0; bit--) if ((mask >> bit) & 1) value = (value << 1) | ((word >> bit) & 1);
        f[letter] = value;
      }
      const unnamed = (item.name === "GET" && f.p > 4) || (item.name === "PUT" && f.p > 1) || (item.name === "CFG" && f.r > 10);
      return unnamed ? { name: "", f: {} } : { name: item.name, f };
    }
    return { name: "", f: {} };
  }

  /** d(D', c) of ISA 4.1. */
  const difference = (deadline, cycle) => ((deadline - cycle) << 16) >> 16;

  const shifter = (value) => ({ bits: (value & 15) + 1, msb: Boolean((value >> 4) & 1), auto: Boolean((value >> 5) & 1) });

  /** All state that has a start value (ISA section 2). */
  function newThread(number) {
    return {
      number, pc: 0, r: [0, 0, 0, 0, 0, 0, 0, 0], d: 0, osr: 0, ocnt: 16, isr: 0, icnt: 0, s: 0, lb: 0, z: false, to: false,
      ls: [1, 1, 1, 1], outPin: [null, null, null, null], inPin: [0, 0, 0, 0],
      outShift: shifter(15), inShift: shifter(15), inLane: 0, faults: 0, tx: [], rx: [], halted: false,
      current: null, // the instruction from its first fetch to its last slot
      snapshots: [], // [ε, cycle, pins of the lanes]
      actions: [], // [cycle, [[pin, level], ...]]
      load: null, // slot of the last LD
    };
  }

  /** An array of numbers that grows. */
  class Growing {
    constructor(Type) { this.Type = Type; this.data = new Type(1 << 16); this.length = 0; }
    push(value) {
      if (this.length === this.data.length) {
        const more = new this.Type(this.data.length * 2);
        more.set(this.data);
        this.data = more;
      }
      this.data[this.length++] = value;
    }
  }

  const SILENT = { instruction() {}, pins() {}, host() {}, dropLoad() {}, lost() {} };

  /** `program` has 256 words. `sink` hears of every record of ARCH "Trace". */
  class Chip {
    constructor(program, sink) {
      this.program = Array.from(program);
      this.data = new Array(MEMORY_WORDS).fill(0);
      this.sink = Object.assign({}, SILENT, sink);
      this.host = new Map(); // cycle: {kind, values}
      this.access = null; // under way
      this.dataBusy = false; // an LD or ST executes in this cycle
      this.run = 0;
      this.entry = [0, 0, 0, 0];
      this.threads = [0, 1, 2, 3].map(newThread);
      this.owner = new Map(); // pin number of CFG OUTn: thread
      this.uo = 0xff; this.uio = 0; this.oe = 0;
      this.shown = 0xff; // what the last P record says: uo, uio << 8, oe << 16
      this.levels = new Growing(Uint16Array); // for each cycle: ui in the bits 0 to 7, uio in the bits 8 to 15
      this.outs = new Growing(Uint32Array); // for each cycle: uo, uio_out << 8, uio_oe << 16
      this.claim = null; // of a pin, by the instruction that executes in this cycle: for the page, not in the model
      this.newFaults = 0; // set by the instruction that executes in this cycle
    }

    runs(number) { return Boolean((this.run >> number) & 1) && !this.threads[number].halted; }

    /** Cycle c = levels.length, with the levels that the outside gives to ui and uio in it. */
    cycle(ui, uioOutside) {
      const c = this.levels.length;
      const action = this.host.get(c);
      let stopped = 0;
      if (action && action.kind === "run") stopped = this.setRun(action.values[0]);
      else if (action && action.kind === "entry") this.entry[action.values[0]] = action.values[1];
      this.pins(c, ui, uioOutside);

      const after = this.host.get(c + 1);
      const room = after !== undefined && after.kind === "tx" && this.threads[after.values[0]].tx.length < FIFO_WORDS;
      let popped = null;
      if (action) {
        this.host.delete(c);
        if (action.kind === "stat") this.sink.host(c, action, this.stat(action.values[0]));
        else if (action.kind === "rx") {
          const thread = this.threads[action.values[0]];
          popped = thread.rx.length ? thread : null;
          if (!popped) this.sink.lost(c, action);
          this.sink.host(c, action, popped ? thread.rx[0] : 0);
        } else if (action.kind === "pread" || action.kind === "pwrite" || action.kind === "dread" || action.kind === "dwrite") {
          this.access = { ...action, cycle: c };
        }
      }

      const allRun = this.runs(0) && this.runs(1) && this.runs(2) && this.runs(3); // before a HALT in this cycle
      const fetching = this.threads[(c + 3) % THREAD_PERIOD_CLOCKS];
      if (fetching.current === null && this.runs(fetching.number)) {
        const word = this.program[fetching.pc];
        fetching.current = { pc: fetching.pc, word, sigma: c + 3, deadline: 0, faults: 0, looked: 0, changed: null, code: decode(word) };
      }
      const thread = this.threads[c % THREAD_PERIOD_CLOCKS];
      this.claim = null;
      this.newFaults = 0;
      this.dataBusy = false;
      let record = null;
      if (thread.current !== null && this.runs(thread.number)) record = this.slot(thread, thread.current, c);
      if (this.access) this.memoryAccess(c, this.access, allRun);
      if (record) this.sink.instruction(record);
      this.endOfCycle(c, thread, after, room, popped, stopped);
    }

    endOfCycle(c, thread, after, room, popped, stopped) {
      if (popped) popped.rx.shift();
      if (after && after.kind === "tx") {
        if (room) this.threads[after.values[0]].tx.push(after.values[1]);
        else this.sink.lost(c, after);
      }
      if (after && after.kind === "clear") this.threads[after.values[0]].faults &= ~after.values[1];
      thread.faults |= this.newFaults;
      if (stopped) for (let n = 0; n < THREADS; n++) if ((stopped >> n) & 1) this.stop(c, n);
    }

    // --- host ---------------------------------------------------------------------------------

    /** Returns the threads that stop. */
    setRun(mask) {
      for (let n = 0; n < THREADS; n++) if (mask & ~this.run & (1 << n)) this.threads[n].pc = this.entry[n];
      const stopped = this.run & ~mask;
      this.run = mask;
      return stopped;
    }

    stop(c, number) {
      const load = this.threads[number].load;
      if (load !== null && c - load <= 2) this.sink.dropLoad(number); // the word was not in the register yet
      this.threads[number] = newThread(number);
      for (const [pin, owner] of [...this.owner]) {
        if (owner !== number) continue;
        this.owner.delete(pin);
        if (pin < 8) this.uo |= 1 << pin;
        else {
          this.uio &= ~(1 << (pin - 8));
          this.oe &= ~(1 << (pin - 8));
        }
      }
    }

    stat(number) {
      const t = this.threads[number];
      return t.faults | (t.halted << 5) | (((this.run >> number) & 1) << 6) | (t.tx.length << 7) | (t.rx.length << 10);
    }

    memoryAccess(c, action, allRun) {
      let memory, refused, free;
      const isProgram = action.kind === "pread" || action.kind === "pwrite";
      if (isProgram) {
        memory = this.program;
        refused = c === action.cycle && allRun;
        free = !this.runs((c + 3) % THREAD_PERIOD_CLOCKS);
      } else {
        memory = this.data;
        free = !this.dataBusy;
        refused = !free && c === action.cycle + DATA_ACCESS_CYCLES - 1;
      }
      let result;
      if (refused) result = "refused";
      else if (!free) return;
      else if (action.values.length === 1) result = memory[action.values[0]];
      else {
        const [address, word] = action.values;
        if (isProgram && word !== memory[address]) {
          for (const t of this.threads) if (t.current && t.current.pc === address) t.current.changed = c;
        }
        memory[address] = word;
        result = "done";
      }
      this.sink.host(c, action, result);
      this.access = null;
    }

    // --- pins ---------------------------------------------------------------------------------

    /** The pin registers and the levels at the inputs in cycle c. ARCH 5.2 and "Trace". */
    pins(c, ui, uioOutside) {
      for (const t of this.threads) {
        if (!t.actions.length) continue;
        for (const [cycle, levels] of t.actions) if (cycle === c) for (const [pin, level] of levels) this.change(pin, level);
        t.actions = t.actions.filter((action) => action[0] > c);
      }
      const now = this.uo | (this.uio << 8) | (this.oe << 16);
      if (now !== this.shown) {
        this.sink.pins(c, this.uo, this.uio, this.oe);
        this.shown = now;
      }
      this.outs.push(now);
      this.levels.push(ui | (((this.uio & this.oe) | (uioOutside & ~this.oe & 0xff)) << 8));
    }

    change(pin, level) {
      const bit = 1 << pin % 8;
      if (pin < 8) this.uo = level === 0 ? this.uo & ~bit : this.uo | bit;
      else if (level === RELEASE) this.oe &= ~bit;
      else {
        this.oe |= bit;
        this.uio = level ? this.uio | bit : this.uio & ~bit;
      }
    }

    level(pin, cycle) { return cycle >= 0 ? (this.levels.data[cycle] >> pin) & 1 : 1; }

    // --- one slot of a thread -----------------------------------------------------------------

    /** Executes in slot c. Returns the record if the instruction ends here. */
    slot(t, now, c) {
      const { name, f } = now.code;
      const timed = name === "SET" || name === "OUT" || name === "WAIT";
      if (c === now.sigma) {
        if (t.snapshots.length) this.showSnapshots(t, c);
        if (timed) this.beginTimed(t, now, name, f, c);
      } else if (now.changed !== null && now.changed < c - 3) {
        throw new Error("a write to the program memory changed the word of an instruction that waits");
      }

      let written = null, ended = true;
      if (name === "WAIT") ended = this.look(t, now, f, c);
      else if (timed) {
        ended = now.deadline - c <= 5;
        if (ended) this.drive(t, now, name, f, c);
      } else {
        t.pc = (now.pc + 1) % MEMORY_WORDS;
        written = this.simple(t, now, name, f, c);
      }
      now.faults |= this.newFaults;
      if (!ended) return null;
      if (timed) t.pc = (now.pc + 1) % MEMORY_WORDS;
      t.current = null;
      if (written !== null) t.r[written[0]] = written[1];
      return { sigma: now.sigma, epsilon: c, thread: t.number, pc: now.pc, word: now.word, written, d: t.d, faults: now.faults };
    }

    /** ISA 4.3: S is the snapshot of the last timed instruction with ε + 8 <= σ. */
    showSnapshots(t, sigma) {
      for (const [epsilon, cycle, pins] of t.snapshots) {
        if (epsilon + 8 > sigma) continue;
        t.s = 0;
        for (let lane = 0; lane < 4; lane++) t.s |= this.level(pins[lane], cycle) << lane;
      }
      t.snapshots = t.snapshots.filter((snapshot) => snapshot[0] + 8 > sigma);
    }

    beginTimed(t, now, name, f, sigma) {
      const step = f.s ? t.r[STEP_REGISTER[f.s]] : 0;
      now.deadline = sigma + difference(t.d + step, sigma);
      if (name === "WAIT") {
        if (sigma - now.deadline > OLDEST) {
          this.newFaults |= LATE;
          now.deadline = sigma - OLDEST;
        }
        now.looked = now.deadline;
      } else if (f.u) this.shiftIn(t, (t.s >> t.inLane) & 1);
    }

    /** ISA 4.2, steps 3 to 5. */
    drive(t, now, name, f, c) {
      let first, last;
      if (name === "SET") first = last = [KEEP, 0, 1, f.m ? TOGGLE : RELEASE];
      else {
        const bit = this.takeBit(t, Boolean(f.k));
        first = [KEEP, bit, 1 - bit, bit ? RELEASE : 0];
        last = [KEEP, 0, 1, RELEASE];
      }
      const levels = [];
      for (let lane = 0; lane < 4; lane++) {
        let level = (lane < 2 ? first : last)[f["abcd"[lane]]];
        if (level === KEEP) continue;
        if (level === TOGGLE) level = t.ls[lane] === RELEASE ? RELEASE : 1 - t.ls[lane];
        t.ls[lane] = level;
        const pin = t.outPin[lane];
        if (pin !== null && !levels.some((given) => given[0] === pin)) levels.push([pin, level]); // the lower lane wins
      }
      let cycle = now.deadline;
      if (cycle - c < 2) {
        this.newFaults |= LATE;
        cycle = c + 2;
      }
      t.actions.push([cycle, levels]);
      t.snapshots.push([c, cycle, t.inPin.slice()]);
      t.d = now.deadline & 0xffff;
    }

    /** ISA 4.5: looks at all cycles up to c - 2 that were not looked at before. True if the WAIT ends. */
    look(t, now, f, c) {
      const pin = t.inPin[f.l], level = f.v;
      const limit = f.t ? now.deadline + t.r[f.t] : null;
      for (let cycle = now.looked; cycle < c - 1; cycle++) {
        const outOfTime = cycle === limit;
        const match = this.level(pin, cycle) === level && !(f.e && this.level(pin, cycle - 1) === level);
        if (outOfTime || match) {
          t.to = outOfTime;
          t.d = cycle & 0xffff;
          t.snapshots.push([c, cycle, t.inPin.slice()]);
          return true;
        }
      }
      now.looked = Math.max(now.looked, c - 1);
      return false;
    }

    // --- shift registers, ISA 4.4 -------------------------------------------------------------

    takeBit(t, useUp) {
      const shift = t.outShift;
      if (t.ocnt === shift.bits && shift.auto && t.tx.length) {
        t.osr = t.tx.shift();
        t.ocnt = 0;
      }
      let bit;
      if (t.ocnt === shift.bits) {
        bit = 1;
        this.newFaults |= UNDER;
      } else {
        bit = (t.osr >> (shift.msb ? shift.bits - 1 - t.ocnt : t.ocnt)) & 1;
        if (useUp) t.ocnt++;
      }
      t.lb = bit;
      return bit;
    }

    shiftIn(t, bit) {
      if (t.icnt === 0) t.isr = 0;
      t.isr = t.inShift.msb ? ((t.isr << 1) | bit) & 0xffff : t.isr | (bit << t.icnt);
      t.icnt++;
      t.lb = bit;
      if (t.icnt === t.inShift.bits) {
        t.icnt = 0;
        if (t.inShift.auto) this.push(t);
      }
    }

    push(t) {
      if (t.rx.length < FIFO_WORDS) t.rx.push(t.isr);
      else this.newFaults |= OVER;
    }

    // --- the instructions of ISA section 5 ----------------------------------------------------

    /** All effects but the register write, which is returned as [register, value]. */
    simple(t, now, name, f, c) {
      switch (name) {
        case "":
          this.newFaults |= ILL;
          t.halted = true;
          return null;
        case "HALT": t.halted = true; return null;
        case "NOW": t.d = (c + f.n) & 0xffff; return null;
        case "ADV": t.d = (t.d + f.n) & 0xffff; return null;
        case "CFG": this.configure(t, f.r, f.i); return null;
        case "GET": return [f.d, [t.d, t.osr, t.isr, t.s, t.number][f.p]];
        case "PUT":
          if (f.p === 0) t.d = t.r[f.s];
          else {
            t.osr = t.r[f.s];
            t.ocnt = 0;
          }
          return null;
        case "PULL":
          if (t.tx.length) {
            t.osr = t.tx.shift();
            t.ocnt = 0;
          } else {
            t.ocnt = t.outShift.bits;
            this.newFaults |= UNDER;
          }
          return null;
        case "PUSH": this.push(t); t.icnt = 0; return null;
        case "BIT": this.takeBit(t, true); return null;
        case "IN": this.shiftIn(t, (t.s >> f.l) & 1); return null;
        case "JMP": if (this.condition(t, f.c)) t.pc = f.a; return null;
        case "DJNZ": {
          const count = (t.r[f.r] - 1) & 0xffff;
          if (count) t.pc = f.a;
          return [f.r, count];
        }
        case "JAL": t.pc = f.a; return [f.r, (now.pc + 1) % MEMORY_WORDS];
        case "JR": t.pc = t.r[f.s] % MEMORY_WORDS; return null;
        case "LD":
        case "ST": {
          this.dataBusy = true;
          const address = (t.r[f.s] + f.o) % MEMORY_WORDS;
          if (name === "ST") {
            this.data[address] = t.r[f.d];
            return null;
          }
          t.load = c;
          return [f.d, this.data[address]];
        }
        default: return this.compute(t, name, f);
      }
    }

    condition(t, code) {
      const bitsLeft = t.ocnt < t.outShift.bits;
      switch (code) {
        case 0: return true;
        case 1: return t.z;
        case 2: return !t.z;
        case 3: return t.to;
        case 4: return !t.to;
        case 5: return t.lb === 1;
        case 6: return t.lb === 0;
        case 7: return t.tx.length === 0;
        case 8: return t.rx.length === FIFO_WORDS;
        case 9: return bitsLeft;
        case 10: case 11: case 12: case 13: return Boolean((t.s >> (code - 10)) & 1);
        case 14: return t.tx.length > 0;
        default: return bitsLeft || t.tx.length > 0;
      }
    }

    /** ISA 5.2. */
    compute(t, name, f) {
      const rd = t.r[f.d];
      const operand = f.i !== undefined ? f.i : t.r[f.s];
      let result;
      switch (name) {
        case "CMPI": case "CMP": t.z = rd === operand; return null;
        case "TSTI": t.z = (rd & operand) === 0; return null;
        case "LTU": t.z = rd < operand; return null;
        case "LDI": case "MOV": return [f.d, operand];
        case "LDIH": return [f.d, (operand << 8) | (rd & 0xff)];
        case "SWAP": return [f.d, ((operand & 0xff) << 8) | (operand >> 8)];
        case "CRC": return [f.d, (rd >> 1) ^ ((rd & 1) ^ t.lb ? operand : 0)];
        case "ADDI": result = rd + (operand ^ 0x80) - 0x80; break;
        case "ADD": result = rd + operand; break;
        case "SUB": result = rd - operand; break;
        case "ANDI": case "AND": result = rd & operand; break;
        case "OR": result = rd | operand; break;
        case "XOR": result = rd ^ operand; break;
        case "SHL": result = operand << 1; break;
        case "SHR": result = operand >> 1; break;
        default: throw new Error(`the instruction table has ${name}, which this port does not know`);
      }
      result &= 0xffff;
      t.z = result === 0;
      return [f.d, result];
    }

    /** ISA 5.4. */
    configure(t, register, value) {
      if (register < 4) {
        const pin = value & 15;
        if (!((value >> 4) & 1)) t.outPin[register] = null;
        else if (pin === HOST_PIN || (this.owner.has(pin) && this.owner.get(pin) !== t.number)) {
          this.newFaults |= PIN;
          this.claim = { thread: t.number, pin, got: false };
        } else {
          this.claim = { thread: t.number, pin, got: true };
          this.owner.set(pin, t.number);
          t.outPin[register] = pin;
          t.ls[register] = pin < 8 ? 1 : RELEASE;
        }
      } else if (register < 8) t.inPin[register - 4] = value & 15;
      else if (register === 8) {
        t.outShift = shifter(value);
        t.ocnt = t.outShift.bits;
      } else if (register === 9) {
        t.inShift = shifter(value);
        t.icnt = 0;
      } else t.inLane = value & 3;
    }
  }

  /** The records of ARCH "Trace", as the model writes them. For the comparison in site/tests/. */
  class Records {
    constructor() { this.lines = []; this.last = [0, 0, 0, 0]; }
    sink() {
      const hex = (value, digits) => value.toString(16).padStart(digits, "0");
      return {
        pins: (c, uo, uio, oe) => this.lines.push(`P ${c} ${hex(uo, 2)} ${hex(uio, 2)} ${hex(oe, 2)}`),
        host: (c, { kind, values }, result) => {
          const memory = kind[0] === "p" || kind[0] === "d";
          const given = memory ? values.map((v, i) => hex(v, i ? 4 : 2)) : values;
          this.lines.push(["H", c, kind, ...given, typeof result === "number" ? hex(result, 4) : result].join(" "));
        },
        instruction: (r) => {
          this.last[r.thread] = this.lines.length;
          const register = r.written ? `r${r.written[0]}=${hex(r.written[1], 4)}` : "-";
          this.lines.push(`I ${r.sigma} ${r.epsilon} ${r.thread} ${hex(r.pc, 2)} ${hex(r.word, 4)} ${register} ${hex(r.d, 4)} ${hex(r.faults, 2)}`);
        },
        dropLoad: (thread) => {
          const fields = this.lines[this.last[thread]].split(" ");
          fields[6] = fields[6].slice(0, 3) + "----";
          this.lines[this.last[thread]] = fields.join(" ");
        },
      };
    }
  }

  Modus.Chip = Chip;
  Modus.Records = Records;
  Modus.Growing = Growing;
  Modus.decode = decode;
  Modus.FAULTS = ["LATE", "ILL", "UNDER", "OVER", "PIN"];
})();
