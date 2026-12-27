"""1-Wire checker for standard speed, seen from the wire and from the output enable of the host.

Rules and times are those of test/surprise/sheets/onewire.md. The design is the host: `uio_oe` tells which low levels it
makes. What else is low on the wire comes from the device, and is held to the device's limits.
"""
from __future__ import annotations

from dataclasses import dataclass

from oracle.check import ConfigError, Violation, choice, fields, integer, items, settled
from oracle.limits import SPEED_KEYS, Limits, match
from oracle.trace import PinTrace

US = 1000
TIMES = {
    "tRSTL": (480 * US, 960 * US), "tRSTH": (480 * US, None), "tPDHIGH": (15 * US, 60 * US),
    "tPDLOW": (60 * US, 240 * US), "tSLOT": (60 * US, None), "tREC": (1 * US, None), "tLOW1": (1 * US, 15 * US),
    "tLOW0": (60 * US, 120 * US), "tRDV": (15 * US, 60 * US),
}
EXACT = ("reset_low_cycles", "write_one_low_cycles", "write_zero_low_cycles", "read_low_cycles", "slot_cycles")


@dataclass(frozen=True)
class _Slot:
    kind: str  # "write", "read" or "poll"
    bit: int
    what: str
    joined: bool  # follows the slot before without a pause: `slot_cycles` holds
    more: int = 0  # poll: how many further slots there may be


