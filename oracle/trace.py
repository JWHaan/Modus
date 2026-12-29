"""Cycle-indexed pin levels, read from a VCD.

Cycle n is the interval from the n-th rising clock edge up to, not including, the next one. Its level
is the settled value just before that next edge. The unfinished interval after the last rising edge
has no settled value yet and is not part of the trace.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import TextIO

_PIN = re.compile(r"^([A-Za-z_][\w$.]*?)(?:\[(\d+)\])?$")
_RANGE = re.compile(r"^(.*?)\[(\d+)(?::(\d+))?\]$")
_TIMESCALE = re.compile(r"^(1|10|100)\s*(s|ms|us|ns|ps|fs)$")
_UNIT_S = {"s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12, "fs": 1e-15}
_NOT_WIRES = {"real", "realtime", "string", "event"}
_READ_BYTES = 1 << 24
_CLOCK_TOLERANCE = 0.001
_GLYPH = {"0": "_", "1": "-", "x": "x", "z": "z"}


class OracleError(Exception):
    """The oracle cannot judge. This is never an acceptance."""


class TraceError(OracleError):
    """The waveform is missing, malformed or incomplete."""


@dataclass(frozen=True)
class Edge:
    cycle: int  # first cycle that has the new level
    old: str
    new: str


@dataclass(frozen=True)
class _Bit:
    """One bit of a VCD variable: character `pos` of the value of identifier `ident`."""

    ident: str
    width: int
    pos: int


Change = tuple[int, str]  # (time, value)


@dataclass(frozen=True)
class _Unclean:
    """A cycle in which a pin changes after the clock edge, or more than once."""

    cycle: int
    delay: int  # from the clock edge to the first change, in time units
    again: bool


class PinTrace:
    """Levels per clock cycle. Pins are named `uo_out[4]`, `uio[2]` (reads `pad`) or `rst_n`."""

    def __init__(self, levels: dict[str, str], unclean: dict[str, list[_Unclean]], edge_times: list[int],
                 timescale_s: float | None) -> None:
        self._levels = levels
        self._unclean = unclean
        self._edge_times = edge_times  # empty when there is no time axis
        self._edges: dict[str, list[Edge]] = {}
        self.timescale_s = timescale_s
        self.n_cycles = len(next(iter(levels.values())))

    @classmethod
    def from_vcd(cls, path: str | Path, clock: str = "tb.clk", signals: list[str] | None = None) -> "PinTrace":
        """Read a VCD. Signals are named relative to the clock's scope; None loads that whole scope."""
        try:
            with open(path, encoding="utf-8", errors="strict") as f:
                return cls._read(f, clock, signals)
        except (OSError, UnicodeDecodeError) as e:
            raise TraceError(f"cannot read {path}: {e}") from e

    @classmethod
    def _read(cls, f: TextIO, clock: str, signals: list[str] | None) -> "PinTrace":
        timescale_s, scopes = _read_header(f)
        scope, _, clock_name = clock.rpartition(".")
        # Verilator may add a TOP scope around the test bench.
        prefix = next((p for p in (scope, f"TOP.{scope}") if (p, clock_name) in scopes), None)
        if prefix is None:
            raise TraceError(f"clock {clock} is not in the VCD")
        if signals is None:
            signals = [name for (where, name) in scopes if where == prefix and name.isidentifier()]
        bits: dict[str, _Bit] = {}
        for name in signals:
            where, _, leaf = f"{prefix}.{name}".rpartition(".")
            if (where, leaf) not in scopes:
                raise TraceError(f"signal {prefix}.{name} is not in the VCD")
            for index, bit in scopes[where, leaf].items():
                bits[_normal(name if index is None else f"{name}[{index}]")] = bit
        clock_bits = list(scopes[prefix, clock_name].values())
        if len(clock_bits) != 1:
            raise TraceError(f"clock {clock} is not one bit wide")

        widths = {b.ident: b.width for b in [*bits.values(), *clock_bits]}
        changes = _read_changes(f, widths)
        rising = _rising_edges(_bit_changes(changes[clock_bits[0].ident], 0))
        if len(rising) < 2:
            raise TraceError(f"clock {clock} has fewer than two rising edges")
        levels, unclean = {}, {}
        for pin, bit in bits.items():
            levels[pin], unclean[pin] = _sample(_bit_changes(changes[bit.ident], bit.pos), rising)
        return cls(levels, unclean, rising, timescale_s)

    @classmethod
    def from_levels(cls, levels: dict[str, list[int | str]]) -> "PinTrace":
        """Build a trace from one level per cycle and pin: 0, 1, '0', '1', 'x' or 'z'."""
        if not levels:
            raise TraceError("no signals")
        out = {}
        for pin, values in levels.items():
            text = [str(v) if type(v) in (int, str) else "?" for v in values]
            if bad := set(text) - set(_GLYPH):
                raise TraceError(f"{pin} has illegal levels {sorted(bad)}")
            out[_normal(pin)] = "".join(text)
        lengths = {len(v) for v in out.values()}
        if len(out) != len(levels) or len(lengths) != 1 or 0 in lengths:
            raise TraceError("signals must be distinct, non-empty and equally long")
        return cls(out, {pin: [] for pin in out}, [], None)

    def head(self, n_cycles: int) -> "PinTrace":
        """The first `n_cycles` cycles."""
        if n_cycles >= self.n_cycles:
            return self
        return PinTrace({pin: s[:n_cycles] for pin, s in self._levels.items()},
                        {pin: [u for u in found if u.cycle < n_cycles] for pin, found in self._unclean.items()},
                        self._edge_times, self.timescale_s)

    def __contains__(self, pin: str) -> bool:
        return _normal(pin) in self._levels

    def levels(self, pin: str) -> str:
        """All levels of a pin, one character per cycle."""
        try:
            return self._levels[_normal(pin)]
        except KeyError:
            raise TraceError(f"signal {pin} is not in the trace") from None

    def level(self, pin: str, cycle: int) -> str:
        if not 0 <= cycle < self.n_cycles:
            raise IndexError(f"cycle {cycle} is outside 0..{self.n_cycles - 1}")
        return self.levels(pin)[cycle]

    def edges(self, pin: str) -> list[Edge]:
        """Every cycle whose settled level differs from the cycle before."""
        pin = _normal(pin)
        if pin not in self._edges:
            s = self.levels(pin)
            runs = re.finditer(r"0+|1+|x+|z+", s)
            next(runs)
            self._edges[pin] = [Edge(m.start(), s[m.start() - 1], s[m.start()]) for m in runs]
        return self._edges[pin]

    def glitches(self, pin: str, output_delay_ns: float = 0) -> list[int]:
        """Cycles with more than one change, or with one later than `output_delay_ns` after the clock edge."""
        self.levels(pin)
        latest = 0.0
        if output_delay_ns and self._edge_times:
            latest = output_delay_ns * 1e-9 / self._time_unit() * (1 + 1e-9)  # not smaller by a rounding error
        return [u.cycle for u in self._unclean[_normal(pin)] if u.again or u.delay > latest]

    def shortest_period_ns(self) -> float | None:
        """None when there is no time axis."""
        if not self._edge_times:
            return None
        return min(b - a for a, b in pairwise(self._edge_times)) * self._time_unit() * 1e9

    def check_clock(self, clock_hz: int, start: int) -> None:
        """Raise unless the clock runs at `clock_hz` from cycle `start` on, within 0.1 percent.

        This holds for the average and for every single period; one period may be off by one more time
        unit, because a VCD rounds its timestamps. Traces made from levels have no time axis to compare.
        """
        if not self._edge_times:
            return
        want = 1 / (clock_hz * self._time_unit())
        periods = [b - a for a, b in pairwise(self._edge_times[start:])]
        mean, slack = sum(periods) / len(periods), _CLOCK_TOLERANCE * want
        if abs(mean - want) > slack or min(periods) < want - slack - 1 or max(periods) > want + slack + 1:
            asked, got, low, high = (f"{t * self._time_unit() * 1e9:.7g} ns" for t in (want, mean, min(periods), max(periods)))
            raise TraceError(f"clock_hz is {clock_hz}, a period of {asked}, but the recorded clock has {got} on "
                             f"average, {low} to {high}")

    def clock_rate(self, start: int) -> tuple[float, float] | None:
        """The average rate of the recorded clock in Hz from cycle `start` on, and its relative uncertainty of one time unit. None without a time axis."""
        times = self._edge_times[start:]
        if len(times) < 2:
            return None
        length = times[-1] - times[0]
        return (len(times) - 1) / (length * self._time_unit()), 1 / length

    def _time_unit(self) -> float:
        if self.timescale_s is None:
            raise TraceError("the VCD has no $timescale, so times in it are unknown")
        return self.timescale_s

    def window(self, pins: list[str], cycle: int, before: int = 12, after: int = 12) -> str:
        """ASCII waveform: `-` is 1, `_` is 0, and `^` marks the cycle."""
        first, last = max(0, cycle - before), min(self.n_cycles - 1, cycle + after)
        title = f"cycles {first}..{last}, ^ is cycle {cycle}"
        if self._edge_times and self.timescale_s and 0 <= cycle < self.n_cycles:
            title += f" at {self._edge_times[cycle] * self.timescale_s * 1e9:.10g} ns"
        pad = max(map(len, pins))
        rows = [f"{p:<{pad}}  " + "".join(_GLYPH[c] for c in self.levels(p)[first:last + 1]) for p in pins]
        return "\n".join([title, *rows, " " * (pad + 2 + cycle - first) + "^"])


