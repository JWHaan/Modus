"""The chip as docs/ISA.md ("ISA") and docs/SPEC.md ("SPEC") with spec/architecture.md ("ARCH") describe it, written for W10 alone.

The model and the RTL must both give the trace that `Reference` works out from the same inputs. So a mistake that model and RTL share is found
too, unless it is made here a third time. Whoever reviews W10 must check this file against the specification.

It also notes in `seen` what happened in a run, in the terms of SPEC section 10.2 (V1 to V7, V11). What must be seen is listed in test_random.py.

Order within one cycle: every reader sees the state at the beginning of the cycle, and effects "at the end of the cycle" come last.
"""
from __future__ import annotations

import collections

# ISA section 3, typed from the table there.
ENCODING = {
    "SET": "0000mussaabbccdd", "OUT": "0001kussaabbccdd", "WAIT": "0010evssllttt000", "CFG": "0011rrrriiiiiiii",
    "LDI": "0100ddd0iiiiiiii", "LDIH": "0100ddd1iiiiiiii", "ADDI": "0101ddd0iiiiiiii", "CMPI": "0101ddd1iiiiiiii",
    "MOV": "01100000dddsss00", "ADD": "01100001dddsss00", "SUB": "01100010dddsss00", "AND": "01100011dddsss00",
    "OR": "01100100dddsss00", "XOR": "01100101dddsss00", "SHL": "01100110dddsss00", "SHR": "01100111dddsss00",
    "CRC": "01101000dddsss00", "SWAP": "01101001dddsss00", "CMP": "01101010dddsss00", "LTU": "01101011dddsss00",
    "GET": "011100ddd0000ppp", "PUT": "011101sss0000ppp", "PULL": "0111100000000000", "PUSH": "0111100100000000",
    "BIT": "0111101000000000", "IN": "01111011ll000000", "JR": "01111100sss00000", "HALT": "0111110100000000",
    "JMP": "1000ccccaaaaaaaa", "DJNZ": "10010rrraaaaaaaa", "JAL": "10011rrraaaaaaaa", "LD": "10100dddsssooooo",
    "ST": "10101dddsssooooo", "NOW": "1011nnnnnnnnnnnn", "ADV": "1100nnnnnnnnnnnn", "ANDI": "1101ddd0iiiiiiii", "TSTI": "1101ddd1iiiiiiii",
}
ILLEGAL = "illegal"
TIMED = ("SET", "OUT", "WAIT")
SETS_Z = ("ADDI", "ANDI", "CMPI", "TSTI", "ADD", "SUB", "AND", "OR", "XOR", "SHL", "SHR", "CMP", "LTU")  # ISA section 5.2, column Z
LATE, ILL, UNDER, OVER, PIN = 1, 2, 4, 8, 16  # SPEC section 7, STAT[4:0]
WRAP = 65536
Z = "z"


def encode(name: str, **fields: int) -> int:
    word, left = 0, {f: ENCODING[name].count(f) for f in fields}
    for letter, value in fields.items():
        assert left[letter] and 0 <= value < 1 << left[letter], f"bad test: {name} {letter}={value}"
    for symbol in ENCODING[name]:
        bit = 0
        if symbol in "01":
            bit = int(symbol)
        elif symbol in left:
            left[symbol] -= 1
            bit = fields[symbol] >> left[symbol] & 1
        word = word << 1 | bit
    return word


def _decode(word: int) -> tuple[str, dict[str, int]]:
    bits = f"{word:016b}"
    for name, encoding in ENCODING.items():
        if all(e not in "01" or e == b for e, b in zip(encoding, bits)):
            f: dict[str, int] = {}
            for e, b in zip(encoding, bits):
                if e not in "01":
                    f[e] = f.get(e, 0) << 1 | int(b)
            # ISA sections 5.3 and 5.4: GET names 0 to 4, PUT 0 and 1, CFG 0 to 10
            if name == "GET" and f["p"] > 4 or name == "PUT" and f["p"] > 1 or name == "CFG" and f["r"] > 10:
                break
            return name, f
    return ILLEGAL, {}


DECODED = [_decode(word) for word in range(65536)]


