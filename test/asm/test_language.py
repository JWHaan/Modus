"""W3: the assembly language of spec/isa.md section 6, its outputs, and what it must refuse, with the line number.

What section 7 refuses (timing, control flow) is W4's part. Every program with `.thread` that must be accepted here
keeps the rules of section 7 too, so these tests stay right when the timing checker exists.
"""
from __future__ import annotations

import hashlib
import json
import re

import pytest

from factory.testing import candidate_root

# --- the listings of the specification ---------------------------------------------------------------

LISTINGS = {"8.1": 40, "8.2": 23, "8.3": 23, "8.4": 72, "8.5": 25}  # section: number of words in its title


def listing(section: str) -> tuple[list[str], list[int]]:
    """Source and words of a listing. Columns: address, word, then the source from column 9 on."""
    text = (candidate_root() / "spec/isa.md").read_text()
    block = re.search(rf"^### {re.escape(section)} .*?^```text\n(.*?)^```", text, re.M | re.S)[1]
    source, words = [], []
    for line in block.splitlines():
        if match := re.match(r"([0-9a-f]{2}) ([0-9a-f]{4})", line):
            assert int(match[1], 16) == len(words), f"section {section}: address {match[1]} is out of order"
            words.append(int(match[2], 16))
        source.append(line[9:])
    assert len(words) == LISTINGS[section], f"section {section}: expected {LISTINGS[section]} words, read {len(words)}"
    return source, words


@pytest.mark.parametrize("section", LISTINGS)
def test_reference_programs(asm, section):
    """Bugs: a construct that real programs use is missing; labels are off after LDW, which has two words."""
    source, words = listing(section)
    actual = asm.build(source).words
    wrong = [f"{i:02x}: expected {e:04x}, got {a:04x}" for i, (e, a) in enumerate(zip(words, actual)) if e != a]
    assert actual == words, f"section {section}: expected {len(words)} words, got {len(actual)}; {wrong[:8]}"


# --- one statement, right and wrong ------------------------------------------------------------------

