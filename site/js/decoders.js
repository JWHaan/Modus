/* Reads the protocols back from the recorded pins, for the labels under the waveforms and the list in plain words.
 *
 * They only see levels and cycles, not the program or the devices. They are for reading, not for judging: a wrong length does not fail
 * here. The project's judges are in oracle/. site/tests/ compares what these say with what the scenarios expect.
 *
 * decode(kind, trace, pins, config, from, to) returns items {begin, end, role, short, text, bad, value}: `role` is the pin under
 * which the label stands, `value` is for the tests.
 */
(function () {
  "use strict";
  const Modus = globalThis.Modus;
  const hex = (value, digits = 2) => value.toString(16).toUpperCase().padStart(digits, "0");
  const list = (values, digits) => values.map((v) => hex(v, digits)).join(" ");
  const number = (bits) => bits.reduce((sum, b) => sum * 2 + b, 0);
  const lsbFirst = (bits) => number([...bits].reverse());
  const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

  /** One pin between two cycles. */
  class Line {
    constructor(trace, name, from, to) {
      this.trace = trace;
      this.line = Modus.Trace.line(name);
      this.from = from;
      this.to = Math.min(to, trace.now);
      this.edges = []; // {at, level}
      const all = trace.edges[this.line];
      for (let i = trace.index(this.line, from) + 1; 2 * i < all.length && all[2 * i] <= this.to; i++) this.edges.push({ at: all[2 * i], level: all[2 * i + 1] });
    }
    level(cycle) { return this.trace.level(this.line, cycle); }
    to_(level) { return this.edges.filter((e) => e.level === level).map((e) => e.at); }
    /** First edge to `level` in or after `cycle`, or null. */
    next(level, cycle) {
      const found = this.edges.find((e) => e.level === level && e.at >= cycle);
      return found ? found.at : null;
    }
  }

  const printable = (byte) => (byte > 32 && byte < 127 ? `'${String.fromCharCode(byte)}'` : byte === 32 ? "a space" : null);

  function uart(line, { bit }, items, who) {
    let at = line.next(0, line.from);
    while (at !== null && at + 9.5 * bit <= line.to) {
      const level = (k) => line.level(Math.round(at + (k + 0.5) * bit));
      if (level(0)) { // only a short pulse
        at = line.next(0, at + 1);
        continue;
      }
      const value = lsbFirst([1, 2, 3, 4, 5, 6, 7, 8].map(level)), good = level(9) === 1;
      const name = printable(value);
      items.push({
        begin: at, end: Math.round(at + 10 * bit), role: "data", value, bad: !good,
        short: `${hex(value)}${name && name.length === 3 ? " " + name : ""}`,
        text: `${who} ${hex(value)}${name ? `, the character ${name}` : ""}${good ? "" : ", but its stop bit is 0"}`,
      });
      at = line.next(0, Math.round(at + 9.5 * bit));
    }
  }

  const DECODERS = {
    uart: (pins, c, items) => uart(pins.data, c, items, c.who || "byte"),

    spi({ cs, sck, mosi, miso }, { mode }, items) {
      const sample = (mode >> 1) ^ (mode & 1) ? 0 : 1; // the level after the edge at which both sides look
      for (const begin of cs.to_(0)) {
        const end = cs.next(1, begin) ?? cs.to;
        const clocks = sck.edges.filter((e) => e.level === sample && e.at > begin && e.at <= end).map((e) => e.at);
        const words = { mosi: [], miso: [] };
        for (let i = 0; i + 8 <= clocks.length; i += 8) {
          for (const [role, line] of [["mosi", mosi], ["miso", miso]]) {
            const value = number(clocks.slice(i, i + 8).map((c) => line.level(c)));
            words[role].push(value);
            items.push({ begin: clocks[i] - 8, end: clocks[i + 7] + 8, role, short: hex(value) });
          }
        }
        if (cs.next(1, begin) !== null) {
          items.push({ begin, end, value: words, text: `transfer of ${count(words.mosi.length, "byte")}: the chip sent ${list(words.mosi)}, the device sent ${list(words.miso)}` });
        }
      }
    },

    i2c({ scl, sda }, _, items) {
      const events = [...scl.to_(1).map((at) => ({ at, bit: sda.level(at) }))];
      for (const e of sda.edges) if (scl.level(e.at) && scl.level(e.at - 1)) events.push({ at: e.at, mark: e.level ? "stop" : "start" });
      events.sort((a, b) => a.at - b.at);
      let open = null, bits = [], first = 0;
      const close = (at, end) => {
        if (open && open.bytes.length) {
          const [address, ...data] = open.bytes, read = address & 1;
          const heard = open.acks[0] ? "" : ", and nobody answered";
          items.push({
            begin: open.begin, end: at, value: { address: address >> 1, rw: read ? "read" : "write", data, acks: open.acks, end },
            text: `${read ? "read from" : "write to"} address ${hex(address >> 1)}: ${data.length ? list(data) : "no data"}${heard}${end === "restart" ? ", then a repeated START" : ""}`,
          });
        }
        open = null;
      };
      for (const e of events) {
        if (e.mark) {
          if (open) close(e.at, e.mark === "stop" ? "stop" : "restart");
          items.push({ begin: e.at, end: e.at, role: "sda", short: e.mark === "stop" ? "P" : "S" });
          if (e.mark === "start") open = { begin: e.at, bytes: [], acks: [] };
          bits = [];
        } else if (open) {
          if (!bits.length) first = e.at;
          bits.push(e.bit);
          if (bits.length === 9) {
            const value = number(bits.slice(0, 8)), ack = bits[8] === 0;
            open.bytes.push(value);
            open.acks.push(ack);
            items.push({ begin: first, end: e.at, role: "sda", short: `${hex(value)} ${ack ? "ACK" : "NACK"}` });
            bits = [];
          }
        }
      }
    },

    onewire({ dq }, { speed }, items) {
      const us = 60 / speed;
      const lows = dq.to_(0).map((at) => [at, dq.next(1, at)]).filter(([, end]) => end !== null);
      let transaction = null, bits = [], begin = 0;
      const names = { 0xcc: "to any sensor", 0x33: "read the ROM code", 0x55: "to one ROM code", 0x44: "measure the temperature", 0xbe: "read the memory", 0x4e: "write the memory" };
      const finish = () => {
        const t = transaction;
        if (!t) return;
        const [rom, command] = t.bytes, rest = t.bytes.slice(rom === 0x33 ? 1 : 2);
        const words = [t.presence ? "a sensor is there" : "nobody is there"];
        if (rom !== undefined) words.push(names[rom] || hex(rom));
        if (command !== undefined && rom !== 0x33) words.push(names[command] || hex(command));
        if (rest.length) words.push(`the sensor sent ${list(rest)}`);
        if (t.polls) words.push(t.polls.includes(1) ? `ready after ${count(t.polls.filter((b) => !b).length, "busy slot")}` : "still busy");
        items.push({ begin: t.begin, end: t.end, value: t, text: `reset: ${words.join("; ")}` });
      };
      for (let i = 0; i < lows.length; i++) {
        const [at, end] = lows[i];
        if (end - at > 400 * us) {
          finish();
          const answer = lows[i + 1];
          const presence = Boolean(answer && answer[0] - end < 65 * us && answer[1] - answer[0] > 50 * us);
          transaction = { begin: at, end: presence ? answer[1] : end, presence, bytes: [], polls: null };
          items.push({ begin: at, end, role: "dq", short: "reset" });
          if (presence) {
            items.push({ begin: answer[0], end: answer[1], role: "dq", short: "here" });
            i++;
          }
          bits = [];
        } else if (transaction) {
          const bit = end - at < 15 * us ? 1 : 0;
          transaction.end = end;
          if (transaction.polls || (transaction.bytes[1] === 0x44 && transaction.bytes[0] === 0xcc)) {
            (transaction.polls = transaction.polls || []).push(bit);
            items.push({ begin: at, end: at + 60 * us, role: "dq", short: String(bit) });
            continue;
          }
          if (!bits.length) begin = at;
          bits.push(bit);
          if (bits.length === 8) {
            const value = lsbFirst(bits);
            transaction.bytes.push(value);
            items.push({ begin, end: Math.round(at + 60 * us), role: "dq", short: hex(value) });
            bits = [];
          }
        }
      }
      finish();
    },

    swd({ swclk, swdio }, _, items) {
      const clocks = swclk.to_(1), bit = (i) => swdio.level(clocks[i] - 1); // a level lasts up to the rising edge
      const names = [["DPIDR", "CTRL/STAT", "SELECT", "RDBUFF"], ["ABORT", "CTRL/STAT", "SELECT", "TARGETSEL"]];
      let i = 0;
      const run = (level) => { let n = 0; while (i + n < clocks.length && bit(i + n) === level) n++; return n; };
      const label = (from, to, short) => items.push({ begin: clocks[from], end: clocks[Math.min(to, clocks.length - 1)], role: "swdio", short });
      while (i < clocks.length) {
        const zeros = run(0);
        i += zeros;
        const ones = run(1);
        if (ones >= 50) {
          label(i, i + ones - 1, "line reset");
          items.push({ begin: clocks[i], end: clocks[i + ones - 1], value: { ones }, text: `line reset, ${ones} clocks at 1` });
          i += ones;
          continue;
        }
        if (i + 12 > clocks.length) break;
        const start = i, port = bit(i + 1), read = bit(i + 2), address = bit(i + 3) + 2 * bit(i + 4);
        const ack = [9, 10, 11].map((k) => bit(i + k)).join("");
        const word = { 100: "OK", "010": "WAIT", "001": "FAULT" }[ack] || "no answer";
        label(i, i + 7, read ? "read" : "write");
        label(i + 9, i + 11, word);
        const register = port ? `access port register ${hex(address * 4)}` : names[read ? 0 : 1][address];
        let text = `${read ? "read" : "write"} ${register}: ${word}`, data = null;
        i += 13;
        if (word === "OK") {
          const from = read ? start + 12 : start + 13;
          if (from + 33 > clocks.length) break;
          data = lsbFirst(Array.from({ length: 32 }, (_, k) => bit(from + k)));
          label(from, from + 31, hex(data, 8));
          text += `, ${hex(data, 8)}`;
          i = from + 33 + (read ? 1 : 0);
        } else if (word === "no answer") {
          items.push({ begin: clocks[start], end: clocks[start + 11], value: { read, port, address, ack }, text });
          while (i < clocks.length && run(1) < 50) i++; // lost until the next line reset
          continue;
        }
        items.push({ begin: clocks[start], end: clocks[Math.min(i, clocks.length) - 1], value: { read, port, address, ack, data }, text });
      }
    },

    dali({ tx, rx }, { te }, items) {
      const frame = (line, begin, length) => { // Manchester: a 1 is low, then high
        const bits = [];
        for (let k = 0; k < length; k++) {
          const [a, b] = [0.5, 1.5].map((half) => line.level(Math.round(begin + (2 * k + half) * te)));
          if (a === b) return null;
          bits.push(b);
        }
        return bits;
      };
      const answerOf = (first) => { // the lamp has a clock of its own: each level lasts one half or two, whatever their exact length
        const halves = [];
        let place = first, level = 0;
        while (halves.length < 18) {
          const change = rx.next(1 - level, place);
          const length = change === null ? Infinity : change - place;
          if (length > 2.56 * te && !(level && halves.length >= 17)) return null;
          for (let n = length > 1.4 * te ? 2 : 1; n; n--) halves.push(level);
          if (change === null || length > 2.56 * te) break;
          place = change;
          level = 1 - level;
        }
        const bits = Array.from({ length: 9 }, (_, i) => [halves[2 * i], halves[2 * i + 1]]);
        return bits.every(([a, b]) => a !== b) ? { bits: bits.map(([, b]) => b), end: place } : null;
      };
      let at = tx.next(0, tx.from);
      while (at !== null && at + 34 * te <= tx.to) {
        const bits = frame(tx, at, 17), end = at + 34 * te;
        if (!bits) {
          at = tx.next(0, at + 1);
          continue;
        }
        const value = number(bits.slice(1));
        items.push({ begin: at, end, role: "tx", short: hex(value, 4) });
        const following = tx.next(0, end + te), answered = rx.next(0, end + 2 * te);
        let answer = null, last = end;
        if (answered !== null && (following === null || answered < following) && answered + 18 * te <= rx.to) {
          const back = answerOf(answered);
          answer = back ? number(back.bits.slice(1)) : undefined;
          last = back ? back.end : answered + 18 * te;
          items.push({ begin: answered, end: last, role: "rx", short: back ? hex(answer) : "damaged", bad: !back });
        }
        const said = answer === null ? "no answer" : answer === undefined ? "a damaged answer" : `the lamp answered ${hex(answer)}`;
        items.push({ begin: at, end: last, value: { forward: value, answer }, text: `command ${hex(value, 4)}: ${said}` });
        at = following;
      }
    },

    nec({ ir }, { unit }, items) {
      const about = (length, units) => Math.abs(length - units * unit) < 0.4 * units * unit;
      const edges = ir.edges;
      for (let i = 0; i + 3 < edges.length; i++) {
        if (edges[i].level || !about(edges[i + 1].at - edges[i].at, 16)) continue;
        const begin = edges[i].at, space = edges[i + 2].at - edges[i + 1].at;
        if (about(space, 4)) {
          items.push({ begin, end: edges[i + 3].at, role: "ir", short: "repeat", value: "repeat", text: "the key is still held" });
          continue;
        }
        items.push({ begin, end: edges[i + 2].at, role: "ir", short: "leader" });
        const bits = [];
        let k = i + 2;
        while (bits.length < 32 && k + 2 < edges.length) {
          bits.push(edges[k + 2].at - edges[k + 1].at > 2 * unit ? 1 : 0);
          k += 2;
          if (bits.length % 8 === 0) items.push({ begin: edges[k - 16].at, end: edges[k].at, role: "ir", short: hex(lsbFirst(bits.slice(-8))) });
        }
        if (bits.length < 32) break;
        const bytes = [0, 8, 16, 24].map((n) => lsbFirst(bits.slice(n, n + 8)));
        const good = (bytes[2] ^ bytes[3]) === 255;
        items.push({ begin, end: edges[k].at + unit, value: bytes, bad: !good, text: `the remote sent ${list(bytes)}: address ${hex(bytes[0])}, command ${hex(bytes[2])}${good ? "" : ", but its check byte is wrong"}` });
        i = k;
      }
    },

    mdio({ mdc, mdio }, _, items) {
      const clocks = mdc.to_(1), bits = clocks.map((c) => mdio.level(c));
      let ones = 0;
      for (let i = 0; i < bits.length; i++) {
        if (bits[i]) {
          ones++;
          continue;
        }
        const enough = ones >= 32;
        ones = 0;
        if (!enough || i + 32 > bits.length || bits[i + 1] !== 1) continue;
        const read = bits[i + 2] === 1, phy = number(bits.slice(i + 4, i + 9)), reg = number(bits.slice(i + 9, i + 14));
        const answered = !read || bits[i + 15] === 0, data = number(bits.slice(i + 16, i + 32));
        const end = clocks[i + 31];
        items.push({ begin: clocks[i], end: clocks[i + 13], role: "mdio", short: `${read ? "read" : "write"} ${phy}.${reg}` });
        items.push({ begin: clocks[i + 16], end, role: "mdio", short: answered ? hex(data, 4) : "nobody" });
        items.push({
          begin: clocks[i], end, value: { read, phy, reg, data: answered ? data : null },
          text: read ? `read register ${reg} of device ${phy}: ${answered ? hex(data, 4) : "nobody answered"}` : `write ${hex(data, 4)} to register ${reg} of device ${phy}`,
        });
        i += 31;
      }
    },

    mil1553({ rxp, rxn, txp, txn }, _, items) {
      const half = 30, messages = [];
      for (const [role, p, n] of [["rxp", rxp, rxn], ["txp", txp, txn]]) {
        let at = p.from, open = null;
        for (;;) {
          // A word that follows directly need not begin with an edge: its sync can go on with the level of the last parity bit.
          const follows = open !== null && p.level(open.end + 45) !== n.level(open.end + 45);
          const starts = follows ? [open.end] : [p.next(1, at), n.next(1, at)].filter((c) => c !== null);
          if (!starts.length) break;
          const begin = Math.min(...starts);
          if (begin + 37 * half > p.to) break;
          const command = p.level(begin + 45) === 1;
          const middle = (command ? n : p).next(1, begin + 60); // the crossing in the middle of the sync
          if (middle === null || middle - begin > 110) {
            at = begin + 1;
            open = null;
            continue;
          }
          const bits = Array.from({ length: 17 }, (_, k) => p.level(middle + 105 + 60 * k));
          const value = number(bits.slice(0, 16)), good = bits.reduce((a, b) => a + b, 0) % 2 === 1, end = middle + 1110;
          items.push({ begin, end, role, short: hex(value, 4), bad: !good });
          if (!follows) messages.push((open = { role, begin, words: [], good: true }));
          open.words.push(value);
          open.end = at = end;
          open.good = open.good && good;
        }
      }
      messages.sort((a, b) => a.begin - b.begin);
      for (const m of messages) {
        const [first, ...data] = m.words, address = first >> 11, words = data.length ? `, data ${list(data, 4)}` : "";
        const asked = (first >> 10) & 1 ? `send ${count(first & 31 || 32, "word")}` : `take ${count(first & 31 || 32, "word")}`;
        const text = m.role === "rxp"
          ? `the controller to ${address === 31 ? "all terminals" : `terminal ${address}`}: ${asked}${words}`
          : `the chip answers as terminal ${address}: status ${hex(first, 4)}${words}`;
        items.push({ begin: m.begin, end: m.end, value: { from: m.role === "rxp" ? "controller" : "chip", words: m.words }, bad: !m.good, text: text + (m.good ? "" : ", with a wrong parity bit") });
      }
    },

    can({ tx, rx }, { bit }, items) {
      let at = rx.next(0, rx.from);
      while (at !== null) {
        const begin = at, wire = [], plain = [], places = [];
        let sync = at, k = 0, run = 0, last = null, size = null, ackAt = null, error = false;
        const sender = tx.level(begin - 8) === 0 || tx.next(0, begin - 12) !== null && tx.next(0, begin - 12) <= begin;
        const falls = rx.to_(0).filter((c) => c > begin);
        for (;;) {
          while (falls.length && falls[0] < sync + k * bit + bit / 2) { // each edge to 0 moves the time base of the bits after it
            const edge = falls.shift();
            sync = edge;
            k = 0;
          }
          const look = sync + Math.round((k + 0.75) * bit);
          if (look > rx.to) return;
          const level = rx.level(look), number_ = wire.length;
          wire.push(level);
          k++;
          if (ackAt !== null) {
            if (number_ === ackAt) {
              at = look;
              break;
            }
            continue;
          }
          if (run === 5) {
            if (level === last) {
              error = true;
              at = look;
              break;
            }
            run = 1;
          } else {
            run = level === last ? run + 1 : 1;
            plain.push(level);
            places.push(look);
          }
          last = level;
          if (plain.length === 19) size = 34 + 8 * Math.min(number(plain.slice(15)), 8);
          if (plain.length === size && run < 5) ackAt = number_ + 2;
        }
        if (error) {
          items.push({ begin, end: at, role: "rx", short: "stuff error", bad: true });
          items.push({ begin, end: at, value: null, bad: true, text: "a frame with a wrong stuff bit" });
          at = rx.next(0, at + 11 * bit);
          continue;
        }
        const id = number(plain.slice(1, 12)), data = [];
        for (let i = 19; i + 15 < size; i += 8) data.push(number(plain.slice(i, i + 8)));
        const good = Modus.canChecksum(plain.slice(0, -15)) === number(plain.slice(-15)), ack = wire[ackAt] === 0;
        const label = (a, b, short, extra) => items.push({ begin: places[a] - 90, end: places[b] + 30, role: "rx", short, ...extra });
        label(1, 11, `ID ${hex(id, 3)}`);
        data.forEach((v, i) => label(19 + 8 * i, 26 + 8 * i, hex(v)));
        label(size - 15, size - 1, "CRC", { bad: !good });
        items.push({ begin: at - 90, end: at + 30, role: "rx", short: ack ? "ACK" : "no ACK", bad: !ack });
        items.push({
          begin, end: at + 30, value: { sender: sender ? "chip" : "node", id, data, crc: good, ack }, bad: !good,
          text: `${sender ? "the chip" : "the other node"} sent identifier ${hex(id, 3)} with ${data.length ? list(data) : "no data"}: ${good ? "checksum right" : "checksum wrong"}, ${ack ? "acknowledged" : "not acknowledged"}`,
        });
        at = rx.next(0, at + 9 * bit);
      }
    },
  };

  function decode(kind, trace, pins, config, from, to) {
    const items = [];
    const lines = Object.fromEntries(Object.entries(pins).map(([role, name]) => [role, new Line(trace, name, from, to)]));
    if (trace.now > from) DECODERS[kind](lines, config || {}, items);
    return items.sort((a, b) => a.begin - b.begin);
  }

  Modus.readPins = decode;
  Modus.hex = hex;
})();
