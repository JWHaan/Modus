"""Reference waveforms of Serial Wire Debug, written from the sheet without any code of the checker or the target.

A wave is one character per clock: "0" and "1" from the host, "a" (0) and "b" (1) from the target, "." from nobody.
"""
from __future__ import annotations

CLK, DIO = 5, 6
CONNECT = "1" * 50 + "00"


def byte(value: int) -> str:
    return "".join("1" if value & (1 << k) else "0" for k in range(8))


def word(value: int, flip: bool = False) -> str:
    bits = format(value, "032b")[::-1]
    return bits + str((bits.count("1") + flip) % 2)


def by_target(bits: str) -> str:
    return bits.replace("0", "a").replace("1", "b")


def read(request: int, value: int, flip: bool = False) -> str:
    return byte(request) + "." + "baa" + by_target(word(value, flip)) + "."


def write(request: int, value: int, flip: bool = False) -> str:
    return byte(request) + "." + "baa" + "." + word(value, flip)


def levels(clocks: str, half: int = 10, delay: int = 1, rest: int = 40, tail: int = 60) -> dict[str, list[int]]:
    """The host changes SWDIO with the falling edge, the target `delay` cycles after the rising edge before its bit."""
    n = rest + 2 * half * len(clocks) + tail
    clk, oe, out = [1] * n, [0] * n, [0] * n
    toe, tout = [0] * n, [0] * n
    for k, c in enumerate(clocks):
        fall = rest + 2 * half * k
        for i in range(fall, fall + half):
            clk[i] = 0
        if c in "01":
            for i in range(fall, fall + 2 * half):
                oe[i], out[i] = 1, int(c)
        elif c in "ab":
            for i in range(fall - half + delay, fall + half + delay):
                toe[i], tout[i] = 1, int(c == "b")
    if clocks[-1] in "01":  # the host keeps the line as it is
        for i in range(rest + 2 * half * len(clocks), n):
            oe[i], out[i] = 1, int(clocks[-1])
    line = [o if e else t if te else 1 for o, e, t, te in zip(out, oe, tout, toe)]
    reset = [0] * 3
    wave = {"rst_n": reset + [1] * n, f"uio[{CLK}]": [1] * 3 + clk, f"uio_oe[{CLK}]": [1] * (n + 3), f"uio[{DIO}]": [1] * 3 + line,
            f"uio_oe[{DIO}]": reset + oe, f"uio_out[{DIO}]": reset + out, f"peer_oe[{DIO}]": reset + toe}
    return wave
