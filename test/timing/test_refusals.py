"""W4: programs that spec/isa.md refuses for another reason than one missing cycle: sections 6, 7.3 and 7.6."""
from __future__ import annotations

import pytest

# --- where execution can go: section 7.3 ------------------------------------------------------------

# name: (good program, bad program, lines of the bad one that may be named). The two differ in one place.
FLOW = {
    # The lag has no bound before the first NOW. Bug: D counts from the start of the thread, or ADV is taken for a time base.
    "no NOW": ([".thread 0", "NOW 9", "SET", "HALT"], [".thread 0", "NOP", "SET", "HALT"], [3]),
    "no NOW before WAIT": ([".thread 0", "NOW 9", "WAIT L0=1", "HALT"], [".thread 0", "ADV 4095", "WAIT L0=1", "HALT"], [3]),
    "no NOW in one thread": (
        [".thread 0", "NOW 9", "SET", "HALT", ".thread 1", "NOW 9", "SET", "HALT"], [".thread 0", "NOW 9", "SET", "HALT", ".thread 1", "NOP", "SET", "HALT"], [7],
    ),
    "no NOW on one way": ([".thread 0", "NOW 10", "JMP Z, on", "NOW 9", "on: SET", "HALT"], [".thread 0", "NOP", "JMP Z, on", "NOW 9", "on: SET", "HALT"], [5]),
    "no NOW from the second entry": (
        [".thread 0", "NOW 9", ".thread 0", "NOW 9", "SET", "HALT"], [".thread 0", "NOW 9", ".thread 0", "NOP", "SET", "HALT"], [5],
    ),
    "PUT D ends the time base": ([".thread 0", "PUT D, r1", "NOW 9", "SET", "HALT"], [".thread 0", "NOW 9", "PUT D, r1", "SET", "HALT"], [4]),
    # A path that leaves the file. Bugs: only jumps or only the end are looked at; a condition that never holds is believed;
    # unreached code is judged as well.
    "runs over the end": ([".thread 0", "NOP", "HALT"], [".thread 0", "NOP", "NOP"], [3]),
    "last JMP has a condition": ([".thread 0", "x: NOP", "JMP x"], [".thread 0", "x: NOP", "JMP TXE, x"], [3]),
    "last word is DJNZ": ([".thread 0", "x: NOP", "JMP AL, x"], [".thread 0", "x: NOP", "DJNZ r1, x"], [3]),
    "last statement is LDW": ([".thread 0", "LDW r1, 5", "HALT"], [".thread 0", "NOP", "LDW r1, 5"], [3]),
    "label behind the last word": ([".thread 0", "JMP x", "x: HALT"], [".thread 0", "JMP x", "HALT", "x:"], [2]),
    "jump behind the file": ([".thread 0", ".word 0x8101", "HALT"], [".thread 0", ".word 0x8102", "HALT"], [2]),
    "jump before the file": ([".org 8", ".thread 0", ".word 0x8109", "HALT"], [".org 8", ".thread 0", ".word 0x8107", "HALT"], [3]),
    "255 to 0 of another file": ([".org 254", ".thread 0", "NOP", "HALT"], [".org 254", ".thread 0", "NOP", "NOP"], [4]),
    "end reached from one entry": ([".thread 0", "HALT", ".thread 1", "HALT"], [".thread 0", "HALT", ".thread 1", "NOP"], [4]),
    # A word without a meaning halts the thread (sections 5 and 7.3), so nothing behind it is reached.
    "illegal word": ([".thread 0", ".word 0xe000", "SET"], [".thread 0", ".word 0x6000", "SET", "HALT"], [3]),
    "illegal selector": ([".thread 0", ".word 0x7005", "SET"], [".thread 0", ".word 0x7004", "SET", "HALT"], [3]),
    "illegal CFG register": ([".thread 0", ".word 0x3b00", "SET"], [".thread 0", ".word 0x3a00", "SET", "HALT"], [3]),
    "illegal WAIT": ([".thread 0", ".word 0x2001", "SET"], [".thread 0", ".word 0x2000", "HALT"], [2]),
    "code that nothing reaches": ([".thread 0", "HALT", "SET", "JR r1", "NOP"], [".thread 0", "NOP", "SET", "HALT"], [3]),
    # JR: every path must bring the return address of a JAL. Bugs: the register is ignored; the last write in the text counts;
    # MOV r, r destroys the address; a copy is accepted, although only JAL may have written the register last.
    "JR": ([".thread 0", "JAL r1, s", "HALT", "s: JR r1"], [".thread 0", "JAL r1, s", "HALT", "s: JR r2"], [4]),
    "JR at the start": ([".thread 0", "JAL r0, s", "HALT", "s: JR r0"], [".thread 0", "NOP", "HALT", "s: JR r0", ".thread 1", "JR r0"], [6]),
    "JR after LDI": ([".thread 0", "JAL r1, s", "HALT", "s: LDI r2, 1", "JR r1"], [".thread 0", "JAL r1, s", "HALT", "s: LDI r1, 1", "JR r1"], [5]),
    "JR after ADDI 0": ([".thread 0", "JAL r1, s", "HALT", "s: CMPI r1, 0", "JR r1"], [".thread 0", "JAL r1, s", "HALT", "s: ADDI r1, 0", "JR r1"], [5]),
    "JR after DJNZ": (
        [".thread 0", "JAL r1, s", "HALT", "s: DJNZ r2, s", "JR r1"], [".thread 0", "JAL r1, s", "HALT", "s: DJNZ r1, s", "JR r1"], [5],
    ),
    "JR after LD": ([".thread 0", "JAL r1, s", "HALT", "s: ST r1, r2, 0", "JR r1"], [".thread 0", "JAL r1, s", "HALT", "s: LD r1, r2, 0", "JR r1"], [5]),
    "JR after GET": ([".thread 0", "JAL r1, s", "HALT", "s: GET r3, D", "JR r1"], [".thread 0", "JAL r1, s", "HALT", "s: GET r1, D", "JR r1"], [5]),
    "JR after LDW": ([".thread 0", "JAL r1, s", "HALT", "s: LDW r2, 1", "JR r1"], [".thread 0", "JAL r1, s", "HALT", "s: LDW r1, 1", "JR r1"], [5]),
    "JR after MOV": ([".thread 0", "JAL r1, s", "HALT", "s: MOV r1, r1", "JR r1"], [".thread 0", "JAL r1, s", "HALT", "s: MOV r2, r1", "JR r2"], [5]),
    "JR after NOP": ([".thread 0", "JAL r0, s", "HALT", "s: NOP", "JR r0"], [".thread 0", "JAL r0, s", "HALT", "s: MOV r0, r1", "JR r0"], [5]),
    "JR on two ways": (
        [".thread 0", "JMP Z, x", "JAL r1, s", "HALT", "x: JAL r1, s", "HALT", "s: JR r1"], [".thread 0", "JMP Z, x", "JAL r1, s", "HALT", "x: JMP s", "HALT", "s: JR r1"], [7],
    ),
    # Section 7.3: the address behind the JAL counts only once JR goes there. The text does not say which of the two is named.
    "JAL is the last word": ([".thread 0", "JMP m", "s: HALT", "m: JAL r1, s"], [".thread 0", "JMP m", "s: JR r1", "m: JAL r1, s"], [3, 4]),
    # Late only on the way back from the subroutine. Bug: the code behind a JAL is not visited, or from the JAL directly.
    "after the return": ([".thread 0", "NOW 14", "JAL r1, s", "SET", "HALT", "s: JR r1"], [".thread 0", "NOW 9", "JAL r1, s", "SET", "HALT", "s: JR r1"], [4]),
    # The second word of an LDW. The text does not say whether the jump or the LDW is named.
    "jump into an LDW": ([".thread 0", ".word 0x8101", "LDW r1, 5", "HALT"], [".thread 0", ".word 0x8102", "LDW r1, 5", "HALT"], [2, 3]),
    "DJNZ into an LDW": ([".thread 0", "LDW A, 5 in 5..9", ".word 0x9100", "HALT"], [".thread 0", "LDW A, 5 in 5..9", ".word 0x9101", "HALT"], [2, 3]),
    "unreached jump into an LDW": ([".thread 0", "LDW A, 5", "HALT", ".word 0x8001"], [".thread 0", "LDW A, 5", "NOP", ".word 0x8001"], [2, 4]),
}  # fmt: skip