class Thread:
    """ISA section 2, with the start values."""

    def __init__(self):
        self.pc, self.r, self.D = 0, [0] * 8, 0
        self.OSR, self.ocnt, self.ISR, self.icnt = 0, 16, 0, 0
        self.LB, self.Z, self.TO = 0, 0, 0
        self.LS = [1, 1, 1, 1]
        self.out: list[int | None] = [None] * 4
        self.inn = [0] * 4
        self.fresh = [False] * 4  # not state of the chip: mapped, and no value given to the lane since
        self.othr, self.omsb, self.oauto = 16, 0, 0
        self.ithr, self.imsb, self.iauto = 16, 0, 0
        self.inlane = 0
        self.faults, self.halted = 0, False
        self.TX: list[int] = []
        self.RX: list[int] = []
        self.word: int | None = None  # the instruction under way, from its first fetch on
        self.sigma = 0
        self.first = 0                # the first slot is the first one in or after this cycle
        # not state of the chip
        self.taken: list[tuple[int, int, list[int]]] = []  # snapshots: ε, cycle, pins of the lanes; the last three
        self.actions: list[tuple[int, dict, tuple]] = []   # cycle, {pin: level}, what to note if a pin moves
        self.own_faults = 0
        self.before: tuple[str, int, int] | None = None    # name, σ, ε of the instruction before
        self.z_from: tuple[str, int] | None = None         # the instruction that Z comes from
        self.load = None                                   # x, record number and word of the last LD
        self.last = None                                   # name and ε of the last instruction, for V6a
        self.entry, self.after = 0, ()                     # where it was started, and what the stop before that start was like (V6a)
        self.edges: tuple | None = None                    # (level, t*) of a WAIT with edge that ended in the instruction before


