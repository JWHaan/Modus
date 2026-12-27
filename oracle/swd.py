"""Serial Wire Debug checker, seen from the two wires and from who drives SWDIO.

Rules are those of test/surprise/sheets/swd.md. The design is the host: it makes SWCLK, changes SWDIO together with a falling
edge, and both sides look at SWDIO at the rising edge. The exchange is a row of clock pulses, and for each one the
scenario says who owns SWDIO and which level it has.
"""
from __future__ import annotations

from dataclasses import dataclass

from oracle.check import ConfigError, Violation, choice, fields, integer, items, settled
from oracle.trace import PinTrace

LONGEST_NS = 500_000  # of one half of the clock, while a transfer is going on
ACKS = {"ok": "100", "wait": "010", "fault": "001", "none": "111"}  # in the order on the wire


@dataclass(frozen=True)
class _Clock:
    owner: str  # "host", "target", "nobody" (a pull-up makes it 1) or "turn"
    level: str  # "0", "1", or "" for a turnaround
    what: str
    first: bool  # the clock may have rested before this pulse


def check(trace: PinTrace, start: int, pins: dict[str, str], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    c = fields(config, "swd config", ("clock_hz",), {"half_period_cycles": None, "tolerance_cycles": 0})
    longest = LONGEST_NS * integer(c["clock_hz"], "clock_hz", 1) // 1_000_000_000
    half = None if "half_period_cycles" not in config else integer(c["half_period_cycles"], "half_period_cycles", 1)
    tolerance = integer(c["tolerance_cycles"], "tolerance_cycles", 0)
    if half is not None and tolerance >= half:
        raise ConfigError("tolerance_cycles must be below half_period_cycles")
    clk, dio = pins["swclk"], pins["swdio"]
    if not dio.startswith("uio["):
        raise ConfigError(f"swd needs a bidirectional swdio, {dio} is not one")
    if "uio_oe" + dio[3:] not in trace or "peer_oe" + dio[3:] not in trace:
        raise ConfigError("swd needs uio_oe and peer_oe in the trace, to know who drives SWDIO")
    clocks = _clocks(expect)
    start = settled(trace, start, {clk: "1", dio: "1"}, settle_cycles)
    _Wires(trace, start, clk, dio, half, tolerance, longest, clocks).run()


def request(ap: int, read: int, address: int) -> str:
    """The 8 bits of a packet request in the order on the wire."""
    middle = f"{ap}{read}{address >> 2 & 1}{address >> 3 & 1}"
    return f"1{middle}{middle.count('1') % 2}01"


def _clocks(expect: object) -> list[_Clock]:
    out: list[_Clock] = []
    ones, connected, fresh = 0, False, False  # fresh: nothing since the line reset, so only DPIDR may be read
    given = items(fields(expect, "swd expect", ("sequence",), {})["sequence"], "sequence")
    for i, op in enumerate(given):
        if not isinstance(op, dict) or len(op) != 1:
            raise ConfigError(f"sequence[{i}] must be one operation, not {op!r}")
        (kind, value), = op.items()
        what = f"{kind} (number {i})"
        if kind in ("ones", "zeros"):
            bits = [("host", str(int(kind == "ones")), f"bit {k}") for k in range(integer(value, what, 1))]
        elif kind == "select":
            bits = [("host", str(integer(value, what, 0, 0xFFFF) >> k & 1), f"bit {k}") for k in range(16)]
        elif kind in ("read", "write"):
            bits = _transfer(kind, value, what)
            if not connected:
                raise ConfigError(f"{what} comes before a line reset: at least 50 ones, then at least 2 zeros")
            if fresh and (kind, value["address"], value.get("ap", False)) != ("read", 0, False):
                raise ConfigError(f"{what}: the first transfer after a line reset must be a read of DPIDR")
            fresh = False
            if value.get("ack") == "none":
                connected = False  # only a line reset wakes the target again
        else:
            raise ConfigError(f"sequence[{i}]: unknown operation {kind!r}")
        if kind == "zeros" and value >= 2 and ones >= 50:
            connected = fresh = True
        ones = ones + value if kind == "ones" else 0
        out += [_Clock(owner, level, f"{name} of {what}", k == 0) for k, (owner, level, name) in enumerate(bits)]
    return out


def _transfer(kind: str, value: object, what: str) -> list[tuple[str, str, str]]:
    t = fields(value, what, ("address",), {"ap": False, "ack": "ok", "data": None, "wrong_parity": False,
                                         "wrong_request_parity": False})
    address = choice(t["address"], f"{what}.address", (0, 4, 8, 12))
    ack = choice(t["ack"], f"{what}.ack", tuple(ACKS))
    for key in ("ap", "wrong_parity", "wrong_request_parity"):
        choice(t[key], f"{what}.{key}", (True, False))
    if (t["data"] is not None) != (ack == "ok"):
        raise ConfigError(f"{what}: data belongs to the answer ok, and only to it")
    if t["wrong_parity"] and (kind, ack) != ("read", "ok"):
        raise ConfigError(f"{what}: only the data of a read can have wrong_parity")
    names = ("start bit", "APnDP", "RnW", "A2", "A3", "request parity", "stop bit", "park bit")
    sent = request(int(t["ap"]), int(kind == "read"), address)
    if t["wrong_request_parity"]:
        sent = sent[:5] + str(1 - int(sent[5])) + sent[6:]
    bits = [("host", level, name) for level, name in zip(sent, names)]
    turn = [("turn", "", "turnaround")]
    answer = [("nobody" if ack == "none" else "target", level, f"ACK bit {k}") for k, level in enumerate(ACKS[ack])]
    bits += turn + answer
    if ack == "none":  # leave the line alone for as long as a data phase could last
        return bits + [("nobody", "1", f"undriven clock {k}") for k in range(33)] + turn
    if ack != "ok":
        return bits + turn
    data = integer(t["data"], f"{what}.data", 0, 0xFFFFFFFF)
    parity = data.bit_count() % 2 ^ int(t["wrong_parity"])
    phase = [("target" if kind == "read" else "host", str(data >> k & 1), f"data bit {k}") for k in range(32)]
    phase += [(phase[0][0], str(parity), "data parity")]
    return bits + phase + turn if kind == "read" else bits + turn + phase


class _Wires:
    def __init__(self, trace: PinTrace, start: int, clk: str, dio: str, half: int | None, tolerance: int,
                 longest: int, clocks: list[_Clock]) -> None:
        self.start, self.clk, self.dio, self.trace = start, clk, dio, trace
        self.half, self.tolerance, self.longest, self.clocks = half, tolerance, longest, clocks
        self.host, self.target = trace.levels("uio_oe" + dio[3:]), trace.levels("peer_oe" + dio[3:])
        self.line = trace.levels(dio)

    def run(self) -> None:
        for pin in (self.clk, self.dio):
            if self.trace.level(pin, self.start) != "1":
                raise Violation("SWD_IDLE_LEVEL", f"{pin} is not 1 before the first clock", self.start, pin, "1",
                                self.trace.level(pin, self.start))
        problems = [self._both(), *self._moves()]
        try:
            self._pulses()
        except Violation as v:
            problems.append(v)
        problems = [p for p in problems if p]
        if problems:
            raise min(problems, key=lambda v: v.cycle)

    def _both(self) -> Violation | None:
        both = next((n for n in range(self.start, len(self.host)) if self.host[n] == self.target[n] == "1"), None)
        if both is None:
            return None
        return Violation("SWD_BOTH_DRIVE", "host and target drive SWDIO at the same time", both, self.dio,
                         "one driver", "two")

    def _moves(self) -> list[Violation]:
        """What the host does to SWDIO happens together with a falling edge of SWCLK (skew at most 5 ns)."""
        falls = [e.cycle for e in self.trace.edges(self.clk) if e.new == "0" and e.cycle > self.start]
        out = self.trace.levels("uio_out" + self.dio[3:]) if "uio_out" + self.dio[3:] in self.trace else self.line
        near, k = [], 0
        for n in range(self.start + 1, len(self.host)):
            if self.host[n] != self.host[n - 1] or (self.host[n] == "1" and out[n] != out[n - 1]):
                while k < len(falls) and falls[k] < n:
                    k += 1
                if k == len(falls) or falls[k] != n:
                    near.append(Violation("SWD_DATA_EDGE", "the host changes SWDIO away from the falling edge", n,
                                          self.dio, "together with SWCLK falling", "at another time"))
                    break
        return near

    def _phase(self, begin: int, end: int, name: str, at: str, free: bool) -> None:
        """One half of the clock. `free` is a pause between two operations, which has only a minimum."""
        cycles = end - begin
        if self.half is not None:
            least, most = self.half - self.tolerance, self.half + self.tolerance
            if cycles < least or (cycles > most and not free):
                raise Violation("SWD_CLOCK", f"SWCLK is {name} for {cycles - self.half:+d} cycles too long before {at}",
                                end, self.clk, f"{self.half} cycles", f"{cycles} cycles")
        elif cycles > self.longest and not free:
            raise Violation("SWD_CLOCK", f"SWCLK is {name} for more than 500 us before {at}", end, self.clk,
                            f"at most {self.longest} cycles", f"{cycles} cycles")

    def _pulses(self) -> None:
        edges = [e.cycle for e in self.trace.edges(self.clk) if e.cycle > self.start]
        last = self.trace.n_cycles - 1
        before = self.start
        for number, clock in enumerate(self.clocks):
            if 2 * number >= len(edges):
                raise Violation("SWD_MISSING_CLOCK", f"no clock for the {clock.what}", last, self.clk,
                                f"{len(self.clocks)} clocks", f"{number} clocks")
            fall = edges[2 * number]
            if number:
                self._phase(before, fall, "high", f"the {clock.what}", clock.first)
            if 2 * number + 1 >= len(edges):
                raise Violation("SWD_TRUNCATED", f"the trace ends in the clock of the {clock.what}", last, self.clk,
                                "a rising edge", "SWCLK 0")
            rise = edges[2 * number + 1]
            self._phase(fall, rise, "low", f"the {clock.what}", False)
            self._look(clock, rise)
            before = rise
        if len(edges) > 2 * len(self.clocks):
            raise Violation("SWD_EXTRA_CLOCK", "SWCLK goes on after everything that is expected",
                            edges[2 * len(self.clocks)], self.clk, f"{len(self.clocks)} clocks", "one more")
        if self.half is not None and last + 1 - before < self.half - self.tolerance:
            raise Violation("SWD_TRUNCATED", "the trace ends in the last clock", last, self.clk, "a complete clock",
                            f"{last + 1 - before} cycles")

    def _look(self, clock: _Clock, rise: int) -> None:
        who = "host" if self.host[rise] == "1" else "target" if self.target[rise] == "1" else "nobody"
        want = "nobody" if clock.owner == "turn" else clock.owner
        if who != want:
            raise Violation("SWD_DRIVER", f"{who} drives SWDIO in the {clock.what}", rise, self.dio, want, who)
        if clock.owner == "turn":
            return
        if self.line[rise] != self.line[rise - 1]:
            raise Violation("SWD_SETUP", f"SWDIO changes at the rising edge in the {clock.what}", rise, self.dio,
                            "stable for one cycle", "a change")
        if self.line[rise] != clock.level:
            kind = "ACK" if "ACK" in clock.what else "PARITY" if "parity" in clock.what else "DATA"
            raise Violation("SWD_" + kind, f"the {clock.what} is {self.line[rise]}", rise, self.dio, clock.level,
                            self.line[rise])