# (good statement, its words, bad statement). The two differ in one point, so a tool that refuses too much fails as
# well. The words follow from the encodings in section 3. The reason for the refusal is the name of the group.
PAIRS = {
    "value out of range": [
        ("LDI r1, 255", [0x42FF], "LDI r1, 256"),
        ("LDI r1, 0", [0x4200], "LDI r1, -1"),
        ("LDIH r1, 255", [0x43FF], "LDIH r1, 256"),
        ("LDIH r1, 0", [0x4300], "LDIH r1, -1"),
        ("CMPI r1, 255", [0x53FF], "CMPI r1, 256"),
        ("CMPI r1, 0", [0x5300], "CMPI r1, -1"),
        ("ANDI r1, 255", [0xD2FF], "ANDI r1, 256"),
        ("ANDI r1, 0", [0xD200], "ANDI r1, -1"),
        ("TSTI r1, 255", [0xD3FF], "TSTI r1, 256"),
        ("TSTI r1, 0", [0xD300], "TSTI r1, -1"),
        ("ADDI r1, 127", [0x527F], "ADDI r1, 128"),
        ("ADDI r1, -128", [0x5280], "ADDI r1, -129"),
        ("ADDI r1, -1", [0x52FF], "ADDI r1, 255"),
        ("NOW 4095", [0xBFFF], "NOW 4096"),
        ("NOW 0", [0xB000], "NOW -1"),
        ("ADV 4095", [0xCFFF], "ADV 4096"),
        ("ADV 0", [0xC000], "ADV -1"),
        ("LD r1, r2, 31", [0xA15F], "LD r1, r2, 32"),
        ("LD r1, r2, 0", [0xA140], "LD r1, r2, -1"),
        ("ST r1, r2, 31", [0xA95F], "ST r1, r2, 32"),
        ("ST r1, r2, 0", [0xA940], "ST r1, r2, -1"),
        (".word 65535", [0xFFFF], ".word 65536"),
        (".word 0", [0x0000], ".word -1"),
        ("CFG OSR, 16", [0x380F], "CFG OSR, 17"),
        ("CFG OSR, 1", [0x3800], "CFG OSR, 0"),
        ("CFG ISR, 16", [0x390F], "CFG ISR, 17"),
        ("CFG ISR, 1", [0x3900], "CFG ISR, 0"),
        ("CFG OUT0, uo7", [0x3017], "CFG OUT0, uo8"),
        ("CFG OUT3, uio7", [0x331F], "CFG OUT3, uio8"),
        ("CFG IN0, ui7", [0x3407], "CFG IN0, ui8"),
        ("CFG IN0, uio7", [0x340F], "CFG IN0, uio8"),
        ("CFG OUT3, uo0", [0x3310], "CFG OUT4, uo0"),
        ("CFG IN3, ui0", [0x3700], "CFG IN4, ui0"),
        ("CFG INLANE, L3", [0x3A03], "CFG INLANE, L4"),
        ("CFG OUT0, uo3", [0x3013], "CFG OUT0, ui3"),  # section 5.4: an output lane has uo or uio
        ("CFG IN0, ui3", [0x3403], "CFG IN0, uo3"),  # and an input lane ui or uio
        ("MOV r7, r0", [0x60E0], "MOV r8, r0"),
        ("MOV r0, r7", [0x601C], "MOV r0, r8"),
        ("IN L3", [0x7BC0], "IN L4"),
        ("JMP P3, here", [0x8D00], "JMP P4, here"),
        # Wrapped arithmetic would bring these back into the range: 32, 64 and 128 bits.
        ("LDI r0, 5", [0x4005], "LDI r0, 65536*65536+5"),
        ("LDI r0, 5", [0x4005], "LDI r0, 18446744073709551621"),
        ("LDI r0, 1", [0x4001], "LDI r0, 9223372036854775807*9223372036854775807"),
        ("LDI r0, 5", [0x4005], "LDI r0, 340282366920938463463374607431768211461"),
    ],
    "unknown name": [
        ("LDI r0, K", [0x4007], "LDI r0, Q"),
        ("LDI r0, K", [0x4007], "LDI r0, k"),  # constants are case-sensitive
        ("JMP here", [0x8000], "JMP there"),
        ("JMP here", [0x8000], "JMP Here"),  # and so are labels
        ("DJNZ r1, here", [0x9100], "DJNZ r1, there"),
        ("JAL r1, here", [0x9900], "JAL r1, there"),
        ("JMP NZ, here", [0x8200], "JMP NX, here"),
        ("SET TX=1", [0x0080], "SET TY=1"),
        ("WAIT TX=1", [0x2400], "WAIT TY=1"),
        ("IN TX", [0x7B00], "IN TY"),
        ("CFG INLANE, CLK", [0x3A02], "CFG INLANE, CLX"),
        (".lane TY L3", [], ".lane TY L4"),
        (".lane TY CLK", [], ".lane TY CLX"),
        ("NOP", [0x6000], "NOPE"),
        (".word 1", [0x0001], ".wort 1"),
        ("CFG OSR, 8", [0x3807], "CFG OSS, 8"),
        ("GET r1, ID", [0x7084], "GET r1, T"),
        ("PUT OSR, r1", [0x7481], "PUT ISR, r1"),  # section 5.3: only D and OSR can be written
        ("PUT D, r1", [0x7480], "PUT S, r1"),
        (".equ Y K+1", [], ".equ Y Y+1"),  # must be defined on an earlier line
    ],
    "repeated name": [
        ("there: NOP", [0x6000], "here: NOP"),
        (".equ k 8", [], ".equ K 8"),
        (".lane TY L1", [], ".lane TX L1"),
        (".lane TY L1", [], ".lane tx L1"),  # lane names may be written in either case
    ],
    "lanes, steps and flags": [
        ("SET TX=z, CLK=1", [0x00C8], "SET TX=z, CLK=t"),
        ("SET TX=t, CLK=0", [0x08C4], "SET TX=t, CLK=z"),
        ("SET TX=0", [0x0040], "SET TX=d"),
        ("SET TX=0", [0x0040], "SET TX=n"),
        ("SET TX=0", [0x0040], "SET TX=o"),
        ("SET CLK=0", [0x0004], "SET CLK=d"),
        ("OUT TX=d", [0x1840], "OUT TX=0"),
        ("OUT TX=d", [0x1840], "OUT TX=1"),
        ("OUT TX=d", [0x1840], "OUT TX=t"),
        ("OUT TX=o", [0x18C0], "OUT TX=z"),  # section 4.2: lanes 0 and 1 have no plain release
        ("OUT L1=n", [0x1820], "OUT L1=0"),
        ("OUT L1=n", [0x1820], "OUT L1=1"),
        ("OUT L1=n", [0x1820], "OUT L1=t"),
        ("OUT L1=o", [0x1830], "OUT L1=z"),
        ("OUT CLK=1", [0x1808], "OUT CLK=d"),
        ("OUT CLK=1", [0x1808], "OUT CLK=n"),
        ("OUT CLK=z", [0x180C], "OUT CLK=o"),
        ("OUT CLK=z", [0x180C], "OUT CLK=t"),
        ("OUT L3=1", [0x1802], "OUT L3=d"),
        ("OUT L3=0", [0x1801], "OUT L3=n"),
        ("OUT L3=z", [0x1803], "OUT L3=o"),
        ("OUT L3=z", [0x1803], "OUT L3=t"),
        ("OUT TX=d, peek", [0x1040], "SET TX=1, peek"),
        ("SET TX=1, +A", [0x0180], "SET TX=1, +A, +B"),
        ("OUT TX=d, +B", [0x1A40], "OUT TX=d, +B, +C"),
        ("WAIT TX=1, +C", [0x2700], "WAIT TX=1, +C, +A"),
        ("SET +A", [0x0100], "SET +A, +A"),
        ("SET +C", [0x0300], "SET +D"),
        ("SET TX=1, CLK=0", [0x0084], "SET TX=1, TX=0"),
        ("SET TX=1, CLK=1", [0x0088], "SET TX=1, TX=1"),
        ("SET TX=1, L1=1", [0x00A0], "SET TX=1, L0=1"),  # the same lane under two names
        ("OUT TX=d, L1=n", [0x1860], "OUT TX=d, L0=n"),
        ("WAIT TX=1, to=r1", [0x2408], "WAIT TX=1, to=r0"),
        ("WAIT TX=1, to=C", [0x2438], "WAIT TX=1, to=r8"),
    ],
    "not in the grammar": [
        ("OUT peek", [0x1000], "OUT"),
        ("WAIT TX=1, edge", [0x2C00], "WAIT edge"),
        ("WAIT TX=0", [0x2000], "WAIT"),
        ("WAIT TX=0", [0x2000], "WAIT TX"),
        ("WAIT TX=0", [0x2000], "WAIT TX=2"),
        ("WAIT TX=0", [0x2000], "WAIT TX=z"),
        ("WAIT TX=0", [0x2000], "WAIT TX=0, in"),
        ("SET TX=1", [0x0080], "SET TX=2"),
        ("SET TX=1", [0x0080], "SET TX"),
        ("HALT", [0x7D00], "HALT r0"),
        ("HALT", [0x7D00], "HALT HALT"),
        ("ADD r0, r1", [0x6104], "ADD r0"),
        ("ADD r0, r1", [0x6104], "ADD r0, r1, r2"),
        ("ADD r0, r1", [0x6104], "ADD r0, r1,"),
        # A comma must be followed by an item, in every statement that has its own list in the grammar.
        ("WAIT TX=1", [0x2400], "WAIT TX=1,"),
        ("WAIT TX=1, edge", [0x2C00], "WAIT TX=1, , edge"),
        ("WAIT TX=1, to=r1", [0x2408], "WAIT TX=1, to="),
        ("SET TX=1", [0x0080], "SET TX=1,"),
        ("SET TX=1, in", [0x0480], "SET TX=1, , in"),
        ("SET", [0x0000], "SET ,"),
        ("OUT TX=d", [0x1840], "OUT TX=d,"),
        ("OUT TX=d, peek", [0x1040], "OUT , TX=d, peek"),
        ("CFG OSR, 8", [0x3807], "CFG OSR, 8,"),
        ("CFG OSR, 8, auto", [0x3827], "CFG OSR, 8, , auto"),
        ("LDW r1, 1", [0x4201, 0x4300], "LDW r1, 1,"),
        ("JMP here", [0x8000], "JMP , here"),
        ("JMP here", [0x8000], "JMP here,"),
        (".word 1", [0x0001], ".word -0"),  # `num` has no sign
        ("ADD r0, r1", [0x6104], "ADD r0 r1"),
        ("ADD r0, r1", [0x6104], "ADD r0, 1"),
        ("LDI r0, 1", [0x4001], "LDI r0"),
        ("LDI r0, 1", [0x4001], "LDI 1, r0"),
        ("LD r1, r2, 3", [0xA143], "LD r1, r2"),
        ("JR r1", [0x7C20], "JR 1"),
        ("JMP here", [0x8000], "JMP 0"),  # a jump takes a label
        ("JMP here", [0x8000], "JMP"),
        ("CFG OUT0, uo3", [0x3013], "CFG OUT0"),
        ("LDW r1, 1", [0x4201, 0x4300], "LDW r1"),
        (".word 1", [0x0001], ".word"),
        (".equ Y 1", [], ".equ Y"),
        (".lane TY L1", [], ".lane TY"),
        ("x1: NOP", [0x6000], "1x: NOP"),
        ("NOP ; @", [0x6000], "NOP @"),
        ("LDI r0, (1+2)*3", [0x4009], "LDI r0, (1+2*3"),
        ("LDI r0, 1+2", [0x4003], "LDI r0, 1+"),
        ("LDI r0, 0x1f", [0x401F], "LDI r0, 0x"),
        ("LDI r0, 0x1F", [0x401F], "LDI r0, 1F"),
        ("LDI r0, 6/1", [0x4006], "LDI r0, 6/0"),
        ("LDI r0, 6%4", [0x4002], "LDI r0, 6%0"),
    ],
}  # fmt: skip
CASES = [(reason, *pair) for reason, pairs in PAIRS.items() for pair in pairs]