def _normal(pin: str) -> str:
    """`uio[2]` is the resolved pad of that pin."""
    m = _PIN.match(pin)
    if not m:
        raise TraceError(f"bad pin name {pin!r}")
    name = "pad" if m[1] == "uio" else m[1]
    return name if m[2] is None else f"{name}[{int(m[2])}]"


Scopes = dict[tuple[str, str], dict[int | None, _Bit]]  # (scope, name) -> bit index -> bit


def _read_header(f: TextIO) -> tuple[float | None, Scopes]:
    """Read up to $enddefinitions."""
    scopes: Scopes = {}
    path: list[str] = []
    timescale_s = None
    for keyword, args in _directives(f):
        if keyword == "$enddefinitions":
            return timescale_s, scopes
        if keyword == "$timescale":
            m = _TIMESCALE.match("".join(args))
            if not m:
                raise TraceError(f"bad $timescale {' '.join(args)!r}")
            timescale_s = int(m[1]) * _UNIT_S[m[2]]
        elif keyword == "$scope":
            if len(args) != 2:
                raise TraceError(f"bad $scope {args}")
            path.append(args[1])
        elif keyword == "$upscope":
            if not path:
                raise TraceError("$upscope without $scope")
            path.pop()
        elif keyword == "$var":
            _declare(scopes, ".".join(path), args)
        elif keyword not in ("$date", "$version", "$comment", "$attrbegin", "$attrend"):
            raise TraceError(f"unknown VCD header keyword {keyword!r}")
    raise TraceError("VCD ends before $enddefinitions")


