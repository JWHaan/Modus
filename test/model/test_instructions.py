"""The effect of every instruction except the timed ones, and pin ownership: ISA sections 2, 3, 4.4 and 5.

Results in the tables are worked out by hand from ISA section 5. Z is seen through JMP NZ: if Z is 1 the
word after the jump executes, else it is skipped and leaves no record.
"""
import itertools
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from w2_bench import (  # noqa: E402
    CFG, COND, HALT, ILL, NOP, OUT, OVER, PIN, SET, UNDER, WAIT, Listing, get, jmp, map_in, map_out, op, pin_records, run, same, shifter, start, started,
)  # fmt: skip

GO = start({0: 0})
PULL, PUSH, BIT = op("PULL"), op("PUSH"), op("BIT")


def show_z(one: Listing, z: int) -> None:
    one.add(jmp("NZ", one.pc + 2))
    one.add(NOP, "r0=0000") if z else one.skip(NOP)


def finish(one: Listing, tmp_path, host=(), pins=()):
    one.add(HALT)
    trace = run(tmp_path, {one.base: one.words}, [*GO, *host], one.slot + 40, list(pins))
    one.check(trace)
    return trace


# (instruction, rd, rs, result, Z); None: not written, or Z as it was
TWO_REGISTERS = [
    ("MOV", 0x1234, 0x0000, 0x0000, None), ("MOV", 0x0000, 0xBEEF, 0xBEEF, None),
    ("ADD", 0xFFFF, 0x0001, 0x0000, 1), ("ADD", 0x7FFF, 0x0001, 0x8000, 0), ("ADD", 0x8000, 0x8001, 0x0001, 0),
    ("SUB", 0x0000, 0x0001, 0xFFFF, 0), ("SUB", 0x8000, 0x8000, 0x0000, 1), ("SUB", 0x1234, 0x0235, 0x0FFF, 0),
    ("AND", 0xF0F0, 0x3CFF, 0x30F0, 0), ("AND", 0xAAAA, 0x5555, 0x0000, 1),
    ("OR", 0xF000, 0x0C0F, 0xFC0F, 0), ("OR", 0x0000, 0x0000, 0x0000, 1),
    ("XOR", 0xFF00, 0x0FF0, 0xF0F0, 0), ("XOR", 0xA5A5, 0xA5A5, 0x0000, 1),
    ("SHL", 0xFFFF, 0x8001, 0x0002, 0), ("SHL", 0xFFFF, 0x8000, 0x0000, 1), ("SHL", 0x0000, 0x4000, 0x8000, 0),
    ("SHR", 0xFFFF, 0x8001, 0x4000, 0), ("SHR", 0xFFFF, 0x0001, 0x0000, 1),
    ("SWAP", 0xFFFF, 0x12AB, 0xAB12, None), ("SWAP", 0xFFFF, 0x0000, 0x0000, None),
    ("CMP", 0x1234, 0x1234, None, 1), ("CMP", 0x1234, 0x9234, None, 0),
    ("LTU", 0x0001, 0x8000, None, 1), ("LTU", 0x8000, 0x0001, None, 0), ("LTU", 0x7777, 0x7777, None, 0),
    # LB is 0 here. CRC: shift right, then xor with rs if bit 0 of rd was 1.
    ("CRC", 0x0003, 0xA001, 0xA000, None), ("CRC", 0x8002, 0xA001, 0x4001, None), ("CRC", 0x0000, 0xA001, 0x0000, None),
]  # fmt: skip
IMMEDIATE = [
    ("LDI", 0xFFFF, 0x80, 0x0080, None), ("LDI", 0x1234, 0x00, 0x0000, None),
    ("LDIH", 0x1234, 0xAB, 0xAB34, None), ("LDIH", 0xFF00, 0x00, 0x0000, None),
    ("ADDI", 0x0000, 0xFF, 0xFFFF, 0), ("ADDI", 0x0001, 0xFF, 0x0000, 1), ("ADDI", 0x0080, 0x80, 0x0000, 1), ("ADDI", 0xFFFF, 0x7F, 0x007E, 0),
    ("ADDI", 0x00FF, 0x01, 0x0100, 0),
    ("ANDI", 0xFF0F, 0xF1, 0x0001, 0), ("ANDI", 0xFF00, 0xFF, 0x0000, 1),
    ("CMPI", 0x00FF, 0xFF, None, 1), ("CMPI", 0xFFFF, 0xFF, None, 0), ("CMPI", 0x0100, 0x00, None, 0),
    ("TSTI", 0xFF00, 0xFF, None, 1), ("TSTI", 0x0081, 0x80, None, 0),
]  # fmt: skip


@pytest.mark.parametrize("old_z", [0, 1])
@pytest.mark.parametrize("table", [TWO_REGISTERS[:13], TWO_REGISTERS[13:], IMMEDIATE], ids=["two-a", "two-b", "immediate"])
def test_compute(tmp_path, table, old_z):
    """Bugs: a carry out of 16 bits, a sign in LTU, LDIH that clears the low byte, ADDI without a sign, Z changed
    by MOV, SWAP, LDI, LDIH or CRC, Z not changed by the others, CMP that writes."""
    one = Listing()
    for name, first, second, result, z in table:
        one.load(2, first)
        if table is not IMMEDIATE:
            one.load(6, second)
        one.add(op("CMPI", d=7, i=1 - old_z))  # r7 is 0: Z = old_z
        word = op(name, d=2, i=second) if table is IMMEDIATE else op(name, d=2, s=6)
        one.add(word, "-" if result is None else f"r2={result:04x}")
        show_z(one, old_z if z is None else z)
        one.add(op("MOV", d=1, s=2), f"r1={first if result is None else result:04x}")
    finish(one, tmp_path)


def test_every_register_is_its_own(tmp_path):
    """ISA section 2: r0 to r7 are 0 at the start, 16 bits wide, and rd = rs works. Bug: r0 that is always 0, A, B, C
    (r5 to r7) kept elsewhere, two registers in one place."""
    one = Listing()
    for r in range(8):
        one.add(op("ADDI", d=r, i=0), f"r{r}=0000")
    for r in range(8):
        one.load(r, 0x1111 * r + 0x8001)
    for r in range(8):
        one.add(op("MOV", d=r, s=r), f"r{r}={0x1111 * r + 0x8001:04x}")
    one.add(op("ADD", d=7, s=7), "r7=eef0")  # f778 + f778
    one.add(op("SUB", d=3, s=3), "r3=0000")
    finish(one, tmp_path)


@pytest.mark.parametrize("initial,result", [(0x0000, 0xBB3D), (0xFFFF, 0x4B37)])
def test_crc_over_shifted_bits(tmp_path, initial, result):
    """Public check values for the text 123456789: CRC-16/ARC is bb3d, CRC-16/MODBUS is 4b37. Polynomial
    8005, bit-reversed a001. LB is the bit that BIT took. Bug: CRC that ignores LB or uses the wrong end."""
    text = b"123456789"
    words = [op("CFG", r=8, i=shifter(8, auto=True)), op("LDI", d=1, i=initial & 255), op("LDIH", d=1, i=initial >> 8)]
    words += [op("LDI", d=2, i=1), op("LDIH", d=2, i=0xA0), op("LDI", d=3, i=72)]
    words += [jmp("MORE", 7), jmp("NZ", 6), BIT, op("CRC", d=1, s=2), op("DJNZ", r=3, a=6), HALT]
    words[6:8] = [jmp("MORE", 8), jmp("AL", 6)]
    host = [f"{1 + 2 * i} tx 0 {b:04x}" for i, b in enumerate(text[:4])]
    host += ["19 run 1"] + [f"{160 * (i + 1)} tx 0 {b:04x}" for i, b in enumerate(text[4:])]
    trace = run(tmp_path, words, host, 1800)
    values = [r["reg"] for r in trace.at(9)]
    assert len(values) == 72 and values[-1] == result, f"CRC of {text!r} from {initial:04x}: expected {result:04x} after 72 steps, got {len(values)} steps, {values[-1:]}"