@pytest.mark.parametrize("n", range(len(CASES)), ids=[f"{bad} - {reason}" for reason, _, _, bad in CASES])
def test_bad_statement_is_refused_on_its_line(asm, n):
    """Bugs: the check is missing or off by one; the word is cut to size; the line number is a constant, counts words,
    starts at 0, or leaves out empty lines and comments; a panic (exit code 101)."""
    reason, good, words, bad = CASES[n]
    head = [".raw", ".equ K 7", *["", "; note"][: n % 3], ".lane TX L0", ".lane CLK L2", "here: LDW r3, 0x0201", *[""] * (n % 4)]
    actual = asm.build([*head, good, "HALT"]).words
    expected = [0x4601, 0x4702, *words, 0x7D00]
    assert actual == expected, f"{good!r}: expected {[f'{w:04x}' for w in expected]}, got {[f'{w:04x}' for w in actual]}"
    asm.refuses([*head, bad, "HALT"], len(head) + 1)


@pytest.mark.parametrize(
    "good, words, bad",
    [
        ("LDW A, 65535", [0x4AFF, 0x4BFF], "LDW A, 65536"),
        ("LDW A, 0", [0x4A00, 0x4B00], "LDW A, -1"),
        ("LDW A, 0x1234", [0x4A34, 0x4B12], "LDW A, 0x11234"),
        ("LDW B, 8 in 8..300", [0x4C08, 0x4D00], "LDW B, 7 in 8..300"),
        ("LDW B, 300 in 8..300", [0x4C2C, 0x4D01], "LDW B, 301 in 8..300"),
        ("LDW C, 9 in 9..9", [0x4E09, 0x4F00], "LDW C, 9 in 10..8"),
        ("LDW C, 9 in 0..65535", [0x4E09, 0x4F00], "LDW C, 9 in 0..65536"),
        ("LDW C, 9 in 0..65535", [0x4E09, 0x4F00], "LDW C, 9 in -1..65535"),
        ("LDW r4, 9 in 4+4..2*5", [0x4809, 0x4900], "LDW r4, 9 in 4+4.."),
    ],
)
def test_ldw(asm, good, words, bad):
    """Section 6: low byte first, then the high byte; the value must lie in its range, both ends included.
    Bugs: the bytes are exchanged; an end of the range is left out; the range is read and ignored."""
    actual = asm.build([".thread 0", good, "HALT"]).words
    assert actual == [*words, 0x7D00], f"{good!r}: expected {words} and 7d00, got {actual}"
    asm.refuses(["; ranges", ".thread 0", bad, "HALT"], 3)