@pytest.mark.parametrize("name", FLOW)
def test_flow_good(checker, name):
    """Bug: a rule that is too wide. This program has everything that the bad one has, except its fault."""
    checker.accepts(FLOW[name][0])


@pytest.mark.parametrize("name", FLOW)
def test_flow_bad(checker, name):
    """The bugs are named in FLOW."""
    _, bad, lines = FLOW[name]
    checker.refuses(bad, *lines)


# --- the message: section 7.6 -----------------------------------------------------------------------


def test_message_names_the_path(checker):
    """Section 7.6: line, path and missing cycles. The same SET fails by the same 9 cycles, once over the first way and once over the
    second. The form of a path is not specified, but the two messages cannot be the same. Bug: the path is left out."""

    def source(first: str, second: str) -> list[str]:
        return [".thread 0", "NOW 9", "JMP Z, other", first, "JMP on", "other: " + second, "NOP", "on: SET", "HALT"]

    # -9 + 4 (JMP) + 4 or -10 (NOP or ADV 14) + 4 (JMP or NOP) + 4 (SET) = 7 or -7; 7 - (-2) = 9.
    over_first = checker.refuses(source("NOP", "ADV 14"), 8, missing=9)
    over_second = checker.refuses(source("ADV 14", "NOP"), 8, missing=9)
    assert over_first != over_second, f"two different paths, one message: {over_first!r}"


