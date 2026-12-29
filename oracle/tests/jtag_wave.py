"""Reference waveforms of JTAG, written from the sheet without any code of the checker or the device.

A wave is a list of clocks (TMS, TDI, TDO, rest): the levels at the rising edge, and how many cycles longer than half a period TCK is low before it.
"""
from __future__ import annotations

TCK, TMS, TDI, TDO = "uio[5]", "uio[6]", "uio[7]", "ui_in[2]"
Clock = tuple[int, int, int, int]
RESET: list[Clock] = [(1, 1, 1, 0)] * 5 + [(0, 1, 1, 0)]


def idle(n: int) -> list[Clock]:
    return [(0, 1, 1, 0)] * n


def scan(ir: bool, n: int, tdi: int, tdo: int, rest: int = 0) -> list[Clock]:
    """From Run-Test/Idle through one register and back. `rest` more cycles come before the first clock and each sixteenth bit."""
    way = [1, 1, 0, 0] if ir else [1, 0, 0]
    out = [(tms, 1, 1, rest * (k == 0)) for k, tms in enumerate(way)]
    for k in range(n):
        out.append((1 if k + 1 == n else 0, tdi // 2**k % 2, tdo // 2**k % 2, rest if k and k % 16 == 0 else 0))
    return [*out, (1, 1, 1, rest), (0, 1, 1, 0)]


def levels(clocks: list[Clock], half: int = 10, delay: int = 1, begin: int = 20, rest: int = 40, tail: int = 40) -> dict[str, list[int]]:
    """The design drives its lines `begin` cycles after reset. It moves TMS and TDI with the falling edge, the device TDO `delay` cycles after it."""
    tck, tms, tdi, tdo = [1] * begin + [0] * rest, [1] * (begin + rest), [1] * (begin + rest), [1] * (begin + rest)
    fall = begin
    for k, (m, i, o, more) in enumerate(clocks):
        low = max(0, begin + rest - fall) if k == 0 else half + more  # the first clock rises after `rest`
        at = len(tck) - (low if k == 0 else 0)
        if k:
            tck += [0] * low
            tms += [m] * low
            tdi += [i] * low
            tdo += [o] * low
            tdo[at:at + delay] = [clocks[k - 1][2]] * delay
        else:
            for line, level in ((tms, m), (tdi, i), (tdo, o)):
                line[at + low - half:] = [level] * half
        for line, level in ((tck, 1), (tms, m), (tdi, i), (tdo, o)):
            line += [level] * half
        fall = len(tck)
    for line, level in ((tck, 0), (tms, clocks[-1][0]), (tdi, clocks[-1][1]), (tdo, 1)):
        line += [level] * tail
    n = len(tck)
    oe = [0] * begin + [1] * (n - begin)
    reset = [0] * 3
    wave = {"rst_n": reset + [1] * n, TCK: [1] * 3 + tck, TMS: [1] * 3 + tms, TDI: [1] * 3 + tdi, TDO: [1] * 3 + tdo}
    return wave | {f"uio_oe[{k}]": reset + oe for k in (5, 6, 7)}
