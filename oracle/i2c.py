"""I2C checker for 7-bit addressing, seen from the bus wires.

Rules and timing are those of the I2C-bus specification (NXP UM10204, table "Characteristics of the
SDA and SCL bus lines"): START and STOP are SDA edges while SCL is high, SDA is otherwise stable while
SCL is high, and a byte is 8 bits, MSB first, followed by an acknowledge bit (0 = ACK). Low and high
times have only a minimum, so clock stretching is legal. tHD;DAT is 0 for I2C devices: SDA may change in
the cycle in which SCL falls, but not before. A data or acknowledge bit must be valid tVD;DAT (tVD;ACK)
after SCL falls, unless the clock is being stretched at that moment.

With `exact` in the config the design is the controller, and each change that it makes has one legal time.
"""
from __future__ import annotations

from dataclasses import dataclass

from oracle.check import ConfigError, Violation, choice, fields, hexes, idle_times, integer, items, settled
from oracle.trace import PinTrace

# Minimum times in ns.
LIMITS_NS = {
    "standard": {"tHD;STA": 4000, "tLOW": 4700, "tHIGH": 4000, "tSU;STA": 4700, "tSU;DAT": 250,
                 "tSU;STO": 4000, "tBUF": 4700, "1/fSCL": 10000},
    "fast": {"tHD;STA": 600, "tLOW": 1300, "tHIGH": 600, "tSU;STA": 600, "tSU;DAT": 100,
             "tSU;STO": 600, "tBUF": 1300, "1/fSCL": 2500},
    "fast_plus": {"tHD;STA": 260, "tLOW": 500, "tHIGH": 260, "tSU;STA": 260, "tSU;DAT": 50,
                  "tSU;STO": 260, "tBUF": 500, "1/fSCL": 1000},
}
# The one maximum, tVD;DAT and tVD;ACK, in ns.
VALID_NS = {"standard": 3450, "fast": 900, "fast_plus": 450}


@dataclass(frozen=True)
class _Transfer:
    bytes: list[int]  # address byte, then data
    acks: list[bool]
    end: str


