"""DALI checker for a control device: forward frames on its TX pin, the bus and the answers on its RX pin.

Rules and times are those of test/surprise/sheets/dali.md. The frames of the design are held to the limits of a sender, or to
exact times with `te_cycles`; those of the gear to the limits that a receiver must accept.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from oracle.check import ConfigError, Violation, choice, fields, integer, items, settled
from oracle.limits import SPEED_KEYS, Limits, match
from oracle.trace import PinTrace

US = 1000
TE = Fraction(1_000_000_000, 2400)
TIMES = {
    "send half": (TE * 9 / 10, TE * 11 / 10), "send double": (TE * 18 / 10, TE * 22 / 10),
    "receive half": (Fraction(1_000_000, 3), 500 * US), "receive double": (Fraction(2_000_000, 3), 1000 * US),
    "stop condition": (2400 * US, None), "answer window": (5500 * US, 10500 * US),
    "gap after an answer": (13500 * US, None), "gap after a forward frame": (13500 * US, None), "echo": (0, 100 * US),
    "pulse": (None, 100 * US),
}


@dataclass(frozen=True)
class _Frame:
    value: int
    answer: int | str | None  # a byte, "none", "damaged", or None if anything may come


def check(trace: PinTrace, start: int, pins: dict[str, str], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    c = fields(config, "dali config", ("clock_hz",), {**SPEED_KEYS, "te_cycles": None, "tolerance_cycles": 0,
                                                   "judge_device": True})
    choice(c["judge_device"], "judge_device", (True, False))
    te = None if "te_cycles" not in config else integer(c["te_cycles"], "te_cycles", 2)
    tolerance = integer(c["tolerance_cycles"], "tolerance_cycles", 0)
    frames = []
    for i, given in enumerate(items(fields(expect, "dali expect", ("frames",), {})["frames"], "frames")):
        f = fields(given, f"frames[{i}]", ("forward", "answer"), {})
        value = integer(f["forward"], f"frames[{i}].forward", 0, 0xFFFF)
        if type(f["answer"]) is int:
            integer(f["answer"], f"frames[{i}].answer", 0, 0xFF)
        else:
            choice(f["answer"], f"frames[{i}].answer", ("none", "damaged"))
        frames.append(_Frame(value, f["answer"]))
    start = settled(trace, start, {pins["tx"]: "1", pins["rx"]: "1"}, settle_cycles)
    _Bus(trace, start, pins["tx"], pins["rx"], Limits(TIMES, c), te, tolerance, c["judge_device"]).run(frames)


def halves(bits: str) -> str:
    """Levels of the two halves of each bit."""
    return "".join("01" if bit == "1" else "10" for bit in bits)


class _Bus:
    def __init__(self, trace: PinTrace, start: int, tx: str, rx: str, limits: Limits, te: int | None, tolerance: int,
                 judge_device: bool) -> None:
        self.trace, self.start, self.tx, self.rx = trace, start, tx, rx
        self.limits, self.te, self.tolerance = limits, te, tolerance
        self.end = trace.n_cycles
        self.half = limits.low["send half"] * Fraction(10, 9)  # Te, near enough to find the end of a frame of the gear
        self.sent = [e.cycle for e in trace.edges(tx) if e.cycle > start]
        self.seen = [e.cycle for e in trace.edges(rx) if e.cycle > start]
        if not judge_device:  # short low pulses on the bus are the scenario's own disturbance
            level = trace.levels(rx)
            short = {n for a, b in zip(self.seen, self.seen[1:]) if level[a] == "0" and b - a <= limits.high["pulse"] for n in (a, b)}
            self.seen = [n for n in self.seen if n not in short]

    def run(self, frames: list[_Frame]) -> None:
        for pin in (self.tx, self.rx):
            if self.trace.level(pin, self.start) != "1":
                raise Violation("DALI_IDLE_LEVEL", f"{pin} is low when reset ends", self.start, pin, "1", "0")
        free, why, rx_at, tx_at = self.start, None, 0, 0
        for number, frame in enumerate(frames):
            what = f"forward frame {number}"
            if tx_at == len(self.sent):
                raise Violation("DALI_MISSING_FRAME", f"{what} never comes", self.end - 1, self.tx, f"0x{frame.value:04X}", "nothing")
            begin = self.sent[tx_at]
            self._quiet(rx_at, begin, f"before {what}")
            if why:
                self.limits.need("DALI_GAP", why, begin - free, begin, self.tx, f"the time before {what}")
            first = tx_at
            finish, tx_at = self._frame(self.sent, tx_at, f"1{frame.value:016b}", self.tx, "send", what)
            rx_at = self._echo(self.sent[first:tx_at], rx_at, what)
            following = self.sent[tx_at] if tx_at < len(self.sent) else self.end
            if following - self.sent[tx_at - 1] < self.limits.low["stop condition"]:
                self._ends(following, what)
                raise Violation("DALI_STOP", f"no stop condition after {what}", following, self.tx,
                                self.limits.text("stop condition"), f"{following - self.sent[tx_at - 1]} cycles")
            free, why = finish, "gap after a forward frame"
            if frame.answer != "none":
                free, rx_at = self._answer(frame.answer, finish, rx_at, following, f"the answer to {what}")
                why = "gap after an answer"
            elif following - finish < self.limits.high["answer window"]:
                self._ends(following, what)
        if tx_at < len(self.sent):
            raise Violation("DALI_EXTRA_FRAME", "the design sends after everything that is expected", self.sent[tx_at],
                            self.tx, f"{len(frames)} frames", "one more")
        self._quiet(rx_at, self.end, "after the last frame")

    def _ends(self, following: int, what: str) -> None:
        if following == self.end:
            raise Violation("DALI_TRUNCATED", f"the trace ends too early after {what}", self.end - 1, self.tx,
                            "the time in which an answer may come", "the end of the trace")

    def _quiet(self, rx_at: int, until: int, when: str) -> None:
        """No edge on the bus that belongs to no frame."""
        if rx_at < len(self.seen) and self.seen[rx_at] < until:
            raise Violation("DALI_BUS", f"the bus goes low {when}", self.seen[rx_at], self.rx, "1", "0")

    def _echo(self, sent: list[int], rx_at: int, what: str) -> int:
        """The bus follows the design, with one delay for all edges. Otherwise somebody else pulls it as well."""
        seen = self.seen[rx_at:rx_at + len(sent)]
        delay = seen[0] - sent[0] if seen else 0
        for a, b in zip(sent, [*seen, *[self.end - 1] * (len(sent) - len(seen))]):
            if b - a != delay or not self.limits.fits("echo", delay):
                raise Violation("DALI_COLLISION", f"the bus does not follow the design in {what}", max(a, min(b, self.end - 1)), self.rx,
                                f"an edge {delay} cycles after the one of the design", f"{b - a} cycles")
        return rx_at + len(sent)

    def _frame(self, edges: list[int], at: int, bits: str, pin: str, side: str, what: str) -> tuple[int, int]:
        """Follow one frame that begins with edge number `at`. Returns the end of its last bit and the number of the next edge."""
        want = halves(bits)
        begin, place, level = edges[at], 0, "0"  # `place` halves are over at edge number `at`, `level` follows it
        while True:
            left = len(want) - place
            following = edges[at + 1] if at + 1 < len(edges) else None
            run = None if following is None else following - edges[at]
            # The last bit is a 1: its second half goes on into the rest of the bus.
            if level == "1" and left == 1 and want[place] == "1" and (run is None or not self.limits.fits(f"{side} half", run)):
                te = self.te if side == "send" and self.te else self.half
                return edges[at] + round(te), at + 1
            if run is None:
                last = self.end - edges[at]
                if level == "1" and last >= self.limits.low["stop condition"]:
                    raise Violation("DALI_LENGTH", f"{what} is over after {place // 2} bits", edges[at], pin, f"{len(bits)} bits", f"{place // 2} bits")
                raise Violation("DALI_TRUNCATED", f"the trace ends in {what}", self.end - 1, pin, f"{len(bits)} bits", f"{place // 2} bits")
            count = next((n for n, name in ((1, "half"), (2, "double")) if self.limits.fits(f"{side} {name}", run)), None)
            if count is None:
                if level == "1" and run >= self.limits.low["stop condition"]:
                    raise Violation("DALI_LENGTH", f"{what} is over after {place // 2} bits", edges[at], pin, f"{len(bits)} bits", f"{place // 2} bits")
                raise Violation("DALI_BIT_TIMING", f"{what} has a level of {run} cycles after {place} halves", following, pin,
                                f"{self.limits.text(side + ' half')}, or {self.limits.text(side + ' double')}", f"{run} cycles")
            for _ in range(count):
                if place == len(want):
                    raise Violation("DALI_LENGTH", f"{what} goes on after its last bit", edges[at], pin, f"{len(bits)} bits", "more")
                if want[place] != level:
                    self._wrong(place, level, want, bits, edges[at], pin, what)
                place += 1
            if side == "send" and self.te:
                match("DALI_EXACT", place * self.te, following - begin, self.tolerance, following, pin, f"the edge after half {place} of {what}")
            at += 1
            level = "1" if level == "0" else "0"
            if place == len(want):
                if level == "1":  # the last bit is a 0 and the line goes to rest
                    return edges[at], at + 1
                raise Violation("DALI_LENGTH", f"{what} goes on after its last bit", edges[at], pin, f"{len(bits)} bits", "more")

    def _wrong(self, place: int, level: str, want: str, bits: str, cycle: int, pin: str, what: str) -> None:
        number = place // 2
        if place % 2:  # the first half was right, so there is no edge in the middle
            raise Violation("DALI_CODE", f"bit {number} of {what} has no edge in its middle", cycle, pin, want[place - 1:place + 1],
                            want[place - 1] + level)
        name = "the start bit" if number == 0 else f"bit {number - 1}"
        raise Violation("DALI_DATA", f"{name} of {what} is wrong", cycle, pin, bits[number], str(1 - int(bits[number])))

    def _legal(self, edges: list[int]) -> bool:
        """Is this row of edges a start bit and 8 bits with the times that a receiver must accept?"""
        text, level = "", 0
        for a, b in zip(edges, edges[1:]):
            count = next((n for n, name in ((1, "half"), (2, "double")) if self.limits.fits(f"receive {name}", b - a)), 0)
            if not count:
                return False
            text += str(level) * count
            level ^= 1
        text += "1" * (len(text) % 2)  # the last bit is a 1: its second half goes on into the rest
        return len(text) == 18 and text[:2] == "01" and all(text[k] != text[k + 1] for k in range(0, 18, 2))

    def _answer(self, answer: int | str | None, finish: int, rx_at: int, until: int, what: str) -> tuple[int, int]:
        """Check the gear's frame. Returns the end of it and the number of the next edge on the bus."""
        if rx_at == len(self.seen) or self.seen[rx_at] >= until:
            if until == self.end and self.end - finish <= self.limits.high["answer window"]:
                self._ends(until, what)
            raise Violation("DALI_NO_ANSWER", f"{what} does not come", until - 1, self.rx, "a backward frame", "nothing")
        if answer == "damaged":  # whatever it is, until the bus rests
            at = rx_at
            while at < len(self.seen) and self.seen[at] < until:
                at += 1
            edges = self.seen[rx_at:at]
            if len(edges) % 2:
                raise Violation("DALI_BUS", f"the bus is still low after {what}", until - 1, self.rx, "1", "0")
            if self._legal(edges):
                raise Violation("DALI_NOT_DAMAGED", f"{what} is a legal backward frame", edges[0], self.rx, "a damaged one", "a legal one")
            return edges[-1], at
        begin = self.seen[rx_at]
        self.limits.need("DALI_ANSWER_TIME", "answer window", begin - finish, begin, self.rx, f"the time to {what}")
        return self._frame(self.seen, rx_at, f"1{answer:08b}", self.rx, "receive", what)