class Reference:
    def __init__(self, programs: dict[int, list[int]], host: list[str], pins: list[str], cycles: int, leak: tuple[str, str | None] | None = None):
        """`leak` = (part of the state, kind of stop or None for every stop) makes the reference wrong on purpose: a stop then keeps this part. It serves test_probe_sees."""
        self.leak = leak
        self.pmem, self.dmem = [0xFFFF] * 256, [0] * 256  # ARCH "Trace", "Input"
        for base, words in programs.items():
            self.pmem[base : base + len(words)] = words
        self.host = {int(line.split()[0]): line.split()[1:] for line in host}
        self.pins = {int(a): int(b, 16) | int(c, 16) << 8 for a, b, c in (line.split() for line in pins)}
        self.cycles = cycles
        self.t = [Thread() for _ in range(4)]
        self.run, self.entry = 0, [0] * 4
        self.owner: dict[int, int] = {}
        self.value, self.enable = 0x00FF, 0x0000  # pins 0 to 7 are uo, 8 to 15 uio; at rest, SPEC section 5.2
        self.level: list[int] = []
        self.records: list[str] = []
        self.seen: collections.Counter = collections.Counter()
        self.pulses: list[tuple] = []
        self.conflicts: list[int] = []
        self.claims: list[tuple] = []  # what is noted at the end of the run, when all levels are known: lanes, snapshots, keys
        self.simulate()

    # --- one cycle ----------------------------------------------------------------------------------------------

    def simulate(self) -> None:
        outside, access, shown = 0xFFFF, None, (self.value, self.enable)
        for c in range(self.cycles):
            action = self.host.get(c, [""])
            stopped = 0
            if action[0] == "run":
                mask = int(action[1], 16)
                stopped = self.run & ~mask
                for t in range(4):
                    if mask & ~self.run & 1 << t:
                        self.t[t].pc, self.t[t].first, self.t[t].entry = self.entry[t], c + 3, self.entry[t]
                self.run = mask
            elif action[0] == "entry":
                self.entry[int(action[1])] = int(action[2], 16)

            # pins, SPEC section 5.2
            for number, t in enumerate(self.t):
                if t.actions and t.actions[0][0] == c:
                    self._move(number, *t.actions.pop(0)[1:])
            if (self.value, self.enable) != shown:
                shown = self.value, self.enable
                self.records.append(f"P {c} {self.value & 255:02x} {self.value >> 8:02x} {self.enable >> 8:02x}")
            outside = self.pins.get(c, outside)
            self.level.append(self.value & self.enable | outside & ~self.enable)

            if not self.run and c not in self.host and c + 1 not in self.host and not access and not stopped:
                continue  # nothing can happen but a pin change, which is above
            # host: what it reads is the state at the beginning of the cycle
            later = self.host.get(c + 1, [""])
            push = later[0] == "tx" and len(self.t[int(later[1])].TX) < 4
            counts = [(len(t.TX), len(t.RX)) for t in self.t]
            pop = None
            if action[0] == "stat":
                n = int(action[1])
                s = self.t[n]
                stat = s.faults | s.halted << 5 | (self.run >> n & 1) << 6 | len(s.TX) << 7 | len(s.RX) << 10
                self.records.append(f"H {c} stat {n} {stat:04x}")
            elif action[0] == "rx":
                n = int(action[1])
                pop = n if self.t[n].RX else None
                self.records.append(f"H {c} rx {n} {self.t[n].RX[0] if self.t[n].RX else 0:04x}")
            elif action[0][1:] in ("read", "write"):
                access = c, action
            busy = [bool(self.run >> t & 1) and not self.t[t].halted for t in range(4)]

            # fetch and execute
            f = (c + 3) % 4
            if busy[f] and self.t[f].word is None and c + 3 >= self.t[f].first:
                self.t[f].word, self.t[f].sigma = self.pmem[self.t[f].pc], c + 3
            x = self.t[c % 4]
            record, new, data = None, 0, False
            if busy[c % 4] and x.word is not None and c >= x.sigma:
                data = DECODED[x.word][0] in ("LD", "ST")
                record, new = self._execute(c % 4, x, c)

            if access:
                access = self._access(c, *access, busy, data)
            if record:
                self.records.append(record)
            self._note_fifos(c, action, later, push, pop, counts)

            # the end of the cycle
            if pop is not None:
                self.t[pop].RX.pop(0)
            if push:
                self.t[int(later[1])].TX.append(int(later[2], 16))
            if later[0] == "clear":
                bits = int(later[2], 16)
                self.seen["clear of a fault on the edge that sets it"] += bool(int(later[1]) == c % 4 and bits & new)
                self.t[int(later[1])].faults &= ~bits
            x.faults |= new
            for t in range(4):
                if stopped >> t & 1:
                    self._stop(t, c)
        for lanes, snapshots, keys in self.claims:
            if all(s is None or s[0] < self.cycles for s in snapshots):
                values = [0 if s is None else sum(self._at(p, s[0]) << lane for lane, p in enumerate(s[1])) for s in snapshots]
                if all((a ^ b) & lanes for a, b in zip(values, values[1:])):
                    for key in keys:
                        self.seen[key] += 1
        for t, start, pin, v in self.pulses:
            end = start
            while end < self.cycles and self.level[end] >> pin & 1 == v:
                end += 1
            if end - start <= 4 and end < self.cycles:
                self.seen["V3 pulse", end - start, (start - t) % 4, v] += 1
                if abs(start - WRAP) <= 8:
                    self.seen["V4 pulse", end - start, (start - t) % 4] += 1

    def _move(self, t: int, levels: dict, note: tuple) -> None:
        old = self.value, self.enable
        for pin, level in levels.items():
            bit = 1 << pin
            if pin < 8:
                self.value = self.value & ~bit if level == 0 else self.value | bit
            elif level == Z:
                self.enable &= ~bit  # the value stays, SPEC section 5.2
            else:
                self.enable |= bit
                self.value = self.value | bit if level else self.value & ~bit
            if (self.value & bit, self.enable & bit) != (old[0] & bit, old[1] & bit):
                self.seen["pin", pin, level] += 1
        if (self.value, self.enable) != old:
            for key in note:
                self.seen[key] += 1

    def _pin(self, pin: int):
        """What the pin registers show now, in the form of LSn; a released uo pin is a 1."""
        return (self.value >> pin & 1) if pin < 8 or self.enable >> pin & 1 else Z

    def _stop(self, number: int, c: int) -> None:
        t = self.t[number]
        if t.load and c - t.load[0] <= 2:  # ARCH "Trace": dropped if RUN = 0 begins in x + 1 or x + 2
            fields = self.records[t.load[1]].split(" ")
            fields[6] = fields[6][:3] + "----"
            self.records[t.load[1]] = " ".join(fields)
        kind, keys = None, []
        if t.word is not None and DECODED[t.word][0] == "WAIT" and t.sigma < c:
            kind = "in a WAIT"
        elif t.last and 1 <= c - t.last[1] <= 4:
            kind = f"{c - t.last[1]} after {t.last[0]}"
        keys.append(("stop", kind))
        if t.load and c - t.load[0] <= 2 and t.load[2]:
            keys.append(("a stop drops a word that is not 0", c - t.load[0]))
        for cycle, levels, _ in t.actions:
            if any(self._pin(pin) != level for pin, level in levels.items()):
                keys.append(("a stop drops a pin change", cycle - c))  # 1: the change and the stop come with one clock edge
        if t.taken and 4 < c - t.taken[-1][0] <= 7 and self._snapshot(t, c + 8) not in (0, self._snapshot(t, c)):  # S is 0 after the stop
            keys.append(("a stop drops a snapshot", t.taken[-1][0] + 7 - c))  # 0: on one clock edge
        new = Thread()
        new.after = tuple(keys)
        kept = self.leak[0] if self.leak and self.leak[1] in (None, kind) else ""
        for pin in [p for p, owner in self.owner.items() if owner == number]:
            if kept != "owner":
                del self.owner[pin]
            if kept != "pins":
                self.value = self.value | 1 << pin if pin < 8 else self.value & ~(1 << pin)
                self.enable &= ~(1 << pin)
        if kept and hasattr(t, kept):
            setattr(new, kept, getattr(t, kept))
            new.ocnt = t.ocnt if kept == "ocnt" else new.othr  # OSR is empty: ocnt = othr
        self.t[number] = new

    def _access(self, c: int, k: int, action: list[str], busy: list[bool], data: bool):
        """ARCH "Trace": returns the access if it is still under way."""
        memory, address = (self.pmem if action[0][0] == "p" else self.dmem), int(action[1], 16)
        if memory is self.pmem:
            refused, free = c == k and all(busy), not busy[(c + 3) % 4]
        else:
            free = not data
            refused = data and c == k + 31
        if not free and not refused:
            return k, action
        words = [f"{int(w, 16):04x}" for w in action[2:]]
        result = "refused" if refused else "done" if words else f"{memory[address]:04x}"
        if words and not refused:
            if memory is self.pmem and memory[address] != int(action[2], 16) and any(t.word is not None and t.pc == address for t in self.t):
                self.conflicts.append(k)  # ARCH "Writes to a running program": not allowed if the instruction waits. The generator takes such a line out
            memory[address] = int(action[2], 16)
        self.seen["access", action[0], "refused" if refused else "at once" if c == k else "later"] += 1
        if action[0][0] == "d":
            self.seen["data memory", "refused" if refused else "done", c - k] += 1
        self.records.append(" ".join(["H", str(c), action[0], f"{address:02x}", *words, result]))
        return None

    def _note_fifos(self, c, action, later, push, pop, counts) -> None:
        """V6: write with read in the same cycle, at each count."""
        t = c % 4
        tx, rx = counts[t]
        if later[0] == "tx" and int(later[1]) == t and self.took:
            self.seen["V6 TX push and take", tx] += 1
        if action[0] == "rx" and int(action[1]) == t and self.gave:
            self.seen["V6 RX push and pop", rx] += 1
        if later[0] == "tx":
            self.seen["V6 TX push", int(later[1]), counts[int(later[1])][0]] += 1
        if action[0] == "rx":
            self.seen["V6 RX pop", int(action[1]), counts[int(action[1])][1]] += 1
        self.took = self.gave = False

    took = gave = False  # the thread of this cycle took a word from TX (or found it empty); gave one to RX (or found it full)

    # --- one slot -----------------------------------------------------------------------------------------------

    def _snapshot(self, t: Thread, before: int) -> int:
        """ISA section 4.3: the snapshot of the last timed instruction with ε + 8 <= `before`."""
        for e, cycle, pins in reversed(t.taken):
            if e + 8 <= before:
                return sum((self._at(p, cycle) << lane) for lane, p in enumerate(pins))
        return 0

    def _at(self, pin: int, cycle: int) -> int:
        return self.level[cycle] >> pin & 1 if cycle >= 0 else 1  # reset sets the history to 1, SPEC section 8

    def _execute(self, number: int, t: Thread, c: int) -> tuple[str | None, int]:
        """Slot c of the instruction. Returns its record if it ends here, and the faults of this cycle."""
        name, f = DECODED[t.word]
        self.new, sigma, reg = 0, t.sigma, None
        if c == sigma:
            if name in TIMED and not t.last:
                self.seen["first instruction", name, "after cycle 0" if c < 16 else "after a stop"] += 1
            t.own_faults = 0
            self.S = self._snapshot(t, sigma)
            self._note_reader(t, name, f, sigma)
        if name in TIMED:
            step = t.r[4 + f["s"]] if f["s"] else 0  # 1 is A = r5, 2 is B, 3 is C
            if c == sigma:
                ahead = (t.D + step - sigma + 32768) % 65536 - 32768  # d(D', σ), ISA section 4.1
                t.due, t.ahead, t.next = sigma + ahead, ahead, sigma - 13
                if name != "WAIT" and f["u"]:
                    self._shift_in(t, self.S >> t.inlane & 1)
            end = self._wait(number, t, f, c) if name == "WAIT" else self._pins(number, t, name, f, c)
            t.own_faults |= self.new
            if not end:
                return None, self.new
            t.pc = (t.pc + 1) % 256
            address = (t.pc - 1) % 256
        else:
            address = t.pc
            t.pc = (t.pc + 1) % 256
            reg = self._simple(number, t, name, f, c, address)
            t.own_faults |= self.new
        text = "-"
        if reg:
            t.r[reg[0]] = reg[1]
            text = f"r{reg[0]}={reg[1]:04x}"
            self.seen["register written", number, reg[0]] += 1
        record = f"I {sigma} {c} {number} {address:02x} {t.word:04x} {text} {t.D:04x} {t.own_faults:02x}"
        if name == "LD":
            t.load = c, len(self.records), reg[1]
        self._note_end(number, t, name, f, c)
        t.before, t.last, t.word = (name, sigma, c), ("CFG IN" if name == "CFG" and 3 < f["r"] < 8 else name, c), None
        return record, self.new

    def _pins(self, number: int, t: Thread, name: str, f: dict, c: int) -> bool:
        """ISA section 4.2."""
        if t.due - c > 5:
            return False
        if name == "OUT":
            b = self._take_bit(t, f["k"])
            data = {1: b, 2: 1 - b, 3: Z if b else 0}
        levels: dict[int, object] = {}
        for lane, code in enumerate((f["a"], f["b"], f["c"], f["d"])):
            if not code:
                continue
            if name == "OUT" and lane < 2:
                level = data[code]
            elif code < 3:
                level = code - 1
            elif name == "SET" and f["m"]:
                level = Z if t.LS[lane] == Z else 1 - t.LS[lane]
                if t.out[lane] is not None:
                    self.seen["toggle", t.LS[lane]] += 1
                    if t.fresh[lane] and (t.out[lane] > 7 or self._pin(t.out[lane]) == 1):  # a uo pin falls, a uio pin stays released
                        self.seen["toggle right after CFG OUT", t.out[lane]] += 1
            else:
                level = Z
            t.LS[lane], t.fresh[lane] = level, False
            if t.out[lane] is not None:
                self.seen["lane", number, lane] += 1
                if t.out[lane] in levels:
                    self.seen["two lanes on one pin", levels[t.out[lane]] != level] += 1
                levels.setdefault(t.out[lane], level)
        late = t.due - c < 2
        cycle = c + 2 if late else t.due
        if late:
            self.new |= LATE
        note = []
        if -3 <= t.ahead <= 9:
            note += [("V1", number, t.ahead), ("V1 by", name, t.ahead)]
            if abs(t.sigma - WRAP) <= 16:
                note.append(("V4 V1", number, t.ahead))
            if (t.sigma < WRAP) != (t.due < WRAP):
                note.append(("V4 V1 across", number, t.ahead))
        if t.ahead == 32767:
            note.append(("V4 deadline 32767 ahead",))
        if t.ahead == -32768:
            note.append(("V4 deadline 32768 ahead is late",))
        if (self.new | t.own_faults) & UNDER and not late:
            note.append(("V6 UNDER with a pin edge in D'",))
        if t.own_faults & OVER and not late:
            note.append(("V6 OVER with a pin edge in D'",))
        t.actions.append((cycle, levels, tuple(note)))
        self._take_snapshot(t, c, cycle)
        t.D = t.due % 65536
        return True

    def _take_snapshot(self, t: Thread, c: int, cycle: int) -> None:
        t.taken = [*t.taken[-2:], (c, cycle, list(t.inn))]

    def _wait(self, number: int, t: Thread, f: dict, c: int) -> bool:
        """ISA section 4.5. In slot c the cycles up to c - 2 are known, so the WAIT ends if t* is one of them.

        t* may be before cycle 0: ISA section 4.5 has no lower bound but σ - 13, and ARCH "Trace", "Pins", says that the levels of the cycles
        before 0 count as 1. D is then t* modulo 65,536, for example ffff for -1."""
        true_due, pin, v = t.sigma + t.ahead, t.inn[f["l"]], f["v"]
        if c == t.sigma and t.ahead < -13:
            self.new |= LATE
            t.due = t.sigma - 13
        limit = t.due + t.r[f["t"]] if f["t"] else None
        matches = lambda n: self._at(pin, n) == v and (not f["e"] or self._at(pin, n - 1) != v)  # noqa: E731
        star = None
        for n in range(max(t.due, t.next), c - 1):
            if n == limit or matches(n):
                star = n
                break
        if star is None:
            t.next = c - 1
            return False
        by_limit = star == limit
        both = by_limit and matches(star)
        t.TO, t.D = int(by_limit), star % 65536
        self._take_snapshot(t, c, star)
        # what this shows
        back, near = -t.ahead, abs(t.sigma - WRAP) <= 20
        self.seen["wait on pin", pin] += not by_limit
        self.seen["wait lane", number, f["l"]] += 1
        if 10 <= back <= 13 and star == true_due and not by_limit:
            self.seen["V2", number, back] += 1
            self.seen["V4 V2", number, back] += near and true_due < WRAP <= t.sigma
        if 14 <= back <= 16 and matches(true_due) and star != true_due and limit is None:
            self.seen["V2", number, back] += 1
            self.seen["V4 V2", number, back] += near and true_due < WRAP <= t.sigma
        if both:
            self.seen["V3 limit and match in one cycle"] += 1
            self.seen["V4 limit and match in one cycle"] += near
        if back > 13 and limit is not None:
            self.seen["V3 late with a limit", "limit" if by_limit else "match"] += 1
            self.seen["V4 late with a limit"] += near
        if limit is not None and by_limit:
            self.seen["limit", limit - t.due] += 1
        if star < 0:
            self.seen["WAIT that ends before cycle 0", "limit" if by_limit else "match"] += 1
        if limit is not None and limit - t.due == 65535 and not by_limit:
            self.seen["V4 limit 65535 behind", min(back, 14)] += 1
        if f["e"] and not by_limit:
            self.pulses.append((number, star, pin, v))
            if t.edges:
                self.seen["V3 two WAIT edge", "same" if t.edges[0] == v else "other"] += 1
            self.seen["found", "in the first slot" if c == t.sigma else "later"] += 1
        if limit is None and c - t.sigma > 65536:
            self.seen["V4 WAIT of more than 65536 cycles"] += 1
        if t.ahead == 32767:
            self.seen["V4 WAIT 32767 ahead"] += 1
        self._waited_edge = (v, star) if f["e"] and not by_limit else None
        return True

    _waited_edge = None

    # --- shift registers, ISA section 4.4 -----------------------------------------------------------------------

    def _take_bit(self, t: Thread, use: int) -> int:
        if t.ocnt == t.othr and t.oauto:
            self.took = True
            if t.TX:
                t.OSR, t.ocnt = t.TX.pop(0), 0
                self.seen["auto-pull"] += 1
        if t.ocnt == t.othr:
            b = 1
            self.new |= UNDER
        else:
            b = t.OSR >> (t.othr - 1 - t.ocnt if t.omsb else t.ocnt) & 1
            t.ocnt += use
            if use and t.ocnt == t.othr:
                self.seen["OSR used up", t.othr, t.omsb] += 1
            if not use:
                self.seen["peek", b] += 1
        t.LB = b
        return b

    def _shift_in(self, t: Thread, b: int) -> None:
        if t.icnt == 0:
            t.ISR = 0
        t.ISR = (t.ISR * 2 + b) % 65536 if t.imsb else t.ISR | b << t.icnt
        t.icnt += 1
        t.LB = b
        if t.icnt == t.ithr:
            t.icnt = 0
            if t.ISR not in (0, (1 << t.ithr) - 1) or t.ithr == 1:
                self.seen["ISR full", t.ithr, t.imsb, t.iauto] += 1
            if t.iauto:
                self._push(t)

    def _push(self, t: Thread) -> None:
        self.gave = True
        if len(t.RX) < 4:
            t.RX.append(t.ISR)
        else:
            self.new |= OVER

    # --- ISA section 5 ------------------------------------------------------------------------------------------

    def _simple(self, number: int, t: Thread, name: str, f: dict, c: int, address: int) -> tuple[int, int] | None:
        r = t.r
        if name == ILLEGAL:
            for group, low in (("0011", 8), ("011100", 0), ("011101", 0)):  # CFG, GET, PUT: illegal by a register or selector alone
                if f"{t.word:016b}".startswith(group) and (low or not t.word & 0x78):
                    self.seen["illegal", group, t.word >> low & (15 if low else 7)] += 1
        if name == ILLEGAL or name == "HALT":
            t.halted = True
            if name == "HALT":
                for key in t.after:
                    self.seen["V6a", t.entry, *key] += 1  # after such a stop the program at this entry ran to its end
            self.new |= ILL if name == ILLEGAL else 0
        elif name == "NOW":
            t.D = (c + f["n"]) % 65536
        elif name == "ADV":
            t.D = (t.D + f["n"]) % 65536
        elif name == "CFG":
            self._configure(number, t, f["r"], f["i"])
        elif name == "GET":
            return f["d"], [t.D, t.OSR, t.ISR, self.S, number][f["p"]]
        elif name == "PUT":
            if f["p"]:
                t.OSR, t.ocnt = r[f["s"]], 0
            else:
                t.D = r[f["s"]]
        elif name == "PULL":
            self.took = True
            if t.TX:
                t.OSR, t.ocnt = t.TX.pop(0), 0
            else:
                t.ocnt = t.othr
                self.new |= UNDER
        elif name == "PUSH":
            self._push(t)
            t.icnt = 0
        elif name == "BIT":
            self._take_bit(t, 1)
        elif name == "IN":
            self._shift_in(t, self.S >> f["l"] & 1)
        elif name == "JMP":
            left = t.ocnt < t.othr
            holds = [1, t.Z, not t.Z, t.TO, not t.TO, t.LB, not t.LB, not t.TX, len(t.RX) == 4, left,
                     self.S & 1, self.S & 2, self.S & 4, self.S & 8, t.TX, left or t.TX][f["c"]]
            if holds:
                t.pc = f["a"]
            if f["a"] != (address + 1) % 256:
                self.seen["JMP", f["c"], bool(holds)] += 1
                if f["c"] in (1, 2) and t.z_from:
                    self.seen["Z seen", *t.z_from] += 1
                if f["c"] in (3, 4) and t.before and t.before[0] == "WAIT":
                    self.seen["TO seen", t.TO] += 1
        elif name == "DJNZ":
            value = (r[f["r"]] - 1) % 65536
            if value:
                t.pc = f["a"]
            if f["a"] != (address + 1) % 256:
                self.seen["DJNZ", "from 0" if value == 65535 else "to 0" if not value else "taken"] += 1
            return f["r"], value
        elif name == "JAL":
            t.pc = f["a"]
            return f["r"], (address + 1) % 256
        elif name == "JR":
            t.pc = r[f["s"]] % 256
            self.seen["JR with high bits"] += r[f["s"]] > 255
        elif name in ("LD", "ST"):
            place = (r[f["s"]] + f["o"]) % 256
            if name == "ST":
                self.dmem[place] = r[f["d"]]
                self.seen["ST"] += r[f["d"]] != 0
            else:
                self.seen["LD"] += self.dmem[place] != 0
                return f["d"], self.dmem[place]
        else:
            return self._compute(t, name, f)
        return None

    def _compute(self, t: Thread, name: str, f: dict) -> tuple[int, int] | None:
        """ISA section 5.2."""
        d, i, s = t.r[f["d"]], f.get("i", 0), t.r[f.get("s", 0)]
        plain = {
            "LDI": i, "LDIH": i * 256 + d % 256, "MOV": s, "SWAP": s % 256 * 256 + s // 256,
            "CRC": d // 2 ^ (s if d % 2 ^ t.LB else 0),
        }
        if name in plain:
            if name == "CRC":
                self.seen["CRC", d % 2, t.LB] += 1
            return f["d"], plain[name]
        if name in ("CMPI", "CMP", "TSTI", "LTU"):
            t.Z = int({"CMPI": d == i, "CMP": d == s, "TSTI": d & i == 0, "LTU": d < s}[name])
            t.z_from = name, t.Z
            return None
        value = {
            "ADDI": d + (i - 256 if i > 127 else i), "ANDI": d & i, "ADD": d + s, "SUB": d - s, "AND": d & s, "OR": d | s, "XOR": d ^ s,
            "SHL": s * 2, "SHR": s // 2,
        }[name] % 65536
        t.Z = int(value == 0)
        t.z_from = name, t.Z
        return f["d"], value

    def _configure(self, number: int, t: Thread, register: int, i: int) -> None:
        """ISA section 5.4."""
        pin = i % 16
        if register < 4:
            if not i >> 4 & 1:
                t.out[register] = None
                self.seen["CFG OUT off"] += 1
            elif pin == 5 or self.owner.get(pin, number) != number:
                self.new |= PIN
                self.seen["PIN", "host" if pin == 5 else "owned"] += 1
            else:
                self.owner[pin] = number
                t.out[register], t.fresh[register] = pin, True
                t.LS[register] = 1 if pin < 8 else Z
        elif register < 8:
            t.inn[register - 4] = pin
        elif register == 8:
            t.othr, t.omsb, t.oauto = pin + 1, i >> 4 & 1, i >> 5 & 1
            t.ocnt = t.othr
        elif register == 9:
            t.ithr, t.imsb, t.iauto = pin + 1, i >> 4 & 1, i >> 5 & 1
            t.icnt = 0
        else:
            t.inlane = i % 4
        self.seen["CFG with unnamed bits"] += bool(i >> (6 if 7 < register < 10 else 2 if register == 10 else 5 if register < 4 else 4))

    # --- what is noted ------------------------------------------------------------------------------------------

    def _note_reader(self, t: Thread, name: str, f: dict, sigma: int) -> None:
        """V5. An instruction that reads S right after an event, or one instruction later, where the two snapshots differ in the lane it reads."""
        if not t.taken:
            return
        lanes = 0
        if name == "IN":
            lanes, reader = 1 << f["l"], "IN"
        elif name in ("SET", "OUT") and f["u"]:
            lanes, reader = 1 << t.inlane, "in"
        elif name == "GET" and f["p"] == 3:
            lanes, reader = 15, "GET S"
        elif name == "JMP" and 10 <= f["c"] <= 13:
            lanes, reader = 1 << f["c"] - 10, "JMP P"
        if not lanes:
            return

        def of(k: int, pins=None) -> tuple | None:
            """The snapshot as (cycle, pins). None is the start value 0."""
            return (t.taken[k][1], pins or t.taken[k][2]) if len(t.taken) >= -k else None

        def differ(snapshots: list, *keys) -> None:
            """Each snapshot differs from the next one in a lane that is read. Some are of a cycle that is still to come, so this is decided at the end of the run."""
            self.claims.append((lanes, snapshots, keys))

        e, cycle, mapped = t.taken[-1]
        phase = ("SET", cycle - e) if cycle > e else ("WAIT", min(e - cycle, 6))
        if e + 4 == sigma:
            differ([of(-1), of(-2)], ("V5 directly after", reader), ("V5 directly after, phase", phase))
            # the instruction in between is a timed one that waited
            if len(t.taken) > 1 and t.before and t.before[2] > t.before[1] and t.taken[-2][0] + 4 == t.before[1]:
                e2, c2, _ = t.taken[-2]
                differ([of(-1), of(-2), of(-3)], ("V5 behind an instruction that waits", c2 - e2 if c2 > e2 else "WAIT"))
        elif e + 8 == sigma:
            differ([of(-1), of(-2)], ("V5 one later", reader), ("V5 one later, phase", phase))
            if t.before[0] == "CFG" and mapped != t.inn:
                differ([of(-2), of(-1), of(-1, list(t.inn))], ("V5 with CFG IN directly after the event", phase[0]))

    def _note_end(self, number: int, t: Thread, name: str, f: dict, c: int) -> None:
        self.seen["executed", name, number] += 1
        if t.before and t.before[2] + 4 == t.sigma:
            self.seen["pair", t.before[0], name] += 1
        for bit in (LATE, ILL, UNDER, OVER, PIN):
            if t.own_faults & bit:
                self.seen["fault", name, bit] += 1
                self.seen["fault of thread", number, bit] += 1
        t.edges, self._waited_edge = self._waited_edge, None
        for p in t.inn if name in TIMED else ():
            self.seen["snapshot of pin", p] += 1