# --- names, expressions, writing ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, value",
    [
        ("2+3*4", 14), ("(2+3)*4", 20), ("20-5-3", 12), ("100/10/5", 2), ("7/2", 3), ("17%5", 2), ("2*7%4", 2), ("20-6/2", 17),
        ("10+(0-7)/2", 6),  # "/ rounds down": -7/2 is -4, not -3
        ("0xAbCd", 0xABCD), ("010", 10), ("N/2+M", 1260), ("(N)*((2))", 2000), ("70000-5000", 65000), ("-3+5", 2),
    ],
)  # fmt: skip
def test_expressions(asm, text, value):
    """Bugs: no precedence; right to left; `/` rounds to zero; 010 read as octal; steps on the way cut to 16 bits."""
    actual = asm.build([".raw", ".equ N 1000", ".equ M N-240", f"LDW r0, {text}"]).words
    expected = [0x4000 | value & 255, 0x4100 | value >> 8]
    assert actual == expected, f"{text}: expected {value} as {expected}, got {actual}"


def test_labels(asm):
    """Grammar and section 6. Bugs: a jump forward fails; a label alone on its line, a second one on a line, or one on
    a `.word` is lost; labels of different case are taken for one."""
    source = [
        ".raw", "JMP Loop", "first: second: NOP", "", "_alone9:", "; still the same place", ".equ X 1", "LDW r1, X",
        "loop: .word 7", "Loop: DJNZ r2, loop", "JAL r3, _alone9", "JMP Z, first", "JMP AL, second",
    ]  # fmt: skip
    expected = [0x8005, 0x6000, 0x4201, 0x4300, 0x0007, 0x9204, 0x9B02, 0x8101, 0x8001]
    assert asm.build(source).words == expected


