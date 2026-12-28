"""Reference waveforms of MDIO clause 22, written from the sheet without any code of the checker or the device.

A wave is one character per clock of MDC: "0" and "1" from the controller, "a" (0) and "b" (1) from the design (a PHY), "p" (0) and
"q" (1) from another PHY, "." from nobody. The design is the only one that changes uio_oe and uio_out.
"""
from __future__ import annotations

MDC, MDIO = "ui_in[2]", 6
PREAMBLE = "1" * 32


def bits(value: int, width: int) -> str:
    """Most significant bit first."""
    return format(value, f"0{width}b")


def head(op: str, phy: int, reg: int) -> str:
    return "01" + op + bits(phy, 5) + bits(reg, 5)


def write(phy: int, reg: int, data: int, preamble: str = PREAMBLE) -> str:
    return preamble + head("01", phy, reg) + "10" + bits(data, 16)


def read(phy: int, reg: int, data: int, preamble: str = PREAMBLE) -> str:
    """A read that the design answers."""
    return preamble + head("10", phy, reg) + "." + ("0" + bits(data, 16)).replace("0", "a").replace("1", "b")


def other(phy: int, reg: int, data: int, preamble: str = PREAMBLE) -> str:
    """A read that another PHY answers."""
    return preamble + head("10", phy, reg) + "." + ("0" + bits(data, 16)).replace("0", "p").replace("1", "q")


def silent(phy: int, reg: int, preamble: str = PREAMBLE) -> str:
    """A read that nobody answers."""
    return preamble + head("10", phy, reg) + "." * 18


def rises(n: int, low: int = 12, high: int = 12, rest: int = 40, longer: dict[int, int] | None = None) -> list[int]:
    """The cycle of each rising edge of MDC, counted in the trace. `longer` adds low time before a clock."""
    out, at = [], 3 + rest
    for k in range(n):
        at += (longer or {}).get(k, 0) + low
        out.append(at)
        at += high
    return out


def levels(clocks: str, low: int = 12, high: int = 12, delay: int = 12, setup: int | None = None, hold: int | None = None,
           phy_delay: int = 18, rest: int = 40, tail: int = 60, longer: dict[int, int] | None = None) -> dict[str, list[int]]:
    """The design changes MDIO `delay` cycles after the rising edge before its bit.

    The controller keeps a bit `hold` cycles after its rising edge (default: up to the falling edge). With `setup` the next
    bit is there only that long before its edge; in between the line has its inverse.
    """
    hold = high if hold is None else hold
    edge = rises(len(clocks), low, high, rest, longer)
    n = edge[-1] + high + tail
    clk = [0] * n
    for at in edge:
        clk[at:at + high] = [1] * high
    oe, out, toe, tout = [0] * n, [0] * n, [0] * n, [0] * n

    def fill(line_oe: list[int], line: list[int], begin: int, end: int, level: int) -> None:
        line_oe[begin:end] = [1] * (end - begin)
        line[begin:end] = [level] * (end - begin)

    for k, c in enumerate(clocks):
        before = edge[k - 1] if k else 3
        if c in "ab":
            fill(oe, out, before + delay, edge[k] + delay, int(c == "b"))
        elif c in "pq":
            fill(toe, tout, before + phy_delay, edge[k] + phy_delay, int(c == "q"))
        elif c in "01":
            begin = before + (hold if k else 0)
            if k and clocks[k - 1] not in "01":
                begin = before + max(hold, delay + 1, 19)  # whoever had the line has let go by now
            end = edge[k] + (hold if k + 1 == len(clocks) or clocks[k + 1] in "01" else min(hold, phy_delay))
            if setup is None:
                fill(toe, tout, begin, end, int(c))
            else:
                fill(toe, tout, begin, edge[k] - setup, 1 - int(c))
                fill(toe, tout, edge[k] - setup, end, int(c))
    line = [o if e else t if te else 1 for o, e, t, te in zip(out, oe, tout, toe)]
    reset = [0] * 3
    wave = {"rst_n": reset + [1] * (n - 3), MDC: clk, f"uio[{MDIO}]": line, f"uio_oe[{MDIO}]": oe,
            f"uio_out[{MDIO}]": out, f"peer_oe[{MDIO}]": toe}
    wave["rst_n"] = wave["rst_n"][:n]
    return wave
