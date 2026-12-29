/* The devices on the other side of each bus: ports of oracle/peers.py, oracle/devices.py, oracle/can_device.py,
 * oracle/mil1553_device.py and oracle/mdio_device.py, without their checks of the configuration.
 *
 * step(levels) gets the settled levels of cycle n and returns what the device drives in cycle n + 1: 0, 1, or null to let
 * go. The devices react to the pins of the chip; nothing here is a recording. They were written by this project from the
 * protocol documents; no real device was used. site/tests/ runs them beside the originals.
 */
(function () {
  "use strict";
  const Modus = (globalThis.Modus = globalThis.Modus || {});

  /** Python's round(): halves go to the even number. */
  function round(x) {
    const down = Math.floor(x), rest = x - down;
    return rest < 0.5 ? down : rest > 0.5 ? down + 1 : down % 2 ? down + 1 : down;
  }

  /** round(a / b) for whole numbers, without a rounding error. */
  function roundRatio(a, b) {
    const down = Math.floor(a / b), rest = 2 * (a - down * b);
    return rest < b ? down : rest > b ? down + 1 : down % 2 ? down + 1 : down;
  }

  const within = (lows, cycle) => lows.some(([begin, end]) => begin <= cycle && cycle < end);
  const bitsLsbFirst = (values) => values.flatMap((v) => [0, 1, 2, 3, 4, 5, 6, 7].map((i) => (v >> i) & 1));
  const binary = (value, digits) => value.toString(2).padStart(digits, "0");

  class UartSender {
    constructor(config) {
      const c = { data_bits: 8, parity: "none", stop_bits: 1, lsb_first: true, baud_offset_percent: 0, delay_cycles: 0, ...config };
      // One bit lasts top / bottom cycles. The scenarios give at most three decimals.
      const top = Math.round(c.cycles_per_bit * 1000) * 100000, bottom = 1000 * Math.round((100 + c.baud_offset_percent) * 1000);
      this.line = new Map();
      let begin = c.delay_cycles;
      for (const value of c.bytes) {
        let data = Array.from({ length: c.data_bits }, (_, i) => (value >> i) & 1);
        const ones = data.reduce((a, b) => a + b, 0);
        if (!c.lsb_first) data = data.reverse();
        const frame = [0, ...data];
        if (c.parity !== "none") frame.push((ones % 2) ^ (c.parity === "odd" ? 1 : 0));
        for (let i = 0; i < c.stop_bits; i++) frame.push(1);
        frame.forEach((level, k) => this.line.set(begin + 1 + roundRatio(k * top, bottom), level));
        begin += roundRatio(frame.length * top, bottom);
      }
      this.now = -1;
      this.level = 1;
      this.end = begin;
    }
    rest() { return { data: 1 }; }
    step() {
      this.now++;
      const level = this.line.get(this.now + 1);
      if (level !== undefined) this.level = level;
      return { data: this.level };
    }
  }

  /** A register file of 256 bytes, like a small EEPROM. */
  class I2cTarget {
    constructor(config) {
      this.c = { registers: [], stretch_cycles: 0, nack_byte: null, ...config };
      this.registers = [...this.c.registers, ...new Array(256 - this.c.registers.length).fill(0)];
      this.pointer = 0;
      this.reading = this.listening = false;
      this.received = 0;
      this.bits = [];
      this.held = 0;
      this.scl = this.sda = 1;
      this.out = { scl: null, sda: null };
      this.now = -1;
    }
    rest() { return { scl: null, sda: null }; }
    step(levels) {
      if (++this.now === 0) return this.out; // the original looks from cycle 1 on
      const wasScl = this.scl, wasSda = this.sda, scl = (this.scl = levels.scl), sda = (this.sda = levels.sda), out = this.out;
      if (this.held && !--this.held) out.scl = null;
      if (wasScl === 1 && scl === 1 && wasSda !== sda) {
        this.listening = sda === 0;
        this.reading = false;
        this.received = 0;
        this.bits = [];
        out.sda = null;
      } else if (!this.listening) return out;
      else if (wasScl === 0 && scl === 1) this.bits.push(sda);
      else if (wasScl === 1 && scl === 0) this.fall(out);
      return out;
    }
    fall(out) {
      const bits = this.bits;
      if (bits.length === 8) { // the acknowledge clock comes next
        if (this.reading) {
          out.sda = null;
          return;
        }
        const byte = parseInt(bits.join(""), 2);
        if (this.c.nack_byte === this.received || (this.received === 0 && byte >> 1 !== this.c.address)) {
          this.listening = false; // until the next START
          return;
        }
        if (this.received === 1) this.pointer = byte;
        else if (this.received > 1) {
          this.registers[this.pointer] = byte;
          this.pointer = (this.pointer + 1) % 256;
        }
        this.received++;
        out.sda = 0;
      } else if (bits.length === 9) {
        if (this.reading) {
          this.pointer = (this.pointer + 1) % 256;
          this.listening = bits[8] === 0; // after a NACK the controller will stop
        } else if (this.received === 1) this.reading = bits[7] === 1;
        this.bits = [];
        out.sda = this.reading && this.listening && !(this.registers[this.pointer] >> 7) ? 0 : null;
        if (this.c.stretch_cycles) {
          out.scl = 0;
          this.held = this.c.stretch_cycles;
        }
      } else if (this.reading && bits.length) out.sda = (this.registers[this.pointer] >> (7 - bits.length)) & 1 ? null : 0;
    }
  }

  /** Returns the words of `miso` one after another, across all frames, then zeros. */
  class SpiTarget {
    constructor(config) {
      const c = { bits: 8, msb_first: true, ...config };
      this.bits = c.bits;
      this.stream = c.miso.flatMap((value) => {
        const word = binary(value, c.bits).split("").map(Number);
        return c.msb_first ? word : word.reverse();
      });
      const idle = c.mode >> 1, phase = c.mode & 1;
      this.shiftTo = phase ? 1 - idle : idle; // SCK level after the edge that shifts; the other edge samples
      this.position = 0; // bits the controller has sampled
      this.cs = 1;
      this.sck = null;
      this.out = { miso: null };
      this.now = -1;
    }
    rest() { return { miso: null }; }
    show() { this.out.miso = this.position < this.stream.length ? this.stream[this.position] : 0; }
    step({ cs, sck }) {
      const wasCs = this.cs, wasSck = this.sck;
      this.sck = sck;
      if (++this.now === 0) return this.out;
      this.cs = cs;
      if (cs === 1 && wasCs !== 1) {
        this.position = Math.ceil(this.position / this.bits) * this.bits; // an unfinished word is lost
        this.out.miso = null;
      } else if (cs === 0 && wasCs === 1) this.show(); // with CPHA 0 the first bit must be there before the first clock edge
      else if (cs === 0 && sck !== wasSck) {
        if (sck === this.shiftTo) this.show();
        else this.position++;
      }
      return this.out;
    }
  }

  function crc8(values) {
    let register = 0;
    for (const bit of bitsLsbFirst(values)) register = (register >> 1) ^ ((register ^ bit) & 1 ? 0x8c : 0);
    return register;
  }

  /** A temperature sensor of the DS18B20 type with a supply of its own. */
  class OneWireDevice {
    constructor(config) {
      const c = (this.c = {
        scratchpad: [0x50, 0x05, 0x4b, 0x46, 0x7f, 0xff, 0x0c, 0x10, 0x1c], converted: null, busy_slots: 0, present: true,
        reset_cycles: 28800, presence_delay_cycles: 1800, presence_low_cycles: 7200, sample_cycles: 1800, hold_cycles: 1800,
        one_high_cycles: 0, glitches: [], ...config,
      });
      this.scratchpad = [...c.scratchpad];
      this.now = -1;
      this.line = 1;
      this.fell = null; // cycle of the last falling edge
      this.pulses = this.slots = 0; // reset pulses so far; slots since the last one
      this.lows = []; // [begin, end) of the low levels that this side makes
      this.sampleAt = null;
      this.deaf = true; // until the next reset
      this.bits = []; // received since the last complete byte
      this.sending = [];
      this.busy = 0;
      this.awaitRom = true;
      this.match = null; // bytes of a Match ROM so far
      this.writing = null; // next scratchpad byte of a Write Scratchpad
      this.own = false;
      this.glitch(null, null, 0);
    }
    rest() { return { dq: null }; }
    glitch(reset, slot, at) {
      for (const g of this.c.glitches) {
        if ((g.reset ?? null) === reset && (g.slot ?? null) === slot) this.lows.push([at + g.delay, at + g.delay + g.length]);
      }
    }
    step({ dq }) {
      this.now++;
      if (dq === 0 && this.line === 1 && !this.own) this.fall();
      else if (dq === 1 && this.line === 0) this.rise();
      this.line = dq;
      if (this.sampleAt === this.now) {
        this.sampleAt = null;
        this.bit(dq);
      }
      const following = this.now + 1;
      if (this.lows.length) this.lows = this.lows.filter(([, end]) => end > following);
      this.own = this.lows.some(([begin]) => begin <= following);
      return { dq: this.own ? 0 : null };
    }
    /** The host begins a slot or a reset pulse. Which of the two shows only later. */
    fall() {
      this.fell = this.now;
      this.glitch(null, this.slots, this.now);
      this.slots++;
      if (this.deaf || !this.c.present) return;
      if (this.busy) {
        this.busy--;
        this.send(0);
        if (!this.busy) this.ready();
      } else if (this.sending.length) this.send(this.sending.shift());
      else this.sampleAt = this.now + this.c.sample_cycles;
    }
    ready() {
      this.scratchpad = [...(this.c.converted || this.scratchpad)];
      this.sending = new Array(4096).fill(1); // every further status slot reads 1
    }
    send(bit) { this.lows.push([this.now + 1, this.now + (bit ? this.c.one_high_cycles : this.c.hold_cycles)]); }
    rise() {
      const fell = this.fell;
      this.fell = null;
      if (fell === null || this.now - fell < this.c.reset_cycles) return;
      this.glitch(this.pulses, null, this.now);
      this.pulses++;
      this.slots = 0;
      this.sampleAt = null; this.bits = []; this.sending = []; this.busy = 0;
      this.awaitRom = true; this.match = null; this.writing = null; this.deaf = !this.c.present;
      if (this.c.present) {
        const begin = this.now + this.c.presence_delay_cycles;
        this.lows.push([begin, begin + this.c.presence_low_cycles]);
      }
    }
    bit(bit) {
      this.bits.push(bit);
      if (this.bits.length < 8) return;
      const byte = this.bits.reduce((sum, b, i) => sum | (b << i), 0);
      this.bits = [];
      if (this.match !== null) {
        this.match.push(byte);
        if (this.match.length === 8) {
          this.deaf = this.match.some((b, i) => b !== this.c.rom[i]);
          this.match = null;
        }
      } else if (this.awaitRom) {
        this.awaitRom = false;
        if (byte === 0x33) this.sending = bitsLsbFirst(this.c.rom);
        else if (byte === 0x55) this.match = [];
        else if (byte !== 0xcc) this.deaf = true;
      } else if (this.writing !== null) {
        this.scratchpad[this.writing] = byte;
        this.scratchpad[8] = crc8(this.scratchpad.slice(0, 8)); // the sensor computes it anew
        this.writing = this.writing < 4 ? this.writing + 1 : null;
      } else if (byte === 0x44) {
        this.busy = this.c.busy_slots;
        if (!this.busy) this.ready();
      } else if (byte === 0xbe) this.sending = bitsLsbFirst(this.scratchpad);
      else if (byte === 0x4e) this.writing = 2;
      else this.deaf = true;
    }
  }

  /** A debug port of the SW-DP kind with the registers DPIDR, CTRL/STAT, SELECT and RDBUFF. */
  class SwdTarget {
    constructor(config) {
      this.c = { answers: [], wrong_parity: [], delay_cycles: 1, ap: [], jtag: false, spikes: [], ...config };
      this.asleep = this.c.jtag;
      this.ap = [...this.c.ap];
      this.now = this.clocks = -1;
      this.requests = this.replies = 0;
      this.clk = 1;
      this.history = ""; // the last levels at rising edges
      this.state = this.lost;
      this.plan = []; // [cycle, level]
      this.level = null;
      this.spike = null;
      this.bits = "";
      this.control = this.select = this.buffer = this.last = 0;
      this.fresh = true; // after a line reset only DPIDR may be read
      this.fault = false;
    }
    rest() { return { swdio: null }; }
    step({ swclk, swdio }) {
      this.now++;
      if (swclk && !this.clk) {
        this.clocks++;
        this.clock(swdio === 0 ? "0" : "1");
        for (const [at, delay, length] of this.c.spikes) if (at === this.clocks) this.spike = [this.now + delay, this.now + delay + length];
      }
      this.clk = swclk;
      while (this.plan.length && this.plan[0][0] <= this.now + 1) this.level = this.plan.shift()[1];
      if (this.spike && this.level !== null && this.spike[0] <= this.now + 1 && this.now + 1 < this.spike[1]) return { swdio: 1 - this.level };
      return { swdio: this.level };
    }
    show(level) { this.plan.push([this.now + this.c.delay_cycles, level]); }
    clock(bit) {
      this.history = (this.history + bit).slice(-68);
      if (this.asleep) {
        if (this.history.endsWith("1".repeat(50) + [...binary(0xe79e, 16)].reverse().join(""))) {
          this.asleep = false;
          this.history = "";
        }
        return;
      }
      if (this.history.endsWith("1".repeat(50) + "00") && this.level === null) {
        this.state = this.idle;
        this.bits = "";
        this.fresh = true;
        return;
      }
      this.state(bit);
    }
    lost() {} // waits for a line reset
    idle(bit) {
      if (bit === "1") {
        this.bits = "1";
        this.state = this.request;
      }
    }
    request(bit) {
      this.bits += bit;
      if (this.bits.length < 8) return;
      const [ap, read, a2, a3] = [...this.bits.slice(1, 5)].map(Number);
      const good = [...this.bits.slice(1, 6)].filter((b) => b === "1").length % 2 === 0 && this.bits.slice(6) === "01";
      this.address = a2 * 4 + a3 * 8;
      this.isRead = read;
      this.isAp = ap;
      if (!good || (this.fresh && !(ap === 0 && read === 1 && this.address === 0))) {
        this.state = this.lost;
        return;
      }
      const number = this.requests++;
      const allowed = !ap && (this.address === 0 || (read && this.address === 4)); // these work while an error flag is set
      const usual = this.fault && !allowed ? "fault" : "ok";
      const answer = number < this.c.answers.length ? this.c.answers[number] : usual;
      if (answer === "none") {
        this.state = this.lost;
        return;
      }
      this.fresh = false;
      this.queue = { ok: "100", wait: "010", fault: "001" }[answer];
      this.afterAck = answer;
      this.state = this.reply;
      if (answer === "ok" && read) {
        const data = this.read();
        const text = binary(data >>> 0, 32);
        const parity = ([...text].filter((b) => b === "1").length % 2) ^ (this.c.wrong_parity.includes(this.replies) ? 1 : 0);
        this.replies++;
        this.queue += [...text].reverse().join("") + parity;
      }
    }
    /** Called for the turnaround clock, then for each clock in which the host looks at a bit. */
    reply() {
      if (this.queue) {
        this.show(Number(this.queue[0]));
        this.queue = this.queue.slice(1);
        return;
      }
      this.show(null);
      this.state = this.idleAfterTurn;
      this.bits = "";
    }
    idleAfterTurn() { this.state = this.afterAck === "ok" && !this.isRead ? this.write : this.idle; }
    write(bit) {
      this.bits += bit;
      if (this.bits.length < 33) return;
      this.state = this.idle;
      if ([...this.bits].filter((b) => b === "1").length % 2) {
        this.fault = true;
        return;
      }
      const data = parseInt([...this.bits.slice(0, 32)].reverse().join(""), 2);
      if (this.isAp) return;
      if (this.address === 0 && data & 8) this.fault = false; // ABORT.WDERRCLR
      else if (this.address === 4) this.control = data;
      else if (this.address === 8) this.select = data;
    }
    read() {
      if (this.isAp) {
        const posted = this.buffer;
        this.buffer = this.ap.length ? this.ap.shift() : 0;
        return (this.last = posted);
      }
      if (this.address === 0) return this.c.dpidr;
      if (this.address === 4) { // the power-up requests in bits 28 and 30 are acknowledged in 29 and 31
        return (this.control | ((this.control & 0x50000000) << 1) | ((this.fault ? 1 : 0) << 7)) >>> 0;
      }
      if (this.address === 12) this.last = this.buffer;
      return this.last; // address 8 is RESEND: the last result once more
    }
  }

  /** The bus and one control gear on it. `rx` is the level of the bus: low if the chip or the gear pulls. */
  class DaliGear {
    constructor(config) {
      this.c = { address: 0, answers: {}, half_cycles: null, raw: {}, pulses: [], wire_delay_cycles: 1, ...config };
      this.te = this.c.te_cycles;
      this.replies = 0;
      this.lengths = this.c.half_cycles || [this.te];
      this.now = -1;
      this.line = 1;
      this.edges = []; // of the frame that is coming in
      this.echo = new Map();
      this.bus = 1;
      this.lows = [];
    }
    rest() { return { rx: 1 }; }
    step({ tx }) {
      this.now++;
      if (tx !== this.line) {
        this.line = tx;
        this.edges.push(this.now);
        this.echo.set(this.now + this.c.wire_delay_cycles, tx);
      } else if (this.edges.length && tx && this.now - this.edges[this.edges.length - 1] === Math.floor((23 * this.te) / 4)) { // 2.4 ms
        this.received();
        this.edges = [];
      }
      const following = this.now + 1;
      if (this.echo.has(following)) {
        this.bus = this.echo.get(following);
        this.echo.delete(following);
      }
      if (this.lows.length) this.lows = this.lows.filter(([, end]) => end > following);
      return { rx: this.lows.some(([begin]) => begin <= following) ? 0 : this.bus };
    }
    received() {
      let levels = "", level = 0;
      for (let i = 1; i < this.edges.length; i++) {
        const length = this.edges[i] - this.edges[i - 1], halves = round(length / this.te);
        if ((halves !== 1 && halves !== 2) || Math.abs(length - halves * this.te) * 5 > halves * this.te) return;
        levels += String(level).repeat(halves);
        level ^= 1;
      }
      let end = this.edges[this.edges.length - 1];
      if (levels.length % 2) { // the last bit is a 1
        levels += "1";
        end += this.te;
      }
      const pairs = levels.match(/../g) || [];
      if (pairs.length !== 17 || pairs[0] !== "01" || pairs.some((p) => p !== "01" && p !== "10")) return;
      const value = parseInt(pairs.slice(1).map((p) => (p === "01" ? "1" : "0")).join(""), 2);
      for (const [delay, length] of this.c.pulses) this.lows.push([end + delay, end + delay + length]);
      const address = value >> 8, command = value & 0xff;
      if ((address !== ((this.c.address << 1) | 1) && address !== 0xff) || !(command in this.c.answers)) return;
      let at = end + this.c.delay_cycles;
      let frame = this.c.raw[this.replies++];
      if (!frame) {
        const both = [..."1" + binary(this.c.answers[command], 8)].map((b) => (b === "1" ? "01" : "10")).join("");
        frame = [...both].map((l, k) => [Number(l), this.lengths[k % this.lengths.length]]);
      }
      for (const [l, cycles] of frame) {
        if (!l) this.lows.push([at, at + cycles]);
        at += cycles;
      }
    }
  }

  /** A remote control seen through a receiver module: `ir` is 0 in a burst. */
  class NecRemote {
    constructor(config) {
      const c = { longer_cycles: 0, pulses: [], ...config };
      const unit = c.unit_cycles, longer = c.longer_cycles;
      this.toggles = new Set();
      const toggle = (n) => { if (!this.toggles.delete(n)) this.toggles.add(n); };
      for (const s of c.signals) {
        let at = s.at, lengths;
        if (s.levels) lengths = s.levels;
        else if (s.repeat) lengths = [16 * unit, 4 * unit, unit];
        else {
          const bits = bitsLsbFirst(s.bytes).slice(0, s.bits ?? 32);
          lengths = [16 * unit, 8 * unit, ...bits.flatMap((b) => [unit, b ? 3 * unit : unit]), unit];
        }
        if (!s.levels) lengths = lengths.map((n, k) => n + (k % 2 ? -longer : longer));
        for (const n of [0, ...lengths]) toggle((at += n));
      }
      for (const [at, length] of c.pulses) {
        toggle(at);
        toggle(at + length);
      }
      this.now = -1;
      this.level = 1;
    }
    rest() { return { ir: 1 }; }
    step() {
      if (this.toggles.has(++this.now + 1)) this.level ^= 1;
      return { ir: this.level };
    }
  }

  /** CRC-15 of CAN. */
  function canChecksum(bits) {
    let crc = 0;
    for (const bit of bits) {
      const top = ((crc >> 14) & 1) ^ bit;
      crc = ((crc << 1) & 0x7fff) ^ (top ? 0x4599 : 0);
    }
    return crc;
  }

  /** The stuffed bits from the start of frame to the CRC, and the places of the stuff bits. */
  function canWire(identifier, data, crcXor) {
    const text = "0" + binary(identifier, 11) + "000" + binary(data.length, 4) + data.map((b) => binary(b, 8)).join("");
    const crc = canChecksum([...text].map(Number)) ^ (crcXor || 0);
    const bits = [], stuffed = [];
    for (const bit of [...text + binary(crc, 15)].map(Number)) {
      bits.push(bit);
      const last = bits.slice(-5);
      if (last.length === 5 && last.every((b) => b === bit)) {
        stuffed.push(bits.length);
        bits.push(1 - bit);
      }
    }
    return { bits, stuffed };
  }

  /** A frame of this node on the bus: its level in any cycle. */
  class CanSent {
    constructor(begin, bits, period, late) {
      Object.assign(this, { begin, bits, period, late });
      this.edges = Array.from({ length: bits.length + 1 }, (_, k) => round(k * period));
    }
    level(cycle) {
      const offset = cycle - this.begin, { bits, edges } = this;
      if (offset < 0 || offset >= edges[edges.length - 1]) return 1;
      let k = Math.min(Math.trunc(offset / this.period), bits.length - 1);
      while (offset < edges[k]) k--;
      while (offset >= edges[k + 1]) k++;
      // A slow edge to recessive: the dominant level stays on for `late` cycles.
      if (bits[k] && k && !bits[k - 1] && offset - edges[k] < this.late) return 0;
      return bits[k];
    }
  }

  /** A frame of the chip, followed bit by bit, to know when to acknowledge it. */
  class CanHeard {
    constructor(begin) {
      this.begin = begin;
      this.k = 0;
      this.plain = [];
      this.run = 0;
      this.last = this.size = this.slot = null; // slot: number of the ACK slot on the wire
      this.good = false;
    }
    take(bit) {
      if (this.slot === null) {
        if (this.run === 5) {
          this.run = 1;
          this.last = bit;
        } else {
          this.run = bit === this.last ? this.run + 1 : 1;
          this.last = bit;
          this.plain.push(bit);
        }
        if (this.plain.length === 19) this.size = 34 + 8 * Math.min(parseInt(this.plain.slice(15).join(""), 2), 8);
        if (this.plain.length === this.size && this.run < 5) {
          this.slot = this.k + 2; // after the CRC delimiter
          this.good = canChecksum(this.plain.slice(0, -15)) === parseInt(this.plain.slice(-15).join(""), 2);
        }
      }
      this.k++;
    }
  }

  const SAMPLE = 90; // cycles into a bit at which this node looks, 75 % of 120

  /** A transceiver with its loop delay, and a second node. `tx` is the chip's output. */
  class CanNode {
    constructor(config) {
      const c = {
        loop_delay_cycles: 8, ack: true, ack_begin_cycles: 0, ack_end_cycles: 0, frames: [], join: [], pulses: [], bit_cycles: 120,
        bit_pulses: [], ...config,
      };
      this.c = c;
      this.delay = c.loop_delay_cycles;
      this.ack = Array.isArray(c.ack) ? c.ack : [c.ack];
      this.bit = c.bit_cycles;
      this.sent = c.frames.map((given) => {
        const f = { bit_cycles: 120, crc_xor: 0, stuff_error: false, stuff_bit: 0, recessive_late_cycles: 0, ...given };
        const { bits, stuffed } = canWire(f.id, f.data, f.crc_xor);
        if (f.stuff_error) bits[stuffed[f.stuff_bit]] ^= 1;
        for (let i = 0; i < 10; i++) bits.push(1); // CRC delimiter, ACK slot, ACK delimiter, end of frame
        return new CanSent(f.at, bits, f.bit_cycles, f.recessive_late_cycles);
      });
      this.join = new Map(c.join.map((f) => [f.sof, { delay_cycles: 0, ack: true, ...f }]));
      this.now = -1;
      this.tx = 1;
      this.history = new Map(); // TX on its way through the transceiver
      this.sofs = 0;
      this.heard = this.rival = null;
      this.busyUntil = 0; // no new start of frame of the chip before this
      this.drives = []; // [begin, end) of further dominant levels
    }
    rest() { return { rx: 1 }; }
    step({ tx }) {
      this.now++;
      this.history.set(this.now + this.delay, tx);
      if (this.tx === 1 && tx === 0 && this.heard === null && this.now >= this.busyUntil) this.chipStarts();
      this.tx = tx;
      if (this.heard !== null) this.listen(tx);
      const following = this.now + 1;
      let level = this.history.has(following) ? this.history.get(following) : 1;
      this.history.delete(following);
      for (const sent of this.sent) level &= sent.level(following);
      if (this.rival !== null) level &= this.rival.level(following);
      if (within(this.drives, following) || this.c.pulses.some(([a, length]) => a <= following && following < a + length)) level = 0;
      return { rx: level };
    }
    chipStarts() {
      const number = this.sofs++;
      this.heard = new CanHeard(this.now);
      this.rival = null;
      if (this.join.has(number)) {
        const f = this.join.get(number), { bits } = canWire(f.id, f.data);
        this.rival = new CanSent(this.now + this.delay + f.delay_cycles, [...bits, ...new Array(10).fill(1)], this.bit, 0);
      }
      for (const [sof, bit, offset, length] of this.c.bit_pulses) {
        if (sof !== number) continue;
        const begin = this.now + this.delay + bit * this.bit + offset;
        this.drives.push([begin, begin + length]);
      }
    }
    listen(tx) {
      const heard = this.heard;
      if (this.now - heard.begin - heard.k * this.bit !== SAMPLE) return;
      if (this.rival !== null && heard.slot === null) {
        const other = this.rival.bits[heard.k];
        if (tx < other) this.rival = null; // this node's rival loses and stops
        else if (tx > other) { // the chip loses and will stop: nothing more to hear
          const { begin, edges, bits } = this.rival;
          this.busyUntil = begin + edges[edges.length - 1];
          if (this.join.get(this.sofs - 1).ack) { // somebody receives the winner's frame and acknowledges it
            const slot = begin + edges[bits.length - 9];
            this.drives.push([slot, slot + this.bit]);
          }
          this.heard = null;
          return;
        }
      }
      heard.take(tx);
      if (heard.slot !== null && heard.k === heard.slot - 1) this.acknowledge(heard);
      if (heard.slot !== null && heard.k === heard.slot + 9) {
        this.busyUntil = this.now;
        this.heard = this.rival = null;
      }
    }
    acknowledge(heard) {
      if (!heard.good || !this.ack[Math.min(this.sofs - 1, this.ack.length - 1)]) return;
      const slot = heard.begin + this.delay + heard.slot * this.bit;
      this.drives.push([slot + this.c.ack_begin_cycles, slot + this.bit + this.c.ack_end_cycles]);
    }
  }

  const HALF = 30; // cycles of half a bit time of MIL-STD-1553
  const QUIET = 60; // so long must the terminal be silent before its transmission counts as over
  const LINES = { P: [1, 0], N: [0, 1], ".": [0, 0] };

  /** The 40 half bits of one word, P or N. */
  function halves(value, command, badParity, flat, badSync) {
    const [first, second] = command ? "PN" : "NP";
    const sync = badSync ? first.repeat(2) + second.repeat(4) : first.repeat(3) + second.repeat(3);
    const ones = [...binary(value, 16)].filter((b) => b === "1").length;
    const pairs = [...binary(value, 16) + ((ones + 1 + (badParity ? 1 : 0)) % 2)].map((b) => (b === "1" ? "PN" : "NP"));
    if (flat !== undefined) pairs[flat] = pairs[flat][0].repeat(2);
    return sync + pairs.join("");
  }

  /** The bus controller of MIL-STD-1553. */
  class Mil1553Controller {
    constructor(config) {
      const c = (this.c = { delay_cycles: 1000, gap_cycles: 240, timeout_cycles: 840, rate_ppm: 0, offsets: [0], ...config });
      this.messages = c.messages.map((given) => {
        const m = { data: [], bad_parity: [], bad_manchester: [], bad_sync: [], glitches: [], gaps: [], silent: false, ...given };
        m.flat = new Map(m.bad_manchester);
        m.gaps = new Map(m.gaps);
        return m;
      });
      this.now = -1;
      this.number = 0; // of the next message
      this.plan = new Map(); // cycle: [rxp, rxn] from then on
      this.noise = []; // [begin, end) and line
      this.level = [0, 0];
      this.sendingUntil = 0;
      this.mine = 0; // last crossing that this side made
      this.seen = null; // last levels of the terminal
      this.theirs = null; // its last crossing since my message
      this.quietSince = 0;
      this.lastSilent = false;
      if (this.messages.length) this.messages[0].at ??= c.delay_cycles;
    }
    rest() { return { rxp: 0, rxn: 0 }; }
    step({ txp, txn }) {
      this.now++;
      this.watch(txp | (txn << 1));
      this.schedule();
      const following = this.now + 1;
      if (this.plan.has(following)) {
        this.level = this.plan.get(following);
        this.plan.delete(following);
      }
      const out = [...this.level];
      for (const [begin, end, line] of this.noise) if (begin <= following && following < end) out[line] = 1;
      return { rxp: out[0], rxn: out[1] };
    }
    watch(tx) {
      if (tx !== 0) {
        if (this.seen !== null && this.seen !== 0 && this.seen !== tx) this.theirs = this.now;
        else if (this.theirs === null) this.theirs = this.now;
        this.quietSince = this.now + 1;
      }
      this.seen = tx;
    }
    /** Plans the next message, once the one before is sent and the time of the next one is known. */
    schedule() {
      if (this.number >= this.messages.length || this.now < this.sendingUntil) return;
      const given = this.messages[this.number], c = this.c, fixed = given.at !== undefined;
      const lead = Math.max(0, ...given.glitches.map(([ahead]) => ahead));
      let begin = given.at;
      if (!fixed) {
        const answered = this.theirs !== null;
        if (answered && this.now - this.quietSince < QUIET) return; // the answer is not over
        const wait = answered || this.lastSilent ? c.gap_cycles : Math.max(c.gap_cycles, c.timeout_cycles);
        const length = (given.bad_sync.includes(0) ? 2 : 3) * HALF;
        const first = round(length * (1 + c.rate_ppm / 1e6)) + c.offsets[1 % c.offsets.length] - c.offsets[0];
        begin = (answered ? this.theirs : this.mine) + wait - first;
      }
      if (this.now + 2 + lead >= begin) this.send(given, fixed ? begin : Math.max(begin, this.now + 2 + lead));
    }
    send(message, begin) {
      const line = [message.command, ...message.data]
        .map((v, i) => halves(v, i === 0, message.bad_parity.includes(i), message.flat.get(i), message.bad_sync.includes(i))).join("") + ".";
      const offsets = this.c.offsets, scale = HALF * (1 + this.c.rate_ppm / 1e6);
      const steps = []; // [half bit, level from there on, quiet cycles before it in all]
      let shift = 0;
      [...line].forEach((level, h) => {
        const gap = h % 40 === 0 ? message.gaps.get(h / 40) || 0 : 0;
        if (gap) {
          steps.push([h, ".", shift]);
          shift += gap;
        }
        steps.push([h, level, shift]);
      });
      const last = message.data.length;
      const middle = message.bad_sync.includes(last) ? 2 : 3; // half bit of the mid-sync crossing of the last word
      let edge = 0, before = ".", crossing = begin, sync = begin, at = begin;
      for (const [h, level, quiet] of steps) {
        if (level === before) continue;
        at = begin + round(h * scale) + quiet + offsets[edge % offsets.length] - offsets[0];
        this.plan.set(at, LINES[level]);
        if (level !== "." && before !== ".") crossing = at;
        if (h === 40 * last + middle) sync = at;
        edge++;
        before = level;
      }
      if (message.flat.get(last) === 16) crossing = sync + 1080 + (3 - middle) * HALF; // no crossing in the last parity bit: its nominal middle
      this.sendingUntil = at;
      this.mine = crossing;
      for (const [ahead, length, pin] of message.glitches) this.noise.push([begin - ahead, begin - ahead + length, "pn".indexOf(pin)]);
      this.number++;
      this.theirs = null;
      this.lastSilent = message.silent;
    }
  }

  const LATEST = 18; // cycles: 300 ns, the latest moment at which a PHY may still move or hold the line

  /** The controller that makes MDC, and other PHYs on the same line. The whole row of clocks is fixed before it begins. */
  class MdioController {
    constructor(config) {
      const c = {
        low_cycles: 12, high_cycles: 12, hold_cycles: null, setup_cycles: null, delay_cycles: 100, phy_delay_cycles: LATEST, glitches: [], ...config,
      };
      this.c = c;
      this.high = c.high_cycles;
      this.hold = c.hold_cycles === null ? this.high : c.hold_cycles;
      this.bits = c.sequence.flatMap((op) => mdioBits(op, c.dut_phy));
      this.rises = [];
      let begin = c.delay_cycles;
      for (const bit of this.bits) {
        this.rises.push(begin + bit.pause + c.low_cycles);
        begin = this.rises[this.rises.length - 1] + this.high;
      }
      this.changes = this.line();
      for (const given of c.glitches) this.glitch(given);
      this.now = -1;
      this.mdio = null;
      this.past = 0; // rising edges so far
    }
    rest() { return { mdc: 0, mdio: null }; }
    step() {
      const cycle = ++this.now + 1;
      if (this.changes.has(cycle)) this.mdio = this.changes.get(cycle);
      while (this.past < this.rises.length && this.rises[this.past] <= cycle) this.past++;
      return { mdc: this.past > 0 && cycle < this.rises[this.past - 1] + this.high ? 1 : 0, mdio: this.mdio };
    }
    /** Cycle: what this side drives from that cycle on. */
    line() {
      const { bits, rises, hold, c } = this, changes = new Map([[c.delay_cycles, bits[0].level]]);
      for (let k = 1; k < bits.length; k++) {
        const before = bits[k - 1], bit = bits[k], rise = rises[k - 1];
        if (before.source === "phy" && bit.source !== "phy") { // the other PHY lets go; the controller waits for that
          changes.set(rise + c.phy_delay_cycles, null);
          changes.set(rise + Math.max(hold, LATEST + 1), bit.level);
        } else if (bit.source === "phy") changes.set(rise + c.phy_delay_cycles, bit.level);
        else if (before.source === "open" && bit.source === "controller") changes.set(rise + Math.max(hold, LATEST + 1), bit.level); // the chip may still drive
        else if (c.setup_cycles === null || bit.level === null || before.level === null) changes.set(rise + hold, bit.level);
        else {
          changes.set(rise + hold, 1 - bit.level);
          changes.set(rises[k] - c.setup_cycles, bit.level);
        }
      }
      const last = bits.length - 1;
      changes.set(rises[last] + (bits[last].source === "phy" ? c.phy_delay_cycles : hold), null);
      return changes;
    }
    glitch([clock, offset, length]) {
      const begin = this.rises[clock - 1] + offset, end = begin + length;
      const cycles = [...this.changes.keys()].sort((a, b) => a - b);
      const held = this.changes.get(cycles.filter((c) => c <= begin).pop());
      const inside = cycles.filter((c) => begin < c && c <= end);
      const after = inside.length ? this.changes.get(inside[inside.length - 1]) : held;
      for (const c of inside) this.changes.delete(c);
      this.changes.set(begin, held === null ? 0 : 1 - held);
      this.changes.set(end, after);
    }
  }

  function mdioBits(op, own) {
    const [[kind, value]] = Object.entries(op);
    const controller = (text) => [...text].map((b) => ({ source: "controller", level: Number(b), pause: 0 }));
    const open = (count) => Array.from({ length: count }, () => ({ source: "open", level: null, pause: 0 }));
    if (kind === "idle") return open(value);
    if (kind === "bits") return controller(value);
    const f = { preamble: 32, pauses: [], ...value };
    const out = controller("1".repeat(f.preamble) + "01" + (kind === "read" ? "10" : "01") + binary(f.phy, 5) + binary(f.reg, 5));
    if (kind === "write") out.push(...controller("10" + binary(f.data, 16)));
    else if (f.data === null || f.phy === own) out.push(...open(18));
    else out.push(...open(1), ...[..."0" + binary(f.data, 16)].map((b) => ({ source: "phy", level: Number(b), pause: 0 })));
    for (const [at, cycles] of f.pauses) out[at].pause = cycles;
    return out;
  }

  Modus.DEVICES = {
    uart_sender: UartSender, i2c_target: I2cTarget, spi_target: SpiTarget, onewire_device: OneWireDevice, swd_target: SwdTarget,
    dali_gear: DaliGear, nec_remote: NecRemote, can_node: CanNode, mil1553_controller: Mil1553Controller, mdio_controller: MdioController,
  };
  Modus.canChecksum = canChecksum;
  Modus.crc8 = crc8;
})();