def test_three_name_spaces(asm):
    """Section 6. Bug: one table for all names, so that the second definition is refused or the wrong one is used."""
    source = [".raw", "NOP", ".equ same 9", ".lane same L2", "same: LDI r0, same", "IN same", "JMP same"]
    assert asm.build(source).words == [0x6000, 0x4009, 0x7B80, 0x8001]


def test_either_case(asm):
    """Section 6: all words of the language and lane names. Bug: only the spelling of the examples is known."""
    source = [
        ".RAW", ".Equ N 3", ".LANE Data L1", ".lane Copy dATA", "set DATA=Z, +a, IN", "Out data=D, PEEK", "wait copy=1, EDGE, TO=R2, +b",
        "ldw a, N", "cfg out0, UO4", "Cfg osr, 8, MSB, Auto", "CFG inlane, DATA", "x: jmp txe, x", "GET R1, id", "put d, c", ".WORD 5", "nop",
    ]  # fmt: skip
    expected = [
        0x0530, 0x1010, 0x2E50, 0x4A03, 0x4B00, 0x3014, 0x3837, 0x3A01, 0x8708, 0x7084, 0x7780, 0x0005, 0x6000,
    ]  # fmt: skip
    assert asm.build(source).words == expected


def test_layout_and_comments(asm):
    """Bugs: `;` works only at the start of a line; the text of a comment is read; the last line needs an end."""
    text = ".raw;x: .org 3\n\n   ; SET Q=9 : \u03b8 ;; \"\n\tSET\tL0=1,+A,in;, +B\na1:NOP\nJMP a1 ; end"
    assert asm.build(text).words == [0x0580, 0x6000, 0x8001]


