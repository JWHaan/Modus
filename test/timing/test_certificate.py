"""W4: the certificate of a good program, spec/isa.md section 7.6, and what 7.3 and 7.4 say about whole programs."""
from __future__ import annotations

import re

import pytest

from factory.testing import candidate_root

# Section 8, "Certified from ...": the least value of each step register that the text names, with its LDW.
# 8.1: BIT = 8 for sending; BIT = 40 for receiving, and B is BIT/2. 8.4: OFS = 48, LOW - OFS = 16, HIGH = 30 and B is HIGH/2.
CERTIFIED = [
    ("8.1", "LDW  A, BIT in 8..", 8), ("8.1", "LDW  B, BIT/2 in 20..", 20), ("8.2", "LDW  A, H in 8..", 8), ("8.3", "LDW  A, H in 8..", 8),
    ("8.4", "LDW  A, LOW-OFS in 16..", 16), ("8.4", "LDW  B, HIGH/2 in 15..", 15), ("8.4", "LDW  C, OFS in 48..", 48), ("8.5", "LDW  A, BIT in 20..", 20),
]  # fmt: skip
SECTIONS = {"8.1": 40, "8.2": 23, "8.3": 23, "8.4": 72, "8.5": 25}  # words, from the titles


def listing(section: str) -> list[str]:
    """The source, which begins in column 9. The line of the second word of an LDW has no source and is left out."""
    text = (candidate_root() / "spec/isa.md").read_text()
    block = re.search(rf"^### {re.escape(section)} .*?^```text\n(.*?)^```", text, re.M | re.S)[1]
    return [line[9:] for line in block.splitlines() if line[9:].strip()]


def event(line: int, address: int, instruction: str, lag: int, spare: int) -> dict:
    return {"line": line, "address": address, "instruction": instruction, "start_lag_max": lag, "spare_cycles": spare}


def by_address(items: list[dict]) -> list[dict]:
    return sorted(items, key=lambda item: item["address"])


# --- the reference programs -------------------------------------------------------------------------


@pytest.mark.parametrize("section", SECTIONS)
def test_reference_programs(checker, section):
    """Bugs: a real program is refused; an event, a pin or a patch is missing; `least` is `low`, or for all LDW together."""
    found = checker.accepts(listing(section))
    assert found["words"] == SECTIONS[section]
    least = {text: n for s, text, n in CERTIFIED if s == section}
    patches = {(t["thread"], p["register"]): p["least"] for t in found["threads"] for p in t["patches"]}
    for text, expected in least.items():
        thread = 1 if text.endswith("20..") and section == "8.1" else 0
        assert patches[thread, text[5]] == expected, f"section {section}, {text}: expected the least value {expected}, got {patches}"


def test_example_of_the_certificate(checker):
    """Section 7.6 shows one entry, one event and one patch of the program in 8.1."""
    first = checker.accepts(listing("8.1"))["threads"][0]
    assert (first["thread"], first["entry"], first["pins"]) == (0, 0, ["uo4"]), f"got {first}"
    assert event(9, 5, "SET", -4, 2) in first["events"], f"got {first['events']}"
    assert first["patches"] == [{"register": "A", "address": 2, "value": 521, "low": 8, "high": 32000, "least": 8}], f"got {first['patches']}"


def test_spi_certificate_by_hand(checker):
    """Section 8.2 with A >= 8: h is -8 after NOW, -2 after each event, 2 after one other instruction; the start is h + 4 - 8.
    Bug: one in w4_rules.py that the candidate shares; all numbers here are written out."""
    found = checker.accepts(listing("8.2"))["threads"]
    events = [
        event(16, 10, "SET", -4, 2), event(19, 13, "OUT", -4, 2), event(20, 14, "SET", -6, 4), event(22, 16, "OUT", -2, 0),
        event(23, 17, "SET", -6, 4), event(25, 19, "SET", -2, 0), event(26, 20, "SET", -6, 4), event(27, 21, "SET", -6, 4),
    ]  # fmt: skip
    assert len(found) == 1 and by_address(found[0]["events"]) == events, f"expected {events}, got {found}"
    assert found[0]["pins"] == ["uio0", "uio1", "uio3"], f"got {found[0]['pins']}"  # OUT3, OUT0, OUT2 in the source


