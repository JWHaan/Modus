"""W4: rules of spec/isa.md that a checker could break without failing the other files.

Written after 81 bugs were planted, one at a time, in an assembler made from the specification alone. Each test here catches one
that got through, or one that only a random program had caught.
"""
from __future__ import annotations

import pytest

# --- a late program would be certified --------------------------------------------------------------


@pytest.mark.parametrize("lead", [9, 90, 4095])
def test_put_d_ends_the_time_base(checker, lead):
    """Section 7.3: after PUT D there is no bound. Bug: it is an ordinary instruction, so a large lead of the NOW before it stays.
    PUT OSR is one."""
    checker.refuses([".thread 0", f"NOW {lead}", "PUT D, r1", "SET", "HALT"], 4)
    checker.accepts([".thread 0", "NOW 10", "PUT OSR, r1", "SET", "HALT"])
    checker.refuses([".thread 0", "NOW 9", "PUT OSR, r1", "SET", "HALT"], 4, missing=1)


def test_no_time_base_at_the_start(checker):
    """Section 7.3: h is +inf at the entry. Bug: D counts from the start of the thread, so that a large ADV makes room."""
    for event in ("SET", "OUT L0=d", "WAIT L0=1"):
        checker.refuses([".thread 0", "ADV 90", event, "HALT"], 3)


@pytest.mark.parametrize("i, start, good", [(-128, 132, True), (-128, 131, False), (-127, 131, True), (127, 0, True)])
def test_addi_is_signed(checker, i, start, good):
    """Section 5.2: -128 to 127. The step must be at least 4. Bug: -128 is taken for +128."""
    source = [".thread 0", f"LDI A, {start}", f"ADDI A, {i}", "NOW 8", "SET", "SET +A", "HALT"]
    checker.accepts(source) if good else checker.refuses(source, 6, missing=1)


@pytest.mark.parametrize("statement", [
    "LDI r1, 5", "LDIH r1, 0", "ADDI r1, 0", "ANDI r1, 255", "MOV r1, r2", "ADD r1, r2", "SUB r1, r2", "AND r1, r2", "OR r1, r2", "XOR r1, r2",
    "SHL r1, r1", "SHR r1, r1", "CRC r1, r2", "SWAP r1, r1", "GET r1, S", "LD r1, r2, 0", "LDW r1, 3", "DJNZ r1, next",
])  # fmt: skip
def test_jr_after_every_write(checker, statement):
    """Section 7.3: every write except that of a JAL makes the register unknown to JR, also if its value cannot change.
    Bug: some instructions keep the old return address."""
    checker.refuses([".thread 0", "JAL r1, s", "HALT", f"s: {statement}", "next: JR r1"], 5)
    other = statement.replace("r1", "r3")
    checker.accepts([".thread 0", "JAL r1, s", "HALT", f"s: {other}", "next: JR r1"])


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 0, 1), (1, 2, 0), (3, 1, 0)])
def test_shared_pin_of_threads_that_are_not_neighbours(checker, order):
    """Section 6. Bug: each .thread is compared only with the one before it, or only with thread 0."""

    def source(last: str) -> list[str]:
        a, b, c = order
        return [f".thread {a}", "CFG OUT0, uo4", "HALT", f".thread {b}", "HALT", f".thread {c}", f"CFG OUT0, {last}", "HALT"]

    checker.accepts(source("uo3"))
    checker.refuses(source("uo4"), 2, 7)


# --- a wrong certificate ----------------------------------------------------------------------------


def test_return_address_behind_the_last_word(checker):
    """Section 5.3: r := (PC + 1) mod 256. The JAL at 255 returns to 0. Bug: 255 or 256, so the SET at 0 is not analysed."""

    def source(lead: int) -> list[str]:
        return ["SET", "HALT", ".thread 0", f"NOW {lead}", "JMP last", "s: JR r1", *["NOP"] * 250, "last: JAL r1, s"]

    found = checker.accepts(source(90))["threads"][0]["events"]
    assert [(e["address"], e["start_lag_max"]) for e in found] == [(0, -74)], f"got {found}"  # -90 + 4 * 4
    checker.refuses(source(17), 1, missing=1)


