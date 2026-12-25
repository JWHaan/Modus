"""The random cases: programs, levels at the pins and host traffic, all from fixed seeds. ISA is spec/isa.md, ARCH is spec/architecture.md, V1 to V11 are
in ARCH section 10.2.

No expected value is made here. Whether the cases reach what they are for is counted by w10_spec.py and required by test_random.py, so a generator
that misses its aim fails a test. The programs are not checked for timing: most of them would be refused by the assembler, as V11 wants.

Registers in the programs: r0 to r2 and r4 hold anything, r3 is only written as the target of a JR, r5 to r7 (the steps A, B, C) are kept small, so that
a deadline is not half a counter away and the thread spends its time on instructions.
"""
from __future__ import annotations

import functools
import random

from w10_run import Case
from w10_spec import DECODED, ENCODING, ILLEGAL, UNDER, WRAP, Reference, encode as op

FREE_OUT = [p for p in range(16) if p != 5]  # ISA section 5.4: 5 is uo[5], the host link's
HALT, NOP = op("HALT"), op("MOV", d=0, s=0)
JUNK = (0, 1, 2, 4)
COMPUTE2 = ("MOV", "ADD", "SUB", "AND", "OR", "XOR", "SHL", "SHR", "CRC", "SWAP", "CMP", "LTU")
IMMEDIATE = ("LDI", "LDIH", "ADDI", "CMPI", "ANDI", "TSTI")
FIRSTS = tuple(n for n in ENCODING if n != "HALT")  # instructions that have a neighbour behind them
SECONDS = (*ENCODING, ILLEGAL)


def illegal(rng: random.Random) -> int:
    """Any of the illegal words: free groups, nonzero fixed bits, unnamed selectors and registers."""
    kind = rng.randrange(4)
    while True:
        word = rng.getrandbits(16)
        if kind == 1:
            word = 0x3000 | rng.randrange(11, 16) << 8 | word & 255
        elif kind == 2:
            word = rng.choice((0x7000 | word & 0x380 | rng.randrange(5, 8), 0x7400 | word & 0x380 | rng.randrange(2, 8)))
        elif kind == 3:  # one bit away from a legal word
            word = op(*[rng.choice(("HALT", "PULL", "PUSH", "BIT"))]) ^ 1 << rng.randrange(8)
        if DECODED[word][0] == ILLEGAL:
            return word