@pytest.mark.parametrize("section, text, n", CERTIFIED, ids=[f"{s} {t[5]}={n - 1}" for s, t, n in CERTIFIED])
def test_reference_program_below_its_least_step(checker, section, text, n):
    """architecture.md V10. The assembled value stays; only the range that the host may write begins one lower."""
    source = listing(section)
    lower = [line.replace(text, text.replace(f" {n}..", f" {n - 1}..")) for line in source]
    assert sum(a != b for a, b in zip(source, lower)) == 1, f"{text!r} must be in one line of section {section}"
    checker.refuses(lower)


@pytest.mark.parametrize("section", SECTIONS)
def test_one_more_instruction_where_no_time_is_left(checker, section):
    """architecture.md V10: an instruction added where 0 to 3 cycles were spare. Bug: only some events are checked."""
    source = listing(section)
    events = [e for t in checker.accepts(source)["threads"] for e in t["events"] if e["spare_cycles"] <= 3]
    assert events
    for n in sorted({e["line"] for e in events}):
        label, colon, statement = source[n - 1].partition(";")[0].rpartition(":")
        checker.refuses([*source[: n - 1], f"{label}{colon} NOP", statement, *source[n:]])


def test_other_address(checker):
    """Section 7.6: every address has `base` included. Bugs: an address counts from the first word of the file; `least` or the
    analysis looks at the wrong word if the file does not begin at 0."""
    here, there = (checker.accepts(source) for source in (listing("8.4"), [".org 184", *listing("8.4")]))  # 184 + 72 = 256
    assert there["base"] == 184 and there["threads"][0]["entry"] == 184
    for key in ("events", "patches"):
        moved = [{**x, "address": x["address"] + 184, **({"line": x["line"] + 1} if key == "events" else {})} for x in here["threads"][0][key]]
        assert by_address(there["threads"][0][key]) == by_address(moved), f"{key}: expected {moved}, got {there['threads'][0][key]}"


def test_same_bytes_every_time(checker):
    """factory/CONTRACTS.md, gate `programs`: the committed files are built again and compared byte by byte.
    Bug: a time, a path or the order of a hash table gets into the output."""
    results = []
    for _ in range(5):
        folder = checker.folder()
        (folder / "in.asm").write_text("\n".join(listing("8.4")) + "\n")
        done = checker.run(folder)
        assert done.returncode == 0, done.stdout + done.stderr
        results.append(((folder / "out.hex").read_bytes(), (folder / "out.cert.json").read_bytes()))
    assert results == results[:1] * 5, "five builds of one source gave different files"


# --- entries, pins, patches -------------------------------------------------------------------------


def test_entries(checker):
    """Section 7.6: one object for each .thread line, in the order of the file, also two for one address. Bugs: sorted by thread;
    one for each thread; the state of one entry flows into the next; code that only another entry reaches is listed."""
    source = [
        ".thread 3", ".thread 1", "NOW 13", "JMP both", ".thread 0", "HALT", ".thread 3", "LDW A, 7", "NOW 20", "both: SET", "HALT", "SET",
    ]  # fmt: skip
    found = checker.accepts(source)["threads"]
    assert [(t["thread"], t["entry"]) for t in found] == [(3, 0), (1, 0), (0, 2), (3, 3)], f"got {found}"
    assert [[(e["address"], e["start_lag_max"]) for e in t["events"]] for t in found] == [[(6, -5)], [(6, -5)], [], [(6, -16)]], f"got {found}"


def test_pins(checker):
    """Section 7.6: output pins of reachable CFG OUTn, each once, uo before uio. Bugs: inputs, `off` or unreachable words count; the
    order of the source; a .word with unnamed bits set (section 5.4: they are ignored) does not claim."""
    source = [
        ".thread 2", "CFG OUT3, uio7", "CFG OUT0, uio0", "CFG OUT1, uo7", "CFG OUT0, uo6", "CFG OUT2, uo6", "CFG IN0, uio3", "CFG IN1, ui2",
        "CFG OUT1, off", ".word 0x3209", ".word 0x33f2", "HALT", "CFG OUT0, uo1",
    ]  # fmt: skip
    found = checker.accepts(source)["threads"][0]["pins"]
    assert found == ["uo2", "uo6", "uo7", "uio0", "uio7"], f"got {found}"