# --- flow -----------------------------------------------------------------------------------------


def test_djnz_jal_jr_and_addresses_modulo_256(tmp_path):
    """ISA 5.3: DJNZ from 0 gives ffff and jumps, Z stays; JAL stores (PC + 1) mod 256; JR uses r[7:0]; the address
    after 255 is 0. Bug: PC that runs past 255, a return address of 0100, JR with 16 bits."""
    djnz = lambda r, a: op("DJNZ", r=r, a=a)  # noqa: E731
    program = {0: op("LDI", d=1, i=2), 1: jmp("AL", 3), 3: djnz(1, 0x40), 0x40: djnz(1, 0x40), 0x41: djnz(2, 0x43), 0x43: jmp("Z", 1), 0x44: op("LDI", d=5, i=0xFF), 0x45: op("LDIH", d=5, i=0x7E),
            0x46: op("JR", s=5), 0xFF: op("JAL", r=3, a=0x90), 0x90: op("JR", s=3)}  # fmt: skip
    words = [HALT] * 256
    for address, word in program.items():
        words[address] = word
    # 00 LDI, 01 JMP, 03 r1 = 1, 40 r1 = 0 (falls through), 41 r2 = ffff, 43 not taken, 44, 45, 46 to ff,
    # ff JAL stores 00, 90 back to 00, where the run is cut off after LDI.
    path = [(0, "r1=0002"), (1, "-"), (3, "r1=0001"), (0x40, "r1=0000"), (0x41, "r2=ffff"), (0x43, "-"), (0x44, "r5=00ff"),
            (0x45, "r5=7eff"), (0x46, "-"), (0xFF, "r3=0000"), (0x90, "-"), (0, "r1=0002")]  # fmt: skip
    expected = [f"I {12 + 4 * i} {12 + 4 * i} 0 {pc:02x} {words[pc]:04x} {reg} 0000 00" for i, (pc, reg) in enumerate(path)]
    same(run(tmp_path, words, GO, 12 + 4 * len(path)).I, expected, "jumps")
    words = [NOP] + [HALT] * 254 + [NOP]
    trace = run(tmp_path, words, start({0: 255}), 24)
    same(trace.I, ["I 12 12 0 ff 6000 r0=0000 0000 00", "I 16 16 0 00 6000 r0=0000 0000 00", "I 20 20 0 01 7d00 - 0000 00"], "address after 255")


@pytest.mark.parametrize("filled", [0, 1])
@pytest.mark.parametrize("bits_left", [0, 1])
def test_conditions(tmp_path, filled, bits_left):
    """All 16 conditions of ISA 5.3, true and false over the four cases; TO is 1 here, the next test has the rest. Bug: two conditions exchanged,
    OSN and TXN mixed up in MORE, RXF true below 4 words."""
    one = Listing(run_cycle=9)
    snapshot = 0b0101 if filled else 0b1010
    for lane in range(4):
        one.add(map_in(lane, f"ui{lane}"))
    if bits_left:
        one.add(op("PUT", s=0, p=1))  # OSR := 0, ocnt := 0
        one.add(BIT)  # LB = 0
    else:
        one.add(BIT, faults=UNDER)  # LB = 1
    for _ in range(4 if filled else 3):
        one.add(PUSH)
    one.add(op("NOW", n=4 if filled else 0), d=one.slot + (4 if filled else 0))
    one.load(1, 1)
    one.add(op("NOW", n=0), d=one.slot)
    one.add(WAIT(0, 0, to=1 if filled else 2), d=one.d + (1 if filled else 0))
    one.add(op("CMPI", d=0, i=bits_left))
    holds = {
        "AL": 1, "Z": 1 - bits_left, "NZ": bits_left, "TO": 1, "NTO": 0, "LB": 1 - bits_left, "NLB": bits_left, "TXE": 1 - filled, "RXF": filled,
        "OSN": bits_left, "P0": snapshot & 1, "P1": snapshot >> 1 & 1, "P2": snapshot >> 2 & 1, "P3": snapshot >> 3 & 1, "TXN": filled, "MORE": bits_left | filled,
    }  # fmt: skip
    assert list(holds) == list(COND), "bad test"
    if not filled:  # ui0 is 0 in this case, so that WAIT ui0 = 0 matches unless its limit of 0 wins the draw
        assert snapshot & 1 == 0, "bad test"
    for name, true in holds.items():
        one.add(jmp(name, one.pc + 2))
        one.skip(NOP) if true else one.add(NOP, "r0=0000")
    pins = [f"0 {0xF0 | snapshot:02x} ff"]
    one.add(HALT)
    host = (["1 tx 0 1234"] if filled else []) + ["9 run 1"]
    one.check(run(tmp_path, one.words, host, one.slot + 8, pins))


def test_condition_nto(tmp_path):
    """TO is 0 at the start, 1 after a limit, 0 after a match. Bug: TO that is never cleared, or cleared by SET."""
    one = Listing()

    def expect(to: int) -> None:
        one.add(jmp("TO", one.pc + 2))
        one.skip(NOP) if to else one.add(NOP, "r0=0000")
        one.add(jmp("NTO", one.pc + 2))
        one.add(NOP, "r0=0000") if to else one.skip(NOP)

    expect(0)
    one.add(op("NOW", n=0), d=one.slot)
    one.add(WAIT(0, 0, to=1))
    expect(1)
    one.add(op("NOW", n=8), d=one.slot + 8)
    one.add(SET())
    expect(1)
    one.add(op("NOW", n=0), d=one.slot)
    one.add(WAIT(0, 1))
    expect(0)
    finish(one, tmp_path)


def test_put_get_and_time(tmp_path):
    """GET and PUT with every legal selector, NOW and ADV up to 4095, D modulo 65,536 (ISA 5.1, 5.3)."""
    one = Listing(thread=3, run_cycle=9, base=32)
    one.load(1, 0xFEDC)
    one.add(op("PUT", s=1, p=0), d=0xFEDC)
    one.add(op("ADV", n=0x123), d=0xFFFF)
    one.add(op("ADV", n=1), d=0)
    one.add(op("NOW", n=4095), d=one.slot + 4095)
    one.add(op("ADV", n=4095), d=one.d + 4095)
    one.add(get(2, "D"), f"r2={one.d:04x}")
    one.add(op("PUT", s=1, p=1))
    one.add(get(3, "OSR"), "r3=fedc")
    one.add(get(4, "ISR"), "r4=0000")
    one.add(get(5, "S"), "r5=0000")
    one.add(get(6, "ID"), "r6=0003")
    one.add(HALT)
    one.check(run(tmp_path, {32: one.words}, start({3: 32}), one.slot + 8))


@pytest.mark.parametrize("z", [0, 1])
def test_z_stays_in_all_other_instructions(tmp_path, z):
    """ISA section 5: Z changes only where the section says so, and DJNZ keeps it. Bug: Z taken from every result."""
    one = Listing()
    one.add(op("CMPI", d=7, i=1 - z))
    one.add(op("DJNZ", r=1, a=one.pc + 1), "r1=ffff")  # not 0
    show_z(one, z)
    one.add(op("LDI", d=1, i=1), "r1=0001")
    one.add(op("DJNZ", r=1, a=0), "r1=0000")
    show_z(one, z)
    one.add(op("JAL", r=2, a=one.pc + 1), f"r2={one.pc + 1:04x}")
    show_z(one, z)
    one.add(op("PUT", s=2, p=1))
    one.add(op("PUT", s=7, p=0), d=0)
    one.add(get(3, "D"), "r3=0000")
    show_z(one, z)
    one.add(get(3, "ID"), "r3=0000")
    one.add(op("ST", d=2, s=7, o=0))
    one.add(op("LD", d=3, s=7, o=1), "r3=0000")
    show_z(one, z)
    one.add(BIT)
    one.add(op("IN", l=0))
    one.add(PULL, faults=UNDER)
    one.add(PUSH)
    show_z(one, z)
    one.add(map_in(0, "ui1"))
    one.add(op("NOW", n=0), d=one.slot)
    one.add(op("ADV", n=12), d=one.d + 12)
    one.add(SET())
    one.add(WAIT(0, 1), end=one.slot + (4 if one.slot < one.d + 2 else 0))
    show_z(one, z)
    finish(one, tmp_path)