def test_order_of_items_is_free(asm):
    """Grammar: items stand in any order. Bug: the place decides instead of the name."""
    source = [".raw", "SET in, L3=1, +B, L0=0", "OUT peek, +C, L2=z, L1=o", "WAIT L3=0, to=r7, edge, +A"]
    assert asm.build(source).words == [0x0642, 0x133C, 0x29F8]


@pytest.mark.parametrize(
    "first, use",
    [(".equ LATER 3", "LDI r0, LATER"), (".lane LATER L1", "IN LATER"), (".lane LATER L1", "SET LATER=1")],
)
def test_constants_and_lanes_come_before_their_use(asm, first, use):
    """Section 6: on an earlier line. Bug: all definitions are collected before the first use is read."""
    assert len(asm.build([".raw", "NOP", first, use]).words) == 2
    asm.refuses([".raw", "NOP", use, first], 3)


# --- directives, size, outputs -----------------------------------------------------------------------


def test_most_words(asm):
    """Section 6: at most 256 words. Bugs: 255 or 257 are the limit; the address wraps; LDW counts as one word."""
    assert asm.build([".raw", *["NOP"] * 256]).words == [0x6000] * 256
    asm.refuses([".raw", *["NOP"] * 257], 258)
    assert asm.build([".raw", *["NOP"] * 254, "LDW r0, 0"]).words == [0x6000] * 254 + [0x4000, 0x4100]
    asm.refuses([".raw", *["NOP"] * 255, "LDW r0, 0"], 257)


def test_org(asm):
    """Section 6: the address of the first word; first address plus number of words at most 256. The hex file has only
    the words. Bugs: jumps stay relative to 0; padding or `@10` in the hex file; the limit ignores the address."""
    done = asm.build([".org 0x10", ".thread 0", "NOP", "here: JMP here"])
    assert done.words == [0x6000, 0x8011]
    assert json.loads(done.cert)["base"] == 16
    assert asm.build([".org 254", ".thread 0", "NOP", "HALT"]).words == [0x6000, 0x7D00]
    # Not specified: whether the line of `.org` or that of the first word without a place is named.
    asm.refuses(["", ".org 255", ".thread 0", "NOP", "HALT"], 2, 5)
    asm.refuses(["", ".org 256", ".thread 0", "HALT"], 2, 4)


def test_org_once_and_before_the_first_word(asm):
    """Grammar. Bugs: the last `.org` wins; words before it move or are written over."""
    asm.refuses([".org 16", ".org 16", ".thread 0", "HALT"], 2)
    asm.refuses([".thread 0", "NOP", ".org 16", "HALT"], 3)


def test_thread_number(asm):
    """Section 1: threads 0 to 3. Bug: the number is cut to two bits."""
    for thread in range(4):
        assert asm.build([f".thread {thread}", "HALT"]).words == [0x7D00]
    asm.refuses(["; none", ".thread 4", "HALT"], 2)


def test_raw_excludes_thread_and_org(asm):
    """Section 6. The text does not say which of the two lines is named. Bug: a file that looks certified but is not."""
    asm.refuses(["", ".raw", ".thread 0", "HALT"], 2, 3)
    asm.refuses(["", ".thread 0", ".raw", "HALT"], 2, 3)
    asm.refuses(["", ".raw", ".org 0", "HALT"], 2, 3)
    asm.refuses(["", ".org 0", ".raw", "HALT"], 2, 3)


