"""UART (asynchronous serial) checker.

Idle is 1. A frame is a start bit (0), the data bits, an optional parity bit and one or two stop bits
(1). Boundary k of a frame lies at start + k * cycles_per_bit; every edge must land on the cycle
nearest to a boundary. A frame may start at any cycle once the previous stop bits are complete;
`idle_cycles` gives each start edge one legal time, counted from the last boundary of the frame before.
"""
from __future__ import annotations

from bisect import bisect_left
from fractions import Fraction
from math import ceil, floor

from oracle.check import ConfigError, Violation, choice, fields, hexes, idle_times, integer, settled, words
from oracle.trace import PinTrace


def check(trace: PinTrace, start: int, pins: dict[str, str], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    c = fields(config, "uart config", ("cycles_per_bit",), {
        "data_bits": 8, "parity": "none", "stop_bits": 1, "lsb_first": True, "tolerance_cycles": 0,
        "idle_cycles": None})
    data_bits = integer(c["data_bits"], "data_bits", 5, 9)
    choice(c["parity"], "parity", ("none", "even", "odd"))
    choice(c["stop_bits"], "stop_bits", (1, 2))
    choice(c["lsb_first"], "lsb_first", (True, False))
    period = _period(c["cycles_per_bit"])
    tolerance = integer(c["tolerance_cycles"], "tolerance_cycles", 0)
    if tolerance and 2 * tolerance + 1 >= period:
        raise ConfigError("tolerance_cycles must be well below half a bit")
    expected = words(fields(expect, "uart expect", ("bytes",), {})["bytes"], "bytes", data_bits)
    idle = idle_times(c["idle_cycles"], len(expected), later=0) if "idle_cycles" in config else [None] * len(expected)
    free_from = Fraction(start)  # the end of reset, then the ideal end of each frame

    pin = pins["data"]
    line = trace.levels(pin)
    start = settled(trace, start, {pin: "1"}, settle_cycles)
    if line[start] != "1":
        raise Violation("UART_IDLE_LEVEL", "the line is not idle high when reset ends", start, pin, "1", line[start])
    edges = [e.cycle for e in trace.edges(pin)]
    seen: list[int] = []
    at = start
    while (begin := line.find("0", at)) >= 0:
        if len(seen) == len(expected):
            raise Violation("UART_EXTRA_DATA", f"a frame starts after the {len(expected)} expected bytes",
                            begin, pin, hexes(expected), "one more start bit")
        frame = _Frame(pin, line, edges, begin, period, tolerance)
        gap, want = idle[len(seen)], expected[len(seen)]
        if gap is not None and abs(begin - free_from - gap) > frame.slack:
            raise Violation("UART_IDLE_TIME", f"the idle time before byte {len(seen)} is off", begin, pin,
                            f"{gap} cycles", f"{float(begin - free_from):g} cycles")
        seen.append(_data(frame, len(seen), want, data_bits, c["parity"], c["lsb_first"]))
        at = _stop(frame, c["stop_bits"])
        free_from = frame.boundary(frame.index + 1)
    if len(seen) < len(expected):
        raise Violation("UART_MISSING_DATA", f"only {len(seen)} of {len(expected)} bytes were sent",
                        trace.n_cycles - 1, pin, hexes(expected), hexes(seen))


def _period(value: object) -> Fraction:
    if type(value) not in (int, float) or not 1 <= value < 1e9:
        raise ConfigError(f"cycles_per_bit must be a number of at least 1, not {value!r}")
    return Fraction(str(value))  # 520.8333 means the decimal number, not its binary approximation


class _Frame:
    """Walks through one frame bit by bit, checking every edge on the way."""

    def __init__(self, pin: str, line: str, edges: list[int], begin: int, period: Fraction, tolerance: int) -> None:
        self.pin, self.line, self.begin, self.period = pin, line, begin, period
        self.slack = Fraction(1, 2) + tolerance  # an edge sits on a whole cycle, a boundary need not
        self.edges = edges
        self.next_edge = bisect_left(edges, begin) + 1
        self.index = -1

    def edge(self, i: int) -> int | None:
        return self.edges[i] if i < len(self.edges) else None

    def boundary(self, k: int) -> Fraction:
        return self.begin + k * self.period

    def on_boundary(self, cycle: int, k: int) -> bool:
        return abs(cycle - self.boundary(k)) <= self.slack

    def bit(self, what: str) -> str:
        """Level of the next bit. All its edges must sit on one of its two boundaries."""
        self.index += 1
        middle = floor(self.boundary(self.index) + self.period / 2)
        while (edge := self.edge(self.next_edge)) is not None and edge <= middle:
            self._check_edge(edge, self.index, what)
            self.next_edge += 1
        if middle >= len(self.line):
            raise Violation("UART_TRUNCATED", f"the trace ends inside the {what}", len(self.line) - 1, self.pin,
                            f"cycle {middle}", f"cycle {len(self.line) - 1}")
        return self.line[middle]

    def _check_edge(self, edge: int, k: int, what: str) -> None:
        previous, following = self.edges[self.next_edge - 1], self.edge(self.next_edge + 1)
        if edge - previous < self.period / 2:
            raise Violation("UART_SHORT_PULSE", f"a pulse of {edge - previous} cycles in the {what}", previous,
                            self.pin, f"{float(self.period):g} cycles", f"{edge - previous} cycles")
        if self.on_boundary(edge, k):
            return
        if following is not None and following - edge < self.period / 2:
            raise Violation("UART_SHORT_PULSE", f"a pulse of {following - edge} cycles in the {what}", edge,
                            self.pin, f"{float(self.period):g} cycles", f"{following - edge} cycles")
        # An edge past the middle of the bit before belongs to this boundary and is early.
        ideal = self.boundary(k)
        raise Violation("UART_BIT_TIMING", f"the edge at the start of the {what} is {float(edge - ideal):+g} cycles off",
                        edge, self.pin, f"cycle {float(ideal):g}", f"cycle {edge}")


def _data(frame: _Frame, index: int, want: int, data_bits: int, parity: str, lsb_first: bool) -> int:
    frame.bit(f"start bit of byte {index}")
    bits = [frame.bit(f"data bit {i} of byte {index}") for i in range(data_bits)]
    value = int("".join(reversed(bits) if lsb_first else bits), 2)
    if value != want:
        raise Violation("UART_DATA", f"byte {index} is 0x{value:02X}, not 0x{want:02X}", frame.begin, frame.pin,
                        f"0x{want:02X}", f"0x{value:02X}")
    if parity != "none":
        # Even parity makes the number of ones, parity bit included, even.
        level = str((want.bit_count() + (parity == "odd")) % 2)
        got = frame.bit(f"parity bit of byte {index}")
        if got != level:
            raise Violation("UART_PARITY", f"byte {index} has the wrong {parity} parity bit",
                            floor(frame.boundary(frame.index)), frame.pin, level, got)
    return value


def _stop(frame: _Frame, stop_bits: int) -> int:
    """Check the stop bits and return the first cycle where a new frame may start."""
    first = frame.index + 1
    for i in range(stop_bits):
        if frame.bit(f"stop bit {i + 1}") != "1":
            raise Violation("UART_STOP_MISSING", f"stop bit {i + 1} is 0", floor(frame.boundary(frame.index)),
                            frame.pin, "1", "0")
    ideal = frame.boundary(first + stop_bits)
    end = ceil(ideal - frame.slack)
    edge = frame.edge(frame.next_edge)
    if edge is not None and edge < end:
        raise Violation("UART_STOP_SHORT", f"the line falls {float(ideal - edge):g} cycles before the stop bit ends",
                        edge, frame.pin, f"cycle {float(ideal):g}", f"cycle {edge}")
    if len(frame.line) < end:
        raise Violation("UART_TRUNCATED", "the trace ends inside the stop bit", len(frame.line) - 1, frame.pin,
                        f"cycle {end}", f"cycle {len(frame.line) - 1}")
    return end
