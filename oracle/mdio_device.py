"""The other side of MDIO (test/surprise/sheets/mdio.md): the controller that makes MDC, and other PHYs on the same line.

In the style of oracle/devices.py: `step(levels)` gets the levels of cycle n and returns what is driven in cycle n + 1. Cycle 0 is
the first cycle in which `rst_n` is 1. The whole row of clocks is fixed before it begins; this side does not look at the line, so it
does the same with any design. It stimulates; it never judges.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

from oracle.check import ConfigError, fields, integer, items

Drives = dict[str, int | None]
LATEST = 18  # cycles: 300 ns, the latest moment at which a PHY may still move or hold the line


@dataclass(frozen=True)
class _Bit:
    source: str  # "controller", "phy" (another PHY, played here) or "open" (nobody here drives)
    level: int | None
    pause: int = 0  # extra low time of MDC before the rising edge of this clock


class MdioController:
    """Plays `sequence`: `{read: {phy, reg, data, preamble, pauses}}`, `{write: {...}}`, `{bits: "0101"}`, `{idle: n}`.

    For a read, `data` is what another PHY answers if `phy` is not `dut_phy`. For `dut_phy` this side lets the line go, and `data`
    is not used. `data` null: nobody else drives. `pauses` is a list of [clock of the frame, cycles]: MDC stays low that much longer
    before that rising edge. Clock 0 is the first preamble bit.

    `low_cycles` and `high_cycles` are the halves of MDC, `delay_cycles` the cycle in which the first low half begins. The controller
    keeps a bit `hold_cycles` after its rising edge (default: up to the falling edge). With `setup_cycles` the new bit is there only
    that long before the next rising edge, and in between the line has the inverse of it. Another PHY moves the line `phy_delay_cycles`
    after a rising edge. `glitches` are [clock, offset, length]: the line has the wrong level for `length` cycles, `offset` cycles
    after the rising edge of the clock before clock number `clock`.
    """

    reads: tuple[str, ...] = ()

    def __init__(self, config: dict) -> None:
        c = fields(config, "mdio_controller config", ("sequence", "dut_phy"), {
            "low_cycles": 12, "high_cycles": 12, "hold_cycles": None, "setup_cycles": None, "delay_cycles": 100,
            "phy_delay_cycles": LATEST, "glitches": []})
        for key in ("low_cycles", "high_cycles", "delay_cycles"):
            integer(c[key], key, 1)
        integer(c["dut_phy"], "dut_phy", 0, 31)
        integer(c["phy_delay_cycles"], "phy_delay_cycles", 1)
        self.low, self.high = c["low_cycles"], c["high_cycles"]
        self.hold = self.high if c["hold_cycles"] is None else integer(c["hold_cycles"], "hold_cycles", 0)
        self.setup = None if c["setup_cycles"] is None else integer(c["setup_cycles"], "setup_cycles", 0)
        period = self.low + self.high
        if max(self.hold, c["phy_delay_cycles"]) + (self.setup or 0) >= period or self.hold >= period:
            raise ConfigError("hold_cycles, setup_cycles and phy_delay_cycles must fit into one MDC period")
        self.delay, self.phy_delay = c["delay_cycles"], c["phy_delay_cycles"]
        self.bits = _bits(c["sequence"], c["dut_phy"])
        self.rises = self._rises()
        self.changes = self._line()
        for given in c["glitches"]:
            self._glitch(given)
        self.now = -1
        self.mdio: int | None = None

    def rest(self) -> Drives:
        return {"mdc": 0, "mdio": None}

    def step(self, levels: dict[str, int | None]) -> Drives:
        self.now += 1
        cycle = self.now + 1
        if cycle in self.changes:
            self.mdio = self.changes[cycle]
        return {"mdc": self._clock(cycle), "mdio": self.mdio}

    def end(self) -> int:
        """The first cycle after the last high half of MDC."""
        return self.rises[-1] + self.high

    def _clock(self, cycle: int) -> int:
        k = bisect_right(self.rises, cycle)
        return int(k > 0 and cycle < self.rises[k - 1] + self.high)

    def _rises(self) -> list[int]:
        out, begin = [], self.delay
        for bit in self.bits:
            out.append(begin + bit.pause + self.low)
            begin = out[-1] + self.high
        return out

    def _line(self) -> dict[int, int | None]:
        """Cycle -> what this side drives from that cycle on."""
        changes: dict[int, int | None] = {self.delay: self.bits[0].level}
        for k in range(1, len(self.bits)):
            before, bit, rise = self.bits[k - 1], self.bits[k], self.rises[k - 1]
            if before.source == "phy" and bit.source != "phy":  # the other PHY lets go; the controller waits for that
                changes[rise + self.phy_delay] = None
                changes[rise + max(self.hold, LATEST + 1)] = bit.level
            elif bit.source == "phy":
                changes[rise + self.phy_delay] = bit.level
            elif before.source == "open" and bit.source == "controller":  # the design may still drive
                changes[rise + max(self.hold, LATEST + 1)] = bit.level
            else:
                self._controller_change(changes, k)
        last = self.bits[-1]
        changes[self.rises[-1] + (self.phy_delay if last.source == "phy" else self.hold)] = None
        return changes

    def _controller_change(self, changes: dict[int, int | None], k: int) -> None:
        rise, level = self.rises[k - 1] + self.hold, self.bits[k].level
        if self.setup is None or level is None or self.bits[k - 1].level is None:
            changes[rise] = level
            return
        changes[rise] = 1 - level
        changes[self.rises[k] - self.setup] = level

    def _glitch(self, given: object) -> None:
        if not isinstance(given, list) or len(given) != 3:
            raise ConfigError("a glitch is [clock, offset, length]")
        clock = integer(given[0], "glitch clock", 1, len(self.bits) - 1)
        offset, length = integer(given[1], "glitch offset", 1), integer(given[2], "glitch length", 1)
        begin = self.rises[clock - 1] + offset
        end = begin + length
        if end >= self.rises[clock] or self.bits[clock].source != "controller":
            raise ConfigError("a glitch must end before its rising edge, in a clock of the controller")
        held = [self.changes[c] for c in sorted(self.changes) if c <= begin][-1]
        inside = sorted(c for c in self.changes if begin < c <= end)
        after = self.changes[inside[-1]] if inside else held
        for c in inside:
            del self.changes[c]
        self.changes[begin] = 0 if held is None else 1 - held
        self.changes[end] = after


def _bits(sequence: object, own: int) -> list[_Bit]:
    out: list[_Bit] = []
    for i, op in enumerate(items(sequence, "sequence")):
        if not isinstance(op, dict) or len(op) != 1:
            raise ConfigError(f"sequence[{i}] must be one operation, not {op!r}")
        (kind, value), = op.items()
        if kind == "idle":
            out += [_Bit("open", None)] * integer(value, "idle", 1)
        elif kind == "bits":
            if not isinstance(value, str) or not value or value.strip("01"):
                raise ConfigError("bits must be a text of 0 and 1")
            out += _controller(value)
        elif kind in ("read", "write"):
            out += _frame(kind, value, own)
        else:
            raise ConfigError(f"sequence[{i}]: unknown operation {kind!r}")
    return out


def _controller(text: str) -> list[_Bit]:
    return [_Bit("controller", int(b)) for b in text]


def _frame(kind: str, value: object, own: int) -> list[_Bit]:
    f = fields(value, kind, ("phy", "reg", "data"), {"preamble": 32, "pauses": []})
    phy, reg = integer(f["phy"], "phy", 0, 31), integer(f["reg"], "reg", 0, 31)
    data = None if f["data"] is None else integer(f["data"], "data", 0, 0xFFFF)
    head = "1" * integer(f["preamble"], "preamble", 0) + "01" + ("10" if kind == "read" else "01")
    out = _controller(head + format(phy, "05b") + format(reg, "05b"))
    if kind == "write":
        if data is None:
            raise ConfigError("a write needs data")
        out += _controller("10" + format(data, "016b"))
    elif data is None or phy == own:
        out += [_Bit("open", None)] * 18
    else:
        out += [_Bit("open", None)] + [_Bit("phy", int(b)) for b in "0" + format(data, "016b")]
    for given in f["pauses"]:
        if not isinstance(given, list) or len(given) != 2:
            raise ConfigError("a pause is [clock, cycles]")
        at = integer(given[0], "pause clock", 0, len(out) - 1)
        out[at] = _Bit(out[at].source, out[at].level, integer(given[1], "pause cycles", 1))
    return out
