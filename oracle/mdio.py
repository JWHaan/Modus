"""MDIO (IEEE 802.3 clause 22) checker, seen from MDC, MDIO and from who drives MDIO.

Rules are those of test/surprise/sheets/mdio.md. The design is a PHY (the target). The controller makes MDC, and both sides look at
MDIO at the rising edge of MDC. The exchange is a row of clocks. For each one the scenario gives the level of the line and says whether
the design drives it. The design may change what it drives only within 300 ns after a rising edge.
"""
from __future__ import annotations

from dataclasses import dataclass

from oracle.check import ConfigError, Violation, choice, fields, integer, items, settled
from oracle.limits import SPEED_KEYS, Limits
from oracle.trace import PinTrace

TIMES = {"mdc_period": (400, None), "mdc_high": (160, None), "mdc_low": (160, None),
         "setup": (10, None), "hold": (10, None), "output_delay": (0, 300)}
PREAMBLE = 32


@dataclass(frozen=True)
class _Clock:
    line: str  # the level of MDIO at the rising edge
    design: str | None  # what the design drives at the rising edge; None: it does not drive
    what: str
    released: bool = False  # the first turnaround bit of a read: nobody drives
    phy: bool = False  # another PHY drives it, so the setup and hold of the controller do not apply


def check(trace: PinTrace, start: int, pins: dict[str, str], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    c = fields(config, "mdio config", ("clock_hz", "phy_address"), {"judge_controller": True})
    own = integer(c["phy_address"], "phy_address", 0, 31)
    choice(c["judge_controller"], "judge_controller", (True, False))
    limits = Limits(TIMES, {**SPEED_KEYS, "clock_hz": c["clock_hz"]})
    mdc, mdio = pins["mdc"], pins["mdio"]
    if not mdio.startswith("uio["):
        raise ConfigError(f"mdio needs a bidirectional data pin, {mdio} is not one")
    for name in ("uio_oe", "uio_out", "peer_oe"):
        if name + mdio[3:] not in trace:
            raise ConfigError(f"mdio needs {name} in the trace, to know who drives MDIO")
    clocks = _clocks(expect, own)
    start = settled(trace, start, {mdc: "0", mdio: "1"}, settle_cycles)
    _Wires(trace, start, mdc, mdio, limits, c["judge_controller"], clocks).run()


def _clocks(expect: object, own: int) -> list[_Clock]:
    out: list[_Clock] = []
    ones = 0  # clocks in a row with the line at 1, up to here
    given = items(fields(expect, "mdio expect", ("sequence",), {})["sequence"], "sequence")
    for i, op in enumerate(given):
        if not isinstance(op, dict) or len(op) != 1:
            raise ConfigError(f"sequence[{i}] must be one operation, not {op!r}")
        (kind, value), = op.items()
        what = f"{kind} (number {i})"
        if kind == "idle":
            new = [_Clock("1", None, f"idle clock {k} of {what}") for k in range(integer(value, what, 1))]
        elif kind == "bits":
            new = _raw(value, what)
        elif kind in ("read", "write"):
            new = _frame(kind, value, what, own, ones)
        else:
            raise ConfigError(f"sequence[{i}]: unknown operation {kind!r}")
        for clock in new:
            ones = ones + 1 if clock.line == "1" else 0
        out += new
    return out


def _raw(value: object, what: str) -> list[_Clock]:
    if not isinstance(value, str) or not value or value.strip("01"):
        raise ConfigError(f"{what} must be a text of 0 and 1")
    return [_Clock(bit, None, f"bit {k} of {what}") for k, bit in enumerate(value)]


def _frame(kind: str, value: object, what: str, own: int, ones: int) -> list[_Clock]:
    f = fields(value, what, ("phy", "reg", "data"), {"preamble": PREAMBLE})
    phy = integer(f["phy"], f"{what}.phy", 0, 31)
    reg = integer(f["reg"], f"{what}.reg", 0, 31)
    preamble = integer(f["preamble"], f"{what}.preamble", 0)
    data = None if f["data"] is None else integer(f["data"], f"{what}.data", 0, 0xFFFF)
    if preamble < PREAMBLE <= ones + preamble:
        raise ConfigError(f"{what}: a preamble of {preamble} after {ones} ones is not specified by the sheet")
    heard = preamble >= PREAMBLE
    out = [_Clock("1", None, f"preamble bit {k} of {what}") for k in range(preamble)]
    head = "01" + ("10" if kind == "read" else "01") + format(phy, "05b") + format(reg, "05b")
    names = ("ST", "ST", "OP", "OP", *["PHYAD"] * 5, *["REGAD"] * 5)
    out += [_Clock(bit, None, f"{name} of {what}") for bit, name in zip(head, names)]
    if kind == "write":
        if data is None:
            raise ConfigError(f"{what}: a write needs data")
        return out + [_Clock(bit, None, f"{_name(k)} of {what}") for k, bit in enumerate("10" + format(data, "016b"))]
    return out + _answer(data, what, phy == own, heard)


def _answer(data: int | None, what: str, ours: bool, heard: bool) -> list[_Clock]:
    """Turnaround and data of a read. `data` None: nobody answers, and the pull-up gives ones."""
    if data is None:
        return [_Clock("1", None, f"{_name(k)} of {what}", k == 0) for k in range(18)]
    if ours and not heard:
        raise ConfigError(f"{what}: after a short preamble nobody answers for the design, so data must be null")
    bits = "10" + format(data, "016b")
    out = [_Clock("1", None, f"TA1 of {what}", True)]
    return out + [_Clock(bit, bit if ours else None, f"{_name(k)} of {what}", phy=not ours) for k, bit in enumerate(bits) if k]


def _name(k: int) -> str:
    """The name of clock k after REGAD: TA1, TA0, then D15 to D0."""
    return ("TA1", "TA0")[k] if k < 2 else f"D{17 - k}"


class _Wires:
    def __init__(self, trace: PinTrace, start: int, mdc: str, mdio: str, limits: Limits, judge_controller: bool,
                 clocks: list[_Clock]) -> None:
        self.trace, self.start, self.mdc, self.mdio = trace, start, mdc, mdio
        self.limits, self.judge_controller, self.clocks = limits, judge_controller, clocks
        self.line = trace.levels(mdio)
        oe, out = trace.levels("uio_oe" + mdio[3:]), trace.levels("uio_out" + mdio[3:])
        self.drive = [o if e == "1" else None for e, o in zip(oe, out)]
        self.oe, self.peer = oe, trace.levels("peer_oe" + mdio[3:])
        self.rises = [e.cycle for e in trace.edges(mdc) if e.new == "1" and e.cycle > start]

    def run(self) -> None:
        problems = [self._mdc_driven(), self._both(), self._count(), self._early(), self._design()]
        if self.judge_controller:  # before _bits, so that a setup or hold is named as such
            problems += [self._clock_times(), self._unanswered(), self._data_times()]
        problems.append(self._bits())
        problems = [p for p in problems if p]
        if problems:
            raise min(problems, key=lambda v: v.cycle)

    def _mdc_driven(self) -> Violation | None:
        if not self.mdc.startswith("uio["):
            return None
        at = self.trace.levels("uio_oe" + self.mdc[3:]).find("1", self.start)
        if at < 0:
            return None
        return Violation("MDIO_MDC_DRIVEN", "the design drives MDC, which belongs to the controller", at, self.mdc,
                         "released", "driven")

    def _both(self) -> Violation | None:
        both = next((n for n in range(self.start, len(self.oe)) if self.oe[n] == self.peer[n] == "1"), None)
        if both is None:
            return None
        return Violation("MDIO_BOTH_DRIVE", "the design and the other side drive MDIO at the same time", both,
                         self.mdio, "one driver", "two")

    def _count(self) -> Violation | None:
        have, want = len(self.rises), len(self.clocks)
        if have < want:
            return Violation("MDIO_MISSING_CLOCK", f"no clock for the {self.clocks[have].what}",
                             self.trace.n_cycles - 1, self.mdc, f"{want} clocks", f"{have} clocks")
        if have > want:
            return Violation("MDIO_EXTRA_CLOCK", "MDC goes on after everything that is expected", self.rises[want],
                             self.mdc, f"{want} clocks", "one more")
        return None

    def _early(self) -> Violation | None:
        """Before the first rising edge the design leaves MDIO alone."""
        end = self.rises[0] if self.rises else self.trace.n_cycles
        at = next((n for n in range(self.start, end) if self.drive[n] is not None), None)
        if at is None:
            return None
        return Violation("MDIO_DRIVE", "the design drives MDIO before the first clock", at, self.mdio, "released",
                         self.drive[at])

    def _design(self) -> Violation | None:
        """After each rising edge the design goes from what the sheet wants for that clock to what it wants for the next."""
        for k in range(min(len(self.rises), len(self.clocks))):
            rise = self.rises[k]
            end = self.rises[k + 1] if k + 1 < len(self.rises) else self.trace.n_cycles
            after = self.clocks[k + 1] if k + 1 < len(self.clocks) else _Clock("1", None, "idle after the last clock")
            found = self._step(rise, end, self.clocks[k].design, after)
            if found:
                return found
        return None

    def _step(self, rise: int, end: int, before: str | None, after: _Clock) -> Violation | None:
        most = self.limits.high["output_delay"]
        changes = [n for n in range(rise, end) if self.drive[n] != self.drive[n - 1]]
        want = after.design
        if before == want:
            if not changes:
                return None
            return self._wrong(changes[0], before, after, "changes MDIO although it has to stay")
        if not changes:
            if end == self.trace.n_cycles and end - rise <= most:
                return Violation("MDIO_TRUNCATED", f"the trace ends before the {after.what}", end - 1, self.mdio,
                                 f"{most} cycles after the clock", f"{end - rise} cycles")
            return self._wrong(min(rise + most + 1, end - 1), want, after, "does not change MDIO")
        first = changes[0]
        if self.drive[first] != want:
            return self._wrong(first, want, after, "drives the wrong thing")
        if first - rise > most:
            return Violation("MDIO_DELAY", f"MDIO changes more than 300 ns after the rising edge, for the {after.what}",
                             first, self.mdio, self.limits.text("output_delay"), f"{first - rise} cycles")
        if len(changes) > 1:
            return self._wrong(changes[1], want, after, "changes MDIO a second time")
        return None

    def _wrong(self, at: int, want: str | None, clock: _Clock, what: str) -> Violation:
        have = self.drive[at]
        code = "MDIO_DRIVE"
        if want is not None and have is not None and have != want:
            code = "MDIO_TA" if clock.what.startswith("TA") else "MDIO_DATA"
        return Violation(code, f"the design {what}, in the {clock.what}", at, self.mdio,
                         "released" if want is None else want, "released" if have is None else have)

    def _bits(self) -> Violation | None:
        """The level of the line at each rising edge. What the design drives is judged by `_design`."""
        for k, (clock, rise) in enumerate(zip(self.clocks, self.rises)):
            taken = clock.released and self.drive[rise] is not None  # 0 ns after the edge; `_design` judges it
            # Another PHY may move the line 0 ns after an edge; the bit of that edge is what was there before.
            level = self.line[rise - 1] if self._phy_bit(k) else self.line[rise]
            if clock.design is None and not taken and level != clock.line:
                return Violation("MDIO_BIT", f"MDIO is {level} in the {clock.what}", rise, self.mdio, clock.line, level)
        return None

    def _clock_times(self) -> Violation | None:
        edges = [e for e in self.trace.edges(self.mdc) if e.cycle > self.start]
        found = []
        for one, two in zip(edges, edges[1:]):
            name = "mdc_high" if one.new == "1" else "mdc_low"
            if not self.limits.fits(name, two.cycle - one.cycle):
                found.append(self._clock_error(name, two.cycle - one.cycle, two.cycle))
                break
        for one, two in zip(self.rises, self.rises[1:]):
            if not self.limits.fits("mdc_period", two - one):
                found.append(self._clock_error("mdc_period", two - one, two))
                break
        return min(found, key=lambda v: v.cycle) if found else None

    def _clock_error(self, name: str, cycles: int, at: int) -> Violation:
        return Violation("MDIO_CLOCK", f"the controller breaks {name}", at, self.mdc, self.limits.text(name),
                         f"{cycles} cycles")

    def _phy_bit(self, k: int) -> bool:
        """Another PHY drives clock k, or takes the line over after its rising edge."""
        return any(clock.phy for clock in self.clocks[k:k + 2])

    def _unanswered(self) -> Violation | None:
        """In a read that no other PHY answers, the controller lets go after REGAD and stays off until D0 is taken."""
        for k, (clock, rise) in enumerate(zip(self.clocks, self.rises)):
            if not clock.released or self._phy_bit(k):
                continue
            let_go = self.peer.find("0", self.rises[k - 1], rise)
            if let_go < 0:
                continue  # still driven at R2: `_data_times` says so
            last = self.rises[min(k + 17, len(self.rises) - 1)]
            driven = self.peer.find("1", let_go, last + 1)
            if driven >= 0:
                return Violation("MDIO_TURNAROUND", f"the other side drives MDIO again in the read with the {clock.what}",
                                 driven, self.mdio, "released", "driven")
        return None

    def _data_times(self) -> Violation | None:
        """Setup and hold of what the design does not drive, and nobody drives the first turnaround bit of a read."""
        setup, hold = self.limits.low["setup"], self.limits.low["hold"]
        for k, (clock, rise) in enumerate(zip(self.clocks, self.rises)):
            if clock.design is not None or clock.phy:
                continue
            if clock.released:  # nobody has to hold it: a PHY may take the line 0 ns after this edge
                # Another PHY may take the line 0 ns after this edge: it begins at the edge, with its first bit.
                taken = self._phy_bit(k) and self.peer[rise - 1] == "0" and self.line[rise] == self.clocks[k + 1].line
                if self.peer[rise] == "1" and not taken:
                    return Violation("MDIO_TURNAROUND", f"the other side still drives MDIO in the {clock.what}", rise,
                                     self.mdio, "released", "driven")
                continue
            moves = [n for n in range(rise - setup + 1, min(rise + hold, self.trace.n_cycles))
                     if self.line[n] != self.line[n - 1]]
            if moves:
                late = moves[0] > rise or self.line[moves[0]] != clock.line
                code, name = ("MDIO_HOLD", "hold") if late else ("MDIO_SETUP", "setup")
                return Violation(code, f"MDIO moves too close to the rising edge of the {clock.what}", moves[0],
                                 self.mdio, f"{name} {self.limits.text(name)}", f"a change at {moves[0] - rise:+d}")
        return None