def test_djnz_counts_16_bits(tmp_path):
    """ISA 5.3: DJNZ jumps if r is not 0, all 16 bits. Bug: a test of the low byte or of bit 15 only."""
    one = Listing()
    for value in (0x0101, 0x8001, 0x1000, 0x0002):
        one.load(1, value)
        one.add(op("DJNZ", r=1, a=one.pc + 2), f"r1={value - 1:04x}")
        one.skip(HALT)
    one.load(1, 1)
    one.add(op("DJNZ", r=1, a=0), "r1=0000")
    finish(one, tmp_path)


# --- memory ---------------------------------------------------------------------------------------


def test_every_register_in_every_field(tmp_path):
    """ST, LD, PUT, DJNZ, JAL and JR with each of the eight registers, which all hold different values. Every record states the number
    of the register that is written. Bug: a register field with two bits, or one read from the wrong place."""
    one = Listing()
    values = [0x2103 + 0x0110 * i for i in range(8)]  # the low bytes 03, 13, ... 73 are the addresses
    for i, value in enumerate(values):
        one.load(i, value)
    for i in range(8):
        one.add(op("ST", d=i, s=(i + 3) % 8, o=2))
    for i in range(8):  # each register gets its own value back, from the word that the third one after it points to
        one.add(op("LD", d=i, s=(i + 3) % 8, o=2), f"r{i}={values[i]:04x}")
    for i in range(8):
        one.add(op("PUT", s=i, p=0), d=values[i])
    for i in range(8):
        one.add(op("DJNZ", r=i, a=one.pc + 2), f"r{i}={values[i] - 1:04x}")
        one.skip(HALT)
    for i in range(8):
        one.load(i, 0x5500 + one.pc + 4)
        one.add(op("JR", s=i))
        one.skip(HALT)
    for i in range(8):
        one.add(op("JAL", r=i, a=one.pc + 2), f"r{i}={one.pc + 1:04x}")
        one.skip(HALT)
    finish(one, tmp_path)


# (instruction, rd, rs or immediate, result, Z) as above, with values that no other register of the test holds.
FIELDS = [
    ("ADDI", 0x5A3D, 0x01, 0x5A3E, 0), ("ANDI", 0x5A3D, 0xFF, 0x003D, 0), ("LDIH", 0x5A3D, 0x77, 0x773D, None),
    ("CMPI", 0x005A, 0x5A, None, 1), ("TSTI", 0x0080, 0x80, None, 0),
    ("MOV", 0x5A3D, 0xC30F, 0xC30F, None), ("ADD", 0x5A3D, 0x0F01, 0x693E, 0), ("SUB", 0x5A3D, 0x0F01, 0x4B3C, 0), ("AND", 0x5A3D, 0xC30F, 0x420D, 0),
    ("OR", 0x5A3D, 0xC30F, 0xDB3F, 0), ("XOR", 0x5A3D, 0xC30F, 0x9932, 0), ("SHL", 0x5A3D, 0x430F, 0x861E, 0), ("SHR", 0x5A3D, 0xC30F, 0x6187, 0),
    ("SWAP", 0x5A3D, 0xC30F, 0x0FC3, None), ("CRC", 0x5A3D, 0xC30F, 0xEE11, None),
    ("CMP", 0x5A3D, 0x5A3D, None, 1), ("LTU", 0x0000, 0x0001, None, 1), ("LTU", 0xFFFE, 0xFFFF, None, 1),  # a wrong rd, a wrong rs
]  # fmt: skip


@pytest.mark.parametrize("name,first,second,result,z", FIELDS, ids=[f"{c[0]}-{c[1]:04x}" for c in FIELDS])
def test_every_register_in_compute(tmp_path, name, first, second, result, z):
    """The same for ISA 5.2: each register once as rd and, if the instruction has one, once as rs. The six or seven others hold small values
    that give another result or another Z. Bug: a field of one instruction that is one bit short."""
    one = Listing()
    rest = [0x2103 + 0x0110 * i for i in range(8)]
    for i, value in enumerate(rest):
        one.load(i, value)
    immediate = name in ("ADDI", "ANDI", "LDIH", "CMPI", "TSTI")
    for d in range(8):
        s = (d + 3) % 8
        one.load(d, first)
        if not immediate:
            one.load(s, second)
        one.add(op(name, d=d, i=second) if immediate else op(name, d=d, s=s), "-" if result is None else f"r{d}={result:04x}")
        if z is not None:
            one.add(jmp("NZ" if z else "Z", one.pc + 2))  # not taken if Z is right, and no register is written
            one.add(op("CMPI", d=0, i=0))
        one.load(d, rest[d])
        one.load(s, rest[s])
    finish(one, tmp_path)


@pytest.mark.parametrize("gap", [1, 2, 3])
@pytest.mark.parametrize("store_first", [False, True])
def test_load_and_store_of_two_threads_in_neighbouring_slots(tmp_path, store_first, gap):
    """LD and ST use the one data memory in their own slot x (ISA 5.3, ARCH 4.1), so they take effect in the order of their cycles,
    1 to 3 cycles apart. Bugs: an LD that reads at the end of x + 2 and returns a later word, an ST that others see too late."""
    first, second = Listing(0, 9, 0), Listing(gap, 9, 64)
    storing, loading = (first, second) if store_first else (second, first)
    for one in (first, second):
        one.load(1, 0x8421)
        one.add(op("ST", d=1, s=0, o=5) if one is first else NOP, "-" if one is first else "r0=0000")  # the old word
        one.load(1, 0xBEEF)
    storing.add(op("ST", d=1, s=0, o=5))
    loading.add(op("LD", d=2, s=0, o=5), f"r2={0xBEEF if store_first else 0x8421:04x}")
    for one in (first, second):
        one.add(HALT)
    trace = run(tmp_path, {0: first.words, 64: second.words}, start({0: 0, gap: 64}), 60)
    first.check(trace)
    second.check(trace)


def test_load_and_store(tmp_path):
    """The address is (rs + o) mod 256, words start as 0000, the next instruction sees the result, and the memory
    is shared by the threads. Bug: rd and rs exchanged in ST, an address above 255, a load that is late."""
    one, two = Listing(0, 9, 0), Listing(2, 9, 64)
    ld = lambda d, s, o: op("LD", d=d, s=s, o=o)  # noqa: E731
    st = lambda d, s, o: op("ST", d=d, s=s, o=o)  # noqa: E731
    one.load(1, 0x12F0)
    one.load(2, 0xCAFE)
    one.add(st(2, 1, 0))  # M[f0]
    one.add(st(1, 1, 31))  # M[0f]
    one.add(ld(3, 1, 0), "r3=cafe")
    one.add(op("ADDI", d=3, i=1), "r3=caff")
    one.add(ld(1, 0, 15), "r1=12f0")
    one.add(ld(1, 1, 31), "r1=12f0")
    one.add(ld(4, 0, 14), "r4=0000")
    one.add(HALT)
    for _ in range(6):
        two.add(NOP, "r0=0000")
    two.add(ld(5, 0, 15), "r5=12f0")  # in slot 38; thread 0 wrote it in slot 32
    two.add(HALT)
    trace = run(tmp_path, {0: one.words, 64: two.words}, start({0: 0, 2: 64}), 80)
    one.check(trace)
    two.check(trace)


