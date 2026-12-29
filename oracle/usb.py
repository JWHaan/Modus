"""Checker of packets on a low-speed USB, seen from what the design drives on D+ and D-. It judges a SENDER, not a USB device.

Rules are those of test/surprise/sheets/usb.md. The levels that count are those that the design drives, not those of the pads: a line that it
leaves alone is held by resistors that the test bench does not have. The wanted packet is built from the fields here, check bits and stuffed
bits included, and compared bit by bit with what is on the wires.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from itertools import groupby

from oracle.check import ConfigError, Violation, choice, fields, integer, items
from oracle.trace import PinTrace, TraceError

BIT_RATE = 1_500_000
RATE_ERROR = Fraction(15, 1000)  # 1.5 percent, for a low-speed device
HOST_RATE_ERROR = Fraction(5, 10_000)  # 0.05 percent, for a host. Only a host sends tokens
SE0_NS = (1250, 1500)
TOKENS = {"out": 0b0001, "in": 0b1001, "setup": 0b1101}
DATA = {"data0": 0b0011, "data1": 0b1011}
HANDSHAKES = {"ack": 0b0010, "nak": 0b1010, "stall": 0b1110}
LONGEST = 8  # data bytes in a low-speed packet
LEAST_GAP = 2  # bit times between two packets of one sender
MOST_REST = 2  # bit times: how long the design may hold the idle level before a packet; our choice


@dataclass(frozen=True)
class _Run:
    state: str  # "J", "K", "0" (both low), "1" (both high), "-" (not driven), "/" (only one line driven)
    begin: int
    end: int


def check(trace: PinTrace, start: int, pins: dict[str, str], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    c = fields(config, "usb config", ("clock_hz", "bit_cycles"), {"tolerance_cycles": 0})
    clock = integer(c["clock_hz"], "clock_hz", 1)
    bit, tolerance = integer(c["bit_cycles"], "bit_cycles", 4), integer(c["tolerance_cycles"], "tolerance_cycles", 0)
    if 4 * tolerance >= bit:
        raise ConfigError("tolerance_cycles must be below a quarter of a bit")
    if settle_cycles is not None:
        raise ConfigError("usb has no settle_cycles: the design leaves both lines alone until a packet")
    for pin in pins.values():
        if not pin.startswith("uio["):
            raise ConfigError(f"usb needs pins that can be let go, {pin} is not one")
        for name in ("uio_oe", "uio_out", "peer_oe"):
            if name + pin[3:] not in trace:
                raise ConfigError(f"usb needs {name} in the trace, to know who drives {pin}")
    packets = [_wire(p, f"packet {i}") for i, p in enumerate(items(fields(expect, "usb expect", ("packets",), {})["packets"], "packets"))]
    host = any("token" in p for p in expect["packets"])
    allowed = HOST_RATE_ERROR if host else RATE_ERROR
    if abs(Fraction(clock, bit) / BIT_RATE - 1) > allowed:
        raise ConfigError(f"{bit} cycles at {clock} Hz are not low speed, 1.5 Mbit/s with an error of at most {float(allowed * 100):g} percent, "
                          f"the limit of a {'host, which sends the tokens' if host else 'device'}")
    recorded = trace.clock_rate(start)
    if recorded is not None and abs(recorded[0] / (bit * BIT_RATE) - 1) > allowed + recorded[1]:
        raise TraceError(f"the recorded clock has {recorded[0]:.0f} Hz on average, so {bit} cycles are not low speed with an error of at most "
                         f"{float(allowed * 100):g} percent")
    se0 = SE0_NS[0] * clock / 1e9, SE0_NS[1] * clock / 1e9
    _Lines(trace, start, pins["dp"], pins["dm"], bit, tolerance, se0).run(packets)


Bits = list[tuple[str, str, str]]  # (bit, code of a wrong one, name)


def _wire(packet: object, what: str) -> Bits:
    """All bits of a packet from the first one of SYNC to the last one before the end of packet, stuffed bits included."""
    if not isinstance(packet, dict) or len(packet) != 1:
        raise ConfigError(f"{what} must be one token, data packet or handshake, not {packet!r}")
    (kind, value), = packet.items()
    payload = check_bits = ""
    if kind == "token":
        f = fields(value, what, ("pid", "address", "endpoint"), {})
        pid = TOKENS[choice(f["pid"], f"{what}.pid", tuple(TOKENS))]
        payload = _low_first(integer(f["address"], "address", 0, 127), 7) + _low_first(integer(f["endpoint"], "endpoint", 0, 15), 4)
        check_bits = _crc(payload, 5, 0b00101)
    elif kind == "data":
        f = fields(value, what, ("pid", "bytes"), {})
        pid = DATA[choice(f["pid"], f"{what}.pid", tuple(DATA))]
        if not isinstance(f["bytes"], list) or len(f["bytes"]) > LONGEST:
            raise ConfigError(f"{what}.bytes must be a list of at most {LONGEST} bytes")
        payload = "".join(_low_first(integer(b, f"{what}.bytes", 0, 0xFF), 8) for b in f["bytes"])
        check_bits = _crc(payload, 16, 0x8005)
    elif kind == "handshake":
        pid = HANDSHAKES[choice(value, what, tuple(HANDSHAKES))]
    else:
        raise ConfigError(f"{what}: unknown kind {kind!r}")
    plain: Bits = [(b, "USB_SYNC", f"bit {k} of SYNC") for k, b in enumerate("00000001")]
    plain += [(b, "USB_PID", f"bit {k} of the PID") for k, b in enumerate(_low_first(pid, 4) + _low_first(pid ^ 15, 4))]
    plain += [(b, "USB_DATA", f"payload bit {k}") for k, b in enumerate(payload)]
    plain += [(b, "USB_CRC", f"check bit {k}") for k, b in enumerate(check_bits)]
    out: Bits = []
    ones = 0
    for bit, code, name in plain:
        out.append((bit, code, f"{name} of {what}"))
        ones = ones + 1 if bit == "1" else 0
        if ones == 6:
            out.append(("0", "USB_STUFF", f"stuffed bit after {name} of {what}"))
            ones = 0
    return out


def _low_first(value: int, width: int) -> str:
    return format(value, f"0{width}b")[::-1]


def _crc(bits: str, width: int, polynomial: int) -> str:
    """The check bits in the order on the wire: the remainder, inverted, highest power first."""
    top, mask = 1 << width - 1, (1 << width) - 1
    register = mask
    for bit in bits:
        feedback = bool(register & top) != (bit == "1")
        register = register << 1 & mask
        if feedback:
            register ^= polynomial
    return format(register ^ mask, f"0{width}b")


class _Lines:
    def __init__(self, trace: PinTrace, start: int, dp: str, dm: str, bit: int, tolerance: int, se0: tuple[float, float]) -> None:
        self.trace, self.start, self.dp, self.dm = trace, start, dp, dm
        self.bit, self.tolerance, self.se0 = bit, tolerance, se0
        self.n = trace.n_cycles
        self.runs = self._runs()

    def _runs(self) -> list[_Run]:
        columns = [self.trace.levels(name + pin[3:])[self.start:] for name in ("uio_oe", "uio_out") for pin in (self.dp, self.dm)]
        names = {"01": "J", "10": "K", "00": "0", "11": "1"}
        out, at = [], self.start
        for state, group in groupby("-" if a + b == "00" else names[c + d] if a + b == "11" else "/" for a, b, c, d in zip(*columns)):
            length = sum(1 for _ in group)
            out.append(_Run(state, at, at + length))
            at += length
        return out

    def run(self, packets: list[Bits]) -> None:
        problems = [self._forbidden(), self._other_side()]
        try:
            k, free = 0, None
            for number, wanted in enumerate(packets):
                k, free = self._packet(k, free, wanted, f"packet {number}")
            if self._from(k, "JK01") is not None:
                run = self.runs[self._from(k, "JK01")]
                raise Violation("USB_EXTRA", "the design drives the lines after everything that is expected", run.begin, self.dp, "released", run.state)
        except Violation as v:
            problems.append(v)
        problems = [p for p in problems if p]
        if problems:
            raise min(problems, key=lambda v: v.cycle)

    def _forbidden(self) -> Violation | None:
        for run in self.runs:
            if run.state == "/":
                return Violation("USB_HALF_DRIVEN", "the design drives only one of the two lines", run.begin, self.dp, "both or none", "one")
            if run.state == "1":
                return Violation("USB_SE1", "both lines are high", run.begin, self.dp, "at most one line high", "two")
        return None

    def _other_side(self) -> Violation | None:
        for pin in (self.dp, self.dm):
            at = self.trace.levels("peer_oe" + pin[3:]).find("1", self.start)
            if at >= 0:
                return Violation("USB_BOTH_DRIVE", f"something else drives {pin}", at, pin, "the design alone", "another driver")
        return None

    def _from(self, k: int, states: str) -> int | None:
        return next((i for i in range(k, len(self.runs)) if self.runs[i].state in states), None)

    def _packet(self, k: int, free: int | None, wanted: Bits, what: str) -> tuple[int, int]:
        """Judge the packet that begins at run `k` or later. Returns the run after it, and the cycle in which its last J began."""
        first = self._from(k, "JK01")
        if first is None:
            raise Violation("USB_MISSING", f"{what} is missing", self.n - 1, self.dp, "a packet", "nothing")
        rest = self.runs[first]
        if rest.state == "J":  # the idle level, driven before the packet
            if rest.end - rest.begin > MOST_REST * self.bit:
                raise Violation("USB_REST", f"the design holds the idle level for too long before {what}", rest.begin + MOST_REST * self.bit, self.dp,
                                f"at most {MOST_REST * self.bit} cycles", f"{rest.end - rest.begin} cycles")
            first += 1
        if first == len(self.runs) or self.runs[first].state != "K":
            at = self.runs[min(first, len(self.runs) - 1)]
            raise Violation("USB_SYNC", f"{what} does not begin with the step from J to K", at.begin, self.dp, "K", at.state)
        begin = self.runs[first].begin
        if free is not None and begin - free < LEAST_GAP * self.bit:
            raise Violation("USB_GAP", f"{what} begins too soon after the packet before it", begin, self.dp, f"at least {LEAST_GAP * self.bit} cycles",
                            f"{begin - free} cycles")
        i, bits = first, 0
        while i < len(self.runs) and self.runs[i].state in "JK":
            run = self.runs[i]
            if run.end == self.n:
                raise Violation("USB_TRUNCATED", f"the trace ends in {what}", self.n - 1, self.dp, "an end of packet", run.state)
            count = self._bits_of(run, begin, bits, what)
            for j in range(count):
                self._compare(wanted, bits + j, "0" if j == 0 else "1", begin + (bits + j) * self.bit, what)
            bits += count
            i += 1
        at = self.runs[i]
        if at.state != "0":
            raise Violation("USB_EOP", f"{what} ends without both lines low", at.begin, self.dp, "both lines 0", at.state)
        if bits < len(wanted):
            _, code, name = wanted[bits]
            raise Violation("USB_STUFF" if code == "USB_STUFF" else "USB_LENGTH", f"{what} ends before the {name}", at.begin, self.dp,
                            f"{len(wanted)} bits", f"{bits} bits")
        return self._end(i, begin, bits, what)

    def _bits_of(self, run: _Run, begin: int, before: int, what: str) -> int:
        """The bit times of a run whose end must be on a bit boundary counted from the first edge of the packet."""
        total = (2 * (run.end - begin) + self.bit) // (2 * self.bit)
        off = run.end - begin - total * self.bit
        if abs(off) > self.tolerance or total <= before:
            raise Violation("USB_BIT_TIME", f"an edge of {what} is {off:+d} cycles off", run.end, self.dp, f"a multiple of {self.bit} cycles after the first edge",
                            f"{run.end - begin} cycles")
        return total - before

    def _compare(self, wanted: Bits, k: int, have: str, at: int, what: str) -> None:
        if k >= len(wanted):
            raise Violation("USB_LENGTH", f"{what} is too long", at, self.dp, f"{len(wanted)} bits", "more")
        bit, code, name = wanted[k]
        if bit != have:
            raise Violation(code, f"the {name} is {have}", at, self.dp, bit, have)

    def _end(self, i: int, begin: int, bits: int, what: str) -> tuple[int, int]:
        """Both lines low for two bit times, J for one, then both released together."""
        low = self.runs[i]
        if low.end == self.n:
            raise Violation("USB_TRUNCATED", f"the trace ends in the end of {what}", self.n - 1, self.dp, "J", "both lines 0")
        off = low.end - begin - (bits + 2) * self.bit
        if abs(off) > self.tolerance or not self.se0[0] <= low.end - low.begin <= self.se0[1]:
            raise Violation("USB_EOP", f"both lines are low for the wrong time at the end of {what}", low.end, self.dp, f"{2 * self.bit} cycles",
                            f"{low.end - low.begin} cycles")
        if self.runs[i + 1].state != "J":
            raise Violation("USB_EOP", f"no J after both lines were low at the end of {what}", low.end, self.dp, "J", self.runs[i + 1].state)
        idle = self.runs[i + 1]
        off = idle.end - begin - (bits + 3) * self.bit
        if idle.end == self.n and off <= self.tolerance:
            raise Violation("USB_TRUNCATED", f"the trace ends in the last J of {what}", self.n - 1, self.dp, "released lines", "J")
        if abs(off) > self.tolerance:
            raise Violation("USB_EOP", f"the last J of {what} has the wrong length", idle.end, self.dp, f"{self.bit} cycles", f"{idle.end - idle.begin} cycles")
        if self.runs[i + 2].state != "-":
            raise Violation("USB_EOP", f"the design does not let go of both lines after {what}", idle.end, self.dp, "released", self.runs[i + 2].state)
        return i + 2, low.end
