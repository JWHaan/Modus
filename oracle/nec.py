"""NEC infrared checker for one line: the light of a sender with or without its carrier, or the output of a receiver module.

Rules and limits are those of test/surprise/sheets/nec.md. With `side: design` the line is an output of the design and is held to the limits
of a sender. With `side: peer` it is an input that the scenario makes; the check then shows that the scenario is legal.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from oracle.check import ConfigError, Violation, choice, fields, integer, items, settled
from oracle.limits import SPEED_KEYS, Limits, match
from oracle.trace import PinTrace

T = Fraction(1_125_000, 2)  # ns
CARRIER = Fraction(1_000_000_000, 38_000)
UNITS = {"leader burst": 16, "leader space": 8, "repeat space": 4, "burst": 1, "space of a 0": 1, "space of a 1": 3}
EXACT = ("period_cycles", "on_cycles", "leader_periods", "burst_periods", "leader_cycles", "repeat_cycles", "zero_cycles", "one_cycles", "frame_cycles")


def _times(module: bool) -> dict:
    shorter, longer = (5 * CARRIER, 6 * CARRIER) if module else (0, 0)
    table = {}
    for name, units in UNITS.items():
        less, more = (shorter, longer) if "burst" in name else (longer, shorter)
        table[name] = (units * T * Fraction(95, 100) - less, units * T * Fraction(105, 100) + more)
    either = shorter + longer
    table["begin to begin"] = (102_600_000 - either, 113_400_000 + either)
    table["carrier period"] = (25_000, Fraction(1_000_000_000, 36_000))
    return table


@dataclass(frozen=True)
class _Burst:
    begin: int
    end: int  # with a carrier: one period after the last flash begins
    flashes: int


def check(trace: PinTrace, start: int, pins: dict[str, str], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    c = fields(config, "nec config", ("clock_hz", "side"), {**SPEED_KEYS, "on_level": 0, "carrier": False, "exact": {}, "tolerance_cycles": 0})
    choice(c["side"], "side", ("design", "peer"))
    choice(c["carrier"], "carrier", (True, False))
    on = str(integer(c["on_level"], "on_level", 0, 1))
    exact = fields(c["exact"], "exact", (), dict.fromkeys(EXACT))
    for key in c["exact"]:
        integer(exact[key], f"exact.{key}", 1)
        if key in ("period_cycles", "on_cycles", "leader_periods", "burst_periods") and not c["carrier"]:
            raise ConfigError(f"exact.{key} needs carrier: true")
    tolerance = integer(c["tolerance_cycles"], "tolerance_cycles", 0)
    if c["side"] == "peer" and (c["carrier"] or exact != dict.fromkeys(EXACT)):
        raise ConfigError("carrier and exact are for side: design")
    signals = []
    for i, given in enumerate(items(fields(expect, "nec expect", ("signals",), {})["signals"], "signals")):
        if given != "repeat":
            if not isinstance(given, list) or len(given) != 4:
                raise ConfigError(f"signals[{i}] must be repeat or 4 bytes, not {given!r}")
            for value in given:
                integer(value, f"signals[{i}]", 0, 0xFF)
        signals.append(given)
    pin = pins["ir"]
    start = settled(trace, start, {pin: str(1 - int(on))}, settle_cycles)
    _Line(trace, start, pin, on, Limits(_times(c["side"] == "peer"), c), c["carrier"], exact, tolerance).run(signals)


class _Line:
    def __init__(self, trace: PinTrace, start: int, pin: str, on: str, limits: Limits, carrier: bool, exact: dict, tolerance: int) -> None:
        self.trace, self.start, self.pin, self.on = trace, start, pin, on
        self.limits, self.carrier, self.exact, self.tolerance = limits, carrier, exact, tolerance

    def run(self, signals: list) -> None:
        if self.trace.level(self.pin, self.start) == self.on:
            raise Violation("NEC_IDLE_LEVEL", "the light is on when reset ends", self.start, self.pin, str(1 - int(self.on)), self.on)
        bursts, broken = self._bursts()
        try:
            self._follow(signals, bursts)
        except Violation as v:
            if broken is None or v.cycle < broken.cycle:
                raise
        if broken:
            raise broken

    def _bursts(self) -> tuple[list[_Burst], Violation | None]:
        """All bursts of the line, and the first flash of a carrier that is wrong."""
        edges = [e.cycle for e in self.trace.edges(self.pin) if e.cycle > self.start]
        pulses = list(zip(edges[::2], edges[1::2]))
        broken = None
        if len(edges) % 2:
            broken = Violation("NEC_TRUNCATED", "the trace ends while the light is on", self.trace.n_cycles - 1, self.pin, "dark", "light")
        if not self.carrier:
            return [_Burst(a, b, 1) for a, b in pulses], broken
        groups: list[list[tuple[int, int]]] = []
        for pulse in pulses:
            if groups and pulse[0] - groups[-1][-1][0] <= 2 * self.limits.high["carrier period"]:
                groups[-1].append(pulse)
            else:
                groups.append([pulse])
        out = []
        for group in groups:
            wrong = self._flashes(group)
            if wrong and (broken is None or wrong.cycle < broken.cycle):
                broken = wrong
            period = Fraction(group[-1][0] - group[0][0], len(group) - 1) if len(group) > 1 else self.limits.low["carrier period"]
            out.append(_Burst(group[0][0], round(group[-1][0] + period), len(group)))
        return out, broken

    def _flashes(self, group: list[tuple[int, int]]) -> Violation | None:
        want_period, want_on = self.exact["period_cycles"], self.exact["on_cycles"]
        try:
            for k, (a, b) in enumerate(group):
                match("NEC_EXACT", want_on, b - a, self.tolerance, b, self.pin, "the light of one carrier period")
                if k:
                    period = a - group[k - 1][0]
                    self.limits.need("NEC_CARRIER", "carrier period", period, a, self.pin, "a period")
                    match("NEC_EXACT", want_period, period, self.tolerance, a, self.pin, "the carrier period")
                    lit = group[k - 1][1] - group[k - 1][0]
                    if not Fraction(1, 4) * period - 1 <= lit <= Fraction(1, 3) * period + 1:  # one cycle of rounding
                        raise Violation("NEC_DUTY", "the light is on for a wrong part of the period", a, self.pin, "1/4 to 1/3", f"{lit} of {period} cycles")
            if len(group) > 1:  # the last flash has no period of its own: the one before it counts
                period, lit = group[-1][0] - group[-2][0], group[-1][1] - group[-1][0]
                if not Fraction(1, 4) * period - 1 <= lit <= Fraction(1, 3) * period + 1:
                    raise Violation("NEC_DUTY", "the last flash of a burst has a wrong length", group[-1][1], self.pin, "1/4 to 1/3", f"{lit} of {period} cycles")
        except Violation as v:
            return v
        return None

    def _follow(self, signals: list, bursts: list[_Burst]) -> None:
        at, before = 0, None
        for number, signal in enumerate(signals):
            what = f"signal {number}"
            if at == len(bursts):
                raise Violation("NEC_MISSING", f"{what} never comes", self.trace.n_cycles - 1, self.pin, "a leader", "nothing")
            begin = bursts[at].begin
            if before is not None:
                if signal == "repeat":
                    self.limits.need("NEC_PERIOD", "begin to begin", begin - before, begin, self.pin, f"the time to {what}")
                elif begin - before < self.limits.low["begin to begin"]:
                    raise Violation("NEC_PERIOD", f"{what} begins too early", begin, self.pin, f"at least {self.limits.low['begin to begin']} cycles", f"{begin - before} cycles")
                match("NEC_EXACT", self.exact["frame_cycles"], begin - before, self.tolerance, begin, self.pin, f"the time to {what}")
            before = begin
            at = self._signal(signal, bursts, at, what)
        if at < len(bursts):
            raise Violation("NEC_EXTRA", "light after everything that is expected", bursts[at].begin, self.pin, "dark", "light")
        dark = self.trace.n_cycles - bursts[-1].end
        if dark <= self.limits.high["space of a 1"]:  # one more bit could still follow
            raise Violation("NEC_TRUNCATED", "the trace ends too early after the last burst", self.trace.n_cycles - 1, self.pin,
                            f"more than {self.limits.high['space of a 1']} dark cycles", f"{dark} cycles")

    def _signal(self, signal: str | list[int], bursts: list[_Burst], at: int, what: str) -> int:
        self._burst(bursts[at], "leader burst", self.exact["leader_periods"], what)
        if signal == "repeat":
            at = self._space(bursts, at, ("repeat space",), "repeat space", "repeat_cycles", what)
            self._burst(bursts[at], "burst", self.exact["burst_periods"], f"the end of {what}")
            return at + 1
        at = self._space(bursts, at, ("leader space",), "leader space", "leader_cycles", what)
        for k in range(32):
            bit = signal[k // 8] >> k % 8 & 1
            where = f"bit {k % 8} of byte {k // 8} of {what}"
            self._burst(bursts[at], "burst", self.exact["burst_periods"], where)
            at = self._space(bursts, at, ("space of a 0", "space of a 1"), f"space of a {bit}", "one_cycles" if bit else "zero_cycles", where)
        self._burst(bursts[at], "burst", self.exact["burst_periods"], f"the end of {what}")
        return at + 1

    def _burst(self, burst: _Burst, name: str, periods: int | None, where: str) -> None:
        self.limits.need("NEC_BURST", name, burst.end - burst.begin, burst.end, self.pin, f"the burst of {where}")
        if periods is not None and burst.flashes != periods:
            raise Violation("NEC_EXACT", f"the burst of {where} has {burst.flashes} carrier periods", burst.end, self.pin, str(periods), str(burst.flashes))

    def _space(self, bursts: list[_Burst], at: int, legal: tuple[str, ...], want: str, key: str, where: str) -> int:
        """Check the space after burst `at`, and return the number of the burst that ends it."""
        begin = bursts[at].end
        if at + 1 == len(bursts):
            last = self.trace.n_cycles - 1
            if last - begin <= self.limits.high[want]:
                raise Violation("NEC_TRUNCATED", f"the trace ends in {where}", last, self.pin, self.limits.text(want), f"{last - begin} cycles")
            raise Violation("NEC_SHORT_FRAME", f"nothing follows in {where}", last, self.pin, "a burst", "dark")
        end = bursts[at + 1].begin
        found = next((n for n in legal if self.limits.fits(n, end - begin)), None)
        if found is None:
            raise Violation("NEC_SPACE", f"the space in {where} has no legal length", end, self.pin, self.limits.text(want), f"{end - begin} cycles")
        if found != want:
            raise Violation("NEC_DATA", f"{where} is wrong", end, self.pin, want[-1], found[-1])
        match("NEC_EXACT", self.exact[key], end - bursts[at].begin, self.tolerance, end, self.pin, f"the time from burst to burst in {where}")
        return at + 1