@pytest.mark.parametrize("swap", [False, True])
def test_every_thread_has_its_own_state(tmp_path, swap):
    """ISA 2 and ARCH 4.3, V7: Z, TO, INLANE, and order, count and contents of ISR belong to one thread. All four write theirs in interleaved
    slots, then wait until the others have written too, and read them back. Each state is 0, 1, 1, 0 in the four threads in one
    run and 0, 0, 1, 1 in the other, so any two threads differ in one of them. Bug: one register for all threads."""
    listings = [Listing(t, 9, 64 * t) for t in range(4)]
    for t, one in enumerate(listings):
        a, b = (0, 1, 1, 0)[t], (0, 0, 1, 1)[t]
        a, b = (b, a) if swap else (a, b)
        bits = [t + 1 >> i & 1 for i in range(4)]
        # Lane 0 is ui0 = 1, lane 1 is ui1 = 0.
        one.add(map_in(1, "ui1"))
        one.add(op("LDI", d=1, i=5), "r1=0005")
        one.add(CFG("INLANE", a))
        one.add(CFG("ISR", shifter(8, msb=bool(b))))
        one.add(op("NOW", n=8), d=one.slot + 8)
        one.add(SET())
        begin = one.slot  # σ = D' of the WAIT: the level is there at once, or the limit of 5 cycles decides
        one.add(WAIT(1, b, to=1), d=begin + 5 * b, end=begin + (8 if b else 4))
        for bit in bits:
            one.add(op("IN", l=1 - bit))
        one.add(op("CMPI", d=0, i=1 - a))  # Z = a
        for _ in range(6):
            one.add(NOP, "r0=0000")
        for condition, true in (("Z", a), ("NZ", 1 - a), ("TO", b), ("NTO", 1 - b)):
            one.add(jmp(condition, one.pc + 2))
            one.skip(NOP) if true else one.add(NOP, "r0=0000")
        value = lambda bits: sum(x << (len(bits) - 1 - i if b else i) for i, x in enumerate(bits))  # noqa: B023, E731
        one.add(get(2, "ISR"), f"r2={value(bits):04x}")
        one.add(op("NOW", n=8), d=one.slot + 8)
        one.add(SET(take=True))  # shifts in lane INLANE = a, whose level is 1 - a
        one.add(get(2, "ISR"), f"r2={value([*bits, 1 - a]):04x}")
        one.add(HALT)
    trace = run(tmp_path, {one.base: one.words for one in listings}, start({t: 64 * t for t in range(4)}), 200, ["0 fd ff"])
    for one in listings:
        one.check(trace)


# --- shift registers and FIFOs --------------------------------------------------------------------


@pytest.mark.parametrize("msb", [False, True])
@pytest.mark.parametrize("bits", [1, 2, 7, 9, 15, 16])
def test_taking_bits(tmp_path, bits, msb):
    """ISA 4.4: thresholds from 1 to 16, both orders, auto-pull exactly when the register is empty and a bit is needed,
    then UNDER and a 1. Bugs: MSB first counted from bit 15 and not from the threshold, a pull that is too
    early, OSR changed by a shift, an empty register that gives 0."""
    words = [0xB38D, 0x4C72]
    one = Listing(run_cycle=9)
    one.add(CFG("OSR", shifter(bits, msb, auto=True)))
    level = lambda w, i: w >> (bits - 1 - i if msb else i) & 1  # noqa: E731
    for w in words:
        for i in range(bits):
            one.add(BIT)
            one.add(jmp("LB", one.pc + 2))
            one.skip(NOP) if level(w, i) else one.add(NOP, "r0=0000")
            one.add(get(1, "OSR"), f"r1={w:04x}")
    one.add(BIT, faults=UNDER)
    one.add(jmp("LB", one.pc + 2))
    one.skip(NOP)
    one.add(get(1, "OSR"), f"r1={words[1]:04x}")
    one.add(HALT)
    host = ["1 tx 0 b38d", "3 tx 0 4c72", "9 run 1"]
    trace = run(tmp_path, one.words, host, one.slot + 8)
    one.check(trace)


@pytest.mark.parametrize("msb", [False, True])
@pytest.mark.parametrize("bits", [1, 2, 7, 9, 15, 16])
def test_collecting_bits(tmp_path, bits, msb):
    """ISA 4.4: words are right-aligned in both orders, ISR is cleared with the first bit of a word and not before,
    auto-push writes with the last bit, a fifth word is lost and sets OVER. Bugs: a word left-aligned, old
    bits that stay, the word lost at the wrong moment."""
    # The snapshot has lane 0 = 0 and lane 3 = 1, so IN 0 and IN 3 give any bit.
    rng = random.Random(bits)
    one = Listing(run_cycle=9)
    one.add(map_in(3, "ui1"))
    one.add(CFG("ISR", shifter(bits, msb, auto=True)))
    one.add(op("NOW", n=8), d=one.slot + 8)
    one.add(SET())
    one.add(NOP, "r0=0000")
    pushed, isr = [], 0
    for n in range(5 if bits < 10 else 3):
        value = rng.randrange(1 << bits) | 1 << bits // 2
        order = [value >> (bits - 1 - i if msb else i) & 1 for i in range(bits)]
        for i, b in enumerate(order):
            isr = 0 if i == 0 else isr
            isr = isr << 1 | b if msb else isr | b << i
            full = i == bits - 1 and n == 4
            one.add(op("IN", l=3 if b else 0), faults=OVER if full else 0)
            if i in (0, bits - 1):
                one.add(get(1, "ISR"), f"r1={isr:04x}")
        one.add(jmp("LB", one.pc + 2))
        one.skip(NOP) if order[-1] else one.add(NOP, "r0=0000")
        pushed += [value] if n < 4 else []
    one.add(HALT)
    reads = [one.slot + 2 * i for i in range(len(pushed) + 1)]
    trace = run(tmp_path, one.words, [*GO, *(f"{c} rx 0" for c in reads)], reads[-1] + 4, ["0 fe ff"])
    one.check(trace)
    same(trace.H, [f"H {c} rx 0 {w:04x}" for c, w in zip(reads, [*pushed, 0])], f"{bits} bits, msb {msb}")


@pytest.mark.parametrize("high", range(4))
def test_every_input_lane(tmp_path, high):
    """ISA 4.2, 4.5, 5.3 and 5.4: IN, the `in` flag with INLANE and WAIT with each of the four lanes, while only one lane is 1. Bug: a lane number
    with one bit, two lanes exchanged, IN that uses INLANE."""
    one = Listing()
    one.load(3, 1)
    for lane, name in enumerate(("ui4", "uio2", "ui7", "uio1")):
        one.add(map_in(lane, name))
    one.add(CFG("INLANE", (high + 1) % 4))
    one.add(op("NOW", n=8), d=one.slot + 8)
    one.add(SET())
    one.add(NOP, "r0=0000")
    for lane in range(4):
        one.add(op("IN", l=lane))
    one.add(get(1, "ISR"), f"r1={1 << high:04x}")
    for lane in range(4):
        one.add(CFG("INLANE", lane))
        one.add(op("NOW", n=8), d=one.slot + 8)
        one.add(SET(take=True))
    one.add(get(1, "ISR"), f"r1={0x11 << high:04x}")
    for lane in range(4):  # a limit of 1 cycle, unless the lane is 1 in cycle D'
        one.add(op("NOW", n=0), d=one.slot)
        one.add(WAIT(lane, 1, to=3), d=one.d + (lane != high))
        one.add(jmp("TO", one.pc + 2))
        one.add(NOP, "r0=0000") if lane == high else one.skip(NOP)
    ui, uio = ((0x10, 0), (0, 0x04), (0x80, 0), (0, 0x02))[high]
    finish(one, tmp_path, pins=[f"0 {ui:02x} {uio:02x}"])


