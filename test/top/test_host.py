"""The host link at the pads of the whole chip. Done when: "A program loads through pins". ARCH is spec/architecture.md, section 7 unless another is named.

`play` compares HMISO and every port of modus_host with a reference in every cycle (w7_rtl.py). What a test states itself are the values that a host reads."""
import random
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "model")]
from w2_bench import CFG, HALT, SET, jmp, op, shifter  # noqa: E402
from w7_rtl import DDATA, DPTR, ENTRY, HERR, ID, MOSI, PDATA, PPTR, RUN, RX, SCK, STAT, TX, Link, play  # noqa: E402

THREADS = range(4)


def expect(run, wanted: list[tuple[int, int, str]]) -> None:
    for position, value, about in wanted:
        got = run.values[position]
        assert got == value, f"{about}: expected {value:04x}, read {'an unknown level' if got is None else f'{got:04x}'}"


class Script(Link):
    """A link that notes what each read must give."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.wanted: list[tuple[int, int, str]] = []

    def check(self, register: int, *values: int, about: str = "") -> None:
        for i, position in enumerate(self.read(register, len(values))):
            self.wanted.append((position, values[i], f"register {register:02x}, word {i} of the frame{about and ', '}{about}"))


@pytest.mark.parametrize("ena", [1, 0])
def test_registers(tmp_path, ena):
    """Start values; all bits of PPTR, DPTR and ENTRY. Bugs: a wrong ID; a register that reset leaves out; two registers in one place; a bit that is stuck, lost or swapped; unnamed
    bits that read back; LSB first; a design that needs `ena` (ARCH section 6: it is ignored)."""
    s = Script()
    fresh = [(ID, 0x4D01), (RUN, 0), (HERR, 0), (PPTR, 0), (DPTR, 0), *((ENTRY + t, 0) for t in THREADS), *((STAT + t, 0) for t in THREADS)]
    for register, value in fresh:
        s.check(register, value, about="after reset")
    s.check(ID, 0x4D01, 0x4D01, about="twice in a frame")
    registers = [PPTR, DPTR, *(ENTRY + t for t in THREADS)]
    # Each bit is 0 and 1 in some pattern, and no two bits agree in all four. Another value in each register; only [7:0] has a name, [15:8] is its inverse.
    for pattern in (0xAA, 0xCC, 0xF0, 0x0F):
        for i, register in enumerate(registers):
            low = pattern ^ 0x11 * i
            s.write(register, (low ^ 0xFF) << 8 | low)
        for i, register in enumerate(registers):
            s.check(register, pattern ^ 0x11 * i, about="[7:0] of the word written, the rest 0")
    s.write(HERR, 0xFFFF)
    s.check(HERR, 0)
    expect(play(tmp_path, s, ena=[(-5, ena), (3000, 1 - ena), (6000, ena)]), s.wanted)


LISTED_READ = {ID, RUN, HERR, PPTR, PDATA, DPTR, DDATA, *range(STAT, STAT + 4), *range(ENTRY, ENTRY + 4), *range(RX, RX + 4)}
LISTED_WRITE = LISTED_READ - {ID, *range(RX, RX + 4)} | set(range(TX, TX + 4))
# Every address that has no meaning and differs in one bit from one that has, and the ends of the gaps.
NEAR = {a ^ 1 << b for a in LISTED_READ | LISTED_WRITE for b in range(7)} | {0x03, 0x08, 0x0F, 0x20, 0x7F}


@pytest.mark.parametrize("write", [False, True])
@pytest.mark.parametrize("half", [0, 1])
def test_unknown_addresses(tmp_path, write, half):
    """Reading TX, writing RX or ID, and any unlisted address: HERR[3], a read gives 0, and nothing else happens (the reference watches all ports and registers).
    Bugs: address bits that are not decoded, so that 0x41 is RUN too; a missing HERR[3]; a refused address that shows old data."""
    addresses = sorted(NEAR - (LISTED_WRITE if write else LISTED_READ))
    s = Script()
    s.write(PPTR, 0x31)
    s.write(ENTRY + 1, 0x77)
    for address in addresses[half::2]:
        if write:
            s.write(address, 0xFFFF)
        else:
            s.check(address, 0, about="has no meaning")
        s.check(HERR, 8, about=f"after the {'write' if write else 'read'} of {address:02x}")
        s.write(HERR, 8)
    s.check(HERR, 0)
    s.check(RUN, 0)
    s.check(PPTR, 0x31)
    s.check(ENTRY + 1, 0x77)
    expect(play(tmp_path, s), s.wanted)


def test_frames(tmp_path):
    """Frames that end early, long ones, and clocks without HCS_N. Bugs: a word that takes effect after its 15th or 17th edge, twice, or when HCS_N rises; bits of a broken
    frame that count for the next one; a second word that goes to the next register; a read that happens with the command, or only when its word is sent; HMISO that stays 0 after
    a read frame that breaks off."""
    s = Script()
    s.select()
    s.deselect()
    for bits in (1, 7):  # not even a command
        s.select()
        s.bits(ID | 0x80, bits)
        s.deselect()
    s.check(ID, 0x4D01, about="after frames with 0, 1 and 7 bits")
    s.write(PPTR, 0x22)
    for bits in (0, 1, 8, 15):  # an incomplete word has no effect
        s.select()
        s.bits(PPTR, 8)
        s.bits(0xFFFF >> 16 - bits, bits)
        s.deselect()
        s.check(PPTR, 0x22, about=f"after a write that ended after {bits} bits")
    s.select()  # one word and 15 bits of another
    s.bits(ENTRY + 2, 8)
    s.bits(0x0033, 16)
    s.bits(0x0044 >> 1, 15)
    s.deselect()
    s.check(ENTRY + 2, 0x33, about="one whole word, then 15 bits")
    s.write(ENTRY + 2, 1, 2, 0xC4)
    s.check(ENTRY + 2, 0xC4, about="the last of three words in a frame")
    s.check(ENTRY + 3, 0, about="all words of a frame go to the same register")
    s.write(PPTR, 0x40)
    s.write(PDATA, 0x1234, 0x1001, 0x6FFE)
    s.check(PPTR, 0x43)
    s.write(PPTR, 0x40)
    s.select()  # the command of a read alone reads nothing
    s.bits(PDATA | 0x80, 8)
    s.deselect()
    s.check(PPTR, 0x40, about="after the command of a read, without a dummy bit")
    for bits, pointer in ((1, 0x41), (8, 0x42), (11, 0x43)):  # the read happens at the first dummy bit; the second and third break off while HMISO is 0: bit 15 of 1001, bit 12 of 6ffe
        s.select()
        s.bits(PDATA | 0x80, 8)
        s.bits(0, bits)
        s.deselect()
        s.check(PPTR, pointer, about=f"after a read that ended after {bits} bits")
    s.write(PPTR, 0x40)
    s.check(PDATA, 0x1234, 0x1001, 0x6FFE)
    s.at += 40
    for i in range(24):  # HCS_N is high: this frames nothing
        s.levels += [(s.at + 16 * i - 1, MOSI, i & 1), (s.at + 16 * i, SCK, 1), (s.at + 16 * i + 8, SCK, 0)]
    s.at += 24 * 16 + 8
    s.check(ID, 0x4D01, about="after clocks without HCS_N")
    s.check(PPTR, 0x43)
    s.check(HERR, 0)
    expect(play(tmp_path, s), s.wanted)


@pytest.mark.parametrize("seed", range(3))
def test_any_rate(tmp_path, seed):
    """Random traffic; each level of HSCK lasts 8 to 23 cycles, each pause of HCS_N too, so edges fall into every phase of the threads. Bugs: a bit counter tied to time; a
    link that works in one phase of the four slots only; pointers that do not wrap at 256."""
    rng = random.Random(700 + seed)
    s = Script(rng=rng)
    memory: dict[tuple[int, int], int] = {}
    plain = {ENTRY + t: 0 for t in THREADS}
    queues: dict[int, int] = dict.fromkeys(THREADS, 0)
    herr = 0
    for _ in range(45):
        kind, t = rng.choice("eepppdddthc"), rng.randrange(4)
        if kind == "e":
            plain[ENTRY + t] = rng.getrandbits(8)
            s.write(ENTRY + t, plain[ENTRY + t] | rng.getrandbits(8) << 8)
            other = rng.choice(list(plain))
            s.check(other, plain[other])
        elif kind in "pd":
            pointer, data = (PPTR, PDATA) if kind == "p" else (DPTR, DDATA)
            words, base = [rng.getrandbits(16) for _ in range(rng.randint(1, 3))], rng.choice([0, 0x80, 0xFE, 0xFF, rng.randrange(256)])
            s.write(pointer, base)
            s.write(data, *words)
            s.check(pointer, (base + len(words)) % 256)
            memory |= {(data, (base + i) % 256): w for i, w in enumerate(words)}
            data, at = rng.choice(list(memory))
            s.write(PPTR if data == PDATA else DPTR, at)
            s.check(data, memory[data, at])
        elif kind == "t":  # nobody takes the words out
            s.write(TX + t, rng.getrandbits(16))
            herr |= 2 * (queues[t] == 4)
            queues[t] = min(4, queues[t] + 1)
            s.check(STAT + t, queues[t] << 7)
        elif kind == "h":
            s.check(RX + t, 0, about="empty")
            herr |= 4
            s.check(HERR, herr)
        else:
            clear = rng.getrandbits(4)
            s.write(HERR, clear | rng.getrandbits(8) << 8)
            herr &= ~clear
            s.check(HERR, herr)
    expect(play(tmp_path, s), s.wanted)


LATE, ILL, UNDER, OVER, PIN = FAULTS = (1, 2, 4, 8, 16)  # STAT[4:0]
FULL = 4 << 10  # STAT: four words in RX
_PUSHES = [CFG("ISR", shifter(16)), *[op("PUSH")] * 5]
# isa.md sections 4.2 (NOW 0 puts D before the slot of the SET), 3 (an illegal word), 5.3 (PULL from an empty TX; the fifth PUSH), 5.4 (PIN for uo[5]).
ONE_FAULT = {LATE: [op("NOW", n=0), SET("----"), HALT], ILL: [0xF000], UNDER: [op("PULL"), HALT], OVER: [*_PUSHES, HALT], PIN: [CFG("OUT0", 16 + 5), HALT]}
ALL_FAULTS = [CFG("OUT0", 16 + 5), op("PULL"), *_PUSHES, op("NOW", n=0), SET("----"), 0xF000]


def test_faults(tmp_path):
    """STAT[4:0]. Each fault is set alone, survives a 1 in all other bits, and is cleared by its own bit alone. Then three threads have all five faults, and each
    fault is cleared alone while the others are set, in another order in each thread. Bugs: a flag in the wrong place; two bits of `stat_clear` swapped; a 1 that clears
    another flag, or a 0 that clears; a clear that reaches another thread; faults that a HALT or a read clears, or that a stop leaves; ILL cleared makes the thread run."""
    s = Script()
    entry = {}
    for i, (faults, words) in enumerate([*ONE_FAULT.items(), (31, ALL_FAULTS)]):
        entry[faults] = 0x10 * i
        s.load(entry[faults], words)

    def start(plan: list[int]) -> list[int]:
        for t in THREADS:
            s.write(ENTRY + t, entry[plan[t]])
        s.write(RUN, 15)
        return [0x60 | faults | (FULL if faults & OVER else 0) for faults in plan]  # [6] RUN bit, [5] halted

    def all_status(status: list[int], about: str) -> None:
        for t in THREADS:
            s.check(STAT + t, status[t], about=about)

    single = [ILL, UNDER, OVER, PIN]
    status = start(single)
    all_status(status, "one fault in each thread")
    for t in THREADS:
        s.write(STAT + t, 0xFFFF ^ single[t])  # the unnamed and the read-only bits are ignored
    all_status(status, "after a 1 for every bit but the fault that is set")
    for t in THREADS:
        s.write(STAT + t, single[t])
        status[t] ^= single[t]
        all_status(status, f"after {single[t]:04x} was written to STAT{t}")
    s.check(RX + 2, 0, 0, 0, 0, about="ISR is 0 at the start")
    s.check(STAT + 2, 0x60, about="RX is empty again")
    s.write(RUN, 0)

    several = [LATE, 31, 31, 31]
    all_status(start(several), "LATE alone in thread 0, all faults in the others")
    s.write(RUN, 0)
    all_status([0] * 4, "a stop clears the faults and empties RX")
    status = start(several)
    for t in THREADS:
        s.write(STAT + t, 0xFFFE if t == 0 else 0xFFE0)
    all_status(status, "after a 0 for each fault that is set")
    s.write(STAT + 0, LATE)
    status[0] ^= LATE
    for step in range(5):
        for t in (1, 2, 3):
            fault = FAULTS[(step * t + t) % 5]
            s.write(STAT + t, fault)
            status[t] ^= fault
        all_status(status, f"{step + 1} of the five faults of threads 1 to 3 cleared, one with each write")
    s.check(HERR, 0)
    expect(play(tmp_path, s), s.wanted)


def test_herr(tmp_path):
    """HERR[3:0]. Each error is set alone, survives a 1 in all other bits, and is cleared by its own bit alone; then each is cleared while the others are set.
    Bugs: a flag in the wrong place; a 1 that clears another flag, or a 0 that clears; an error that shows in STAT; a stop that clears HERR or leaves words in TX."""
    s = Script()
    for t in THREADS:  # four threads that run for ever, so that the program memory is refused
        s.load(0x10 * t, [jmp("AL", 0x10 * t)])
        s.write(ENTRY + t, 0x10 * t)
    s.write(RUN, 15)
    s.write(TX + 2, 1, 2, 3, 4)
    s.check(HERR, 0, about="four words fit into TX")
    causes = {1: lambda: s.write(PDATA, 0xDEAD), 2: lambda: s.write(TX + 2, 5), 4: lambda: s.check(RX + 1, 0, about="empty"), 8: lambda: s.write(0x03, 0)}
    for bit, cause in causes.items():
        cause()
        s.check(HERR, bit, about="one error")
        s.write(HERR, 0xFFFF ^ bit)
        s.check(HERR, bit, about="after a 1 for every other bit")
        s.write(HERR, bit)
        s.check(HERR, 0, about=f"after {bit:04x} was written")
    left = 0
    for bit, cause in causes.items():
        cause()
        left |= bit
        s.check(HERR, left, about="one error more")
    s.write(HERR, 0xFFF0)
    s.check(HERR, 15, about="after a 0 for all four")
    for bit in (4, 1, 8, 2):
        s.write(HERR, bit)
        left ^= bit
        s.check(HERR, left, about=f"after {bit:04x} was written")
    for t in THREADS:
        s.check(STAT + t, 0x40 | (4 << 7 if t == 2 else 0), about="runs, no fault")
    for cause in causes.values():
        cause()
    s.write(RUN, 0)
    s.check(HERR, 15, about="a stop does not touch HERR")
    for t in THREADS:
        s.check(STAT + t, 0, about="a stop empties TX")
    expect(play(tmp_path, s), s.wanted)
