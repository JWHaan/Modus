"""PS/2 checker for a device (a keyboard or a mouse), seen from CLK and DATA and from who pulls them low.

Rules are those of test/surprise/sheets/ps2.md. The design is the device: it makes the clock in both directions. The host stops it by pulling
CLK low, and asks to send by pulling DATA low as well. Both lines are open drain: nobody drives a 1.
"""
from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from oracle.check import ConfigError, Violation, choice, fields, integer, items, settled
from oracle.limits import SPEED_KEYS, Limits, match
from oracle.trace import PinTrace

TIMES = {"clock_low": (30_000, 50_000), "clock_high": (30_000, 50_000), "data_after_rise": (5_000, None),
         "data_before_fall": (5_000, 25_000), "idle_before_start": (50_000, None),
         "response": (None, 15_000_000), "after_release": (5_000, None),  # from the begin of the stop of the host, and from its end
         "host_settle": (0, 1_000),  # the host may still move DATA so long after the rising edge
         "inhibit": (100_000, None), "notice": (0, 25_000), "let_go": (0, 100_000), "ack_release": (0, 50_000)}
EXACT = ("low_cycles", "high_cycles", "data_cycles", "lead_cycles")
REACTION = 11  # cycles, not divided by `speedup`: a pull that comes so shortly before a change of a pin, or later, no program of the chip can heed (ps2.md)
CLOCKS = 11  # start, 8 data bits, parity, stop; from the host: 8 data bits, parity, stop, acknowledge. One more for each clock with a low stop bit
NAMES = ("start bit", *(f"data bit {k}" for k in range(8)), "parity bit", "stop bit")
CODES = ("PS2_START", *["PS2_DATA"] * 8, "PS2_PARITY", "PS2_STOP")

_NOT_ENABLED = str.maketrans("xz", "00")
_NOT_ZERO = str.maketrans("xz", "11")

Span = tuple[int, int]  # [begin, end) in cycles


@dataclass(frozen=True)
class _Op:
    kind: str  # "send", "receive"
    bits: str  # what DATA is in each of the clocks, as far as the scenario knows
    what: str
    stopped: bool = False  # the host stops it by pulling CLK low
    clocks: int | None = None  # so many clocks came before it stopped
    low_stop: int = 0  # the host holds DATA low for so many clocks more, where the stop bit belongs

    @property
    def total(self) -> int:
        return CLOCKS + self.low_stop