def test_push_pull_and_configuration_of_the_shifters(tmp_path):
    """PUSH at any time writes ISR and restarts the count; PULL replaces what is left, and an empty TX empties OSR and
    sets UNDER; without auto nothing is pulled or pushed; CFG OSR empties, CFG ISR restarts the count but
    keeps ISR; PUT OSR fills (ISA 4.4, 5.3, 5.4)."""
    one = Listing(run_cycle=11)
    one.add(PULL)
    one.add(get(1, "OSR"), "r1=00a5")
    one.add(BIT)  # 1
    one.add(PULL)  # drops 15 bits
    one.add(BIT)  # bit 0 of 0002
    one.add(jmp("NLB", one.pc + 2))
    one.skip(HALT)
    one.add(CFG("OSR", shifter(2)))  # empty now, and no auto-pull, though TX has a word
    one.add(jmp("OSN", 0))
    one.add(BIT, faults=UNDER)
    one.add(jmp("TXN", one.pc + 2))
    one.skip(HALT)
    one.add(PULL)  # 0001
    one.add(PULL, faults=UNDER)
    one.add(jmp("OSN", 0))
    one.add(get(1, "OSR"), "r1=0001")  # PULL from an empty TX leaves OSR
    one.add(op("PUT", s=1, p=1))
    one.add(BIT)
    one.add(BIT)
    one.add(jmp("OSN", 0))  # two bits, threshold 2
    one.add(CFG("ISR", shifter(3)))
    for word in ("IN", "IN"):
        one.add(op(word, l=0))  # S = 0
    one.add(CFG("INLANE", 0))
    one.add(op("NOW", n=8), d=one.slot + 8)
    one.add(SET())
    one.add(NOP, "r0=0000")
    one.add(op("IN", l=0))  # third bit, 1: ISR = 4, icnt = 0, and no auto-push
    one.add(get(1, "ISR"), "r1=0004")
    one.add(PUSH)
    one.add(op("IN", l=0))  # first bit of a new word
    one.add(get(1, "ISR"), "r1=0001")
    one.add(CFG("ISR", shifter(16, msb=True)))
    one.add(get(1, "ISR"), "r1=0001")
    one.add(op("IN", l=0))
    one.add(op("IN", l=0))
    one.add(get(1, "ISR"), "r1=0003")
    one.add(PUSH)
    one.add(op("IN", l=0))  # PUSH restarted the count
    one.add(get(1, "ISR"), "r1=0001")
    one.add(PUSH)
    one.add(PUSH)  # ISR is still there
    one.add(PUSH, faults=OVER)
    one.add(HALT)
    host = ["1 tx 0 00a5", "3 tx 0 0002", "5 tx 0 0001", "11 run 1"]
    reads = [one.slot + 2 * i for i in range(5)]
    trace = run(tmp_path, one.words, [*host, *(f"{c} rx 0" for c in reads)], reads[-1] + 4)
    one.check(trace)
    same(trace.H, [f"H {c} rx 0 {w:04x}" for c, w in zip(reads, [4, 3, 1, 1, 0])], "PUSH")


@pytest.mark.parametrize("way", ["PUSH", "IN"])
def test_a_lost_word_restarts_the_count(tmp_path, way):
    """ISA 4.4, step 3, and 5.3, PUSH: icnt := 0 also if RX is full and the word is lost. ISR itself stays until the next bit.
    Bug: the count goes back to 0 only if the word was written."""
    one = Listing()
    one.add(op("NOW", n=8), d=one.slot + 8)
    one.add(SET())
    one.add(NOP, "r0=0000")  # S[0] = 1 from here on
    for _ in range(4):
        one.add(PUSH)
    one.add(CFG("ISR", shifter(3, auto=way == "IN")))
    one.add(op("IN", l=0))
    one.add(op("IN", l=0))
    one.add(PUSH if way == "PUSH" else op("IN", l=0), faults=OVER)
    one.add(get(1, "ISR"), f"r1={3 if way == 'PUSH' else 7:04x}")
    one.add(op("IN", l=0))  # the first bit of a new word
    one.add(get(1, "ISR"), "r1=0001")
    finish(one, tmp_path)


@pytest.mark.parametrize("to", [0, 1])
@pytest.mark.parametrize("lb", [0, 1])
def test_lb_and_to_stay_in_all_other_instructions(tmp_path, lb, to):
    """ISA section 2: LB is the last bit that was shifted, TO belongs to the last WAIT. No other instruction changes them. Bug: LB
    taken from a word that PULL or PUT loads, LB or TO cleared by CFG, NOW, a timed event or arithmetic."""
    one = Listing(run_cycle=9)
    one.load(1, 0xFFFE | lb)  # the first bit is lb, LSB first
    one.load(2, 0x0001 ^ lb)  # and here it is the other one
    one.add(op("PUT", s=1, p=1))
    one.add(BIT)

    def show() -> None:
        for condition, true in (("LB", lb), ("TO", to)):
            one.add(jmp(condition, one.pc + 2))
            one.skip(NOP) if true else one.add(NOP, "r0=0000")

    one.add(op("NOW", n=0), d=one.slot)
    one.add(WAIT(0, 1, to=3 if to else 0))  # ui0 is 1; r3 is 0, a limit that wins at once
    show()
    one.add(PULL)
    show()
    one.add(PULL, faults=UNDER)
    show()
    for step in (op("PUT", s=2, p=1), CFG("OSR", shifter(4)), CFG("OSR", shifter(4, msb=True)), CFG("ISR", shifter(4)), CFG("INLANE", 1), map_in(2, "ui2"), PUSH):
        one.add(step)
        show()
    one.add(op("PUT", s=2, p=0), d=0x0001 ^ lb)
    show()
    for step, reg in ((get(4, "S"), "r4=000f"), (get(4, "OSR"), f"r4={0x0001 ^ lb:04x}"), (op("ADD", d=4, s=4), f"r4={2 * (0x0001 ^ lb):04x}"),
                      (op("SHL", d=4, s=2), f"r4={2 * (0x0001 ^ lb):04x}"), (op("SHR", d=4, s=2), "r4=0000"), (op("CRC", d=4, s=3), "r4=0000")):  # fmt: skip
        one.add(step, reg)
        show()
    one.add(op("CMPI", d=4, i=0))
    one.add(op("ST", d=2, s=3, o=0))
    one.add(op("LD", d=4, s=3, o=0), f"r4={0x0001 ^ lb:04x}")
    show()
    one.add(op("NOW", n=8), d=one.slot + 8)
    one.add(op("ADV", n=4), d=one.d + 4)
    one.add(SET())
    show()
    one.add(HALT)
    one.check(run(tmp_path, one.words, [f"1 tx 0 {0xFFFF ^ lb:04x}", "9 run 1"], one.slot + 8))


