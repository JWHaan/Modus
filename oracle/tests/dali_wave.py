"""Reference waveforms of a DALI bus, written from the sheet without any code of the checker or the gear.

Times are in cycles at 60 MHz divided by 50, so Te is 500. A frame is drawn with one character per half bit.
"""
from __future__ import annotations

TE = 500
SPEEDUP = 50


def drawn(value: int, bits: int) -> str:
    """The start bit and `bits` bits: "_-" is a 1, "-_" is a 0."""
    text = "_-"
    for k in reversed(range(bits)):
        text += "_-" if value & (1 << k) else "-_"
    return text


def runs(text: str, lengths: list[int]) -> list[tuple[str, int]]:
    return [(c, lengths[k % len(lengths)]) for k, c in enumerate(text)]


def levels(parts: list[tuple], delay: int = 1, idle: int = 300, tail: int = 13000) -> dict[str, list[int]]:
    """`parts`: ("tx" or "rx", text, [half lengths]) and ("gap", cycles). A gap begins when the last half is over."""
    tx, rx = [1] * idle, [1] * idle
    for part in parts:
        if part[0] == "gap":
            tx += [1] * part[1]
            rx += [1] * part[1]
            continue
        for c, n in runs(part[1], part[2]):
            tx += [int(c == "-" or part[0] == "rx")] * n
            rx += [int(c == "-" or part[0] == "tx")] * n
    tx += [1] * tail
    rx += [1] * tail
    late = [1] * delay + tx[:-delay] if delay else tx
    bus = [a & b for a, b in zip(late, rx)]
    return {"rst_n": [0] * 3 + [1] * len(tx), "uo_out[6]": [1] * 3 + tx, "ui_in[7]": [1] * 3 + bus}
