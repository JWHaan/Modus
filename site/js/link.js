/* The host link of spec/architecture.md section 7: the pins ui[4] (HCS_N), ui[5] (HSCK), ui[6] (HMOSI) and uo[5] (HMISO).
 *
 * model/chip.py has no serial port: it takes the host's actions with their cycles. This file reads the pins and gives the
 * chip the same actions, 4 cycles after the edge at the pin, as the table "Exact times" says. HMISO is judged by the
 * project's own oracle in site/tests/, not by the model, which leaves it out.
 */
(function () {
  "use strict";
  const Modus = globalThis.Modus;
  const CS = 4, SCK = 5, MOSI = 6;
  const DELAY = 4; // cycles from an edge at a pin to its effect
  const R = { ID: 0, RUN: 1, HERR: 2, PPTR: 4, PDATA: 5, DPTR: 6, DDATA: 7, STAT: 0x10, ENTRY: 0x14, TX: 0x18, RX: 0x1c };
  const ID = 0x4d01;
  const REFUSED = 1, FULL = 2, EMPTY = 4, UNKNOWN = 8; // HERR

  class Link {
    /** `heard(frame)` is told of each frame when it ends: {begin, end, read, register, words}. */
    constructor(heard) {
      this.heard = heard || (() => {});
      this.chip = null;
      this.cs = 1; this.sck = 0;
      this.miso = 1;
      this.next = []; // [cycle, level] of HMISO
      this.frame = null;
      this.run = 0; this.herr = 0; this.pptr = 0; this.dptr = 0;
      this.entry = [0, 0, 0, 0];
    }

    /** The calls that the chip makes. They finish the reads and count the refusals. */
    sink() {
      return {
        host: (c, action, result) => {
          if (action.done) action.done(result);
        },
        lost: (c, action) => { this.herr |= action.kind === "tx" ? FULL : EMPTY; },
      };
    }

    /** The levels of ui in cycle c. Returns HMISO in cycle c. */
    cycle(c, ui) {
      const cs = (ui >> CS) & 1, sck = (ui >> SCK) & 1;
      while (this.next.length && this.next[0][0] <= c) this.miso = this.next.shift()[1];
      if (cs !== this.cs) {
        if (cs) {
          this.next.push([c + DELAY, 1]);
          if (this.frame) this.heard({ ...this.frame, end: c });
          this.frame = null;
        } else this.frame = { begin: c, bits: 0, command: 0, read: false, register: null, words: [], word: 0, out: 0 };
      } else if (!cs && this.frame && sck !== this.sck) {
        if (sck) this.rise(c, (ui >> MOSI) & 1);
        else this.next.push([c + DELAY, this.output()]);
      }
      this.cs = cs;
      this.sck = sck;
      return this.miso;
    }

    /** The bit that HMISO shows for the next rising edge. Not fixed during a write: 1 here. */
    output() {
      const f = this.frame;
      if (!f.read) return 1;
      const place = (f.bits - 8) % 24;
      return place < 8 ? 1 : (f.out >> (23 - place)) & 1;
    }

    rise(c, bit) {
      const f = this.frame;
      const k = f.bits++;
      if (k < 8) {
        f.command = (f.command << 1) | bit;
        if (k === 7) {
          f.read = f.command > 127;
          f.register = f.command & 127;
        }
      } else if (f.read) {
        if ((k - 8) % 24 === 0) this.read(c + DELAY, f);
      } else {
        f.word = ((f.word << 1) | bit) & 0xffff;
        if ((k - 8) % 16 === 15) {
          f.words.push(f.word);
          this.write(c + DELAY, f.register, f.word);
        }
      }
    }

    act(at, kind, values, done) { this.chip.host.set(at, { kind, values, done }); }

    read(at, f) {
      const register = f.register, thread = register & 3, slot = f.words.length;
      const give = (value) => { f.out = value; f.words[slot] = value; };
      give(0);
      const memory = (kind, pointer) => this.act(at, kind, [this[pointer]], (result) => {
        if (result === "refused") this.herr |= REFUSED;
        else {
          give(result);
          this[pointer] = (this[pointer] + 1) & 255;
        }
      });
      if (register === R.ID) give(ID);
      else if (register === R.RUN) give(this.run);
      else if (register === R.HERR) give(this.herr);
      else if (register === R.PPTR) give(this.pptr);
      else if (register === R.DPTR) give(this.dptr);
      else if (register === R.PDATA) memory("pread", "pptr");
      else if (register === R.DDATA) memory("dread", "dptr");
      else if (register >> 2 === R.STAT >> 2) this.act(at, "stat", [thread], give);
      else if (register >> 2 === R.ENTRY >> 2) give(this.entry[thread]);
      else if (register >> 2 === R.RX >> 2) this.act(at, "rx", [thread], give);
      else this.herr |= UNKNOWN;
    }

    write(at, register, word) {
      const thread = register & 3;
      const memory = (kind, pointer) => this.act(at, kind, [this[pointer], word], (result) => {
        if (result === "refused") this.herr |= REFUSED;
        else this[pointer] = (this[pointer] + 1) & 255;
      });
      if (register === R.RUN) this.act(at, "run", [(this.run = word & 15)]);
      else if (register === R.HERR) this.herr &= ~word;
      else if (register === R.PPTR) this.pptr = word & 255;
      else if (register === R.DPTR) this.dptr = word & 255;
      else if (register === R.PDATA) memory("pwrite", "pptr");
      else if (register === R.DDATA) memory("dwrite", "dptr");
      else if (register >> 2 === R.STAT >> 2) this.act(at, "clear", [thread, word & 31]);
      else if (register >> 2 === R.ENTRY >> 2) this.act(at, "entry", [thread, (this.entry[thread] = word & 255)]);
      else if (register >> 2 === R.TX >> 2) this.act(at, "tx", [thread, word]);
      else this.herr |= UNKNOWN;
    }
  }

  Link.CS = CS;
  Link.SCK = SCK;
  Link.MOSI = MOSI;
  Modus.Link = Link;
  Modus.REGISTERS = R;
})();