class Maker:
    """Writes one program from address `base` on, of `size` words at most."""

    def __init__(self, rng: random.Random, base: int, size: int, outs=None, ins=None, wild: float = 0.0, forward: bool = False):
        self.rng, self.base, self.size, self.words = rng, base, size, []
        self.outs, self.ins = outs or FREE_OUT, list(ins or range(16))
        self.wild = wild  # share of words with any 16 bits
        self.forward = forward  # no jump goes back but the last one, so the thread goes round its whole program

    def add(self, *words: int) -> None:
        self.words += words

    @property
    def here(self) -> int:
        return (self.base + len(self.words)) % 256

    @property
    def room(self) -> int:
        return self.size - len(self.words)

    def target(self) -> int:
        """Mostly a little forward, so that the thread sees all of its program."""
        if self.forward or self.rng.random() < 0.8:
            return min(self.here + self.rng.randint(1, 4), self.base + self.size - 1) % 256
        return self.base + self.rng.randrange(self.size)

    def steps(self) -> None:
        for r in (5, 6, 7):
            self.add(op("LDI", d=r, i=self.rng.choice((0, 1, 2, 3, 5, 8, 9, 12, 17, 30))), op("LDIH", d=r, i=0))

    def setup(self) -> None:
        """Lanes, shift registers, steps, and all output lanes driven, in the order of a real program."""
        rng = self.rng
        for lane in range(4):
            self.add(op("CFG", r=lane, i=16 | rng.choice(self.outs)), op("CFG", r=4 + lane, i=rng.choice(self.ins)))
        self.add(op("LDI", d=3, i=self.base))  # a JR that is reached without its LDI stays in the region
        self.shifters()
        self.add(op("CFG", r=10, i=rng.randrange(4)))
        self.steps()
        self.add(op("NOW", n=8), op("SET", m=0, u=0, s=0, a=1, b=2, c=1, d=2))

    def shifters(self) -> None:
        for r in (8, 9):
            self.add(op("CFG", r=r, i=self.rng.randrange(64) if self.rng.random() < 0.6 else 32 | self.rng.randrange(4)))

    def instruction(self, name: str, near: bool = False) -> int:
        """One instruction with random operands. `near`: jumps go to the next address."""
        rng = self.rng
        junk = lambda: rng.choice(JUNK)  # noqa: E731
        anywhere = lambda: rng.randrange(8)  # noqa: E731
        goal = (self.here + 1) % 256 if near else self.target()
        if name in COMPUTE2:
            return op(name, d=junk() if name not in ("CMP", "LTU") else anywhere(), s=anywhere())
        if name in IMMEDIATE:
            i = rng.choice((0, 1, 127, 128, 255, rng.randrange(256)))
            return op(name, d=junk() if name not in ("CMPI", "TSTI") else anywhere(), i=i)
        if name == "SET":
            m = rng.randrange(2)
            return op("SET", m=m, u=rng.randrange(2), s=rng.randrange(4), **{x: rng.randrange(4) for x in "abcd"})
        if name == "OUT":
            return op("OUT", k=int(rng.random() < 0.8), u=rng.randrange(2), s=rng.randrange(4), **{x: rng.randrange(4) for x in "abcd"})
        if name == "WAIT":
            limit = rng.choice((5, 6, 7)) if rng.random() < 0.7 else rng.choice((0, 0, anywhere()))
            return op("WAIT", e=rng.randrange(2), v=rng.randrange(2), s=rng.randrange(4), l=rng.randrange(4), t=limit)
        if name == "CFG":
            r = rng.randrange(11)
            if r < 4:
                i = rng.randrange(256) & ~31 | (rng.choice(self.outs + [5]) | 16 if rng.random() < 0.8 else rng.randrange(16))
            elif r < 8:
                i = rng.randrange(256) & ~15 | rng.choice(self.ins)
            else:
                i = rng.randrange(256)
            return op("CFG", r=r, i=i)
        if name == "GET":
            return op("GET", d=junk(), p=rng.randrange(5))
        if name == "PUT":
            return op("PUT", s=rng.choice((5, 6, 7)), p=0) if rng.randrange(2) else op("PUT", s=anywhere(), p=1)
        if name == "IN":
            return op("IN", l=rng.randrange(4))
        if name == "JR":
            return op("JR", s=3)
        if name == "JMP":
            return op("JMP", c=rng.randrange(16), a=goal)
        if name in ("DJNZ", "JAL"):
            return op(name, r=junk(), a=goal)
        if name in ("LD", "ST"):
            return op(name, d=junk() if name == "LD" else anywhere(), s=anywhere(), o=rng.randrange(32))
        if name == "NOW":
            return op("NOW", n=rng.randint(0, 24))
        if name == "ADV":
            return op("ADV", n=rng.randint(0, 9))
        return illegal(rng) if name == ILLEGAL else op(name)

    # --- pieces, each for one row of ARCH section 10.2 ----------------------------------------------------------

    def filler(self, count: int) -> None:
        """Instructions that take one slot and leave D and the snapshots alone."""
        for _ in range(count):
            self.add(self.instruction(self.rng.choice((*COMPUTE2, *IMMEDIATE, "GET", "IN", "BIT", "ST"))))

    def event(self) -> int:
        """A SET or OUT that moves pins."""
        rng = self.rng
        if rng.randrange(2):
            return op("SET", m=1, u=rng.randrange(2), s=0, a=3, b=3, c=rng.choice((3, 3, 1)), d=rng.choice((3, 3, 2)))
        return op("OUT", k=1, u=rng.randrange(2), s=0, a=rng.choice((1, 2)), b=rng.choice((1, 2, 3)), c=rng.randint(1, 3), d=rng.randint(1, 3))

    def deadline(self, ahead: int) -> None:
        """V1: a SET or OUT with D' - σ = `ahead`; NOW is in σ - 4."""
        self.add(op("NOW", n=ahead + 4), self.event())

    def look_back(self, back: int, **fields: int) -> None:
        """V2: a WAIT with σ - D' = `back`; NOW is j + 1 slots before it."""
        rng = self.rng
        j = max(0, (back + 3) // 4 - 1)
        self.add(op("NOW", n=4 * (j + 1) - back))
        self.filler(j)
        self.add(op("WAIT", **({"e": 0, "v": rng.randrange(2), "s": 0, "l": rng.randrange(4), "t": 0} | fields)))

    def edges(self) -> None:
        """V3: one or two WAIT with edge, with and without a limit."""
        rng = self.rng
        self.add(op("NOW", n=rng.randint(0, 9)))
        lane = rng.randrange(4)
        for _ in range(rng.randint(1, 3)):
            self.add(op("WAIT", e=1, v=rng.randrange(2), s=rng.randrange(4), l=lane if rng.random() < 0.7 else rng.randrange(4), t=rng.choice((0, 5, 6, 7))))
        if rng.randrange(2):
            self.add(op("JMP", c=rng.choice((3, 4)), a=self.target()))  # TO, NTO

    def readers(self) -> None:
        """V5: an event, perhaps a CFG INn or another timed instruction, then instructions that read S."""
        rng = self.rng
        self.add(op("NOW", n=rng.randint(4, 14)))
        for _ in range(rng.randint(1, 3)):
            self.add(op("WAIT", e=rng.randrange(2), v=rng.randrange(2), s=0, l=rng.randrange(4), t=rng.choice((0, 5))) if rng.random() < 0.4 else
                     op("SET", m=0, u=rng.randrange(2), s=rng.choice((0, 1, 2)), a=0, b=0, c=0, d=rng.randrange(4)))
        if rng.random() < 0.4:
            self.add(op("CFG", r=rng.randrange(4, 8), i=rng.choice(self.ins)))
        for _ in range(rng.randint(1, 2)):
            self.add(rng.choice((op("IN", l=rng.randrange(4)), op("GET", d=rng.choice(JUNK), p=3), op("GET", d=rng.choice(JUNK), p=3), op("JMP", c=rng.randint(10, 13), a=self.target()),
                                 op("SET", m=0, u=1, s=1, a=0, b=0, c=0, d=0))))

    def queues(self) -> None:
        """V6: the FIFOs from both sides, between events."""
        rng = self.rng
        for _ in range(rng.randint(2, 6)):
            self.add(rng.choice((op("PULL"), op("PUSH"), op("PUSH"), op("BIT"), op("IN", l=rng.randrange(4)), op("JMP", c=rng.choice((7, 8, 9, 14, 15)), a=self.target()),
                                 op("OUT", k=1, u=1, s=1, a=1, b=2, c=0, d=0), op("GET", d=rng.choice(JUNK), p=rng.choice((1, 2))))))

    def mixture(self) -> None:
        rng = self.rng
        kind = rng.randrange(14)
        if kind == 0:
            self.deadline(rng.randint(-3, 9))
        elif kind == 1:
            self.look_back(rng.randint(10, 16), t=rng.choice((0, 0, 5)))
        elif kind == 2:
            self.edges()
        elif kind == 3:
            self.readers()
        elif kind == 4:
            self.queues()
        elif kind == 5:
            r = rng.choice(JUNK)
            self.add(op("LDI", d=r, i=rng.choice((0, 1, 2, 255))), op("DJNZ", r=r, a=self.target()), rng.choice((op("CMP", d=r, s=rng.randrange(8)), op("CMPI", d=r, i=rng.randrange(3)), op("TSTI", d=r, i=1),
                     op("LTU", d=r, s=rng.randrange(8)), op("SUB", d=r, s=r), op("SHR", d=r, s=r), op("ANDI", d=r, i=rng.randrange(4)))), op("JMP", c=rng.choice((1, 2)), a=self.target()))
        elif kind == 6 and self.room > 3:
            self.add(op("LDI", d=3, i=(self.here + rng.randint(3, 5)) % 256 if self.room > 6 else self.base), *([op("LDIH", d=3, i=rng.randrange(256))] if rng.randrange(2) else []), op("JR", s=3))
        elif kind == 7:  # a word through the data memory, used by the very next instruction
            d, s, o = rng.choice(JUNK), rng.randrange(8), rng.randrange(32)
            self.add(op("ST", d=rng.randrange(8), s=s, o=o), op("LD", d=d, s=s, o=o), op(rng.choice(("ADD", "XOR", "MOV")), d=rng.choice(JUNK), s=d))
        elif kind == 8:  # results that are 0 because a carry or a bit is lost, and the last bit
            r, (low, high, test) = rng.choice(JUNK), rng.choice(((1, 0, "ADDI"), (0, 128, "SHL"), (0, 128, "ADD"), (1, 0, "SHR"), (255, 255, "XOR"), (255, 255, "AND"), (0, 0, "OR")))
            self.add(op("LDI", d=r, i=low), op("LDIH", d=r, i=high), op("ADDI", d=r, i=255) if test == "ADDI" else op(test, d=r, s=r), op("JMP", c=rng.choice((1, 2)), a=self.target()))
            self.add(op("BIT"), op("JMP", c=rng.choice((5, 6)), a=self.target()))
        elif kind == 9:  # a limit so long that D' + limit - 65,536 is just before D': it must not count as reached
            self.add(op("LDI", d=4, i=rng.choice((255, 255, 254, 253))), op("LDIH", d=4, i=255))
            self.look_back(rng.choice((2, 5, 9, 12, 13, 14, 15, rng.randint(1, 20))), t=4, e=rng.randrange(2))
        elif kind == 10:  # CFG OUTn sets LSn, and a toggle is the first thing that shows it
            lane = rng.randrange(4)
            self.add(op("CFG", r=lane, i=16 | rng.choice(self.outs)), op("NOW", n=rng.randint(6, 12)), *[op("SET", m=1, u=0, s=s, **{x: 3 * (x == "abcd"[lane]) for x in "abcd"}) for s in (0, 1)])
        else:
            for _ in range(rng.randint(1, 5)):
                name = rng.choice([n for n in FIRSTS if n != "JR"])
                self.add(rng.getrandbits(16) if rng.random() < self.wild else self.instruction(name))
                if name == "PUT":
                    self.add(op("NOW", n=rng.randint(4, 12)))

    def finish(self) -> list[int]:
        """Cut to size; the last word goes back to the beginning, so that no thread leaves its region by itself."""
        self.words = self.words[: self.size - 1]
        self.add(op("JMP", c=0, a=self.base))
        return self.words


def program(rng: random.Random, base: int, size: int = 64, **options) -> list[int]:
    m = Maker(rng, base, size, **options)
    m.setup()
    while m.room > 1:
        m.mixture()
    return m.finish()


# --- pins and host --------------------------------------------------------------------------------


def levels(rng: random.Random, start: int, end: int, quiet: int = 0) -> list[str]:
    """Every line for itself: pulses of 1 to 4 cycles (V3) between longer levels. A line of `quiet` (a mask) stays 1."""
    changes: dict[int, int] = {}
    for line in [p for p in range(16) if not quiet >> p & 1]:
        c = start + rng.randrange(8)
        while c < end:
            changes[c] = changes.get(c, 0) ^ 1 << line
            c += rng.randint(1, 4) if rng.random() < 0.6 else rng.randint(5, 40)
    value, lines = 0xFFFF, []
    for c in sorted(changes):
        value ^= changes[c]
        lines.append(f"{c} {value & 255:02x} {value >> 8:02x}")
    return lines


def traffic(rng: random.Random, start: int, end: int, entries, mask: int = 15, threads=(0, 1, 2, 3), words=None, slow: int = 14) -> list[str]:
    """ARCH "Trace", "Host": one action at a time, 2 cycles apart at least, 40 after an access to a memory, two `run` 8 apart.

    `run` stops and starts one of `threads`; `entries(t)` gives an address for the next start; `words()` a word to write into the program memory."""
    k, last_run, lines = start, -99, []
    while k < end - 44:
        t, dice = rng.choice(threads), rng.random()
        if dice < 0.45:
            lines.append(f"{k} tx {t} {rng.choice((0, 0xFFFF, 0xAAAA, *[rng.getrandbits(16)] * 5)):x}")
        elif dice < 0.70:
            lines.append(f"{k} rx {t}")
        elif dice < 0.80:
            lines.append(f"{k} stat {t}")
        elif dice < 0.88:
            lines.append(f"{k} clear {t} {rng.choice((31, rng.randrange(32))):02x}")
        elif dice < 0.92:
            lines.append(f"{k} entry {t} {entries(t):x}")
        elif dice < 0.96:
            if k - last_run >= 8:
                mask ^= 1 << t if rng.random() < 0.6 or not mask >> t & 1 else 0
                off = [u for u in threads if not mask >> u & 1]
                if off and rng.random() < 0.5:
                    mask |= 1 << rng.choice(off)
                lines.append(f"{k} run {mask:x}")
                last_run = k
        else:
            address, kind = rng.randrange(256), rng.randrange(8)
            lines.append(f"{k} " + (f"pread {address:x}" if kind < 2 else f"pwrite {address:x} {words():x}" if kind < 4 and words else f"dread {address:x}" if kind < 6 else f"dwrite {address:x} {rng.getrandbits(16):x}"))
            k += 40
        k += rng.randint(2, slow)
    return lines


def _start(entries: list[int], mask: int, cycle: int = 10) -> list[str]:
    return [f"{cycle - 8 + 2 * t} entry {t} {entry:x}" for t, entry in enumerate(entries)] + [f"{cycle} run {mask:x}"]


def _case(about: str, programs, host, pins, cycles) -> Case:
    """A `pwrite` that would change the word of an instruction under way becomes a `pread`: ARCH "Writes to a running program" forbids such a file."""
    while True:
        case = Case(about, programs, list(host), list(pins), cycles)
        if not case.reference.conflicts:
            return case
        bad = {str(k) for k in case.reference.conflicts}
        host = [" ".join([k, "pread", rest[1]]) if k in bad else line for line in host for k, *rest in [line.split()]]


# --- the groups -----------------------------------------------------------------------------------


def scene(seed: int, wild: float = 0.0, cycles: int = 5000) -> Case:
    """Four random programs, random levels and host traffic: V1 to V3, V5, V6, V11."""
    rng = random.Random(f"scene {seed} {wild}")
    pins = rng.sample(FREE_OUT, 15)
    shared = [pins[4 * t : 4 * t + 4] or pins[:4] for t in range(4)]  # few conflicts, so that most events move a pin; CFG in the programs adds some
    programs = {64 * t: program(rng, 64 * t, outs=shared[t] if rng.random() < 0.8 else None, wild=wild) for t in range(4)}
    entries = lambda t: 64 * t if rng.random() < 0.7 else rng.randrange(256)  # noqa: E731
    host = _start([0, 64, 128, 192], 15) + traffic(rng, 20, cycles, entries, words=lambda: Maker(rng, 0, 256).instruction(rng.choice(FIRSTS)))
    return _case(f"scene {seed}, wild {wild}", programs, host, levels(rng, 0, cycles), cycles)


def pairs() -> list[Case]:
    """V11: each instruction directly before each other one, with random operands. A program ends with a pair whose second is HALT or illegal; two fit into one run."""
    rng = random.Random("pairs")
    ends = [(a, b) for a in FIRSTS for b in ("HALT", ILLEGAL)]
    middle = [(a, b) for a in FIRSTS for b in FIRSTS]
    rng.shuffle(ends)
    rng.shuffle(middle)
    share = -(-len(middle) // len(ends))
    cases = []
    for n in range(0, len(ends), 2):
        programs, starts, mask, cycles = {}, [0] * 4, 0, 2000
        for side in (0, 1):
            m = Maker(rng, 128 * side, 128, ins=range(8))  # a WAIT on a pin that the thread itself drives might never end
            m.setup()
            for a, b in [*middle[(n + side) * share : (n + side + 1) * share], ends[n + side]]:
                if rng.random() < 0.6:
                    m.add(op("NOW", n=rng.randint(4, 14)))
                jumps = (a, b).count("JR")
                place = m.here + jumps  # address of a, behind one LDI for each JR; near=True and these LDI lead every jump to the next word
                if jumps == 2:
                    m.add(op("LDI", d=4, i=place + 1), op("LDI", d=3, i=place + 2))
                elif jumps:
                    m.add(op("LDI", d=3, i=place + (1 if a == "JR" else 2)))
                m.add(op("JR", s=4) if jumps == 2 else m.instruction(a, near=True))
                m.add(m.instruction(b, near=True))
            assert m.room >= 0, f"bad test: {len(m.words)} words"
            thread = (n // 2 + 2 * side + n // 8) % 4
            programs[128 * side], starts[thread], mask = m.words, 128 * side, mask | 1 << thread
        host = [line for line in traffic(rng, 20, cycles, lambda t: 0, mask, slow=30) if line.split()[1] != "run"]
        cases.append(_case(f"pairs {n // 2}", programs, _start(starts, mask) + host, levels(rng, 0, cycles), cycles))
    return cases


def wrap(number: int) -> Case:
    """V4: V1 to V3 with T and D' around 65,535. Each of the four threads has a task that depends on `number`, then goes on at random."""
    rng = random.Random(f"wrap {number}")
    cycles, programs, start = WRAP + 900, {}, WRAP - 150
    pulses: dict[int, tuple[int, int]] = {}
    for t in range(4):
        m = Maker(rng, 64 * t, 64, outs=[2 * t, 2 * t + 8, 2 * t + 9] if t != 3 else [6, 7, 14, 15], ins=[t, 8 + 2 * t])
        m.add(op("CFG", r=0, i=16 | m.outs[0]), op("CFG", r=1, i=16 | m.outs[1]), op("CFG", r=4, i=t), op("CFG", r=9, i=rng.randrange(16)))
        m.steps()
        m.add(op("NOW", n=8), op("SET", m=0, u=0, s=0, a=1, b=1, c=0, d=0))
        slot = start + 3 + (t - start - 3) % 4  # σ of the first word, ARCH "Trace", "Host"
        now = lambda: slot + 4 * len(m.words)  # noqa: B023, E731  -- σ of the next word, as nothing waits: the SET above starts 4 cycles before its deadline
        kind, value = _TASKS[number]
        if kind == "V1":
            place = WRAP + t - (0 if value < 0 else 4)  # σ: the slot next to the wrap, so that D' is on its other side wherever it can be
            m.filler((place - 4 - now()) // 4)
            m.add(op("NOW", n=value + 4), op("SET", m=1, u=0, s=0, a=3, b=3, c=0, d=0) if t % 2 else op("OUT", k=1, u=0, s=0, a=1, b=3, c=0, d=0))  # 0 becomes 1: TX is empty
        elif kind in ("V2", "late"):
            place = WRAP + (t - WRAP) % 4 + (4 if value < 13 else 8)  # σ, with D' before the wrap
            j = max(0, (value + 3) // 4 - 1)
            m.filler((place - 4 * (j + 1) - now()) // 4)
            if kind == "V2":
                pulses[t] = place - value, 1  # the line is 0 in D' alone, or for ever if D' is too old
                m.look_back(value, l=0, v=0)
                if value > 13:
                    pulses[t] = place - value, 40
            else:
                m.look_back(value, l=0, v=0, t=5)
        else:  # V3: a pulse of `value` = (length, phase of its first cycle)
            length, phase = value
            begin = WRAP + t + phase - (4 if number % 2 else 8)
            pulses[t] = begin, length
            m.filler((begin - 14 - now()) // 4)
            if kind == "V3":
                m.add(op("NOW", n=6), op("WAIT", e=1, v=0, s=0, l=0, t=0), op("WAIT", e=1, v=1, s=0, l=0, t=0))
            else:  # the limit in the cycle of the match: D' = NOW + 6 is known, so the limit is begin - D'
                m.add(op("LDI", d=4, i=0), op("LDIH", d=4, i=0))
                m.words[-2] = op("LDI", d=4, i=begin - (now() + 6))
                m.add(op("NOW", n=6), op("WAIT", e=1, v=0, s=0, l=0, t=4))
        while m.room > 1:
            m.mixture()
        programs[64 * t] = m.finish()
    value, changes, noise = 0xFFFF, {}, {}
    for line in levels(rng, WRAP + 40, cycles):
        c, ui, uio = line.split()
        noise[int(c)] = int(ui, 16) | int(uio, 16) << 8
    for t, (begin, length) in pulses.items():
        changes[begin] = changes.get(begin, 0) ^ 1 << t
        if length < 40:
            changes[begin + length] = changes.get(begin + length, 0) ^ 1 << t
    lines = []
    for c in sorted({*changes, *noise}):
        value = noise.get(c, value) ^ changes.get(c, 0)
        lines.append(f"{c} {value & 255:02x} {value >> 8:02x}")
    host = _start([0, 64, 128, 192], 15, start) + traffic(rng, WRAP + 60, cycles, lambda t: 64 * t)
    return _case(f"wrap {number}, tasks {_TASKS[number]}", programs, host, lines, cycles)


_TASKS = [("V1", a) for a in range(-3, 10)] + [("V2", b) for b in range(10, 17)] + [("V3", (n, p)) for n in range(1, 5) for p in range(4)] + [("both", (2, p)) for p in range(4)] + [("late", 15), ("late", 16)]
WRAP_CASES = len(_TASKS)


def far(turn: int) -> Case:
    """V4: long limits on a quiet line, a deadline 32,767 cycles ahead (and 32,768, which is late), a WAIT of more than 65,536 cycles."""
    rng = random.Random(f"far {turn}")
    ldw = lambda r, x: [op("LDI", d=r, i=x % 256), op("LDIH", d=r, i=x // 256)]  # noqa: E731
    limit = lambda x: [*ldw(1, x), op("NOW", n=rng.randint(0, 9)), op("WAIT", e=rng.randrange(2), v=0, s=0, l=0, t=1), op("SET", m=1, u=0, s=1, a=3, b=0, c=0, d=0)]  # noqa: E731
    ahead = lambda x, word: [*ldw(5, x), op("NOW", n=4), word, *ldw(5, 20)]  # noqa: E731
    event, wait = op("SET", m=1, u=0, s=1, a=3, b=0, c=0, d=0), op("WAIT", e=0, v=1, s=1, l=0, t=0)
    tasks = [
        [*limit(65535), *limit(32767), *limit(0)],
        [*limit(65534), *limit(1), *limit(32768)],
        [*limit(65533), *ahead(32767, event), *ahead(32768, event), *ahead(32767, wait)],
        [*limit(65532), op("NOW", n=0), op("WAIT", e=1, v=0, s=0, l=1, t=0), event],  # lane 1 falls after more than 65,536 cycles
    ]
    programs, cycles = {}, 2 * WRAP + 3500
    for t in range(4):
        words = [op("CFG", r=0, i=16 | (t + 8 if turn % 2 else t)), op("CFG", r=4, i=0), op("CFG", r=5, i=1), *ldw(5, 20), op("NOW", n=8), op("SET", m=0, u=0, s=0, a=1, b=0, c=0, d=0)]
        programs[64 * t] = [*words, *tasks[(t + turn) % 4], HALT]
    return _case(f"far {turn}", programs, _start([0, 64, 128, 192], 15, 10 + turn), [f"{cycles - 300 + rng.randrange(200)} fd ff"], cycles)


def shifts(number: int) -> Case:
    """ISA section 4.4: whole words of every length, in both directions, with and without auto-pull and auto-push."""
    rng = random.Random(f"shifts {number}")
    kinds, programs, cycles = [(n, msb, auto) for n in range(16) for msb in (0, 16) for auto in (0, 32)], {}, 6000
    for t in range(4):
        m = Maker(rng, 64 * t, 64)
        m.add(op("CFG", r=0, i=16 | t), *(op("CFG", r=4 + lane, i=rng.randrange(16)) for lane in range(4)), op("LDI", d=5, i=rng.randint(12, 19)))
        for n, msb, auto in kinds[4 * number + t :: 16]:
            m.add(op("CFG", r=8, i=n | msb | auto), op("CFG", r=9, i=n | msb ^ 16 | auto), op("LDI", d=0, i=2 * n + 2))
            m.add(*([] if auto else [op("PULL")]), op("NOW", n=4))
            loop = m.here
            m.add(op("OUT", k=1, u=1, s=1, a=rng.randint(1, 3), b=0, c=0, d=0), op("GET", d=2, p=2), op("DJNZ", r=0, a=loop), op("GET", d=1, p=1))
        programs[64 * t] = m.finish()
    host, k = _start([0, 64, 128, 192], 15), 20
    while k < cycles - 10:  # TX stays filled, RX is emptied
        host.append(f"{k} " + rng.choice((f"tx {k // 4 % 4} {rng.getrandbits(16):x}", f"rx {rng.randrange(4)}")))
        k += rng.randint(2, 9)
    return _case(f"shifts {number}", programs, host, levels(rng, 0, cycles), cycles)


def crowd(number: int) -> Case:
    """ARCH section 7, "Memory access": LD and ST in many slots of all threads, so that the host waits up to 31 cycles for the data memory or is refused."""
    rng = random.Random(f"crowd {number}")
    programs, cycles = {}, 6000
    for t in range(4):
        m = Maker(rng, 64 * t, 64)
        while m.room > 1:
            for _ in range(rng.choice((7, 8, 9, 10, 20))):
                m.add(m.instruction(rng.choice(("LD", "ST"))))
            m.add(op("LDI", d=5, i=rng.randrange(256)))
        programs[64 * t] = m.finish()
    host = _start([0, 64, 128, 192], 15)
    host += [f"{k + rng.randrange(8)} " + (f"dread {rng.randrange(256):x}" if rng.randrange(2) else f"dwrite {rng.randrange(256):x} {rng.getrandbits(16):x}") for k in range(30, cycles - 60, 48)]
    return _case(f"crowd {number}", programs, host, levels(rng, 0, cycles), cycles)


# V6a: a program that shows every start value of ISA section 2 in its records, before it writes there. The host puts one word, 1, into TX while the thread is stopped.
LOOP = "loop"  # rows that run several times, with different results


def probe(lane: int, pin: int, back: int) -> list[tuple]:
    """Rows (word, REG, FAULTS) as the record of ARCH "Trace" must show them; every value is worked out from ISA sections 2, 4 and 5, not taken from a run.

    `lane` is mapped to `pin` while the others have none; `back` is the uio pin that the probe reads back. ui[0] is 1 all the time."""
    x = lambda word, reg="-", faults=0: (word, reg, faults)  # noqa: E731
    others = {name: int(n != lane) for n, name in enumerate("abcd")}
    end = 0xC0 + 54  # the HALT: a jump goes there if a condition holds that must not hold
    rows = [x(op("MOV", d=r, s=r), f"r{r}=0000") for r in range(8)]
    # S first of all timed things: a snapshot that the stop did not drop has arrived by now. Then D, OSR, ISR
    rows += [x(op("GET", d=0, p=p), "r0=0000") for p in (3, 0, 1, 2)]
    rows += [x(op("JMP", c=c, a=end)) for c in (1, 3, 5, 9, 8)]  # Z, TO, LB, OSN, RXF
    rows += [x(op("BIT"), "-", UNDER), x(op("JMP", c=6, a=end)), x(op("PULL"))]  # no auto-pull although TX has a word: the bit is 1
    # OSR = 1: LSB first gives 1, 0, 0 ..., MSB first gives the 1 last. CRC brings each bit into r4. The number of rounds is the threshold
    rows += [x(op("LDI", d=3, i=0xA5), "r3=00a5"), x(op("BIT"), LOOP), x(op("CRC", d=4, s=3), LOOP), x(op("JMP", c=9, a=0xC0 + 21), LOOP)]
    # no lane has a pin, so none moves. Two snapshots, all lanes on ui[0]
    rows += [x(op("NOW", n=8)), x(op("SET", m=0, u=0, s=0, a=1, b=1, c=1, d=1)), x(op("ADV", n=16)), x(op("GET", d=0, p=3), "r0=000f"), x(op("SET", m=0, u=0, s=0, a=0, b=0, c=0, d=0)), x(NOP, "r0=000f"),
             x(op("GET", d=0, p=3), "r0=000f")]
    # the thread owns a pin again, but the other lanes still have none: the pin stays
    rows += [x(op("CFG", r=lane, i=16 | pin)), x(op("NOW", n=8)), x(op("SET", m=0, u=0, s=0, **others))]
    # lanes 1 to 3 read a pin that is 0, so S = 0001 and `in` shows INLANE = 0
    rows += [x(op("CFG", r=0, i=16 | back)), *(x(op("CFG", r=r, i=back)) for r in (5, 6, 7)), x(op("NOW", n=8)), x(op("SET", m=0, u=0, s=0, a=1, b=0, c=0, d=0)), x(op("ADV", n=12))]
    # ISR: 1, 0 is 01 LSB first and 10 MSB first
    rows += [x(op("SET", m=0, u=1, s=0, a=0, b=0, c=0, d=0)), x(op("IN", l=1)), x(op("GET", d=0, p=2), "r0=0001")]
    # the 16th bit is still in the same word, the 17th begins a new one. Nothing goes to RX but by the PUSH: the host reads it
    rows += [x(op("LDI", d=1, i=13), "r1=000d"), x(op("IN", l=2), LOOP), x(op("DJNZ", r=1, a=0xC0 + 45), LOOP), x(op("IN", l=0)), x(op("GET", d=0, p=2), "r0=8001"), x(op("PUSH")), x(op("IN", l=0)),
             x(op("GET", d=0, p=2), "r0=0001")]
    rows += [x(NOP, "r0=0001")] * (end - 0xC0 - len(rows)) + [x(HALT)]
    assert len(rows) == 55, f"bad test: {len(rows)} rows"
    return rows


PROBE_ENTRY, PROBE_TIME = 0xC0, 640  # address; cycles from its start until the host looks at the FIFOs again
STOP_KINDS = [(name, d) for name in ("LD", "CFG IN", "SET") for d in (1, 2, 3, 4)] + [("WAIT", 0), ("snapshot", 5), ("snapshot", 6), ("snapshot", 7)]
STEPS = 6  # stops of a case that have a probe behind them


def stops(number: int) -> Case:
    """V6a: each stop hits a chosen instruction from 1 to 4 cycles after its end, a snapshot under way, or a WAIT. Then the thread starts again, in the probe.

    One program, the victim, has pins of its own, which the probe uses again. After each probe the victim moves to another thread, which must be able to claim these pins."""
    for attempt in range(50):
        case = _stops(number, random.Random(f"stops {number} {attempt}"))
        if case:
            return case
    raise AssertionError(f"bad test: stops {number}: no program has all the instructions that are to be hit")


def _stops(number: int, rng: random.Random) -> Case | None:
    size, end = 48, 20_000
    mine = [*rng.sample((0, 1, 2, 3, 4, 6, 7), 2), *rng.sample(range(8, 16), 2)]
    others = [p for p in FREE_OUT if p not in mine]
    programs = {size * n: program(rng, size * n, size, outs=mine if n == 0 else others, ins=range(1, 8) if n == 0 else None) for n in range(4)}
    programs[PROBE_ENTRY] = [word for word, _, _ in probe(number % 4, mine[number // 4 % 4], mine[3])]
    pins = levels(rng, 0, end, quiet=1)  # ui[0], the start value of the input lanes, is 1
    place = [0, 1, 2, 3]  # the program of each thread
    place[0], place[number % 4] = place[number % 4], place[0]
    host, after = _start([size * n for n in place], 15), 220
    for step in range(STEPS):
        name, delay = STOP_KINDS[(number * STEPS + step) % len(STOP_KINDS)]
        victim, found = place.index(0), []
        reference = Reference(programs, host, pins, after + 1500)
        for record in reference.records:
            kind, *f = record.split()
            if kind != "I" or int(f[2]) != victim or int(f[1]) <= after:
                continue
            sigma, last, word = int(f[0]), int(f[1]), int(f[4], 16)
            what, fields = DECODED[word]
            what = "CFG IN" if what == "CFG" and 3 < fields["r"] < 8 else what
            if what == name == "WAIT" and last > sigma and sigma >= after:
                found.append(rng.randint(sigma + 1, last))
            elif what == name != "WAIT" or name == "snapshot" and what in ("SET", "OUT", "WAIT"):
                if name != "LD" or not f[5].endswith("=0000"):  # a word that would show
                    found.append(last + delay)
        if not found:
            return None
        k, rest = rng.choice(found[:8]), 15 & ~(1 << victim)
        host += [f"{k} run {rest:x}", f"{k + 2} entry {victim} {PROBE_ENTRY:x}", f"{k + 4} stat {victim}", f"{k + 6} tx {victim} 1", f"{k + 8} run f"]
        k += 8 + PROBE_TIME
        host += [f"{k} stat {victim}", f"{k + 2} rx {victim}", f"{k + 4} rx {victim}"]
        other = rng.choice([t for t in range(4) if t != victim])
        place[victim], place[other] = place[other], place[victim]
        host += [f"{k + 10} run {rest & ~(1 << other):x}", f"{k + 12} entry {victim} {size * place[victim]:x}", f"{k + 14} entry {other} 0", f"{k + 18} run f"]
        host += [f"{k + 20 + 2 * i} tx {(victim, other)[i % 2]} {rng.getrandbits(16):x}" for i in range(6)]
        after = k + 220
    cycles = after + 100
    return _case(f"stops {number}", programs, host, [line for line in pins if int(line.split()[0]) < cycles], cycles)


def isolation(seed: int, victim: int) -> list[Case]:
    """V7: the same program in thread `victim`, with the same levels and the same host actions for it, beside 0, 1, 2 and 3 others with random programs and traffic.

    P5 of ARCH section 10.1 names what the victim must not do: load from the data memory, read a pin that differs, or claim a pin that another thread claims."""
    base = random.Random(f"isolation {seed} {victim}")
    mine = [base.choice((0, 1, 2)), base.choice((3, 4, 6, 7)), 8 + base.randrange(4), 12 + base.randrange(4)]
    others = [p for p in FREE_OUT if p not in mine]
    while True:
        words = program(base, 192, outs=mine, ins=[*range(8), *mine[2:]], forward=True)
        words = [w if DECODED[w][0] not in ("LD", ILLEGAL) else NOP for w in words]
        cycles, pins = 3000, levels(base, 0, 3000)
        own = {}  # the host's actions for the victim, at fixed cycles with 50 cycles between them
        for k in range(60, cycles - 60, 50):
            own[k] = base.choice((f"{k} tx {victim} {base.getrandbits(16):x}",) * 3 + (f"{k} rx {victim}", f"{k} stat {victim}", f"{k} clear {victim} 1f"))
        alone, _ = _beside(base, 0, seed, victim, words, others, own, pins, cycles)
        if sum(r[0] == "P" for r in alone.reference.records) >= 60:  # else its pins would show little
            break
    cases = []
    for count in range(4):
        for attempt in range(50):  # until each neighbour really runs: one that hangs in a WAIT shows nothing
            case, beside = _beside(random.Random(f"beside {seed} {victim} {count} {attempt}"), count, seed, victim, words, others, own, pins, cycles)
            slots = [sum(r[0] == "I" and int(r.split()[3]) == t for r in case.reference.records) for t in beside]
            if all(n >= 60 for n in slots):
                break
        cases.append(case)
    return cases


def _beside(rng: random.Random, count: int, seed: int, victim: int, words: list[int], others: list[int], own: dict, pins: list[str], cycles: int):
    beside = rng.sample([t for t in range(4) if t != victim], count)
    starts, programs = [0, 0, 0, 0], {192: words}
    starts[victim] = 192
    for i, t in enumerate(beside):
        starts[t] = 64 * i
        m = Maker(rng, 64 * i, 64, outs=others)
        m.setup()
        while m.room > 1:
            m.mixture()
        programs[64 * i] = m.finish()
    mask, host = 1 << victim, _start(starts, 1 << victim)
    for k, line in own.items():
        if count:
            t = rng.choice(beside)
            dice = rng.random()
            extra = [f"{k - 48} run {mask | sum(1 << t for t in beside if rng.random() < 0.8):x}"] if dice < 0.35 or k == 60 else []
            if k == 60:
                extra = [f"{k - 40} run {mask | sum(1 << t for t in beside):x}"]
            elif dice > 0.6:
                extra = [f"{k - 46} " + rng.choice((f"dwrite {rng.randrange(256):x} {rng.getrandbits(16):x}", f"dread {rng.randrange(256):x}", f"pread {rng.randrange(256):x}"))]
            else:
                extra += [f"{k - 38 + 3 * i} " + rng.choice((f"tx {t} {rng.getrandbits(16):x}", f"rx {t}", f"clear {t} 1f", f"stat {t}", f"entry {t} {starts[t]:x}")) for i in range(10)]
            host += extra
        host.append(line)
    return _case(f"isolation {seed}, thread {victim} beside {sorted(beside)}", programs, host, pins, cycles), beside


@functools.cache
def group(name: str) -> tuple[Case, ...]:
    if name == "isolation":
        cases = [case for n in range(GROUPS[name] // 16) for victim in range(4) for case in isolation(n, victim)]
    elif name == "pairs":
        cases = pairs()
    else:
        make = {"scenes": scene, "wild": lambda n: scene(n, 0.25, 4000), "wrap": wrap, "far": far, "stops": stops, "shifts": shifts, "crowd": crowd, "first": first, "illegals": illegals, "early": early}[name]
        cases = [make(n) for n in range(GROUPS[name])]
    assert len(cases) == GROUPS[name], f"bad test: group {name} has {len(cases)} cases, expected {GROUPS[name]}"
    return tuple(cases)


# the number of cases of each group, known without making them: test_random.py makes one test for each part that has a case
GROUPS = {"first": 8, "illegals": 3, "scenes": 60, "wild": 24, "pairs": 36, "wrap": WRAP_CASES, "far": 4, "shifts": 4, "crowd": 6, "stops": 16, "early": 12, "isolation": 32}


def illegals(number: int) -> Case:
    """V11, P8: words without a meaning, one after the other, each as the only instruction after a start. They set ILL, halt and do nothing else (ISA sections 3 and 5.3 to 5.4)."""
    rng = random.Random(f"illegals {number}")
    words = [0x7000 | rng.randrange(8) << 7 | p for p in range(5, 8)] + [0x7400 | rng.randrange(8) << 7 | p for p in range(2, 8)]  # selectors of GET and PUT
    words += [0x3000 | r << 8 | rng.randrange(256) for r in range(11, 16)] + [n << 12 | rng.getrandbits(12) for n in (14, 15)]
    for encoding in ENCODING.values():  # one fixed bit wrong, the operands at random
        legal = int("".join(b if b in "01" else rng.choice("01") for b in encoding), 2)
        words += [legal ^ 1 << 15 - i for i, b in enumerate(encoding) if b in "01"]
    words = [w for w in words if DECODED[w][0] == ILLEGAL]
    rng.shuffle(words)
    words = (words + [illegal(rng) for _ in range(256)])[:256]
    host, k = [], 3
    for n in range(0, 256, 4):
        host += [f"{k + 2 * t} entry {t} {n + (t + number) % 4:x}" for t in range(4)] + [f"{k + 8} run f", f"{k + 17} stat {n // 4 % 4}", f"{k + 19} run 0"]
        k += 21
    return _case(f"illegals {number}", {0: words}, host, levels(rng, 0, k + 20), k + 20)


def first(number: int) -> Case:
    """V6a, V4: a timed instruction is the very first one of a thread, after reset and after a stop in the middle of a WAIT. D is 0, so D' is cycle 0 or the wrap."""
    rng = random.Random(f"first {number}")
    start, programs = [WAIT0, 0][number % 2], {}
    for t in range(4):
        lead = [op("WAIT", e=0, v=1, s=0, l=0, t=0), op("SET", m=0, u=1, s=0, a=0, b=0, c=0, d=0), op("WAIT", e=0, v=0, s=0, l=0, t=7), op("OUT", k=1, u=0, s=0, a=0, b=0, c=0, d=0)][(t + number // 2) % 4]
        hang = [op("NOW", n=0), op("WAIT", e=0, v=0, s=0, l=0, t=0)]  # the line is 1 for as long as this runs
        programs[64 * t] = [lead, op("GET", d=1, p=0), op("GET", d=2, p=3), op("GET", d=2, p=3), HALT, *hang]
    if start:  # first a WAIT that has passed its D' and is stopped, then the start that counts, less than 200 cycles before the wrap
        lines = [f"{start - 200 + 2 * t} entry {t} {64 * t + 5:x}" for t in range(4)] + [f"{start - 190} run f"]
        lines += [f"{start - 60 + rng.randrange(4)} run 0"] + [f"{start - 50 + 2 * t} entry {t} {64 * t:x}" for t in range(4)] + [f"{start - 40 + rng.randrange(4)} run f"]
        return _case(f"first {number}, before the wrap", programs, lines, levels(rng, WRAP + 20, WRAP + 200), WRAP + 200)
    # after reset: thread 0 starts in cycle 4, D' = 0 is 4 cycles old and the levels before it are 1 as well
    return _case(f"first {number}, after reset", programs, ["1 run 1", "3 entry 1 40", "5 entry 2 80", "7 entry 3 c0", "9 run f"], levels(rng, 6, 300), 300)


WAIT0 = WRAP - 100


def early(number: int) -> Case:
    """A WAIT whose D' is before cycle 0. Thread 0 starts in cycle 4 with D = 0, and its step is made -1 to -8, so t* can be -1 to -8 or, late, σ - 13."""
    rng = random.Random(f"early {number}")
    programs = {}
    for t in range(4):
        limit = [op("LDI", d=7, i=rng.randint(1, 4))] if number % 3 == 2 else []  # else r7 = 0: the limit D' + 0 decides at once
        wait = op("WAIT", e=int(number % 4 == 3), v=number % 2, s=1, l=0, t=0 if number % 4 == 1 else 7)
        programs[64 * t] = [op("ADDI", d=5, i=255 - number % 8), *limit, wait, op("GET", d=1, p=0), op("GET", d=2, p=3), op("GET", d=2, p=3), op("JMP", c=3, a=64 * t + 63), HALT]
    return _case(f"early {number}", programs, ["1 run 1", "3 entry 1 40", "5 entry 2 80", "7 entry 3 c0", "9 run f"], levels(rng, 0, 400), 400)