def _directives(f: TextIO) -> Iterator[tuple[str, list[str]]]:
    """Header sections `$keyword ... $end`. Stops reading right after the line with $enddefinitions."""
    keyword, args = "", []
    for line in f:
        for token in line.split():
            if not keyword:
                if not token.startswith("$"):
                    raise TraceError(f"unexpected {token!r} in the VCD header")
                keyword, args = token, []
            elif token == "$end":
                if keyword == "$enddefinitions" and not line.rstrip().endswith("$end"):
                    raise TraceError("value changes on the $enddefinitions line are not supported")
                yield keyword, args
                keyword = ""
            else:
                args.append(token)


def _declare(scopes: Scopes, scope: str, args: list[str]) -> None:
    """Handle `$var wire 8 # name [7:0]`, `name[7:0]`, `name [3]` and `name`."""
    if len(args) < 4 or not args[1].isdigit() or int(args[1]) < 1:
        raise TraceError(f"bad $var {args}")
    kind, width, ident, name = args[0], int(args[1]), args[2], "".join(args[3:])
    if kind in _NOT_WIRES:
        return
    m = _RANGE.match(name)
    indices: list[int | None]
    if m and m[3] is not None:
        left, right = int(m[2]), int(m[3])
        name, indices = m[1], list(range(left, right + 1) if left <= right else range(left, right - 1, -1))
    elif m and width == 1:
        name, indices = m[1], [int(m[2])]
    else:  # no range: a scalar, or a vector that starts at bit 0
        indices = [None] if width == 1 else list(range(width - 1, -1, -1))
    if len(indices) != width:
        raise TraceError(f"range and width of {scope}.{name} disagree")
    bits = scopes.setdefault((scope, name), {})
    for pos, index in enumerate(indices):
        bit = _Bit(ident, width, pos)
        if bits.setdefault(index, bit) != bit:
            raise TraceError(f"{scope}.{name} is declared twice")


