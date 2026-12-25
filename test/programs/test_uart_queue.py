"""W12: `programs/uart.asm` when bytes come close together: short pauses at many rates, and a sender that is fast for so long that the queue is full.

Like test_data.py: in the model, on random data with fixed seeds, judged by the oracle with tolerance 0. The rules are those of test/programs/README.md.
"""
from __future__ import annotations

import random

import pytest

from w12_judge import accept, change

QUIET = [f"uo_out[{i}]" for i in (0, 1, 2, 3, 6, 7)] + [f"uio[{i}]" for i in range(8)]
FAULTS = 0x13  # LATE, ILL and PIN in STAT, architecture.md section 7
WAITING = 6  # so many bytes may wait: README.md


def frame(ui: dict[int, int], begin: int, byte: int, bit: int) -> None:
    for k, level in enumerate([0, *(byte >> i & 1 for i in range(8)), 1]):
        ui[begin + k * bit] = 0xFF if level else 0xF7


def echo(programs, bit: int, ui: dict[int, int], idle: list[int], data: list[int], free: int, what: str) -> None:
    program = programs("uart")
    threads = sorted({t["thread"] for t in program.certificate["threads"]})
    cycles = free + 15 * bit
    levels, stats = program.run(
        change("uart", bit), {t: program.entries(t)[-1] for t in threads},
        [f"{cycles - 20 + 2 * i} stat {t}" for i, t in enumerate(threads)], ui, {}, cycles)  # fmt: skip
    check = {"protocol": "uart", "pins": {"data": "uo_out[4]"}, "config": {"cycles_per_bit": bit, "idle_cycles": idle}, "expect": {"bytes": data}}
    accept(levels, check, QUIET, f"uart.asm, {bit} cycles per bit, {what}")
    assert not any(s & FAULTS for s in stats), f"{what}: expected no LATE, ILL or PIN, STAT of threads {threads} is {[f'{s:04x}' for s in stats]}"


@pytest.mark.parametrize("seed", range(3))
@pytest.mark.parametrize("bit", [60, 61, 62, 64, 87, 130, 260, 521])
def test_short_pauses(programs, bit, seed):
    """Pauses of 0 to 2 bit times between the received frames, so an echo begins 0 to 2 bit times after the one before.
    Bugs: a sender that looks for the next byte too late, or that sends it directly after the last one although it is due a few cycles later."""
    rng = random.Random(f"short pauses {bit} {seed}")
    at, free, ui, idle, data, pauses = 1000 + rng.randrange(8), 0, {}, [], [], []
    for _ in range(24):
        data.append(rng.randrange(256))
        frame(ui, at, data[-1], bit)
        begin = max(free, at + 12 * bit)
        idle.append(begin - free)
        free = begin + 10 * bit
        pauses.append(rng.choice([0, 1, 2, 3, rng.randrange(40), rng.randrange(2 * bit), rng.randrange(bit - 8, bit + 9)]))
        at += 10 * bit + pauses[-1]
    echo(programs, bit, ui, idle, data, free, f"seed {seed}, pauses {pauses}")


def test_full_queue(programs):
    """A sender that is 4 % fast, without pauses, until bytes are dropped; then a pause in which the queue runs empty, and three more bytes. At 521 cycles per bit, where the echoes are late by the
    most cycles. A byte is dropped if and only if 6 wait in the middle of its last data bit. The sender pauses for some cycles where an echo begins so close to it that the answer depends on the program.
    Bugs: a full queue that looks empty, so that all of it is lost; a byte that overwrites one that waits; more bytes in the queue than a signed 16-bit time difference allows."""
    rng = random.Random("full queue")
    bit, fast = 521, 500
    at, free, ui, idle, data, begins, dropped, most = 1000, 0, {}, [], [], [], [], 0

    def receive(byte: int, sender: int) -> None:
        nonlocal at, free, most
        looks = lambda: at + 8 * bit + bit // 2  # noqa: E731
        while any(looks() - 40 <= begin <= looks() + 80 for begin in begins[-8:]):
            at += 1
        frame(ui, at, byte, sender)
        waiting = sum(begin > looks() for begin in begins)
        most = max(most, waiting)
        if waiting >= WAITING:
            dropped.append(len(data) + len(dropped))
        else:
            begins.append(max(free, at + 12 * bit))
            idle.append(begins[-1] - free)
            free = begins[-1] + 10 * bit
            data.append(byte)
        at += 10 * sender

    while len(dropped) < 3:
        assert len(data) < 250, "the sender of this test never fills the queue"
        receive(rng.randrange(256), fast)
    at = free + 5 * bit
    for _ in range(3):
        receive(rng.randrange(256), bit)
    assert most == WAITING and dropped[-1] - dropped[0] > 2, "the test must see a full queue, and bytes that fit between those that do not"
    echo(programs, bit, ui, idle, data, free, f"{len(data) + len(dropped)} bytes received, numbers {dropped} came while {WAITING} waited")
