"""W4: pairs of programs that differ by one cycle, one pair for each rule of spec/isa.md section 7.3.

Every number is worked out by hand from the tables there; h is the upper bound of the lag before an instruction. In the
good program the marked instruction has no cycle to spare, in the bad one exactly one is missing.
"""
from __future__ import annotations

import pytest

HEAD = [".lane X L0", ".thread 0"]

# name: (lines, good number, bad number, missing cycles in the bad one). {} is the number, "<<" marks the line that fails.
# None: the lag has no bound, or the event is too far ahead; then section 7.6 does not define the number.
PAIRS = {
    # SET and OUT: h + 4 - a <= -2. Bugs: <= -1 or < -2; the 4 cycles of the instruction are left out.
    "SET after NOW": (["NOW {}", "SET X=1 <<"], 6, 5, 1),
    "OUT after NOW": (["NOW {}", "OUT X=d <<"], 6, 5, 1),
    "SET without lanes": (["NOW {}", "SET <<"], 6, 5, 1),
    "SET as a number": (["NOW {}", ".word 0x0080 <<"], 6, 5, 1),
    # WAIT: h + 4 - a <= 13. -n + 4 * 3 + 4 <= 13. Bug: the limit of SET is used, or 12 or 14.
    "WAIT after NOW": (["NOW {}", "NOP", "NOP", "NOP", "WAIT X=1 <<"], 3, 2, 1),
    "WAIT edge with a limit": (["LDI r1, 9", "NOW {}", "NOP", "NOP", "NOP", "WAIT X=0, edge, to=r1 <<"], 3, 2, 1),
    # The rule of thumb in 7.4, first row: 4(n + 1).
    "SET, SET": (["LDW A, {}", "NOW 8", "SET", "SET +A <<"], 4, 3, 1),
    "OUT, SET with B": (["LDW A, 90", "LDW B, {}", "LDW C, 90", "NOW 8", "OUT X=n", "SET +B <<"], 4, 3, 1),
    "SET, OUT with C": (["LDW A, 90", "LDW B, 90", "LDW C, {}", "NOW 8", "SET", "NOP", "OUT X=o, peek, +C <<"], 8, 7, 1),
    "SET, 4 others, SET": (["LDW A, {}", "NOW 8", "SET", "BIT", "PULL", "IN X", "GET r1, D", "SET +A <<"], 20, 19, 1),
    # Second row: 4(n + 1) + 7. Bug: H after WAIT is 2, or stays h.
    "WAIT, SET": (["LDW A, {}", "NOW 8", "WAIT X=1", "SET +A <<"], 11, 10, 1),
    "WAIT, 2 others, OUT": (["LDW A, {}", "NOW 8", "WAIT X=1", "NOP", "NOP", "OUT X=d, +A <<"], 19, 18, 1),
    # Third row: 4(n + 1) - 15 for n = 4. Fourth row: 4(n + 1) - 8 for n = 2.
    "SET, 4 others, WAIT": (["LDW A, {}", "NOW 8", "SET", "NOP", "NOP", "NOP", "NOP", "WAIT X=1, +A <<"], 5, 4, 1),
    "WAIT, 2 others, WAIT": (["LDW A, {}", "NOW 8", "WAIT X=1", "NOP", "NOP", "WAIT X=0, +A <<"], 4, 3, 1),
    # max(h + 4 - a, 5): the first WAIT starts 12 cycles after D, so it can end 12 after it. Bug: H after WAIT is always 5.
    "WAIT that started late": (["LDW A, {}", "NOW 0", "NOP", "NOP", "WAIT X=1", "SET +A <<"], 18, 17, 1),
    "step of the WAIT before": (["LDW A, {}", "LDW B, 11", "NOW 0", "NOP", "NOP", "WAIT X=1, +A", "SET +B <<"], 7, 6, 1),
    # Other rows for the lag.
    "ADV": (["NOW 8", "SET", "ADV {}", "SET <<"], 8, 7, 1),
    "ADV adds up": (["NOW 8", "SET", "ADV 5", "ADV {}", "SET <<"], 7, 6, 1),
    "NOW ends the past": (["LDW A, 4", "NOW 8", "SET", "NOP", "NOP", "NOP", "NOW {}", "SET <<"], 6, 5, 1),
    "after a late NOW": (["NOW {}", "NOP", "NOP", "CFG INLANE, X", "PUSH", "LD r1, r1, 0", "ST r1, r1, 0", "SET <<"], 30, 29, 1),
    # Lower bound: l + 4 - b >= -32767, with l = 0, -5 and 2. Bugs: -32768; H is used for L; the condition is missing.
    "far ahead after NOW": (["LDW A, {}", "NOW 0", "SET +A <<"], 32771, 32772, None),
    "far ahead after SET": (["LDW A, {}", "NOW 8", "SET", "SET +A <<"], 32766, 32767, None),
    "far ahead after WAIT": (["LDW A, {}", "NOW 8", "WAIT X=1", "SET +A <<"], 32773, 32774, None),
    "WAIT far ahead": (["LDW A, {}", "NOW 0", "WAIT X=1, +A <<"], 32771, 32772, None),
    "ADV far ahead": (["NOW 0", *["ADV 4095"] * 8, "ADV {}", "SET <<"], 32767 + 40 - 8 * 4095, 32768 + 40 - 8 * 4095, None),
    # Ranges of LDW: both ends count, not the value. Bug: only the assembled value is tried.
    "low end of a range": (["LDW A, 100 in {}..200", "NOW 8", "SET", "SET +A <<"], 4, 3, 1),
    "high end of a range": (["LDW A, 100 in 4..{}", "NOW 8", "SET", "SET +A <<"], 32766, 32767, None),
    # Where paths meet, the worst one counts, whichever side it is on, and whether or not it can happen (7.5).
    "longer way falls through": (["NOW {}", "JMP Z, over", "NOP", "over: SET <<"], 14, 13, 1),
    "longer way jumps": (["NOW {}", "JMP TO, far", "SET", "HALT", "far: NOP", "SET <<"], 14, 13, 1),
    "smaller step on one way": (["LDI A, 40", "JMP Z, over", "LDI A, {}", "over: NOW 8", "SET", "SET +A <<"], 4, 3, 1),
    "larger step on one way": (["LDI A, 40", "JMP Z, over", "LDW A, {}", "over: NOW 8", "SET", "SET +A <<"], 32766, 32767, None),
    "longest lead on one way": (["LDW A, {}", "NOW 0", "JMP Z, over", "ADV 100", "over: SET +A <<"], 32767 + 12 - 100, 32768 + 12 - 100, None),
    # Loops. DJNZ goes both ways. Bug: the way back is not followed, or a loop is walked through once.
    "bit loop": (["LDW A, {}", "NOW 8", "SET", "bit: SET X=t, +A <<", "NOP", "DJNZ r1, bit"], 12, 11, 1),
    "after a loop": (["LDW A, 8", "LDW B, {}", "NOW 8", "SET", "bit: SET +A", "DJNZ r1, bit", "NOP", "SET +B <<"], 12, 11, 1),
    # WAIT does not bring the lag back: 3 instructions need 12 cycles in each round.
    "loop of WAIT": (["LDW A, {}", "NOW 8", "l: WAIT X=1, +A <<", "WAIT X=0 <<", "JMP l"], 12, 11, None),
    # Without an event the ADV must make up for 2 instructions. h after the loop: -8 in both rounds.
    "loop of ADV": (["NOW 8", "l: ADV {}", "JMP TXE, l", "SET <<"], 8, 7, None),
    # With more than that the lead has no bound: after enough rounds D is over 32,767 cycles ahead, and the event would be late.
    "loop of ADV with a growing lead": (["NOW 8", "l: ADV {}", "JMP TXE, l", "SET <<"], 8, 9, None),
    # Register ranges.
    "LDI": (["LDI A, {}", "NOW 8", "SET", "SET +A <<"], 4, 3, 1),
    "LDIH keeps the low half": (["LDI A, {}", "LDIH A, 0", "NOW 8", "SET", "SET +A <<"], 4, 3, 1),
    "LDIH sets the high half": (["LDI A, 5", "LDIH A, {}", "NOW 8", "SET", "NOP", "SET +A <<"], 1, 0, 3),
    # 260..511 has one high byte, so the low byte is 4 to 255; with 512 it may be anything from 0 on.
    "LDIH on a range": (["LDW A, 300 in 260..{}", "LDIH A, 0", "NOW 8", "SET", "SET +A <<"], 511, 512, 4),
    "ADDI adds": (["LDW A, {}", "ADDI A, 6", "NOW 8", "SET", "NOP", "SET +A <<"], 2, 1, 1),
    "ADDI below 0": (["LDW A, {}", "ADDI A, -40", "ADDI A, 40", "NOW 8", "SET", "SET +A <<"], 40, 39, None),
    # 65531 + 4 = 65535 is still known, and half of it is far ahead but allowed. One more: 0 to 32767.
    "ADDI above 65535": (["LDW A, {}", "ADDI A, 4", "SHR A, A", "NOW 0", "SET +A <<"], 65531, 65532, 6),
    "ANDI starts at 0": (["LDI A, 255", "ANDI A, 255", "ADDI A, {}", "NOW 8", "SET", "SET +A <<"], 4, 3, 1),
    # The upper end is min(i, hi), 200 or 100. Eight ADV bring l to 32 - (sum of n), so l + 4 - b = 36 - sum - b.
    "ANDI ends at i": (["LDW A, 40000", "ANDI A, 200", "NOW 0", *["ADV 4095"] * 7, "ADV {}", "SET +A <<"], 32767 + 36 - 7 * 4095 - 200, 32768 + 36 - 7 * 4095 - 200, None),
    "ANDI ends at hi": (["LDW A, 100", "ANDI A, 200", "NOW 0", *["ADV 4095"] * 7, "ADV {}", "SET +A <<"], 32767 + 36 - 7 * 4095 - 100, 32768 + 36 - 7 * 4095 - 100, None),
    "MOV": (["LDW r1, {}", "LDW A, 90", "MOV A, r1", "NOW 8", "SET", "SET +A <<"], 4, 3, 1),
    "SHR rounds down": (["LDW B, {}", "SHR A, B", "NOW 8", "SET", "SET +A <<"], 8, 7, 1),
    # The measured bit time of section 7.3: [n, n + 255]. After the second WAIT there are 5 others: 4 * 6 + 7 = 31.
    # That WAIT starts 5 + 4 + (4 - 8) + 4 = 9 cycles after its D, 4 more than 5, and these come on top (7.4): 35.
    "measured step": (
        ["NOW 8", "WAIT X=0", "GET r1, D", "ADV 8", "WAIT X=1", "GET A, D", "SUB A, r1", "ADDI A, -40", "ANDI A, 255", "ADDI A, {}", "SET +A <<"], 35, 34, 1,
    ),
    # A subroutine returns to every caller, so the smallest lead of all callers counts at each return address.
    "two callers": (
        ["NOW 90", "JAL r1, sub", "SET <<", "NOW {}", "JAL r1, sub", "SET <<", "HALT", "sub: JR r1"], 14, 13, 1,
    ),
}  # fmt: skip