def _read_changes(f: TextIO, widths: dict[str, int]) -> dict[str, list[Change]]:
    """Value changes of the wanted identifiers, one per timestamp: the last value wins."""
    changes: dict[str, list[Change]] = {ident: [] for ident in widths}
    time = 0
    value = None  # vector or real value that waits for its identifier
    in_comment = False
    last_line = "\n"
    while lines := f.readlines(_READ_BYTES):
        last_line = lines[-1]
        for token in "".join(lines).split():
            if in_comment:
                in_comment = token != "$end"
                continue
            if value is not None:
                ident, bits, value = token, value, None
            else:
                kind = token[0]
                if kind in "01xzXZ":
                    ident, bits = token[1:], kind
                    if not ident:
                        raise TraceError("value change without an identifier")
                elif kind == "#":
                    if not token[1:].isdigit() or int(token[1:]) < time:
                        raise TraceError(f"bad or decreasing timestamp {token!r}")
                    time = int(token[1:])
                    continue
                elif kind in "bBrRsS":
                    value = token[1:] if kind in "bB" else ""
                    continue
                elif token == "$comment":
                    in_comment = True
                    continue
                elif token in ("$dumpvars", "$dumpall", "$dumpon", "$dumpoff", "$end"):
                    continue
                else:
                    raise TraceError(f"unexpected {token!r} in the VCD")
            history = changes.get(ident)
            if history is None:
                continue
            bits = _extend(bits, widths[ident])
            if history and history[-1][0] == time:
                history[-1] = (time, bits)
            else:
                history.append((time, bits))
    if value is not None or in_comment or not last_line.endswith("\n"):
        raise TraceError("the VCD is cut off in the middle of a record")
    return changes


def _extend(bits: str, width: int) -> str:
    """IEEE 1364 rule for shortened vectors: x and z repeat, 0 and 1 are filled with 0."""
    bits = bits.lower()
    if not bits or len(bits) > width or bits.strip("01xz"):
        raise TraceError(f"bad value {bits!r} for a signal of {width} bits")
    return bits.rjust(width, bits[0] if bits[0] in "xz" else "0")


def _bit_changes(history: list[Change], pos: int) -> list[Change]:
    """Real changes of one bit of a vector. The first entry is its first known value."""
    out: list[Change] = []
    for time, bits in history:
        if not out or out[-1][1] != bits[pos]:
            out.append((time, bits[pos]))
    return out


def _rising_edges(clock: list[Change]) -> list[int]:
    rising = [time for (time, new) in clock[1:] if new == "1"]
    if rising and any(level in "xz" for time, level in clock if time > rising[0]):
        raise TraceError("the clock becomes x or z while running")
    return rising


def _sample(changes: list[Change], rising: list[int]) -> tuple[str, list[_Unclean]]:
    """Settled level per cycle, and the cycles that are not one change at the clock edge."""
    n_cycles = len(rising) - 1
    pieces: list[str] = []
    unclean: list[_Unclean] = []
    level, done, last_changed = "x", 0, -1
    for time, new in changes:
        cycle = bisect_right(rising, time) - 1  # -1 is before the first edge
        if cycle >= n_cycles:
            break
        if cycle > done:
            pieces.append(level * (cycle - done))
            done = cycle
        level = new
        if cycle >= 0 and cycle == last_changed:
            delay = unclean.pop().delay if unclean and unclean[-1].cycle == cycle else 0
            unclean.append(_Unclean(cycle, delay, True))
        elif cycle >= 0 and time != rising[cycle]:
            unclean.append(_Unclean(cycle, time - rising[cycle], False))
        last_changed = cycle
    pieces.append(level * (n_cycles - done))
    return "".join(pieces), unclean
