"""The bus controller of the MIL-STD-1553 scenarios, in the style of oracle/devices.py (test/surprise/sheets/mil1553.md).

It drives the two receiver lines of the terminal and watches its two transmitter lines. `step(levels)` gets the levels
of cycle n and returns what it drives in cycle n + 1. It stimulates; it never judges. All times are cycles at 60 MHz.

Config: `messages` (may be empty: a bus on which nobody talks) and
    delay_cycles    first cycle of the first message
    gap_cycles      mid parity crossing to the next mid sync crossing; at least 240 is legal
    timeout_cycles  the same, after a message that got no answer; at least 840 (14 us)
    rate_ppm        length of its bit times, -1000 to 1000 parts in a million
    offsets         edge number k of a message is moved by offsets[k % len] cycles; each -5 to 5, all within 9 of each other,
                    within 8 if rate_ppm is not 0, so that no length is off by more than 9 cycles with both
Keys of a message: `command`, and
    data            data words; their number need not be what the command says
    at              first cycle of the sync, in place of the gap rule
    bad_parity      numbers of the words (0 is the command) whose parity bit is wrong
    bad_manchester  [word, bit]: that bit (0 to 16, 16 is parity) has no transition in its middle
    bad_sync        numbers of the words whose sync has halves of 1 and 2 us in place of 1.5 and 1.5 us
    glitches        [before, length, "p" or "n"]: that line is 1 for `length` cycles, beginning `before` cycles ahead of the message
    gaps            [word, cycles]: the bus is quiet for `cycles` before word number `word` (1 or more), inside the message
    silent          true: the controller expects no answer to this one and only keeps the gap, not the time-out

Gaps count from the middle of the last parity bit. If that bit has no transition (`bad_manchester`), they count from its
nominal middle, 1,080 cycles after the mid-sync crossing of its word.
"""
from __future__ import annotations

from oracle.check import ConfigError, choice, fields, integer, items, words

HALF = 30  # cycles of half a bit time
QUIET = 60  # so long must the terminal be silent before its transmission counts as over
Drives = dict[str, int | None]
LEVELS = {"P": (1, 0), "N": (0, 1), ".": (0, 0)}


def halves(value: int, command: bool, bad_parity: bool = False, flat: int | None = None, bad_sync: bool = False) -> str:
    """The 40 half bits of one word, P or N."""
    first, second = ("P", "N") if command else ("N", "P")
    sync = first * 2 + second * 4 if bad_sync else first * 3 + second * 3
    parity = (value.bit_count() + 1 + bad_parity) % 2
    pairs = ["PN" if bit == "1" else "NP" for bit in f"{value:016b}{parity}"]
    if flat is not None:
        pairs[flat] = pairs[flat][0] * 2
    return sync + "".join(pairs)