def test_least_if_only_the_low_byte_counts(checker):
    """Section 7.4. After LDIH A, 0 the step is the low byte, at most 100 here. 1033 = 0x0409 is good, 1023 = 0x03ff is not.
    Bug: the search goes through the values below 1024 as if the step fell with the value."""
    source = [".thread 0", "LDW A, 1033", "LDIH A, 0", "NOW 0", *["ADV 4095"] * 7, "ADV 4038", "SET +A", "HALT"]
    found = checker.accepts(source)["threads"][0]["patches"]
    assert [p["least"] for p in found] == [1024], f"got {found}"


# --- a good program would be refused, or the message says too little --------------------------------


def test_far_ends_of_the_ranges(checker):
    """Section 7.3: l + 4 - b >= -32,767, with l = -5 after SET and OUT, and SHR halves both ends downwards.
    Bugs: l is -4 after one of them; the upper end is rounded up."""
    for event in ("SET", "OUT L0=d"):
        checker.accepts([".thread 0", "LDW A, 32766", "NOW 8", event, "SET +A", "HALT"])
        checker.refuses([".thread 0", "LDW A, 32767", "NOW 8", event, "SET +A", "HALT"], 5)
    checker.accepts([".thread 0", "LDW B, 65535", "SHR A, B", "NOW 4", "SET +A", "HALT"])


def test_widening_does_not_begin_too_early(checker):
    """Section 7.3. The bounds of r1 settle just before the count is 3N + 21. Bug: widening from 3N + 20 on."""
    source = [".thread 0", "loop: ADDI r1, 1", "ANDI r1, 16", "JMP OSN, loop", "ADDI r1, 40", "MOV A, r1", "NOW 8", "SET +A", "HALT"]
    checker.accepts(source)


def test_two_ways_that_meet_after_widening_has_begun(checker):
    """Section 7.3: only a value that still changes is widened. The waiting loop takes the count past the limit; then both ways bring
    their own A to `on` in one round. Bug: the join of two arrivals counts as a change."""
    source = [
        ".thread 0", "NOW 4095", "idle: JMP TXE, idle", "JMP Z, x", "LDI A, 20", "JMP on", "x: LDI A, 40", "NOP", "on: NOW 8", "SET", "SET +A", "HALT",
    ]  # fmt: skip
    checker.accepts(source)


def test_message_names_the_path_for_every_failed_condition(checker):
    """Section 7.6. test_refusals.py has a finite lag. Here the lag has no bound, and then the event is too far ahead.
    Bug: the path is left out of these two messages."""

    def source(head: list[str], first: str, second: str, event: str) -> list[str]:
        return [".thread 0", *head, "JMP Z, other", first, "JMP on", "other: " + second, "NOP", "on: " + event, "HALT"]

    for head, fault, event in (["NOW 90"], "PUT D, r1", "SET"), (["LDW A, 32700", "NOW 0"], "ADV 100", "SET +A"):
        line = len(head) + 7
        messages = {checker.refuses(source(head, *ways, event), line) for ways in ((fault, "NOP"), ("NOP", fault))}
        assert len(messages) == 2, f"two different paths, one message: {messages}"


def test_refusal_removes_a_link_to_the_old_hex_file(checker):
    """Section 6: the file at the path of the hex file is deleted. Bug: a link is left alone, so the old program can still be loaded."""
    folder = checker.folder()
    (folder / "in.asm").write_text(".thread 0\nSET\nHALT\n")
    (folder / "old.hex").write_text("7d00\n")
    (folder / "out.hex").symlink_to("old.hex")
    done = checker.run(folder)
    assert done.returncode == 1, f"expected exit code 1, got {done.returncode}: {done.stdout + done.stderr}"
    assert not (folder / "out.hex").exists(), "the old program can still be read at the path of the hex file"