def programs(name: str) -> tuple[list[str], list[str], list[int]]:
    lines, good, bad, _ = PAIRS[name]
    whole = [*HEAD, *lines, "HALT"]
    marked = [n for n, line in enumerate(whole, 1) if line.endswith("<<")]
    return *([line.removesuffix("<<").strip().replace("{}", str(k)) for line in whole] for k in (good, bad)), marked


@pytest.mark.parametrize("name", PAIRS)
def test_good_program(checker, name):
    """Bug: a checker that is too strict, or that refuses what it does not understand; wrong numbers in the certificate."""
    good, _, marked = programs(name)
    certificate = checker.accepts(good)
    if PAIRS[name][3] == 1:  # one cycle less is one too few, so here none is to spare
        spare = {e["line"]: e["spare_cycles"] for t in certificate["threads"] for e in t["events"] if e["line"] in marked}
        assert spare == dict.fromkeys(marked, 0), f"expected 0 spare cycles on the lines {marked}, got {spare}"


@pytest.mark.parametrize("name", PAIRS)
def test_same_program_one_cycle_worse(checker, name):
    """Bug: the rule is missing, or off by one, or the message names another line or another number of cycles."""
    _, bad, marked = programs(name)
    checker.refuses(bad, *marked, missing=PAIRS[name][3])