def test_patches(checker):
    """Section 7.6. Bugs: r5 is not called A; an LDW of r1 without `in` is listed, or one with `in` is not; `least` of r1 is a number;
    an LDW that this entry does not reach is listed; two LDW of one register are taken for one."""
    source = [
        ".thread 0", "LDW r5, 30", "LDW r1, 300 in 7..301", "LDW r2, 5", "LDW B, 9 in 9..9", "NOW 8", "SET", "SET +A", "LDW A, 40 in 20..50",
        "SET +A", "SET +B", "HALT", "LDW C, 4",
    ]  # fmt: skip
    # 30: the first SET +A needs 4. 40: one SET, then 2 words, then SET +A: 4 * 3 = 12. B: 4.
    expected = [
        {"register": "A", "address": 0, "value": 30, "low": 30, "high": 30, "least": 4},
        {"register": "r1", "address": 2, "value": 300, "low": 7, "high": 301, "least": None},
        {"register": "B", "address": 6, "value": 9, "low": 9, "high": 9, "least": 4},
        {"register": "A", "address": 11, "value": 40, "low": 20, "high": 50, "least": 12},
    ]
    found = by_address(checker.accepts(source)["threads"][0]["patches"])
    assert found == expected, f"expected {expected}, got {found}"


def test_least_is_for_one_entry(checker):
    """Section 7.6: "computed for this entry alone". Both entries call the subroutine with the LDW; then the first has 1 instruction
    between its events (4 * 2 = 8) and the second has 4 (4 * 5 = 20). Bug: one number for the whole file."""
    first = [".thread 0", "JAL r1, s", "NOW 8", "SET", "NOP", "SET +A", "HALT"]
    second = [".thread 0", "JAL r1, s", "NOW 8", "SET", "NOP", "NOP", "NOP", "NOP", "SET +A", "HALT"]
    found = checker.accepts([*first, *second, "s: LDW A, 50", "JR r1"])["threads"]
    assert [[(p["address"], p["least"]) for p in t["patches"]] for t in found] == [[(15, 8)], [(15, 20)]], f"got {found}"


def test_least_leaves_the_other_ranges_whole(checker):
    """Section 7.4. h before WAIT is -2 + 20 - A + 4 = 22 - A, at most 13, and SET +B needs B >= max(22 - A, 5) + 6. So A >= 9 with
    B >= 19 and B >= 11 with A >= 17. Bug: the other LDW is taken at its value 40, or both are lowered together."""

    def source(a: int, b: int) -> list[str]:
        head = [".thread 0", f"LDW A, 40 in {a}..50", f"LDW B, 40 in {b}..50", "NOW 8", "SET"]
        return [*head, *["NOP"] * 5, "WAIT L0=1, +A", "SET +B", "HALT"]

    for (a, b), expected in {(17, 19): [9, 11], (14, 19): [9, 14], (17, 15): [13, 11]}.items():
        found = [p["least"] for p in by_address(checker.accepts(source(a, b))["threads"][0]["patches"])]
        assert found == expected, f"A in {a}..50, B in {b}..50: expected the least values {expected}, got {found}"
    checker.refuses(source(9, 11), 12, missing=8)  # V10: two steps lowered together; 13 + 4 - 11 = 6, and 6 - (-2) = 8


def test_least_wants_every_value_up_to_the_assembled_one(checker):
    """Section 7.4. After LDIH A, 0 the step is the low byte of the LDW, and at least 4 is needed. 1033 = 0x0409 is good, and so is
    1023 = 0x03ff, but 1024 to 1027 are not. Bug: a search by halves, or upwards from 0, which find 4 or another good value."""
    found = checker.accepts([".thread 0", "LDW A, 1033", "LDIH A, 0", "NOW 8", "SET", "SET +A", "HALT"])["threads"][0]["patches"]
    assert [p["least"] for p in found] == [1028], f"got {found}"


def test_least_can_be_zero(checker):
    """Section 7.4: the smallest v is 0 if no value fails. Bug: the search stops at 1, goes on below 0, or finds nothing for a
    register that no event uses."""
    found = checker.accepts([".thread 0", "LDW A, 3", "LDW C, 6 in 0..9", "NOW 30", "SET +A", "HALT"])["threads"][0]["patches"]
    assert [(p["register"], p["least"]) for p in by_address(found)] == [("A", 0), ("C", 0)], f"got {found}"


# --- rounds, widening, subroutines ------------------------------------------------------------------


@pytest.mark.parametrize("extra", [0, 40])
def test_widening_begins_late_enough_and_not_too_late(checker, extra):
    """Section 7.3: from a count of 3N + 21 on. r1 counts up in a loop of 3 instructions until ANDI holds it, one step every 3 rounds.
    If the end comes before the count, the step is known; otherwise r1 is unknown and SET +A is refused. Whether the
    round with this count widens already is not clear in the text, so the two limits stay clear of it.
    Bugs: another limit, so that the certificate depends on the assembler; all values are widened instead of those that change;
    no widening, so that a counter without an end takes 65,535 rounds or more."""

    def source(limit: int) -> list[str]:
        # N = 8 and 48, so 45 and 165 rounds after the last word was reached for the first time.
        loop = ["loop: ADDI r1, 1", f"ANDI r1, {limit}", "JMP OSN, loop", "ADDI r1, 40", "MOV A, r1", "NOW 8", "SET +A"]
        return [".thread 0", *loop, *["NOP"] * extra, "HALT"]

    known, unknown = {0: (15, 17), 40: (69, 71)}[extra]
    checker.accepts(source(known))
    checker.refuses(source(unknown), 8)