class Mil1553Controller:
    reads = ("txp", "txn")

    def __init__(self, config: dict) -> None:
        c = fields(config, "mil1553_controller config", ("messages",), {
            "delay_cycles": 1000, "gap_cycles": 240, "timeout_cycles": 840, "rate_ppm": 0, "offsets": [0]})
        for key in ("delay_cycles", "gap_cycles", "timeout_cycles"):
            integer(c[key], key, 1)
        integer(c["rate_ppm"], "rate_ppm", -1000, 1000)
        offsets = [integer(o, "offsets", -5, 5) for o in items(c["offsets"], "offsets")]
        most = 8 if c["rate_ppm"] else 9
        if max(offsets) - min(offsets) > most:
            raise ConfigError(f"at this rate the offsets may differ from each other by {most} cycles at most")
        self.c = c
        self.messages = [_message(m) for m in (items(c["messages"], "messages") if c["messages"] != [] else [])]
        self.now = -1
        self.number = 0  # of the next message
        self.plan: dict[int, tuple[int, int]] = {}  # cycle -> (rxp, rxn) from then on
        self.noise: list[tuple[int, int, int]] = []  # [begin, end) and line
        self.level = (0, 0)
        self.sending_until = 0
        self.mine = 0  # last crossing that this side made
        self.seen: tuple[int, int] | None = None  # last levels of the terminal
        self.theirs: int | None = None  # its last crossing since my message
        self.quiet_since = 0
        self.starts: list[int] = []  # first cycle of each message
        self.last_silent = False
        if self.messages:
            self.messages[0].setdefault("at", c["delay_cycles"])

    def rest(self) -> Drives:
        return {"rxp": 0, "rxn": 0}

    def step(self, levels: dict[str, int | None]) -> Drives:
        self.now += 1
        self._watch((levels["txp"] or 0, levels["txn"] or 0))
        self._next()
        self.level = self.plan.pop(self.now + 1, self.level)
        out = list(self.level)
        for begin, end, line in self.noise:
            if begin <= self.now + 1 < end:
                out[line] = 1
        return {"rxp": out[0], "rxn": out[1]}

    def _watch(self, tx: tuple[int, int]) -> None:
        if tx != (0, 0):
            if self.seen not in (None, (0, 0), tx):
                self.theirs = self.now
            elif self.theirs is None:
                self.theirs = self.now
            self.quiet_since = self.now + 1
        self.seen = tx

    def _next(self) -> None:
        """Schedule the next message, once the one before is sent and the time of the next one is known."""
        if self.number >= len(self.messages) or self.now < self.sending_until:
            return
        given = self.messages[self.number]
        if "at" in given:
            begin = given["at"]
        else:
            answered = self.theirs is not None
            if answered and self.now - self.quiet_since < QUIET:
                return  # the answer is not over
            wait = self.c["gap_cycles"] if answered or self.last_silent else max(self.c["gap_cycles"], self.c["timeout_cycles"])
            begin = (self.theirs if answered else self.mine) + wait - self._first_half(given)
        if self.now + 2 + _lead(given) >= begin:
            self._schedule(begin if "at" in given else max(begin, self.now + 2 + _lead(given)))

    def _first_half(self, message: dict) -> int:
        """Cycles from the start of a message to its first crossing."""
        length = (2 if 0 in message["bad_sync"] else 3) * HALF
        offsets = self.c["offsets"]
        return round(length * (1 + self.c["rate_ppm"] / 1e6)) + offsets[1 % len(offsets)] - offsets[0]

    def _schedule(self, begin: int) -> None:
        message = self.messages[self.number]
        if begin - _lead(message) <= self.now:
            raise ConfigError(f"message {self.number} is due in cycle {begin}, which has passed")
        line = "".join(halves(value, i == 0, i in message["bad_parity"], message["flat"].get(i), i in message["bad_sync"])
                       for i, value in enumerate([message["command"], *message["data"]])) + "."
        offsets, scale = self.c["offsets"], HALF * (1 + self.c["rate_ppm"] / 1e6)
        steps: list[tuple[int, str, int]] = []  # (half bit, level from there on, quiet cycles before it in all)
        shift = 0
        for h, level in enumerate(line):
            gap = message["gaps"].get(h // 40, 0) if h % 40 == 0 else 0
            if gap:
                steps.append((h, ".", shift))
                shift += gap
            steps.append((h, level, shift))
        last = len(message["data"])
        middle = 2 if last in message["bad_sync"] else 3  # half bit of the mid-sync crossing of the last word
        edge, before, crossing, sync = 0, ".", begin, begin
        for h, level, quiet in steps:
            if level == before:
                continue
            at = begin + round(h * scale) + quiet + offsets[edge % len(offsets)] - offsets[0]
            self.plan[at] = LEVELS[level]
            if level != "." and before != ".":
                crossing = at
            if h == 40 * last + middle:
                sync = at
            edge, before = edge + 1, level
        if message["flat"].get(last) == 16:  # no crossing in the last parity bit: its nominal middle
            crossing = sync + 1080 + (3 - middle) * HALF
        self.sending_until, self.mine = at, crossing
        for ahead, length, pin in message["glitches"]:
            self.noise.append((begin - ahead, begin - ahead + length, "pn".index(pin)))
        self.starts.append(begin)
        self.number += 1
        self.theirs = None
        self.last_silent = message["silent"]


def _lead(message: dict) -> int:
    return max((ahead for ahead, _, _ in message["glitches"]), default=0)


def _message(given: object) -> dict:
    m = fields(given, "message", ("command",), {"data": [], "at": None, "bad_parity": [], "bad_manchester": [],
                                                 "bad_sync": [], "glitches": [], "gaps": [], "silent": False})
    integer(m["command"], "command", 0, 0xFFFF)
    choice(m["silent"], "silent", (True, False))
    m["data"] = words(m["data"], "data", 16) if m["data"] != [] else []
    last = len(m["data"])
    for key in ("bad_parity", "bad_sync"):
        for word in m[key]:
            integer(word, key, 0, last)
    m["flat"] = {}
    for word, bit in m["bad_manchester"]:
        m["flat"][integer(word, "bad_manchester word", 0, last)] = integer(bit, "bad_manchester bit", 0, 16)
    gaps = {}
    for word, cycles in m["gaps"]:
        gaps[integer(word, "gap before word", 1, last)] = integer(cycles, "gap cycles", 1, 1200)
    m["gaps"] = gaps
    for ahead, length, pin in m["glitches"]:
        integer(length, "glitch length", 1, HALF)
        integer(ahead, "glitch before", length + 1)
        choice(pin, "glitch line", ("p", "n"))
    if m["at"] is None:
        del m["at"]
    else:
        integer(m["at"], "at", 1)
    return m