def check(trace: PinTrace, start: int, pins: dict[str, str], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    c = fields(config, "onewire config", ("clock_hz",), {**SPEED_KEYS, "exact": None, "judge_device": True})
    choice(c["judge_device"], "judge_device", (True, False))
    exact = dict.fromkeys(EXACT)
    tolerance = 0
    if "exact" in config:
        given = fields(c["exact"], "exact", (), {**exact, "tolerance_cycles": 0})
        for key in EXACT:
            if key in c["exact"]:
                integer(given[key], key, 1)
        tolerance = integer(given.pop("tolerance_cycles"), "tolerance_cycles", 0)
        exact = given
    pin = pins["dq"]
    if not pin.startswith("uio["):
        raise ConfigError(f"onewire needs a bidirectional pin, {pin} is not one")
    if "uio_oe" + pin[3:] not in trace or "uio_out" + pin[3:] not in trace:
        raise ConfigError("onewire needs uio_oe and uio_out in the trace, to tell the host from the device")
    expected = _expected(expect)
    start = settled(trace, start, {pin: "1"}, settle_cycles)
    driven, value = trace.levels("uio_oe" + pin[3:]), trace.levels("uio_out" + pin[3:])
    high = next((n for n in range(start, trace.n_cycles) if driven[n] == "1" and value[n] != "0"), None)
    try:
        _Line(trace, start, pin, driven, Limits(TIMES, c), exact, tolerance, c["judge_device"], expected).run()
    except Violation as v:
        if high is None or v.cycle < high:
            raise
    if high is not None:
        raise Violation("ONEWIRE_DRIVES_HIGH", f"the design drives {pin} high instead of releasing it", high, pin,
                        "output 0, or released", f"output {value[high]}")


def _expected(expect: object) -> list[tuple[bool, list[_Slot]]]:
    """For each reset: whether a device is there, and the slots that follow."""
    out = []
    for i, given in enumerate(items(fields(expect, "onewire expect", ("transactions",), {})["transactions"],
                                    "transactions")):
        what = f"transactions[{i}]"
        t = fields(given, what, ("presence",), {"ops": []})
        choice(t["presence"], f"{what}.presence", (True, False))
        if not isinstance(t["ops"], list):
            raise ConfigError(f"{what}.ops must be a list")
        slots: list[_Slot] = []
        for op in t["ops"]:
            slots += _slots(op, what, len(slots))
        out.append((t["presence"], slots))
    return out


def _slots(op: object, what: str, before: int) -> list[_Slot]:
    if not isinstance(op, dict) or len(op) != 1 or (kind := next(iter(op))) not in ("write", "read", "poll"):
        raise ConfigError(f"{what}: an operation is one of write, read and poll, not {op!r}")
    if kind == "poll":
        p = fields(op["poll"], f"{what}.poll", ("max_slots",), {"min_busy": 0, "ready": True})
        most = integer(p["max_slots"], "max_slots", 1)
        choice(p["ready"], "ready", (True, False))
        busy = integer(p["min_busy"], "min_busy", 0, most - 1) if p["ready"] else most
        fixed = [_Slot("read", 0, f"status slot {k}", k > 0) for k in range(busy)]
        return [*fixed, _Slot("poll", 1, "status slot", busy > 0, most - busy - 1)] if p["ready"] else fixed
    values = [integer(v, f"{what}.{kind}", 0, 0xFF) for v in items(op[kind], f"{what}.{kind}")]
    return [_Slot(kind, v >> b & 1, f"bit {b} of the byte 0x{v:02X} ({kind} number {n}, slot {before + 8 * n + b})",
                  b > 0) for n, v in enumerate(values) for b in range(8)]


class _Line:
    def __init__(self, trace: PinTrace, start: int, pin: str, driven: str, limits: Limits, exact: dict,
                 tolerance: int, judge_device: bool, expected: list[tuple[bool, list[_Slot]]]) -> None:
        self.trace, self.start, self.pin, self.driven = trace, start, pin, driven
        self.wire = trace.levels(pin)
        self.limits, self.exact, self.tolerance = limits, exact, tolerance
        self.judge_device, self.expected = judge_device, expected
        self.end = trace.n_cycles
        self.free = start  # the slot or reset before is over from this cycle on

    def run(self) -> None:
        if self.wire[self.start] != "1":
            raise Violation("ONEWIRE_BUS_NOT_IDLE", "the line is low when reset ends", self.start, self.pin, "1",
                            self.wire[self.start])
        fall = self._next_pull(self.start)
        self._quiet(self.start, fall)
        for number, (presence, slots) in enumerate(self.expected):
            fall = self._reset(fall, f"reset {number}", presence)
            before = None
            todo = list(slots)
            while todo:
                slot = todo.pop(0)
                if fall is None:
                    raise Violation("ONEWIRE_MISSING_SLOT", f"no slot for {slot.what} after reset {number}",
                                    self.end - 1, self.pin, slot.what, "no more slots")
                following, bit = self._slot(fall, slot, before if slot.joined else None)
                if slot.kind == "poll" and bit == 0:
                    if not slot.more:
                        raise Violation("ONEWIRE_NOT_READY", "the last status slot still says busy", fall, self.pin,
                                        "1", "0")
                    todo.insert(0, _Slot("poll", 1, "status slot", True, slot.more - 1))
                before, fall = fall, following
        if fall is not None:
            raise Violation("ONEWIRE_EXTRA", "the host pulls the line after everything that is expected", fall,
                            self.pin, "a quiet line", "one more pulse")

    def _next_pull(self, after: int) -> int | None:
        at = self.driven.find("1", after)
        return None if at < 0 else at

    def _pull(self, fall: int) -> int:
        """First cycle after the host's pulse that begins in `fall`."""
        rise = self.driven.find("0", fall)
        if rise < 0:
            raise Violation("ONEWIRE_TRUNCATED", "the trace ends while the host holds the line low", self.end - 1,
                            self.pin, "a release", "0")
        return rise

    def _low_runs(self, begin: int, end: int) -> list[tuple[int, int]]:
        """Low levels of the wire that touch [begin, end), cut at both ends."""
        runs, at = [], begin
        while (low := self.wire.find("0", at, end)) >= 0:
            at = self.wire.find("1", low, end)
            at = end if at < 0 else at
            runs.append((low, at))
        return runs

    def _quiet(self, begin: int, end: int | None) -> None:
        """Nobody else pulls the line from `begin` until the host's next pulse."""
        runs = self._low_runs(begin, self.end if end is None else end)
        if runs and self.judge_device:
            raise Violation("ONEWIRE_DEVICE_LOW", "the line is pulled low by another side than the host", runs[0][0],
                            self.pin, "1", "0")

    def _recovered(self, fall: int) -> None:
        """The line has been high for tREC before the host's pulse in `fall`."""
        cycles = fall - 1 - self.wire.rfind("0", self.start, fall)
        if self.wire.rfind("0", self.start, fall) >= 0:
            self.limits.need("ONEWIRE_TREC", "tREC", cycles, fall, self.pin, "the time that the line was high")

    def _reset(self, fall: int | None, what: str, presence: bool) -> int | None:
        if fall is None:
            raise Violation("ONEWIRE_MISSING_RESET", f"{what} never comes", self.end - 1, self.pin, what, "nothing")
        self._recovered(fall)
        rise = self._pull(fall)
        cycles = rise - fall
        if cycles <= self.limits.high["tLOW0"]:
            raise Violation("ONEWIRE_EXTRA_SLOT", f"a slot in the place of {what}", fall, self.pin,
                            self.limits.text("tRSTL"), f"{cycles} cycles")
        self.limits.need("ONEWIRE_TRSTL", "tRSTL", cycles, rise, self.pin, f"the low time of {what}")
        match("ONEWIRE_EXACT_RESET", self.exact["reset_low_cycles"], cycles, self.tolerance, rise, self.pin,
              f"the low time of {what}")
        following = self._next_pull(rise)
        until = self.end if following is None else following
        self._presence(rise, until, presence, what)
        if until - rise < self.limits.low["tRSTH"]:
            if following is None:
                raise Violation("ONEWIRE_TRUNCATED", f"the trace ends too early after {what}", self.end - 1, self.pin,
                                self.limits.text("tRSTH"), f"{until - rise} cycles")
            raise Violation("ONEWIRE_TRSTH", f"the next pulse comes too early after {what}", following, self.pin,
                            self.limits.text("tRSTH"), f"{until - rise} cycles")
        return following

    def _presence(self, rise: int, until: int, wanted: bool, what: str) -> None:
        runs = self._low_runs(rise, until)
        long = [r for r in runs if r[1] - r[0] >= self.limits.low["tPDLOW"]]
        if not wanted:
            if long or (runs and self.judge_device):
                raise Violation("ONEWIRE_UNEXPECTED_PRESENCE", f"something pulls the line low after {what}",
                                (long or runs)[0][0], self.pin, "1", "0")
            return
        if not (long or runs):
            raise Violation("ONEWIRE_NO_PRESENCE", f"no device answers {what}", min(until, self.end) - 1, self.pin,
                            "a presence pulse", "none")
        low, high = (long or runs)[0]
        self.limits.need("ONEWIRE_PRESENCE", "tPDHIGH", low - rise, low, self.pin, "the time to the presence pulse")
        self.limits.need("ONEWIRE_PRESENCE", "tPDLOW", high - low, high, self.pin, "the length of the presence pulse")
        if self.judge_device and len(runs) > 1:
            raise Violation("ONEWIRE_DEVICE_LOW", f"a second low pulse after {what}", runs[1][0], self.pin, "1", "0")

    def _slot(self, fall: int, slot: _Slot, before: int | None) -> tuple[int | None, int]:
        """Check one slot. Returns the begin of the host's next pulse and the bit on the wire."""
        rise = self._pull(fall)
        cycles = rise - fall
        self._recovered(fall)
        if before is not None:
            match("ONEWIRE_EXACT_SLOT", self.exact["slot_cycles"], fall - before, self.tolerance, fall, self.pin,
                  f"the slot before {slot.what}")
        if cycles > self.limits.high["tLOW0"]:
            code = "ONEWIRE_EARLY_RESET" if self.limits.fits("tRSTL", cycles) else "ONEWIRE_LOW_TIME"
            raise Violation(code, f"a long low pulse in the place of {slot.what}", rise, self.pin,
                            self.limits.text("tLOW0" if (slot.kind, slot.bit) == ("write", 0) else "tLOW1"),
                            f"{cycles} cycles")
        zero = slot.kind == "write" and slot.bit == 0
        if slot.kind == "write" and self.limits.fits("tLOW1" if zero else "tLOW0", cycles):
            raise Violation("ONEWIRE_DATA", f"the host writes {slot.bit ^ 1} for {slot.what}", fall, self.pin,
                            slot.bit, slot.bit ^ 1)
        name = "tLOW0" if zero else "tLOW1"
        self.limits.need("ONEWIRE_LOW_TIME", name, cycles, rise, self.pin, f"the low time of {slot.what}")
        valid = self.limits.low["tRDV"]
        if slot.kind != "write" and cycles >= valid:
            raise Violation("ONEWIRE_READ_WINDOW", f"no time is left to look at {slot.what}", rise, self.pin,
                            f"less than {valid} cycles", f"{cycles} cycles")
        key = "write_zero_low_cycles" if zero else "write_one_low_cycles" if slot.kind == "write" else "read_low_cycles"
        match("ONEWIRE_EXACT_LOW", self.exact[key], cycles, self.tolerance, rise, self.pin,
              f"the low time of {slot.what}")

        following = self._next_pull(rise)
        until = self.end if following is None else following
        high = self.wire.find("1", rise)
        high = self.end if high < 0 else high
        bit = slot.bit
        if slot.kind == "write":
            self._quiet(rise, following)
        else:
            bit = 0 if high - fall >= valid else 1
            if slot.kind == "read" and bit != slot.bit:
                raise Violation("ONEWIRE_DATA", f"the device sends {bit} for {slot.what}", fall, self.pin, slot.bit, bit)
            if bit == 0:
                self.limits.need("ONEWIRE_DEVICE_HOLD", "tRDV", high - fall, min(high, self.end - 1), self.pin,
                                 f"the time that the device holds {slot.what}")
            self._quiet(high, following)
        if until - fall < self.limits.low["tSLOT"]:
            if following is None:
                raise Violation("ONEWIRE_TRUNCATED", f"the trace ends in the slot of {slot.what}", self.end - 1,
                                self.pin, self.limits.text("tSLOT"), f"{until - fall} cycles")
            raise Violation("ONEWIRE_TSLOT", f"the slot of {slot.what} is too short", following, self.pin,
                            self.limits.text("tSLOT"), f"{until - fall} cycles")
        return following, bit