def check(trace: PinTrace, start: int, pins: dict[str, str], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    c = fields(config, "ps2 config", ("clock_hz",), {**SPEED_KEYS, "exact": None})
    limits = Limits(TIMES, {"clock_hz": c["clock_hz"], "speedup": c["speedup"]})
    exact, tolerance = dict.fromkeys(EXACT), 0
    if c["exact"] is not None:
        given = fields(c["exact"], "ps2 exact", (), {**exact, "tolerance_cycles": 0})
        exact = {k: v if v is None else integer(v, k, 1) for k, v in given.items() if k in EXACT}
        tolerance = integer(given["tolerance_cycles"], "tolerance_cycles", 0)
    for pin in pins.values():
        if not pin.startswith("uio["):
            raise ConfigError(f"ps2 needs bidirectional pins, {pin} is not one")
        for name in ("uio_oe", "uio_out", "peer_oe", "peer_out"):
            if name + pin[3:] not in trace:
                raise ConfigError(f"ps2 needs {name} in the trace, to know who pulls {pin} low")
    ops = _ops(expect)
    start = settled(trace, start, {pins["clk"]: "1", pins["data"]: "1"}, settle_cycles)
    _Bus(trace, start, pins["clk"], pins["data"], limits, exact, tolerance).run(ops)


def _ops(expect: object) -> list[_Op]:
    out = []
    for i, op in enumerate(items(fields(expect, "ps2 expect", ("transfers",), {})["transfers"], "transfers")):
        if not isinstance(op, dict):
            raise ConfigError(f"transfers[{i}] must be a mapping, not {op!r}")
        kind = "send" if "send" in op else "receive"
        f = fields(op, f"transfers[{i}]", (kind,), {"stopped": False, "clocks": None, **({"wrong_parity": False, "low_stop": 0} if kind == "receive" else {})})
        value = integer(f[kind], f"transfers[{i}].{kind}", 0, 0xFF)
        choice(f["stopped"], "stopped", (True, False))
        low_stop = integer(f.get("low_stop", 0), "low_stop", 0)
        if f["clocks"] is not None:
            integer(f["clocks"], "clocks", 0, CLOCKS + low_stop - 1)
            if not f["stopped"]:
                raise ConfigError("clocks belongs to a transfer that is stopped")
        parity = 1 - value.bit_count() % 2
        if kind == "receive":
            parity ^= choice(f["wrong_parity"], "wrong_parity", (True, False))
        data = format(value, "08b")[::-1] + str(parity) + "0" * low_stop + "1"
        out.append(_Op(kind, "0" + data if kind == "send" else data + "0", f"{kind} 0x{value:02X} (number {i})", f["stopped"], f["clocks"], low_stop))
    return out


def _spans(levels: str, begin: int) -> list[Span]:
    """The runs of "1" from `begin` on."""
    return [m.span() for m in re.compile("1+").finditer(levels, begin)]


class _Bus:
    def __init__(self, trace: PinTrace, start: int, clk: str, data: str, limits: Limits, exact: dict, tolerance: int) -> None:
        self.trace, self.start, self.clk, self.data = trace, start, clk, data
        self.limits, self.exact, self.tolerance = limits, exact, tolerance
        self.n = trace.n_cycles
        self.line = {clk: trace.levels(clk), data: trace.levels(data)}
        self.pulses = _spans(self._low("uio", clk), start)  # the design pulls CLK low
        self.pulls = _spans(self._low("uio", data), start)  # the design pulls DATA low
        self.stops = _spans(self._low("peer", clk), start)  # the host pulls CLK low
        self.asks = _spans(self._low("peer", data), start)

    def _driven(self, side: str, pin: str, high: bool) -> str:
        """"1" in each cycle in which this side drives the pin to this level. A level that is not 0 counts as high."""
        oe, out = self.trace.levels(f"{side}_oe{pin[3:]}"), self.trace.levels(f"{side}_out{pin[3:]}")
        enabled = int(oe.translate(_NOT_ENABLED), 2)
        ones = int(out.translate(_NOT_ZERO), 2)
        return format(enabled & ones if high else enabled & ~ones, f"0{self.n}b")

    def _low(self, side: str, pin: str) -> str:
        return self._driven(side, pin, False)

    def run(self, ops: list[_Op]) -> None:
        for pin in (self.clk, self.data):
            if self.line[pin][self.start] != "1":
                raise Violation("PS2_IDLE_LEVEL", f"{pin} is low at the start", self.start, pin, "1", self.line[pin][self.start])
        problems = [self._drives_high(), self._short_stop()]
        try:
            t = self.start
            for op in ops:
                t = self._send(op, t) if op.kind == "send" else self._receive(op, t)
            self._nothing_until(t, self.n, "PS2_EXTRA", "the design goes on after everything that is expected")
        except Violation as v:
            problems.append(v)
        problems = [p for p in problems if p]
        if problems:
            raise min(problems, key=lambda v: v.cycle)

    # -- what holds all the time ------------------------------------------------

    def _drives_high(self) -> Violation | None:
        for pin in (self.clk, self.data):
            at = self._driven("uio", pin, True).find("1", self.start)
            if at >= 0:
                return Violation("PS2_DRIVES_HIGH", f"the design drives {pin} high; the lines are open drain", at, pin, "released", "1")
        return None

    def _short_stop(self) -> Violation | None:
        for begin, end in self.stops:
            if end < self.n and not self.limits.fits("inhibit", end - begin):
                return Violation("PS2_HOST", "the host pulls CLK low for too short a time", end, self.clk, self.limits.text("inhibit"),
                                 f"{end - begin} cycles")
        return None

    # -- helpers ----------------------------------------------------------------

    @staticmethod
    def _next(spans: list[Span], at: int) -> Span | None:
        """The first span that begins at or after `at`."""
        k = bisect_left(spans, (at, 0))
        return spans[k] if k < len(spans) else None

    def _nothing_until(self, begin: int, end: int, code: str, what: str) -> None:
        """The design pulls no line low in [begin, end)."""
        found = [(max(a, begin), pin) for pin, spans in ((self.clk, self.pulses), (self.data, self.pulls)) for a, b in spans
                 if b > begin and a < end]
        if found:
            at, pin = min(found)
            raise Violation(code, what, at, pin, "released", "pulled low")

    def _end_of_trace(self, code: str, what: str) -> Violation:
        return Violation(code, what, self.n - 1, self.clk, "more clocks", "the end of the trace")

    def _clocks_from(self, at: int, stop: int | None, what: str, most: int = CLOCKS) -> list[Span]:
        """Up to `most` clock pulses of the design from `at` on, with their times; only those that begin before `stop`."""
        k = bisect_left(self.pulses, (at, 0))
        out = [p for p in self.pulses[k:k + most] if stop is None or p[0] < stop]
        for i, (fall, rise) in enumerate(out):
            if rise == self.n:
                raise self._end_of_trace("PS2_TRUNCATED", f"the trace ends in clock {i} of {what}")
            self._time("clock_low", "low_cycles", rise - fall, rise, f"the low time of clock {i} of {what}")
            if i:
                high = fall - out[i - 1][1]
                self._time("clock_high", "high_cycles", high, fall, f"the high time before clock {i} of {what}")
        return out

    def _time(self, name: str, exact: str | None, cycles: int, at: int, what: str) -> None:
        if exact and self.exact[exact] is not None:
            match("PS2_EXACT", self.exact[exact], cycles, self.tolerance, at, self.clk, what)
        self.limits.need("PS2_TIME", name, cycles, at, self.clk, what)

    def _stop_in(self, begin: int, end: int) -> int | None:
        """When the host pulls CLK low in [begin, end)."""
        found = self._next(self.stops, begin)
        return found[0] if found and found[0] < end else None

    def _edges_of_data(self, begin: int, end: int) -> list[int]:
        """Cycles in (begin, end) in which the design pulls DATA low or lets it go."""
        return sorted(n for span in self.pulls for n in span if begin < n < end)

    def _stopped(self, op: _Op, stop: int, pulses: list[Span], begin: int | None = None) -> int:
        """The host has pulled CLK low at `stop`: the design makes no new clock and lets go of both lines in time.
        Until then its clock was not late either: `begin` is the start bit of the design, for a stop before the first clock."""
        due = pulses[-1][1] + self.limits.high["clock_high"] if pulses else None if begin is None else begin + self.limits.high["data_before_fall"]
        if due is not None and stop > due:
            raise Violation("PS2_MISSING_CLOCK", f"clock {len(pulses)} of {op.what} does not come, and the host stops it later", due + 1, self.clk, "CLK low", "CLK high")
        late = self._next(self.pulses, stop + self.limits.high["notice"] + 1)
        held = next((s for s in self.stops if s[0] == stop), (stop, self.n))
        if held[1] == self.n and self.n - stop < self.limits.high["let_go"]:
            raise self._end_of_trace("PS2_TRUNCATED", f"the trace ends while the host stops {op.what}")
        if late and late[0] < held[1]:
            raise Violation("PS2_INHIBIT_IGNORED", f"the design goes on with its clock while the host stops {op.what}", late[0], self.clk,
                            f"no clock from {self.limits.high['notice']} cycles after the host", f"{late[0] - stop} cycles after")
        limit = stop + self.limits.high["let_go"]
        self._nothing_until(limit, max(limit, held[1]), "PS2_LET_GO", f"the design holds a line after the host has stopped {op.what}")
        if op.clocks is not None and op.clocks != len(pulses):
            raise Violation("PS2_CLOCKS", f"{op.what} stops after another number of clocks", stop, self.clk, op.clocks, len(pulses))
        return max([limit, *(p[1] for p in pulses)])

    # -- the two directions -----------------------------------------------------

    def _send(self, op: _Op, t: int) -> int:
        """From the design to the host. DATA falls first; the host takes a bit at each falling edge of CLK."""
        first = self._next(self.pulls, t)
        clock = self._next(self.pulses, t)
        if clock and (first is None or clock[0] < first[0]):
            raise Violation("PS2_START", f"the clock begins before the start bit of {op.what}", clock[0], self.clk, "DATA low first", "CLK low")
        if first is None:
            raise self._end_of_trace("PS2_MISSING", f"the design does not {op.what}")
        begin = first[0]
        # The host may have pulled CLK a moment before, too late for any design to hold the start bit back. Then it stops this frame.
        race = next((a for a, b in self.stops if begin - REACTION <= a <= begin < b), None)
        self._idle_before(begin, op, race)
        stop = self._stop_in(begin, self._last_fall(begin, CLOCKS)) if race is None else race
        if (stop is not None) != op.stopped:
            raise Violation("PS2_OUTCOME", f"{op.what} is {'' if stop is not None else 'not '}stopped by the host", begin if stop is None else stop,
                            self.clk, "stopped" if op.stopped else "complete", "complete" if stop is None else "stopped")
        last = None if stop is None else stop + self.limits.high["notice"] + 1
        pulses = self._clocks_from(begin, last, op.what)
        if stop is None and len(pulses) < CLOCKS:
            raise self._end_of_trace("PS2_MISSING_CLOCK", f"{op.what} has only {len(pulses)} clocks")
        if pulses:
            lead = pulses[0][0] - begin
            if self.exact["lead_cycles"] is not None:
                match("PS2_EXACT", self.exact["lead_cycles"], lead, self.tolerance, pulses[0][0], self.data, f"the start bit of {op.what}")
            self.limits.need("PS2_DATA_TIME", "data_before_fall", lead, pulses[0][0], self.data, f"the start bit of {op.what}")
        for k, (fall, rise) in enumerate(pulses):
            if self.line[self.data][fall] != op.bits[k]:
                raise Violation(CODES[k], f"the {NAMES[k]} of {op.what} is wrong", fall, self.data, op.bits[k], self.line[self.data][fall])
        self._data_moves(pulses, begin, op, stop)
        if stop is not None:
            return self._stopped(op, stop, pulses, begin)
        self._nothing_until(pulses[-1][1], pulses[-1][1] + 1, "PS2_STOP", f"the design holds a line at the end of {op.what}")
        return pulses[-1][1]

    def _last_fall(self, begin: int, clocks: int) -> int:
        """The falling edge of the last of so many clocks from `begin` on: until then the host may stop the frame."""
        k = bisect_left(self.pulses, (begin, 0)) + clocks - 1
        return self.pulses[k][0] if k < len(self.pulses) else self.n

    def _idle_before(self, begin: int, op: _Op, race: int | None) -> None:
        low = max(self.line[self.clk].rfind("0", 0, begin + 1 if race is None else race), self.start - 1)
        self.limits.need("PS2_NOT_IDLE", "idle_before_start", begin - low - 1, begin, self.clk, f"the time with CLK high before {op.what}")
        if self.line[self.data][begin - 1] != "1":
            raise Violation("PS2_NOT_IDLE", f"DATA is low before {op.what}: the host wants to send", begin, self.data, "1", "0")

    def _data_moves(self, pulses: list[Span], begin: int, op: _Op, stop: int | None) -> None:
        """The design moves DATA only while CLK is high, once at most before each falling edge."""
        end = pulses[-1][1] if pulses else begin
        rises = [p[1] for p in pulses]
        seen: set[int] = set()
        for at in self._edges_of_data(begin, end + 1 if stop is None else stop + 1):  # after `stop` it lets go: `_stopped` judges that
            k = bisect_right(rises, at) - 1
            if pulses and stop is not None and at >= end:
                self.limits.need("PS2_DATA_TIME", "data_after_rise", at - end, at, self.data, f"the last change of DATA of {op.what}")
                if len(pulses) in seen:
                    raise Violation("PS2_DATA_TIME", f"DATA moves twice after the last clock of {op.what}", at, self.data, "one change", "two")
                seen.add(len(pulses))
                continue
            if not pulses:
                raise Violation("PS2_DATA_TIME", f"DATA moves before the first clock of {op.what}", at, self.data, "DATA low", "a change")
            if at == end:
                raise Violation("PS2_DATA_TIME", f"DATA moves together with the last clock of {op.what}", at, self.data, "stable", "a change")
            fall = pulses[k + 1][0]
            if k < 0 or at >= fall:
                raise Violation("PS2_DATA_TIME", f"DATA moves while CLK is low, or before the first clock of {op.what}", at, self.data,
                                "a change while CLK is high", "CLK low")
            if k in seen:
                raise Violation("PS2_DATA_TIME", f"DATA moves twice before clock {k + 1} of {op.what}", at, self.data, "one change", "two")
            seen.add(k)
            what = f"the change of DATA before clock {k + 1} of {op.what}"
            if self.exact["data_cycles"] is not None:
                match("PS2_EXACT", self.exact["data_cycles"], at - rises[k], self.tolerance, at, self.data, what)
            self.limits.need("PS2_DATA_TIME", "data_after_rise", at - rises[k], at, self.data, what)
            self.limits.need("PS2_DATA_TIME", "data_before_fall", fall - at, at, self.data, what)

    def _receive(self, op: _Op, t: int) -> int:
        """From the host to the design. The host takes DATA low before it lets CLK go; the design makes the clock and takes each bit
        while CLK is high. DATA counts from `host_settle` after the rising edge on."""
        # b == t: the stop that ended the transfer before took the shortest time, and it asks as well
        ask = next(((a, b) for a, b in self.stops if b >= t and b < self.n and self._asks_at(b)), None)
        if ask is None:
            raise Violation("PS2_HOST", f"the host does not ask to send, for {op.what}", self.n - 1, self.data, "a request", "none")
        go = ask[1]
        if go - ask[0] > self.limits.high["response"] - self.limits.low["after_release"]:
            raise Violation("PS2_HOST", f"the host holds CLK so long that no time is left to answer, for {op.what}", go, self.clk,
                            self.limits.text("response") + " to the first clock", f"{go - ask[0]} cycles")
        self._nothing_until(t, go, "PS2_EXTRA", f"the design pulls a line low before {op.what}")
        clock = self._next(self.pulses, go)
        limit = ask[0] + self.limits.high["response"]  # the last cycle for the first falling edge
        given_up = self._stop_in(go, self.n)
        first = min(limit + 1, *(at for at in (clock and clock[0], given_up, self.n) if at is not None))
        let_go = next(b for a, b in self.asks if a < go < b)
        if let_go < first:
            raise Violation("PS2_HOST", f"the host lets go of its start bit before the first clock of {op.what}", let_go, self.data, "0", "released")
        if given_up is not None and given_up > limit and (clock is None or clock[0] > given_up + self.limits.high["notice"]):
            raise Violation("PS2_NO_ANSWER", f"the design makes no clock for {op.what} until the host gives up", limit + 1, self.clk,
                            self.limits.text("response") + " to the first clock", f"none in {given_up - ask[0]} cycles")
        if clock is None and not op.stopped:
            raise self._end_of_trace("PS2_NO_ANSWER", f"the design makes no clock for {op.what}")
        stop = self._stop_in(go, self._last_fall(go, op.total))
        if (stop is not None) != op.stopped:
            raise Violation("PS2_OUTCOME", f"{op.what} is {'' if stop is not None else 'not '}stopped by the host", go if stop is None else stop,
                            self.clk, "stopped" if op.stopped else "complete", "complete" if stop is None else "stopped")
        pulses = self._clocks_from(go, None if stop is None else stop + self.limits.high["notice"] + 1, op.what, op.total)
        if stop is None and len(pulses) < op.total:
            raise self._end_of_trace("PS2_MISSING_CLOCK", f"{op.what} has only {len(pulses)} clocks")
        if pulses:
            self._time("after_release", None, pulses[0][0] - go, pulses[0][0], f"the time from CLK let go to the first clock of {op.what}")
            self._time("response", None, pulses[0][0] - ask[0], pulses[0][0], f"the time from CLK pulled low by the host to the first clock of {op.what}")
        self._nothing_on_data(go, self.n if stop is None else max(stop + self.limits.high["let_go"], go), op, pulses)
        for k, (_, rise) in enumerate(pulses[:op.total - 1]):
            if k == op.total - 2:
                self._acknowledge_begins(op, go, pulses, stop)
            high_end = pulses[k + 1][0] if k + 1 < len(pulses) else rise + self.limits.low["clock_high"]
            settled_at = rise + self.limits.high["host_settle"]
            if stop is not None and settled_at >= stop:
                break
            if settled_at >= self.n:
                raise self._end_of_trace("PS2_TRUNCATED", f"the trace ends in {op.what}")
            name = NAMES[min(k + 1, 10)]
            if self.line[self.data][settled_at] != op.bits[k]:
                raise Violation("PS2_HOST_BIT", f"the {name} of {op.what} is wrong", settled_at, self.data, op.bits[k], self.line[self.data][settled_at])
            quiet = high_end if stop is None else min(high_end, stop)
            moved = next((n for span in self.asks for n in span if settled_at < n < quiet), None)
            if moved is not None:
                raise Violation("PS2_HOST", f"the host moves DATA while CLK is high, in the {name} of {op.what}", moved, self.data, "stable", "a change")
        if stop is not None:
            return self._stopped(op, stop, pulses)
        return self._acknowledge(op, go, pulses)

    def _asks_at(self, at: int) -> bool:
        """The host holds DATA low when it lets CLK go in cycle `at`."""
        return any(a < at < b for a, b in self.asks)

    def _nothing_on_data(self, begin: int, end: int, op: _Op, pulses: list[Span]) -> None:
        """The design pulls DATA only for its acknowledge, after the clock with the stop bit."""
        last = op.total - 2  # the clock with the stop bit
        first = pulses[last][1] if len(pulses) > last else end
        found = self._next(self.pulls, begin)
        if found and found[0] < min(first, end):
            raise Violation("PS2_DRIVER", f"the design pulls DATA low while the host sends, in {op.what}", found[0], self.data, "released", "pulled low")

    def _acknowledge_begins(self, op: _Op, go: int, pulses: list[Span], stop: int | None) -> None:
        """When the design pulls DATA after the clock with the stop bit, also if the host then stops the byte. After the stop only `_stopped` judges."""
        pull = self._next(self.pulls, go)
        fall = pulses[op.total - 1][0] if len(pulses) == op.total else None
        if pull is None or (fall is not None and pull[0] >= fall) or (stop is not None and pull[0] > stop):
            return
        (begin, end), stop_bit = pull, pulses[op.total - 2][1]
        what = f"the begin of the acknowledge of {op.what}"
        if self.exact["data_cycles"] is not None:
            match("PS2_EXACT", self.exact["data_cycles"], begin - stop_bit, self.tolerance, begin, self.data, what)
        self.limits.need("PS2_DATA_TIME", "data_after_rise", begin - stop_bit, begin, self.data, what)
        if fall is not None:
            self.limits.need("PS2_DATA_TIME", "data_before_fall", fall - begin, begin, self.data, what)
        if stop is not None and end <= stop:
            raise Violation("PS2_ACK_SHORT", f"the design lets DATA go before the host stops {op.what}", end, self.data, "0", "released")

    def _acknowledge(self, op: _Op, go: int, pulses: list[Span]) -> int:
        fall, rise = pulses[-1]
        pull = self._next(self.pulls, go)
        if pull is None or pull[0] >= fall:
            raise Violation("PS2_ACK_MISSING", f"the design does not acknowledge {op.what}", fall, self.data, "0", self.line[self.data][fall])
        end = pull[1]
        if end < rise:
            raise Violation("PS2_ACK_SHORT", f"the design lets DATA go before the last clock of {op.what} is over", end, self.data, "0", "released")
        if end == self.n and end - rise <= self.limits.high["ack_release"]:
            raise self._end_of_trace("PS2_TRUNCATED", f"the trace ends in the acknowledge of {op.what}")
        what = f"the end of the acknowledge of {op.what}"
        if self.exact["data_cycles"] is not None:
            match("PS2_EXACT", self.exact["data_cycles"], end - rise, self.tolerance, end, self.data, what)
        self.limits.need("PS2_ACK_LONG", "ack_release", end - rise, end, self.data, what)
        extra = self._next(self.pulses, rise)
        if extra and extra[0] <= end:
            raise Violation("PS2_EXTRA", f"another clock before {what}", extra[0], self.clk, "released", "pulled low")
        return end