def test_peek_and_order_of_in_and_out(tmp_path):
    """ISA 4.2 and 4.4: `peek` leaves the bit, but pulls a word if there is none; with the `in` flag LB ends as the bit that went
    out; OVER of the flag and UNDER of the bit come in one record. Bug: LB from the wrong side, peek that uses the bit."""
    one = Listing(run_cycle=9)
    one.add(CFG("OSR", shifter(2, auto=True)))
    one.add(CFG("ISR", shifter(1, auto=True)))
    one.add(map_out(0, "uo0"))
    one.add(op("LDI", d=5, i=16), "r5=0010")
    one.add(op("NOW", n=8), d=one.slot + 8)
    changes = []
    # Word 0002, LSB first: 0, then 1. Every OUT also shifts in S[0]: 0 for the first one, then ui0 = 1.
    for n, (word, level, faults) in enumerate([
        (OUT("d---", "", take=True, peek=True), 0, 0), (OUT("n---", "A", take=True), 1, 0), (OUT("d---", "A", take=True, peek=True), 1, 0),
        (OUT("n---", "A", take=True), 0, 0), (OUT("n---", "A", take=True), 0, UNDER | OVER), (OUT("d---", "A"), 1, UNDER),
    ]):  # fmt: skip
        due = one.d + (16 if n else 0)
        changes.append((due, {"uo0": level}))
        slot = one.slot
        end = next(c for c in range(slot, slot + 40, 4) if c >= due - 5)
        one.add(word, d=due, end=end, faults=faults)
        bit = level if "dndnnd"[n] == "d" else 1 - level
        one.add(jmp("LB", one.pc + 2))
        one.skip(NOP) if bit else one.add(NOP, "r0=0000")
    one.add(HALT)
    reads = [one.slot + 2 * i for i in range(5)]
    trace = run(tmp_path, one.words, ["1 tx 0 0002", "9 run 1", *(f"{c} rx 0" for c in reads)], reads[-1] + 4)
    one.check(trace)
    same(trace.P, pin_records(changes), "peek")
    # JMP makes every OUT start in ε + 8 or later, so the flag sees the snapshot of the OUT before.
    same(trace.H, [f"H {c} rx 0 {w:04x}" for c, w in zip(reads, [0, 1, 1, 1, 0])], "in flag")


def test_a_peek_writes_lb(tmp_path):
    """ISA 4.4: step 4, LB := the bit, holds for a `peek` as well; only the count stays. LB is `old` from a BIT, the next bit is `new`.
    There is no `in` flag, which would write LB too. Bug: a peek that leaves LB alone, or one that uses the bit."""
    one = Listing()
    for old, new in itertools.product((0, 1), repeat=2):
        value = old | new << 1 | (1 - new) << 2
        one.add(op("LDI", d=1, i=value), f"r1={value:04x}")
        one.add(op("PUT", s=1, p=1))
        one.add(BIT)
        one.add(op("NOW", n=8), d=one.slot + 8)
        one.add(OUT(peek=True))
        for bit in (new, new, 1 - new):  # after the peek, after a BIT that takes the same bit, after the next BIT
            for condition, true in (("LB", bit), ("NLB", 1 - bit)):
                one.add(jmp(condition, one.pc + 2))
                one.skip(NOP) if true else one.add(NOP, "r0=0000")
            one.add(BIT)
    finish(one, tmp_path)


# --- pins and owners ------------------------------------------------------------------------------


def test_every_lane_code_on_both_kinds_of_pin(tmp_path):
    """The table of ISA 4.2 and ARCH 5.2: a released uio pin keeps its value and drops its enable, a released uo pin is 1,
    toggle leaves a released lane alone, LSn starts as 1 on uo and as released on uio. The levels are written
    out as uo, uio value and uio enable. Bug: a release that drives a 1, a toggle from the wrong level."""
    one = Listing()
    # Lane 0: uo0. Lane 1: uio1. Lane 2: uio2. Lane 3: uo3.
    for lane, name in enumerate(("uo0", "uio1", "uio2", "uo3")):
        one.add(map_out(lane, name))
    one.load(5, 16)
    one.add(CFG("OSR", shifter(16)))
    one.add(op("LDI", d=1, i=0b0110), "r1=0006")
    one.add(op("PUT", s=1, p=1))  # bits 0, 1, 1, 0, 0 ...
    one.add(op("NOW", n=24), d=one.slot + 24)
    steps = [
        (SET("tt--", "A"), "fe 00 00"),  # uo0 from 1 to 0; uio1 is released and stays so
        (SET("t11-", "A"), "ff 06 06"),
        (SET("-tt0", "A"), "f7 00 06"),
        (SET("z1z1", "A"), "ff 02 02"),
        (SET("tt-t", "A"), "f7 00 02"),  # uo0 was released: it stays released, at 1
        (SET("--1-", "A"), "f7 04 06"),
        (SET("--zz", "A"), "ff 04 02"),  # uio2 keeps its value 1
        (OUT("do0-", "A"), "fe 00 06"),  # data 0
        (OUT("no10", "A"), "f6 04 04"),  # data 1: o releases
        (OUT("ooz1", "A"), "ff 04 00"),  # data 1
        (OUT("nd-z", "A"), None),  # data 0: uo0 = 1 already, uio1 = 0 driven
        (OUT("on-0", "A"), "f6 06 02"),  # data 0
        (SET("tt--", "A"), "f7 04 02"),  # toggles what OUT left behind
        (SET("----", "A"), None),
    ]
    expected = []
    for word, levels in steps:
        due = one.d + 16
        one.add(word, d=due, end=max(one.slot, due - 4 if (due - 4) % 4 == 0 else due - 5 + (one.thread - due + 5) % 4))
        if word == OUT("nd-z", "A"):
            levels = "ff 04 02"
        if levels:
            expected.append(f"P {due} {levels}")
    trace = finish(one, tmp_path)
    same(trace.P, expected, "lane codes")


@pytest.mark.parametrize("names", [("uio0", "uio3", "uio5", "uio6"), ("uo1", "uo2", "uo3", "uo7"), ("uio7", "uo6", "uo4", "uio4")], ids=["uio", "uo", "both"])
def test_every_code_on_every_lane(tmp_path, names):
    """The table of ISA 4.2: all codes of SET with m = 0 and 1 and of OUT, on all four lanes, with data bits 0 and 1, in a seeded mixed order, so
    that every code follows many levels. Bugs: a code that is wrong on one lane only, two lanes exchanged, `o` or `n` with the wrong bit."""
    rng = random.Random(77)
    one, changes = Listing(), []
    for lane, name in enumerate(names):
        one.add(map_out(lane, name))
    one.add(op("LDI", d=5, i=16), "r5=0010")
    level = [1 if name.startswith("uo") else "z" for name in names]  # LSn after the claim
    one.add(op("NOW", n=16), d=one.slot + 16)
    for n in range(108):
        if n % 3 == 2:
            data = rng.randrange(2)
            one.add(op("LDI", d=1, i=data), f"r1={data:04x}")
            one.add(op("PUT", s=1, p=1))  # the next bit is `data`
            lanes = "".join(rng.choice("-dno") for _ in range(2)) + "".join(rng.choice("-01z") for _ in range(2))
            word = OUT(lanes, "A")
        else:
            data = 0
            lanes = "".join(rng.choice("-01t" if n % 3 else "-01z") for _ in range(4))
            word = SET(lanes, "A")
        given = {}
        for lane, code in enumerate(lanes):
            if code != "-":
                toggled = {0: 1, 1: 0, "z": "z"}[level[lane]]
                level[lane] = {"0": 0, "1": 1, "z": "z", "t": toggled, "d": data, "n": 1 - data, "o": "z" if data else 0}[code]
                given[names[lane]] = level[lane]
        due = one.d + 16
        one.add(word, d=due, end=max(one.slot, due - 4))  # D' mod 4 = 0: the slot in D' - 4
        changes.append((due, given))
    same(finish(one, tmp_path).P, pin_records(changes), f"codes on {names}")