@pytest.mark.parametrize("n", [4, 5, 30, 57])
def test_message_names_the_missing_cycles(checker, n):
    """h is -12 + 4n before SET, so h + 4 is 4n - 8, and 4n - 6 cycles are missing. Bug: always 1, or the lag instead of the difference."""
    checker.refuses([".thread 0", "NOW 12", *["NOP"] * n, "SET", "HALT"], n + 3, missing=4 * n - 6)


# --- uo5 and shared pins: section 6 -----------------------------------------------------------------


@pytest.mark.parametrize("lane", range(4))
def test_uo5_is_refused(checker, lane):
    """Section 6: in a file with .thread no word may map an output lane to uo5, whatever its unnamed bits are, and whether or not an
    entry reaches it. Bugs: only OUT0; only the statement and not the .word; only reached words; bits [7:5] are compared."""
    checker.accepts([".thread 0", "NOP", f"CFG OUT{lane}, uo4", "HALT"])
    checker.refuses([".thread 0", "NOP", f"CFG OUT{lane}, uo5", "HALT"], 3)
    checker.refuses([".thread 0", "HALT", "", f"CFG OUT{lane}, uo5"], 4)
    for unnamed in range(8):
        word = 0x3015 | lane << 8 | unnamed << 5
        checker.refuses([".thread 0", "HALT", f".word 0x{word:04x}"], 3)
        checker.refuses([".thread 0", f".word {word}", "HALT"], 2)


@pytest.mark.parametrize(
    "word", [0x3005, 0x3105, 0x32E5, 0x301D, 0x331D, 0x3014, 0x3016, 0x3415, 0x3715, 0x3815, 0x3915, 0x3A15, 0x3B15, 0x2015, 0x4015, 0x7015, 0xB015]
)
def test_words_that_look_like_uo5(checker, word):
    """Section 5.4: [4] = 0 unmaps the lane and [3:0] is ignored; pin 13 is uio5; registers 4 to 15 are no output lanes.
    Bug: the mask of the rule is too wide."""
    checker.accepts([".thread 0", "HALT", f".word 0x{word:04x}"])
    checker.accepts([".thread 0", "LDI r1, 9", f".word 0x{word:04x}", "HALT"])