def test_file_without_thread_and_raw(asm):
    """Section 6. No line is at fault, so any line of the file will do. Bug: it is taken for thread 0 or for .raw."""
    asm.refuses(["; nothing says where it starts", "NOP", "HALT"], 1, 2, 3)


def test_two_threads_cannot_claim_one_pin(asm):
    """Sections 5.4 and 6. Bugs: the lanes are compared instead of the pins; a pin counts for the `.thread` above it and
    not for the threads that get there; two entries of one thread, uo4 and uio4, or a shared input are refused."""

    def two(first: str, second: str, other: int = 1) -> list[str]:
        return [".thread 0", first, "HALT", f".thread {other}", second, "HALT"]

    asm.refuses(two("CFG OUT0, uo4", "CFG OUT1, uo4"), 2, 5)
    asm.refuses(two("CFG OUT3, uio0", "CFG OUT3, uio0", 3), 2, 5)
    assert asm.build(two("CFG OUT0, uo4", "CFG OUT0, uo6")).words == [0x3014, 0x7D00, 0x3016, 0x7D00]
    assert asm.build(two("CFG OUT0, uo4", "CFG OUT0, uio4")).words == [0x3014, 0x7D00, 0x301C, 0x7D00]
    assert asm.build(two("CFG OUT0, uo4", "CFG OUT0, uo4", 0)).words == [0x3014, 0x7D00, 0x3014, 0x7D00]
    assert asm.build(two("CFG IN0, ui4", "CFG IN0, ui4")).words == [0x3404, 0x7D00, 0x3404, 0x7D00]
    asm.refuses([".thread 0", "JMP both", ".thread 1", "NOP", "both: CFG OUT0, uo4", "HALT"], 5)


def test_error_names_the_file(asm):
    """CONTRACTS.md: "IN.asm:LINE: error: ...". Bug: a fixed name."""
    asm.refuses([".raw", "NOP", "NOP", "FOO"], 4, name="other_name.asm")


def certificate(done) -> dict:
    def once(pairs):
        assert len({key for key, _ in pairs}) == len(pairs), f"a key occurs twice in the certificate: {[k for k, _ in pairs]}"
        return dict(pairs)

    assert done.words and done.cert is not None, f"no certificate was written for\n{done.source}"
    return json.loads(done.cert, object_pairs_hook=once)


def header(done, base: int, words: int) -> dict:
    """Section 7.6: exactly these keys, apart from `threads`."""
    return {
        "format": 1, "source_sha256": hashlib.sha256(done.source.encode()).hexdigest(), "hex_sha256": hashlib.sha256(done.hex).hexdigest(),
        "clock_hz": 60_000_000, "base": base, "words": words,
    }  # fmt: skip


def test_certificate_of_a_raw_file(asm):
    """Sections 6 and 7.6. Bugs: `.raw` certifies something; the hash is of other bytes than those in the file."""
    done = asm.build([".raw", "; \u03b8 = 0", "LDW A, 5", "SET +A"])
    expected = {**header(done, 0, 3), "threads": []}
    assert certificate(done) == expected, f"expected {expected}, got {done.cert!r}"


def test_certificate_of_threads(asm):
    """Section 7.6. The entries in `threads` need the timing checker, which is W4. CONTRACTS.md: the list has the entries
    whose timing was checked. So it is empty as long as nothing is checked, or it has every `.thread` line in the order
    of the file. Bugs: base left out of `entry` or `base`; threads sorted; an entry left out."""
    source = [".org 32", ".thread 2", "HALT", ".thread 0", "CFG OUT0, uo4", "HALT", ".thread 2", "LDW r0, 1", "HALT"]
    done = asm.build(source)
    found = certificate(done)
    threads = found.pop("threads")
    assert found == header(done, 32, 6), f"expected {header(done, 32, 6)}, got {found}"
    entries = [(t["thread"], t["entry"]) for t in threads]
    assert entries in ([], [(2, 32), (0, 33), (2, 35)]), f"expected no entries or (2, 32), (0, 33), (2, 35), got {entries}"