def test_loop_that_never_settles(checker):
    """Section 7.3: h grows by 4 for each instruction of a waiting loop, so it is widened. NOW after it makes the program good
    again, and A keeps its range: only the values that change are widened."""
    head = [".thread 0", "LDW A, 9", "idle: JMP TXE, idle"]
    checker.accepts([*head, "NOW 8", "SET", "SET +A", "HALT"])
    checker.refuses([".thread 0", "NOW 4095", "idle: JMP TXE, idle", "SET", "HALT"], 4)


def test_many_calls_of_one_subroutine(checker):
    """Section 7.3: the count starts again when an instruction is reached for the first time or a set of return addresses grows.
    Each of the 12 calls is found only after the one before has returned, 23 rounds later, with one more cycle of lag. That takes more than 3N + 21
    rounds in all. Bug: the count never starts again, and a correct program is refused."""
    calls = [line for i in range(12) for line in (f"NOW {200 - i}", "JAL r1, sub")]
    sub = ["sub: NOP", *["NOP"] * 19, "SET X=1", "JR r1"]
    found = checker.accepts([".lane X L0", ".thread 0", *calls, "HALT", *sub])["threads"][0]["events"]
    # The last call starts with NOW 189: -189 + 4 (JAL) + 80 (20 NOP) + 4 = -101.
    assert found == [event(48, 45, "SET", -101, 99)], f"got {found}"


def test_count_starts_again_when_only_return_addresses_change(checker):
    """Section 7.3, the second reason to start again. The second call returns to a place that is already known, so while its return address
    moves through the 41 words of the subroutine, no instruction is reached for the first time. The counter in the
    loop needs about 3 * 136 rounds. That is too long if the count runs on during those 41 rounds, and fits if it does not."""
    source = [
        ".thread 0", "JMP Z, loop", "JMP NZ, two", "JMP TO, back", "JAL r1, s", "HALT", "two: NOP", *["NOP"] * 49, "JAL r1, s", "back: HALT",
        "s: NOP", *["NOP"] * 39, "JR r1",
        "loop: ADDI r2, 1", "ANDI r2, 136", "JMP OSN, loop", "ADDI r2, 40", "MOV A, r2", "NOW 8", "SET +A", "HALT",
    ]  # fmt: skip
    checker.accepts(source)


def test_full_memory(checker):
    """Sections 6 and 7.3: 256 words, and the address after 255 is 0. Bugs: the path from 255 to 0 leaves the file; too slow."""
    checker.accepts([".thread 0", "NOW 8", *["SET +A", "ADV 8"] * 127, "SET L0=1"])  # 255 is followed by NOW


# --- what makes a register unknown ------------------------------------------------------------------

WRITES = [
    "ADD A, r1", "SUB A, r1", "AND A, r1", "OR A, r1", "XOR A, r1", "SHL A, A", "CRC A, r1", "SWAP A, A", "GET A, S", "LD A, r1, 0",
    "DJNZ A, next", "JAL A, next",
]  # fmt: skip
READS = ["CMP A, r1", "LTU A, r1", "CMPI A, 9", "TSTI A, 9", "ST A, r1, 0", "PUT OSR, A", "MOV r1, A", "MOV A, A", "ANDI r1, 0", "DJNZ r1, next", ".word 0x60b4"]


def around(statement: str) -> list[str]:
    return [".thread 0", "LDI A, 90", statement, "next: NOW 8", "SET", "SET +A", "HALT"]


@pytest.mark.parametrize("statement", READS)
def test_step_stays_known(checker, statement):
    """Section 7.3: only a write of rd changes its range, and MOV r, r does not. Bug: every use of a register makes it unknown."""
    checker.accepts(around(statement))


@pytest.mark.parametrize("statement", WRITES)
def test_step_becomes_unknown(checker, statement):
    """Section 7.3, "Every other instruction that writes rd". Bug: the old range stays, and a step of any size is certified."""
    checker.refuses(around(statement), 6)