def test_who_may_drive_a_pin(tmp_path):
    """ISA 5.4, ARCH 5.4: the first claim wins, a refused one changes nothing and sets PIN, uo5 is never free, a pin that was
    once claimed stays claimed when its lane moves on or is unmapped, and the lower lane wins on one pin.
    Bug: a refused claim that unmaps the lane, a claim that is given back, uo5 that moves."""
    first, second = Listing(0, 9, 0), Listing(1, 9, 64)
    first.add(map_out(0, "uo0"))
    second.add(map_out(0, "uo0"), faults=PIN)  # one cycle later
    first.add(map_out(0, "uo5"), faults=PIN)  # lane 0 stays on uo0
    second.add(map_out(1, "uio0"))
    first.add(map_out(1, "uio0"), faults=PIN)
    second.add(map_out(0, "uo1"))
    first.add(op("NOW", n=8), d=first.slot + 8)
    a = first.d
    second.add(op("NOW", n=40), d=second.slot + 40)
    first.add(SET("00--"))  # lane 1 has no pin
    second.add(SET("01--"), end=second.d - 4)
    changes = [(a, {"uo0": 0}), (second.d, {"uo1": 0, "uio0": 1})]
    first.add(map_out(0, "uo2"))
    first.add(CFG("OUT3", 0x00))  # unmap, whatever [3:0] says
    first.add(map_out(2, "uo2"))
    first.add(op("NOW", n=8), d=first.slot + 8)
    first.add(SET("1-0-"))  # lanes 0 and 2 on uo2: the lower one wins, uo2 stays 1
    first.add(op("NOW", n=8), d=first.slot + 8)
    first.add(SET("0-1-"))
    changes.append((first.d, {"uo2": 0}))
    first.add(CFG("OUT2", 0x05))  # unmapped: no PIN though it says uo5
    first.add(CFG("OUT0", 0x02))
    first.add(op("NOW", n=8), d=first.slot + 8)
    first.add(SET("1-1-"))  # nothing is mapped
    first.add(map_out(3, "uo0"))  # still ours
    first.add(op("NOW", n=8), d=first.slot + 8)
    first.add(SET("---t"))  # mapping set LS3 to 1, the pin itself was still 0: toggle drives 0
    first.add(op("NOW", n=8), d=first.slot + 8)
    first.add(SET("---t"))
    changes.append((first.d, {"uo0": 1}))
    for _ in range(25):
        second.add(NOP, "r0=0000")
    second.add(map_out(2, "uo2"), faults=PIN)
    first.add(HALT)
    second.add(HALT)
    trace = run(tmp_path, {0: first.words, 64: second.words}, start({0: 0, 1: 64}), 260)
    first.check(trace)
    second.check(trace)
    same(trace.P, pin_records(changes), "pin owners")


def test_level_of_a_lane_after_another_claim(tmp_path):
    """ISA 5.4: a refused claim changes nothing, so LSn is still the level that the lane gave last, and a toggle inverts it. A claim that
    is accepted sets LSn to 1, also for the pin that the lane has already. Bugs: LSn set by a refused claim, or kept by a new one."""
    one, changes = Listing(), []

    def event(lanes: str, level: int | None = None) -> None:
        one.add(op("NOW", n=8), d=one.slot + 8)
        one.add(SET(lanes))
        if level is not None:
            changes.append((one.d, {"uo0": level}))

    one.add(map_out(0, "uo0"))
    event("0---", 0)
    one.add(map_out(0, "uo5"), faults=PIN)
    event("t---", 1)
    event("t---", 0)
    one.add(map_out(0, "uo0"))  # LS0 = 1, while the pin is still 0
    event("t---")  # drives 0
    event("t---", 1)
    same(finish(one, tmp_path).P, pin_records(changes), "toggles after CFG OUT0")


def test_a_new_mapping_does_not_move_an_action_under_way(tmp_path):
    """ISA 4.2 and 5.4: the instruction changes the pins of its lanes, and CFG OUTn after it does not touch the pin. All three
    waiting times between them. Bug: the pin looked up in cycle D'."""
    one, changes = Listing(), []
    for ahead, (old, new) in zip((3, 4, 5), (("uo0", "uo1"), ("uo2", "uo3"), ("uo6", "uo7"))):
        one.add(map_out(0, old))
        one.add(op("NOW", n=4 + ahead), d=one.slot + 4 + ahead)
        one.add(SET("0---"))
        one.add(map_out(0, new))
        changes.append((one.d, {old: 0}))
    same(finish(one, tmp_path).P, pin_records(changes), "CFG OUT0 directly after SET")


def test_own_and_foreign_outputs_can_be_read(tmp_path):
    """ARCH "Trace", "Pins": a uio pin that the chip drives has the chip's level, in the same cycle, whatever the outside says; a
    released one has the level from outside. Bug: inputs taken from the pins file alone, one cycle of delay."""
    one = Listing()
    one.add(map_out(0, "uio6"))
    one.add(map_in(1, "uio6"))
    levels = []
    for lane, outside in (("0---", 0), ("1---", 1), ("z---", 0), ("0---", 0)):
        one.add(op("NOW", n=8), d=one.slot + 8)
        due = one.d
        one.add(SET(lane))
        one.add(NOP, "r0=0000")
        level = {"0---": 0, "1---": 1, "z---": outside}[lane]
        one.add(get(1, "S"), f"r1={level << 1 | 0b1101:04x}")  # the other lanes are on ui0, which is 1
        levels.append((due, outside))
    # The outside is always the opposite of what the chip drives.
    pins = ["0 ff ff", f"{levels[1][0]} ff bf", f"{levels[3][0]} ff ff"]
    finish(one, tmp_path, pins=pins)


# --- words without a meaning ----------------------------------------------------------------------


def is_illegal(word: int) -> bool:
    """ISA sections 3, 5.3 and 5.4, read from the table: the rows, and the selectors and registers without a name."""
    top, low = word >> 12, word & 0xFFF
    if top == 2:
        return word & 7 != 0
    if top == 3:
        return low >> 8 > 10
    if top == 6:
        return low >> 8 > 11 or word & 3 != 0
    if top == 7:
        kind = low >> 8
        if kind < 4:  # GET
            return word & 0x78 != 0 or word & 7 > 4
        if kind < 8:  # PUT
            return word & 0x78 != 0 or word & 7 > 1
        if kind in (8, 9, 10, 13):  # PULL, PUSH, BIT, HALT
            return word & 0xFF != 0
        if kind == 11:  # IN
            return word & 0x3F != 0
        if kind == 12:  # JR
            return word & 0x1F != 0
        return True
    return top > 13


