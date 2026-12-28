"""Reference waveforms of MIL-STD-1553B, written from the sheet without any code of the checker or the controller.

A transmission is a list of stretches [level, cycles], level "+" or "-". The tests change single stretches, place the
transmissions on the two pairs of lines and leave the rest quiet.
"""
from __future__ import annotations

from itertools import groupby

RXP, RXN, TXP, TXN = "ui_in[2]", "ui_in[7]", "uo_out[6]", "uo_out[7]"
HALF = 30
WORD = 20 * 2 * HALF  # 1,200 cycles
MID_SYNC = 3 * HALF  # from the start of a word
MID_PARITY = WORD - HALF


def word(value: int, command: bool, flip: bool = False) -> str:
    ones = sum(value >> k & 1 for k in range(16))
    bits = [value >> k & 1 for k in range(15, -1, -1)] + [(ones + 1 + flip) & 1]
    sync = "+++---" if command else "---+++"
    return sync + "".join("+-" if bit else "-+" for bit in bits)


def stretches(*words: str) -> list[list]:
    return [[level, HALF * len(list(run))] for level, run in groupby("".join(words))]


def message(first: int, *data: int) -> list[list]:
    """A command or status word and the data words behind it."""
    return stretches(word(first, True), *(word(value, False) for value in data))


def length(sent: list[list]) -> int:
    return sum(cycles for _, cycles in sent)


def middle(sent: list[list], start: int) -> int:
    """The crossing in the middle of the last parity bit: the last change from one level to the other."""
    return start + length(sent) - sent[-1][1]


def answer_at(sent: list[list], start: int, response: int, reply: list[list]) -> int:
    """The first cycle of a reply whose mid-sync crossing comes `response` cycles after the middle above."""
    return middle(sent, start) + response - reply[0][1]


def levels(rx: list[tuple], tx: list[tuple], tail: int = 2000) -> dict[str, list[int]]:
    """`rx` and `tx` are lists of (start cycle, stretches). Three cycles of reset come first."""
    end = max((start + length(sent) for start, sent in [*rx, *tx]), default=0) + tail
    wave = {"rst_n": [0] * 3 + [1] * (end - 3), **{pin: [0] * end for pin in (RXP, RXN, TXP, TXN)}}
    for pair, all_sent in (((RXP, RXN), rx), ((TXP, TXN), tx)):
        for start, sent in all_sent:
            at = start
            for level, cycles in sent:
                pin = pair[0] if level == "+" else pair[1]
                wave[pin][at:at + cycles] = [1] * cycles
                at += cycles
    return wave
