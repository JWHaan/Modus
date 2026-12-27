"""Reference waveforms of the NEC protocol, written from the sheet without any code of the checker or the remote.

A signal is a list of lengths in cycles: burst, space, burst, ... The unit T is 675 cycles: 562.5 us at 60 MHz, divided by 50.
"""
from __future__ import annotations

UNIT, SPEEDUP = 675, 50
REPEAT = [16, 4, 1]


def units(data: list[int]) -> list[int]:
    out = [16, 8]
    for byte in data:
        for bit in format(byte, "08b")[::-1]:
            out += [1, 3 if bit == "1" else 1]
    return out + [1]


def scaled(shape: list[int], unit: int = UNIT, longer: int = 0) -> list[int]:
    return [n * unit + (-longer if k % 2 else longer) for k, n in enumerate(shape)]


def line(signals: list[tuple[int, list[int]]], n: int, pin: str = "ui_in[2]", on: int = 0) -> dict[str, list[int]]:
    """`signals`: (first cycle, lengths)."""
    out = [1 - on] * n
    for at, lengths in signals:
        level = on
        for length in lengths:
            out[at:at + length] = [level] * length
            at += length
            level = 1 - level
    assert len(out) == n
    return {"rst_n": [0] * 3 + [1] * n, pin: [1 - on] * 3 + out}


def light(starts: list[tuple[int, int]], n: int, period: int, on_cycles: int, pin: str = "uo_out[7]") -> dict[str, list[int]]:
    """A carrier: (first cycle, number of periods) for each burst; the light is on at level 0."""
    out = [1] * n
    for at, periods in starts:
        for k in range(periods):
            out[at + k * period:at + k * period + on_cycles] = [0] * on_cycles
    return {"rst_n": [0] * 3 + [1] * n, pin: [1] * 3 + out}