def test_raw_file_may_do_anything(checker):
    """Section 6: .raw turns the analysis off, and uo5 is allowed. The certificate certifies nothing. Bug: the rules of section 7 are
    applied to .raw files, which the disassembler writes."""
    found = checker.accepts([".raw", "CFG OUT0, uo5", ".word 0x33f5", "SET +A", "JR r1", ".word 0x80ff"])
    assert found["threads"] == [], f"expected no threads, got {found['threads']}"


def test_pin_of_two_threads(checker):
    """Section 6. Bugs: claims that only an unnamed bit hides; claims in shared code; unreached claims are counted."""
    checker.refuses([".thread 0", ".word 0x30f4", "HALT", ".thread 1", "CFG OUT1, uo4", "HALT"], 2, 5)
    checker.refuses([".thread 0", "JAL r1, s", "HALT", ".thread 3", "JAL r1, s", "HALT", "s: CFG OUT0, uio1", "JR r1"], 7)
    checker.accepts([".thread 0", "CFG OUT0, uo4", "HALT", ".thread 1", "CFG OUT0, off", ".word 0x3004", "CFG IN0, uio4", "HALT"])
    checker.accepts([".thread 0", "CFG OUT0, uo4", "HALT", ".thread 0", "CFG OUT3, uo4", "HALT"])


# --- the hex file of an earlier build: section 6 ----------------------------------------------------

REFUSED = {
    "not in the language": [".thread 0", "FOO", "HALT"],
    "value out of range": [".thread 0", "LDI r1, 256", "HALT"],
    "in a raw file": [".raw", "LDI r1, 256"],
    "neither .thread nor .raw": ["NOP", "HALT"],
    "too many words": [".raw", *["NOP"] * 257],
    "one cycle late": [".thread 0", "NOW 5", "SET", "HALT"],
    "leaves the file": [".thread 0", "NOP"],
    "uo5": [".thread 0", "CFG OUT0, uo5", "HALT"],
}


@pytest.mark.parametrize("name", REFUSED)
def test_refusal_deletes_the_old_hex_file(checker, name):
    """Section 6. Bug: the old program stays, for a reason found while reading or one found by the analysis."""
    folder = checker.folder()
    (folder / "in.asm").write_text("\n".join([".thread 0", "NOW 9", "SET", "HALT"]) + "\n")
    done = checker.run(folder)
    assert done.returncode == 0 and (folder / "out.hex").exists(), f"the good program was not built: {done.stdout + done.stderr}"
    (folder / "in.asm").write_text("\n".join(REFUSED[name]) + "\n")
    done = checker.run(folder)
    assert done.returncode == 1, f"{REFUSED[name][:4]}: expected exit code 1, got {done.returncode}: {done.stdout + done.stderr}"
    assert not (folder / "out.hex").exists(), f"{REFUSED[name][:4]}: the hex file of the build before is still there"


@pytest.mark.parametrize("name", REFUSED)
@pytest.mark.parametrize("out", ["in.asm", "./in.asm", "sub/../in.asm", "ABSOLUTE", "link.hex", "IN.ASM"])
def test_refusal_never_deletes_the_source(checker, name, out):
    """Section 6: "even if both paths are the same". Bug: only the text of the two paths is compared. IN.ASM is the same file on a
    Mac and another one, which does not exist, on Linux. Through link.hex, only the link may go."""
    folder = checker.folder()
    (folder / "sub").mkdir()
    text = "\n".join(REFUSED[name]) + "\n"
    (folder / "in.asm").write_text(text)
    if out == "link.hex":
        (folder / out).symlink_to("in.asm")
    done = checker.run(folder, out=str(folder / "in.asm") if out == "ABSOLUTE" else out)
    assert done.returncode == 1, f"-o {out}: expected exit code 1, got {done.returncode}: {done.stdout + done.stderr}"
    assert (folder / "in.asm").is_file(), f"-o {out}: the source was deleted"
    assert (folder / "in.asm").read_text() == text, f"-o {out}: the source was changed"
