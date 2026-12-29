"""JTAG checker (IEEE 1149.1), seen from the four wires. The design is the controller: it makes TCK, TMS and TDI and looks at TDO.

Rules are those of test/surprise/sheets/jtag.md. Both sides look at the rising edge of TCK and move their lines after the falling one. The
exchange is a row of clocks; for each one the scenario says which level TMS has and, while a register is shifted, which levels TDI and TDO have.
"""
from __future__ import annotations

from dataclasses import dataclass

from oracle.check import ConfigError, Violation, choice, fields, integer, items, settled, words
from oracle.trace import PinTrace

WORD = 16  # bits of a scan between two places where the clock may rest: the size of the design's words, our choice


@dataclass(frozen=True)
class _Clock:
    tms: str
    what: str
    tdi: str | None = None  # None: the level does not matter in this clock
    tdo: str | None = None
    rest: bool = False  # TCK may stay low for any time before this clock


def check(trace: PinTrace, start: int, pins: dict[str, str], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    c = fields(config, "jtag config", ("clock_hz", "half_period_cycles"), {"tolerance_cycles": 0, "judge_device": True})
    integer(c["clock_hz"], "clock_hz", 1)
    half = integer(c["half_period_cycles"], "half_period_cycles", 2)
    tolerance = integer(c["tolerance_cycles"], "tolerance_cycles", 0)
    if tolerance >= half:
        raise ConfigError("tolerance_cycles must be below half_period_cycles")
    choice(c["judge_device"], "judge_device", (True, False))
    clocks = _clocks(expect)
    if settle_cycles is not None:
        _one_change(trace, start, pins)
    start = settled(trace, start, {pins["tck"]: "0", pins["tms"]: "1", pins["tdi"]: "1"}, settle_cycles)
    _Wires(trace, start, pins, half, tolerance, c["judge_device"], clocks).run()


def _one_change(trace: PinTrace, start: int, pins: dict[str, str]) -> None:
    """The design takes all its lines over in the same cycle, each at its idle level. That it does so in time is judged for every protocol."""
    begins = {}
    for role in ("tck", "tms", "tdi"):
        enable = "uio_oe" + pins[role][3:]
        if pins[role].startswith("uio[") and enable in trace:
            begins[role] = trace.levels(enable).find("1", start)
    if not begins or min(begins.values()) < 0:  # an output that is always driven, or a line that never is: not_driven in check.py
        return
    first, last = min(begins, key=begins.get), max(begins, key=begins.get)
    if begins[first] != begins[last]:
        raise Violation("JTAG_READY", f"{first.upper()} is driven before {last.upper()}, not in one change", begins[first], pins[last], "driven", "released")
    for role in begins:
        level, have = "0" if role == "tck" else "1", trace.level(pins[role], begins[role])
        if have != level:
            raise Violation("JTAG_READY", f"{role.upper()} is not {level} when the design begins to drive it", begins[role], pins[role], level, have)


def _clocks(expect: object) -> list[_Clock]:
    out: list[_Clock] = []
    known = False  # the state of the TAP: after a reset every operation ends in Run-Test/Idle
    for i, op in enumerate(items(fields(expect, "jtag expect", ("sequence",), {})["sequence"], "sequence")):
        if not isinstance(op, dict) or len(op) != 1:
            raise ConfigError(f"sequence[{i}] must be one operation, not {op!r}")
        (kind, value), = op.items()
        what = f"{kind} (number {i})"
        if kind == "reset":
            ones = integer(value, what, 5)  # fewer do not reach Test-Logic-Reset from every state
            new = [("1", f"clock {k} of {what}") for k in range(ones)] + [("0", f"way to Run-Test/Idle in {what}")]
            out += [_Clock(tms, name, rest=k == 0) for k, (tms, name) in enumerate(new)]
            known = True
            continue
        if not known:
            raise ConfigError(f"{what} comes before a reset, so nobody knows the state of the TAP")
        if kind == "idle":
            out += [_Clock("0", f"clock {k} of {what}", rest=k == 0) for k in range(integer(value, what, 1))]
        elif kind in ("ir", "dr"):
            out += _scan(kind, value, what)
        else:
            raise ConfigError(f"sequence[{i}]: unknown operation {kind!r}")
    return out


def _scan(kind: str, value: object, what: str) -> list[_Clock]:
    f = fields(value, what, ("bits", "tdi", "tdo"), {})
    n = integer(f["bits"], f"{what}.bits", 1)
    tdi, tdo = (_bits(f[key], n, f"{what}.{key}") for key in ("tdi", "tdo"))
    before = ("1", "Select-DR-Scan"), *((("1", "Select-IR-Scan"),) if kind == "ir" else ()), ("0", "Capture"), ("0", "Shift")
    out = [_Clock(tms, f"way to {name} in {what}", rest=k == 0) for k, (tms, name) in enumerate(before)]
    out += [_Clock(str(int(k == n - 1)), f"bit {k} of {what}", tdi[k], tdo[k], k % WORD == 0) for k in range(n)]
    return out + [_Clock("1", f"way to Update in {what}", rest=True), _Clock("0", f"way to Run-Test/Idle in {what}")]


def _bits(value: object, n: int, what: str) -> str:
    """The bits of a list of 16-bit words, bit 0 of the first word first."""
    given = words(value, what, WORD)
    bits = "".join(format(word, "016b")[::-1] for word in given)
    if len(given) != -(-n // WORD) or "1" in bits[n:]:
        raise ConfigError(f"{what} must have {-(-n // WORD)} words, and 0 in the bits after bit {n - 1}")
    return bits[:n]


class _Wires:
    def __init__(self, trace: PinTrace, start: int, pins: dict[str, str], half: int, tolerance: int, judge_device: bool,
                 clocks: list[_Clock]) -> None:
        self.trace, self.start, self.pins, self.clocks = trace, start, pins, clocks
        self.half, self.tolerance, self.judge_device = half, tolerance, judge_device
        self.line = {role: trace.levels(pin) for role, pin in pins.items()}
        edges = [e for e in trace.edges(pins["tck"]) if e.cycle > start]
        self.rises = [e.cycle for e in edges if e.new == "1"]
        self.falls = [e.cycle for e in edges if e.new == "0"]

    def run(self) -> None:
        for role, level in (("tck", "0"), ("tms", "1"), ("tdi", "1")):
            if self.line[role][self.start] != level:
                raise Violation("JTAG_IDLE_LEVEL", f"{role.upper()} is not {level} before the first clock", self.start,
                                self.pins[role], level, self.line[role][self.start])
        problems = [self._times(), self._moves("tms"), self._moves("tdi"), self._levels(), self._count()]
        problems = [p for p in problems if p]
        if problems:
            raise min(problems, key=lambda v: v.cycle)

    def _times(self) -> Violation | None:
        """TCK is high for exactly half a period, and low for as long, or longer where it may rest."""
        for k, rise in enumerate(self.rises):
            clock = self.clocks[k] if k < len(self.clocks) else None
            low = rise - (self.falls[k - 1] if k else self.start)
            if low < self.half - self.tolerance or (low > self.half + self.tolerance and clock and not clock.rest):
                return self._clock_error("low", low, rise, k)
            if k < len(self.falls):
                high = self.falls[k] - rise
                if abs(high - self.half) > self.tolerance:
                    return self._clock_error("high", high, self.falls[k], k)
        return None

    def _clock_error(self, level: str, cycles: int, at: int, k: int) -> Violation:
        name = self.clocks[k].what if k < len(self.clocks) else "clock after the last one"
        return Violation("JTAG_CLOCK", f"TCK is {level} for {cycles - self.half:+d} cycles too long in the {name}", at,
                         self.pins["tck"], f"{self.half} cycles", f"{cycles} cycles")

    def _moves(self, role: str) -> Violation | None:
        """TMS and TDI move only while TCK is low, once at most, and at least half a period before it rises."""
        pin, tck = self.pins[role], self.line["tck"]
        after = 0  # number of rising edges up to the change
        last = -1
        for edge in self.trace.edges(pin):
            if edge.cycle <= self.start:
                continue
            while after < len(self.rises) and self.rises[after] <= edge.cycle:
                after += 1
            if tck[edge.cycle] == "1":
                return Violation("JTAG_DATA_EDGE", f"{role.upper()} changes while TCK is high", edge.cycle, pin,
                                 "a change after the falling edge", "TCK 1")
            if after < len(self.rises) and self.rises[after] - edge.cycle < self.half - self.tolerance:
                return Violation("JTAG_DATA_EDGE", f"{role.upper()} changes too late before TCK rises", edge.cycle, pin,
                                 f"{self.half} cycles before", f"{self.rises[after] - edge.cycle} cycles before")
            if after == last:
                return Violation("JTAG_DATA_EDGE", f"{role.upper()} changes twice between two clocks", edge.cycle, pin,
                                 "one change", "two")
            last = after
        return None

    def _levels(self) -> Violation | None:
        for clock, rise in zip(self.clocks, self.rises):
            for role, want in (("tms", clock.tms), ("tdi", clock.tdi), ("tdo", clock.tdo)):
                if want is None or (role == "tdo" and not self.judge_device):
                    continue
                have = self.line[role][rise]
                if have != want:
                    return Violation(f"JTAG_{role.upper()}", f"{role.upper()} is {have} in the {clock.what}", rise,
                                     self.pins[role], want, have)
                if role == "tdo" and self.line[role][rise - 1] != have:
                    return Violation("JTAG_TDO_SETUP", f"TDO changes at the rising edge in the {clock.what}", rise,
                                     self.pins[role], "stable for one cycle", "a change")
        return None

    def _count(self) -> Violation | None:
        have, want, last = len(self.rises), len(self.clocks), self.trace.n_cycles - 1
        if have < want:
            return Violation("JTAG_MISSING_CLOCK", f"no clock for the {self.clocks[have].what}", last, self.pins["tck"],
                             f"{want} clocks", f"{have} clocks")
        if have > want:
            return Violation("JTAG_EXTRA_CLOCK", "TCK goes on after everything that is expected", self.rises[want],
                             self.pins["tck"], f"{want} clocks", "one more")
        if len(self.falls) < want or last + 1 - self.falls[want - 1] < self.half:
            return Violation("JTAG_TRUNCATED", "the trace ends in the last clock", last, self.pins["tck"],
                             "a complete clock", "a part of it")
        return None