def min_cycles(name: str, speed: str, clock_hz: int) -> int:
    """A minimum time in clock cycles, rounded up."""
    return -(-LIMITS_NS[speed][name] * clock_hz // 1_000_000_000)


def check(trace: PinTrace, start: int, pins: dict[str, str], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    c = fields(config, "i2c config", ("clock_hz", "speed"), {"open_drain": True, "exact": None})
    integer(c["clock_hz"], "clock_hz", 1)
    choice(c["speed"], "speed", tuple(LIMITS_NS))
    choice(c["open_drain"], "open_drain", (True,))
    for pin in pins.values():
        if not pin.startswith("uio["):
            raise ConfigError(f"i2c needs bidirectional pins, {pin} is not one")
    expected = _expected(expect)
    exact = _exact_config(c["exact"], expected) if "exact" in config else None

    found = _drives_high(trace, start, pins)
    begin = None
    try:
        begin = settled(trace, start, dict.fromkeys(pins.values(), "1"), settle_cycles)
        _Bus(trace, begin, pins, c, expected).run()
    except Violation as v:
        found.append(v)
    if exact and begin is not None:
        # Before the first violation the waveform is legal and as expected; _Exact relies on that.
        legal_until = min((v.cycle for v in found), default=trace.n_cycles)
        try:
            _Exact(trace, start, pins, exact, expected).run(begin, legal_until)
        except Violation as v:
            found.append(v)
    if found:
        raise min(found, key=lambda v: v.cycle)


def _exact_config(given: object, expected: list[_Transfer]) -> dict:
    e = fields(given, "exact", ("low_cycles", "high_cycles", "data_offset_cycles"),
               {"tolerance_cycles": 0, "idle_cycles": None})
    low, high = integer(e["low_cycles"], "low_cycles", 1), integer(e["high_cycles"], "high_cycles", 1)
    offset = integer(e["data_offset_cycles"], "data_offset_cycles", 0)
    tolerance = integer(e["tolerance_cycles"], "exact.tolerance_cycles", 0)
    if offset + 2 * tolerance >= low or 2 * tolerance >= high:
        raise ConfigError("data_offset_cycles plus twice the tolerance must be below low_cycles, and twice the "
                          "tolerance below high_cycles")
    starts = 1 + sum(t.end == "stop" for t in expected[:-1])
    if "idle_cycles" not in given:
        if starts > 1:
            raise ConfigError("exact needs idle_cycles, because a transfer follows a STOP; see oracle/README.md")
        e["idle_cycles"] = [None]
    idle_times(e["idle_cycles"], starts)
    return e


def _expected(expect: object) -> list[_Transfer]:
    out = []
    given = items(fields(expect, "i2c expect", ("transactions",), {})["transactions"], "transactions")
    for i, t in enumerate(given):
        what = f"transactions[{i}]"
        t = fields(t, what, ("address", "rw", "data", "acks", "end"), {})
        integer(t["address"], f"{what}.address", 0, 0x7F)
        choice(t["rw"], f"{what}.rw", ("read", "write"))
        choice(t["end"], f"{what}.end", ("stop", "restart"))
        if not isinstance(t["data"], list) or not isinstance(t["acks"], list):
            raise ConfigError(f"{what}: data and acks must be lists")
        data = [integer(v, f"{what}.data", 0, 0xFF) for v in t["data"]]
        for ack in t["acks"]:
            choice(ack, f"{what}.acks", (True, False))
        if len(t["acks"]) != 1 + len(data):
            raise ConfigError(f"{what}: acks needs one entry for the address and one for each data byte")
        out.append(_Transfer([t["address"] << 1 | (t["rw"] == "read"), *data], t["acks"], t["end"]))
    if out[-1].end != "stop":
        raise ConfigError("the last transaction must end with stop")
    return out


def _drives_high(trace: PinTrace, start: int, pins: dict[str, str]) -> list[Violation]:
    """An open-drain output only pulls low or lets go."""
    found = []
    for pin in pins.values():
        enable, value = "uio_oe" + pin[3:], "uio_out" + pin[3:]
        if enable not in trace or value not in trace:
            continue
        for cycle, (oe, out) in enumerate(zip(trace.levels(enable)[start:], trace.levels(value)[start:]), start):
            if oe == "1" and out != "0":
                found.append(Violation("I2C_DRIVES_HIGH", f"the design drives {pin} high instead of releasing it",
                                       cycle, pin, "output 0, or released", f"output {out}"))
                break
    return found


class _Bus:
    """Follows the bus edge by edge and compares with the expected transfers."""

    def __init__(self, trace: PinTrace, start: int, pins: dict[str, str], config: dict,
                 expected: list[_Transfer]) -> None:
        self.trace, self.start, self.scl, self.sda = trace, start, pins["scl"], pins["sda"]
        self.expected = expected
        self.minimum = {name: min_cycles(name, config["speed"], config["clock_hz"])
                        for name in LIMITS_NS[config["speed"]]}
        self.valid = VALID_NS[config["speed"]] * config["clock_hz"] // 1_000_000_000  # rounded down
        self.late = None  # cycle in which SDA changed too late for the bit of this clock pulse
        self.busy = False  # between START and STOP
        self.transfer = -1  # index of the current transfer
        self.seen: list[int] = []  # complete bytes of the current transfer
        self.bits = ""  # bits sampled in the current byte, acknowledge included
        self.clocked = False  # SCL has fallen since the last START
        self.at: dict[str, int] = {}  # latest cycle of each kind of event

    def run(self) -> None:
        for pin in (self.scl, self.sda):
            if self.trace.level(pin, self.start) != "1":
                raise Violation("I2C_BUS_NOT_IDLE", f"{pin} is low when reset ends", self.start, pin, "1",
                                self.trace.level(pin, self.start))
        scl, sda = self.trace.levels(self.scl), self.trace.levels(self.sda)
        moved_scl = {e.cycle for e in self.trace.edges(self.scl) if e.cycle > self.start}
        moved_sda = {e.cycle for e in self.trace.edges(self.sda) if e.cycle > self.start}
        for cycle in sorted(moved_scl | moved_sda):
            if cycle in moved_scl and scl[cycle] == "0":
                self._scl_falls(cycle)
            if cycle in moved_sda:
                if scl[cycle] == "1" and cycle not in moved_scl:
                    self._sda_while_high(cycle, sda[cycle])
                self.at["sda"] = cycle
            if cycle in moved_scl and scl[cycle] == "1":
                self._scl_rises(cycle, sda[cycle])
        self._finish()

    def _need(self, name: str, since: str, cycle: int, pin: str, what: str) -> None:
        if since in self.at and cycle - self.at[since] < self.minimum[name]:
            raise Violation("I2C_" + {"1/fSCL": "CLOCK_RATE"}.get(name, name.upper().replace(";", "_")),
                            f"{what} is shorter than {name}", cycle, pin, f"at least {self.minimum[name]} cycles",
                            f"{cycle - self.at[since]} cycles")

    def _scl_falls(self, cycle: int) -> None:
        if not self.busy:
            raise Violation("I2C_CLOCK_WHILE_IDLE", "SCL falls without a START", cycle, self.scl, "1", "0")
        if self.clocked:
            self._need("tHIGH", "rise", cycle, self.scl, "SCL high time")
            if self.late is not None:  # now it is certain that the pulse was a bit and no STOP or repeated START
                raise Violation("I2C_TVD_DAT", "SDA is valid too late after SCL falls", self.late, self.sda,
                                f"at most {self.valid} cycles", f"{self.late - self.at['fall']} cycles")
            if len(self.bits) == 9:
                self.bits = ""
        else:
            self._need("tHD;STA", "start", cycle, self.scl, "START hold time")
            self.clocked = True
        self.at["fall"] = cycle

    def _scl_rises(self, cycle: int, sda: str) -> None:
        self._need("tLOW", "fall", cycle, self.scl, "SCL low time")
        self._need("1/fSCL", "rise", cycle, self.scl, "SCL period")
        self._need("tSU;DAT", "sda", cycle, self.sda, "data setup time")
        self.at["rise"] = cycle
        change = self.at.get("sda", 0)
        self.late = change if change - self.at["fall"] > self.valid and not self._stretched(change) else None
        self.bits += sda
        want = self.expected[self.transfer]
        index = len(self.seen)
        if len(self.bits) == 8:
            if index == len(want.bytes):
                raise Violation("I2C_EXTRA_BYTE", f"transfer {self.transfer} has more than {index - 1} data bytes",
                                cycle, self.sda, hexes(want.bytes), "one more byte")
            byte = int(self.bits, 2)
            if byte != want.bytes[index]:
                code, what = ("I2C_ADDRESS", "address byte") if index == 0 else ("I2C_DATA", f"data byte {index - 1}")
                raise Violation(code, f"{what} of transfer {self.transfer} is 0x{byte:02X}, not "
                                f"0x{want.bytes[index]:02X}", cycle, self.sda, hexes(want.bytes),
                                hexes([*self.seen, byte]))
        elif len(self.bits) == 9:
            self.seen.append(want.bytes[index])
            if (sda == "0") != want.acks[index]:
                names = {True: "ACK (0)", False: "NACK (1)"}
                raise Violation("I2C_ACK", f"wrong acknowledge after byte {index} of transfer {self.transfer}", cycle,
                                self.sda, names[want.acks[index]], names[sda == "0"])

    def _stretched(self, cycle: int) -> bool:
        """Whether SCL is held low by another side than the one that made it fall, or by both."""
        enables = [self.trace.levels(name) for name in (kind + self.scl[3:] for kind in ("uio_oe", "peer_oe"))
                   if name in self.trace]
        return any(pulls[cycle] != pulls[self.at["fall"]] for pulls in enables)

    def _sda_while_high(self, cycle: int, level: str) -> None:
        if not self.busy:
            # The bus is idle with both lines high, so this is a START.
            self._need("tBUF", "stop", cycle, self.sda, "bus free time")
            self._begin(cycle)
            return
        # Legal only in the first clock pulse after a complete byte, which then is no data bit.
        if not self.clocked or len(self.bits) != 1 or not self.seen:
            raise Violation("I2C_DATA_WHILE_SCL_HIGH", "SDA changes while SCL is high", cycle, self.sda,
                            "stable SDA", f"SDA goes to {level}")
        end = "stop" if level == "1" else "restart"
        name = "tSU;STO" if end == "stop" else "tSU;STA"
        self._need(name, "rise", cycle, self.sda, f"{end} setup time")
        want = self.expected[self.transfer]
        if len(self.seen) < len(want.bytes):
            raise Violation("I2C_MISSING_BYTE", f"transfer {self.transfer} ends early", cycle, self.sda,
                            hexes(want.bytes), hexes(self.seen))
        if end != want.end:
            raise Violation("I2C_END", f"transfer {self.transfer} ends with {end}, not {want.end}", cycle, self.sda,
                            want.end, end)
        if end == "stop":
            self.busy = False
            self.at = {"stop": cycle}
        else:
            self._begin(cycle)

    def _begin(self, cycle: int) -> None:
        self.transfer += 1
        if self.transfer == len(self.expected):
            raise Violation("I2C_EXTRA_TRANSFER", f"a START after the {self.transfer} expected transfers", cycle,
                            self.sda, f"{self.transfer} transfers", "one more")
        self.busy, self.clocked, self.seen, self.bits = True, False, [], ""
        self.at["start"] = cycle

    def _finish(self) -> None:
        last = self.trace.n_cycles - 1
        if self.busy:
            want = self.expected[self.transfer]
            if len(self.seen) == len(want.bytes):
                raise Violation("I2C_MISSING_STOP", f"transfer {self.transfer} never ends", last, self.sda, want.end,
                                "no STOP or repeated START")
            raise Violation("I2C_TRUNCATED", f"the trace ends inside transfer {self.transfer}", last, self.sda,
                            hexes(want.bytes), hexes(self.seen))
        if self.transfer + 1 < len(self.expected):
            raise Violation("I2C_MISSING_TRANSFER", "transfers are missing", last, self.sda,
                            f"{len(self.expected)} transfers", f"{self.transfer + 1} transfers")


class _Exact:
    """Compares each change that the controller makes with its one legal time.

    It follows the output enables, because on the wires a target that pulls low hides what the controller
    does. It checks SCL pulled and released, SDA changed once in a low phase, START, STOP, the idle time
    before a START, and that the controller lets go of SDA whenever the target owns the bit.
    """

    def __init__(self, trace: PinTrace, reset_end: int, pins: dict[str, str], exact: dict,
                 expected: list[_Transfer]) -> None:
        self.trace, self.exact, self.expected = trace, exact, expected
        self.scl, self.sda = pins["scl"], pins["sda"]
        self.scl_level, self.sda_level = trace.levels(self.scl), trace.levels(self.sda)
        self.pull_scl, self.pull_sda = "uio_oe" + self.scl[3:], "uio_oe" + self.sda[3:]
        self.pulls = trace.levels(self.pull_sda)
        self.idle = iter(exact["idle_cycles"])
        self.busy = False
        self.transfer = -1
        self.pulses = 0  # SCL high phases since the last START
        self.changes = 0  # changes of SDA by the controller in this low phase
        self.at = {"idle": reset_end}  # cycle of the events that the next times are measured from

    def run(self, begin: int, until: int) -> None:
        """Look at the changes after `begin`, where the bus is idle, and before `until`."""
        names = (self.scl, self.sda, self.pull_scl, self.pull_sda)
        moved = {name: {e.cycle for e in self.trace.edges(name) if begin < e.cycle < until} for name in names}
        for cycle in sorted(set().union(*moved.values())):
            high = self.scl_level[cycle] == "1"
            if cycle in moved[self.scl] and not high:
                self._scl_falls(cycle)
            elif cycle in moved[self.pull_scl]:
                self._scl_released(cycle)
            if high and cycle not in moved[self.scl]:
                if cycle in moved[self.sda] or cycle in moved[self.pull_sda]:
                    self._start_or_stop(cycle, cycle in moved[self.sda], cycle in moved[self.pull_sda])
            elif cycle in moved[self.pull_sda]:
                self._sda_changes(cycle)
            if cycle in moved[self.scl] and high:
                self.at["rise"] = cycle
                self.pulses += 1

    def _match(self, code: str, since: str, cycle: int, want: int, pin: str, what: str) -> None:
        cycles = cycle - self.at[since]
        if abs(cycles - want) > self.exact["tolerance_cycles"]:
            raise Violation(code, f"{what} is {cycles - want:+d} cycles off", cycle, pin, f"{want} cycles",
                            f"{cycles} cycles")

    def _wrong_driver(self, cycle: int, pin: str, what: str) -> Violation:
        return Violation("I2C_EXACT_DRIVER", what, cycle, pin, "a change or level made by its owner",
                         f"{'uio_oe' + pin[3:]} is {self.trace.level('uio_oe' + pin[3:], cycle)}")

    def _scl_falls(self, cycle: int) -> None:
        if self.trace.level(self.pull_scl, cycle) != "1":
            raise self._wrong_driver(cycle, self.scl, "SCL falls, but the controller does not pull it")
        if "start" in self.at:
            self._match("I2C_EXACT_START_HOLD", "start", cycle, self.exact["high_cycles"], self.scl, "START hold time")
        else:
            self._match("I2C_EXACT_HIGH", "rise", cycle, self.exact["high_cycles"], self.scl, "SCL high time")
            self._bit_owner(self.at["rise"])
        self.at = {"fall": cycle}
        self.changes = 0

    def _bit_owner(self, rise: int) -> None:
        """The bit of a finished SCL pulse is pulled low by the side that owns it."""
        byte, place = divmod(self.pulses - 1, 9)
        want = self.expected[self.transfer].bytes
        reading = byte > 0 and want[0] & 1 == 1
        mine = (place == 8) == reading
        if (self.pulls[rise] == "1") != (mine and self.sda_level[rise] == "0"):
            what = "the target pulls SDA in a bit of the controller" if mine else \
                "the controller pulls SDA in a bit of the target"
            raise self._wrong_driver(rise, self.sda, what)

    def _scl_released(self, cycle: int) -> None:
        if self.trace.level(self.pull_scl, cycle) == "1":
            raise Violation("I2C_EXACT_LOW", "the controller pulls SCL again before it went high", cycle, self.scl,
                            "one release", "a second pull")
        self._match("I2C_EXACT_LOW", "fall", cycle, self.exact["low_cycles"], self.scl, "SCL low time")

    def _sda_changes(self, cycle: int) -> None:
        self._match("I2C_EXACT_DATA", "fall", cycle, self.exact["data_offset_cycles"], self.sda,
                    "the time from SCL falling to the SDA change")
        self.changes += 1
        if self.changes > 1:
            raise Violation("I2C_EXACT_DATA", "the controller changes SDA twice in one low phase", cycle, self.sda,
                            "one change", "two changes")

    def _start_or_stop(self, cycle: int, on_wire: bool, by_controller: bool) -> None:
        """SDA moves while SCL is high. The wire was checked, so it is a START or STOP if it moves there."""
        if not on_wire:
            raise Violation("I2C_EXACT_DATA", "the controller changes SDA while SCL is high, hidden by the target",
                            cycle, self.sda, "a change while SCL is low", "a change while SCL is high")
        if not by_controller:
            raise self._wrong_driver(cycle, self.sda, "a START or STOP that the controller does not make")
        if self.sda_level[cycle] == "1":
            self._match("I2C_EXACT_STOP_SETUP", "rise", cycle, self.exact["high_cycles"], self.sda, "STOP setup time")
            self.busy = False
            self.at = {"idle": cycle}
            return
        if self.busy:
            self._match("I2C_EXACT_START_SETUP", "rise", cycle, self.exact["high_cycles"], self.sda,
                        "repeated START setup time")
        elif (want := next(self.idle)) is not None:
            self._match("I2C_EXACT_IDLE", "idle", cycle, want, self.sda, "the idle time before START")
        self.busy = True
        self.transfer += 1
        self.pulses = 0
        self.at = {"start": cycle}