def first_records(folder: Path, words: list[int]) -> dict[int, str]:
    """Runs each word (at most 256) as the first instruction of a freshly started thread, four at a time.
    Returns {index of the word: its record} for those that left one. What the threads do after it is not looked at."""
    host, slots = [], []
    for block in range(0, len(words), 4):
        k = 11 + block // 4 * 20
        host += [f"{k + 2 * t} entry {t} {(block + t) % 256:02x}" for t in range(4) if block + t < len(words)]
        host += [f"{k + 8} run f", f"{k + 16} run 0"]
        slots.append(k + 8)
    trace = run(folder, words, host, slots[-1] + 12)
    by_slot = {(int(line.split()[1]), int(line.split()[3])): line for line in trace.I}
    found = {}
    for i in range(len(words)):
        line = by_slot.get((started(i % 4, slots[i // 4]), i % 4))
        if line:
            found[i] = line
    return found


ILLEGAL = [w for w in range(0x10000) if is_illegal(w)]


@pytest.mark.parametrize("group", [2, 3, 6, 7, 14, 15])
def test_illegal_words(tmp_path, group):
    """ISA 3 and 5.3, P8: every word that matches no row, and every selector without a name, sets ILL and halts the thread. All
    of them are tried, each as the first instruction of a freshly started thread, four threads at a time.
    The halt is seen twice: the trace has no record but the expected ones, though each thread has at least one more slot before
    STAT is read and two before it is stopped, and the words behind it are illegal too, so they would leave a record at once. And STAT has
    bit 5. No register write, no new D, no other fault, empty FIFOs and no pin change are expected as well.
    Bugs: a decoder that ignores bits that must be 0, one that sets ILL and goes on, one that halts without ILL."""
    words = [w for w in ILLEGAL if w >> 12 == group]
    for at in range(0, len(words), 256):
        part = words[at : at + 256]
        host, records, stats = [], [], []
        for block in range(0, len(part), 4):
            k = 1 + block * 8  # 32 cycles for each four words
            here = list(enumerate(part[block : block + 4]))
            host += [f"{k + 2 * t} entry {t} {block + t:02x}" for t, _ in here]
            host.append(f"{k + 8} run {(1 << len(here)) - 1:x}")
            for t, word in here:
                slot = started(t, k + 8)  # k + 11 to k + 14
                assert slot + 4 < k + 20 + 2 * t and slot + 8 < k + 28, "bad test: too few slots to see that the thread goes on"
                records.append((slot, f"I {slot} {slot} {t} {block + t:02x} {word:04x} - 0000 {ILL:02x}"))
                host.append(f"{k + 20 + 2 * t} stat {t}")
                # RUN stays 1, bit 5 is `halted`, TX and RX are empty (ARCH section 7).
                stats.append(f"H {k + 20 + 2 * t} stat {t} {0x60 | ILL:04x}")
            host.append(f"{k + 28} run 0")
        trace = run(tmp_path, part, host, k + 32)
        about = f"illegal words {part[0]:04x} to {part[-1]:04x}"
        same(trace.I, [line for _, line in sorted(records)], about)
        same(trace.H, stats, about)
        same(trace.P, [], about)


def test_legal_words_are_not_illegal(tmp_path):
    """The other side: all 2,816 words of the CFG registers 0 to 10, a seeded sample of 1,024 legal words and one of 256 from
    the groups 6 and 7. Only ILL is judged here. That the unnamed bits of CFG have no effect is the subject of
    test_unnamed_bits_of_cfg_have_no_effect. Bug: a decoder that is too strict. Timed instructions may still be
    waiting, the others must have a record."""
    rng = random.Random(21)
    legal = [w for w in range(0x10000) if not is_illegal(w)]
    words = [*range(0x3000, 0x3B00), *rng.sample(legal, 1024), *rng.sample([w for w in legal if w >> 12 in (6, 7)], 256)]
    for at in range(0, len(words), 256):
        part = words[at : at + 256]
        found = first_records(tmp_path, part)
        for i, word in enumerate(part):
            assert i in found or word >> 12 < 3, f"word {word:04x} is legal and cannot wait: expected a record, got none"
            line = found.get(i, "- - - - - - - - 00")
            assert not int(line.split()[8], 16) & ILL, f"word {word:04x} is legal: expected no ILL, got {line!r}"


@pytest.mark.parametrize("level", [0, 1])
@pytest.mark.parametrize("auto", [False, True])
@pytest.mark.parametrize("msb", [False, True])
def test_unnamed_bits_of_cfg_have_no_effect(tmp_path, msb, auto, level):
    """ISA 5.4: "Unnamed bits must be written as 0 and are ignored". They are [7:5] of OUTn, [7:4] of INn, [7:6] of OSR and ISR and
    [7:2] of INLANE. Each bit is set alone, then all together, and the named bits must work as without them. Bugs: auto read as
    `i >> 5 != 0` or `i >> 5 == 1`, MSB first as `i >> 4 != 0`, a lane that is mapped by `i >> 4 != 0`, a pin number or INLANE
    stored with more bits than it has."""
    # ui2 and uio4 have `level`, ui1 and ui3 the other one. The pin with the same [2:0] on the other port always has the
    # opposite level, so that a pin number with a wrong bit 3 is seen.
    ui, other = 0x04 if level else 0xFB, 1 - level
    # INLANE is 2 and 1: lane 0 has the level of lane 2, so only with 1 is a wrong 0 seen.
    for junk, inlane in itertools.product((0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0xFC), (2, 1)):
        one = Listing(run_cycle=9)
        for lane, name in enumerate(("ui2", "ui1", "uio4", "ui3")):
            one.add(map_in(lane, name) | junk & 0xF0)
        one.add(CFG("INLANE", inlane | junk))
        one.add(CFG("ISR", shifter(3, msb, auto) | junk & 0xC0))
        one.add(CFG("OSR", shifter(5, msb, auto) | junk & 0xC0))
        one.add(CFG("OUT0", 0x00 | junk & 0xE0))  # [4] = 0: not mapped, so SET does not move uo0
        one.add(map_out(1, "uio7") | junk & 0xE0)
        one.add(CFG("OUT2", 0x05 | junk & 0xE0))  # [4] = 0: no claim of uo5, so no PIN
        one.add(map_out(3, "uo6") | junk & 0xE0)
        one.add(op("NOW", n=8), d=one.slot + 8)
        one.add(SET("0000"))
        moved = one.d
        one.add(NOP, "r0=0000")
        one.add(get(1, "S"), f"r1={0b0101 if level else 0b1010:04x}")
        # The flag takes lane 2 = level or lane 1 = the other one, IN takes lane 1, twice: three bits, a whole word.
        flag = level if inlane == 2 else other
        one.add(op("NOW", n=8), d=one.slot + 8)
        one.add(SET(take=True))
        one.add(op("IN", l=1))
        one.add(op("IN", l=1))
        word = flag << 2 | other << 1 | other if msb else flag | other << 1 | other << 2
        one.add(get(1, "ISR"), f"r1={word:04x}")
        one.add(op("IN", l=1))  # the first bit of the next word
        one.add(get(1, "ISR"), f"r1={other:04x}")
        # OSR gets ffe1. Its five low bits are 1, 0, 0, 0, 0 with LSB first and 0, 0, 0, 0, 1 with MSB first.
        if not auto:
            one.add(BIT, faults=UNDER)  # TX has two words, but nothing pulls them
            one.add(PULL)
        for i in range(5):
            one.add(BIT)
            one.add(jmp("LB", one.pc + 2))
            one.skip(NOP) if i == (4 if msb else 0) else one.add(NOP, "r0=0000")
        one.add(jmp("OSN", 0))  # not taken: the threshold is 5
        one.add(BIT, faults=0 if auto else UNDER)
        one.add(get(1, "OSR"), f"r1={0x7C1E if auto else 0xFFE1:04x}")
        one.add(HALT)
        end = one.slot
        host = ["1 tx 0 ffe1", "3 tx 0 7c1e", "9 run 1", f"{end} stat 0", f"{end + 2} rx 0", f"{end + 4} rx 0"]
        trace = run(tmp_path, one.words, host, end + 8, [f"0 {ui:02x} {ui ^ 0xFF:02x}"])
        about = f"unnamed bits {junk:02x}, INLANE {inlane}, msb {msb}, auto {auto}, level {level}"
        same(trace.I, one.records, about)
        same(trace.P, pin_records([(moved, {"uio7": 0, "uo6": 0})]), about)
        # RUN and halted; with auto one word in RX and none in TX, without it one word left in TX, and UNDER.
        stat = 0x60 | 1 << 10 if auto else 0x60 | 1 << 7 | UNDER
        same(trace.H, [f"H {end} stat 0 {stat:04x}", f"H {end + 2} rx 0 {word if auto else 0:04x}", f"H {end + 4} rx 0 0000"], about)


def test_a_halted_thread_stays_halted(tmp_path):
    """HALT and an illegal word stop only their own thread, and the pins stay (ISA 5.3). Bug: a halt that releases the
    pins or stops the others."""
    one, two = Listing(0, 9, 0), Listing(1, 9, 64)
    one.add(map_out(0, "uio0"))
    one.add(op("NOW", n=9), d=one.slot + 9)
    one.add(SET("1---"))
    one.add(0xFFFF, faults=ILL)  # the action is still under way: the pin changes 5 cycles after ε
    for _ in range(12):
        two.add(NOP, "r0=0000")
    two.add(HALT)
    trace = run(tmp_path, {0: one.words, 64: two.words}, start({0: 0, 1: 64}), 100)
    one.check(trace)
    two.check(trace)
    same(trace.P, pin_records([(one.d, {"uio0": 1})]), "pin of a halted thread")
