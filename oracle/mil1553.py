"""MIL-STD-1553B checker for a remote terminal, seen from the four logic lines between it and the transceiver.

Rules are those of test/surprise/sheets/mil1553.md. The design is the terminal: it drives `txp` and `txn`. The bus
controller drives `rxp` and `rxn`. A line pair at 0 0 is a quiet bus, 1 0 is positive, 0 1 is negative. The scenario
says for each message of the controller what the terminal must send back: a list of words, or null for silence.
`expect.sent`, if given, lists for each message the words that the controller sends, the command first. A null in such a
list is a gap inside the message: what follows it, beginning with a data sync, belongs to the same message.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from math import floor

from oracle.check import ConfigError, Violation, fields, integer, items, settled, words
from oracle.limits import Limits
from oracle.trace import PinTrace

NS = {  # (min, max) in ns
    "half": (475, 525),  # 500 ns +-25 between two zero crossings; 1000, 1500 and 2000 ns have the same +-25
    "response": (4_000, 12_000),  # mid parity crossing to mid sync crossing of the status word
    "gap": (4_000, None),  # the same points, before a command word
    "no_reply": (14_000, None),  # how long the controller waits for a status word
    "word": (19_980, 20_020),  # 20 us, from the mid-sync crossing of a word to that of the next
}
RATE = Fraction(1, 1000)  # accuracy of the bit rate
GLITCH_NS = 500  # activity of the controller up to here is noise and no message
HALVES_PER_WORD = 40
SYNC = {True: "PPPNNN", False: "NNNPPP"}  # status word; data word
HALF = 30  # cycles of half a bit time
SYNC_TO_PARITY = 1080  # mid-sync crossing of a word to the middle of its parity bit


@dataclass(frozen=True)
class _Burst:
    """Cycles [begin, end) in which a pair of lines is not quiet."""

    begin: int
    end: int
    levels: str  # one of P, N, B (both 1) for each cycle

    def swaps(self) -> list[int]:
        """Cycles of the zero crossings: from positive straight to negative or back."""
        return [self.begin + i for i in range(1, len(self.levels))
                if {self.levels[i - 1], self.levels[i]} == {"P", "N"}]


def check(trace: PinTrace, start: int, pins: dict[str, str], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    c = fields(config, "mil1553 config", ("clock_hz",), {})
    limits = Limits(NS, {"clock_hz": c["clock_hz"], "speedup": 1})
    clock = integer(c["clock_hz"], "clock_hz", 1)
    replies, words_sent = _expected(expect)
    rx, tx = (pins["rxp"], pins["rxn"]), (pins["txp"], pins["txn"])
    start = settled(trace, start, {tx[0]: "0", tx[1]: "0"}, settle_cycles)
    for pin in (*rx, *tx):
        if trace.level(pin, start) != "0":
            raise Violation("MIL1553_IDLE_LEVEL", f"{pin} is not 0 on the quiet bus at the start", start, pin, "0",
                            trace.level(pin, start))
    noise = GLITCH_NS * clock // 1_000_000_000
    heard = [b for b in _bursts(trace, start, rx) if b.end - b.begin > noise]
    sent = _bursts(trace, start, tx)
    _Exchange(trace, limits, rx[0], tx[0], _join(heard, words_sent), sent, replies, words_sent).run()


def _expected(expect: object) -> tuple[list[list[int] | None], list[list[int | None]] | None]:
    f = fields(expect, "mil1553 expect", ("replies",), {"sent": None})
    given = items(f["replies"], "replies") if f["replies"] != [] else []
    replies = [None if r is None else words(r, f"replies[{i}]", 16) for i, r in enumerate(given)]
    if f["sent"] is None:
        return replies, None
    sent = items(f["sent"], "sent") if f["sent"] != [] else []
    if len(sent) != len(replies):
        raise ConfigError(f"sent has {len(sent)} messages and replies has {len(replies)}")
    for i, message in enumerate(sent):
        items(message, f"sent[{i}]")
        if None in (message[0], message[-1]) or (None, None) in zip(message, message[1:]):
            raise ConfigError(f"sent[{i}]: a gap (null) stands between two words")
        words([w for w in message if w is not None], f"sent[{i}]", 16)
    return replies, sent


@dataclass(frozen=True)
class _Message:
    """What the controller sends as one message: one burst, or several with a gap between words."""

    parts: tuple[_Burst, ...]

    @property
    def begin(self) -> int:
        return self.parts[0].begin

    @property
    def end(self) -> int:
        return self.parts[-1].end

    def swaps(self) -> list[int]:
        return [s for part in self.parts for s in part.swaps()]

    def last_middle(self) -> int | None:
        """The middle of the last parity bit: its crossing, or where it belongs by the sync of that word if it has none."""
        swaps = self.swaps()
        halves, starts = _nearest_halves(self.parts[-1])
        if halves and len(halves) % HALVES_PER_WORD == 0 and halves[-2] == halves[-1]:
            word = halves[-HALVES_PER_WORD:]
            h = next((h for h in range(1, 6) if word[h] != word[h - 1]), None)
            if h is not None:
                return starts[len(halves) - HALVES_PER_WORD + h] + SYNC_TO_PARITY + (3 - h) * HALF
        return swaps[-1] if swaps else None


def _nearest_halves(burst: _Burst) -> tuple[str, list[int]]:
    """A letter and the first cycle for each half bit of the controller, each stretch rounded to whole half bits."""
    halves, starts = "", []
    for m in re.finditer(r"P+|N+|B+", burst.levels):
        n = (m.end() - m.start() + HALF // 2) // HALF
        halves += m.group()[0] * n
        starts += [burst.begin + m.start() + k * HALF for k in range(n)]
    return halves, starts


def _join(heard: list[_Burst], sent: list[list[int | None]] | None) -> list[_Message]:
    out: list[_Message] = []
    at = 0
    while at < len(heard):
        parts = [heard[at]]
        at += 1
        gaps = sent[len(out)].count(None) if sent is not None and len(out) < len(sent) else 0
        # Only a data sync, which begins negative, continues a message.
        while gaps and at < len(heard) and heard[at].levels[0] == "N":
            parts.append(heard[at])
            at, gaps = at + 1, gaps - 1
        out.append(_Message(tuple(parts)))
    return out


def _bursts(trace: PinTrace, start: int, pair: tuple[str, str]) -> list[_Burst]:
    both = zip(trace.levels(pair[0])[start:], trace.levels(pair[1])[start:])
    kinds = {("1", "0"): "P", ("0", "1"): "N", ("1", "1"): "B"}
    line = "".join(kinds.get(levels, ".") for levels in both)
    return [_Burst(start + m.start(), start + m.end(), m.group()) for m in re.finditer(r"[PNB]+", line)]


class _Exchange:
    def __init__(self, trace: PinTrace, limits: Limits, rx: str, tx: str, messages: list[_Message],
                 sent: list[_Burst], replies: list[list[int] | None], words_sent: list[list[int | None]] | None) -> None:
        self.last, self.limits, self.rx, self.tx = trace.n_cycles - 1, limits, rx, tx
        self.messages, self.sent, self.replies, self.words_sent = messages, sent, replies, words_sent
        self.found: list[Violation] = []

    def run(self) -> None:
        self._count()
        self._collisions()
        self._early()
        for number, message in enumerate(self.messages[:len(self.replies)]):
            until = self.messages[number + 1].begin if number + 1 < len(self.messages) else self.last + 1
            own = [b for b in self.sent if message.begin <= b.begin < until]
            self._controller(number, message)
            self._message(number, message, own)
            self._gap(number, own)
        if self.found:
            raise min(self.found, key=lambda v: v.cycle)

    def _add(self, code: str, message: str, cycle: int, signal: str, expected: object, actual: object) -> None:
        self.found.append(Violation(code, message, cycle, signal, expected, actual))

    def _count(self) -> None:
        want, got = len(self.replies), len(self.messages)
        if got < want:
            self._add("MIL1553_MISSING_MESSAGE", "the controller sends fewer messages than expected", self.last,
                      self.rx, f"{want} messages", f"{got}")
        elif got > want:
            self._add("MIL1553_EXTRA_MESSAGE", "the controller sends more messages than expected",
                      self.messages[want].begin, self.rx, f"{want} messages", f"{got}")

    def _collisions(self) -> None:
        for own in self.sent:
            for other in (part for message in self.messages for part in message.parts):
                if own.begin < other.end and other.begin < own.end:
                    self._add("MIL1553_COLLISION", "the terminal and the controller send at the same time",
                              max(own.begin, other.begin), self.tx, "a quiet bus", "two senders")

    def _early(self) -> None:
        first = self.messages[0].begin if self.messages else self.last + 1
        for own in self.sent:
            if own.begin < first:
                self._add("MIL1553_UNWANTED", "the terminal sends before any message", own.begin, self.tx,
                          "silence", "a transmission")

    def _controller(self, number: int, message: _Message) -> None:
        """The words of the controller are those of `sent`, with gaps where `sent` has them. Faults that the controller
        plants in parity, in a sync or in the middle of a bit do not change them: a bit is read from its first half."""
        if self.words_sent is None:
            return
        want: list[list[int]] = [[]]
        for word in self.words_sent[number]:
            want.append([]) if word is None else want[-1].append(word)
        got, first = [], True
        for part in message.parts:
            halves, _ = _nearest_halves(part)
            values = []
            for k in range(0, len(halves), HALVES_PER_WORD):
                word = halves[k:k + HALVES_PER_WORD]
                if len(word) < HALVES_PER_WORD or word[0] != ("P" if first else "N") or "B" in word:
                    values.append(None)
                else:
                    values.append(int("".join("1" if word[6 + 2 * b] == "P" else "0" for b in range(16)), 2))
                first = False
            got.append(values)
        if got != want:
            shown = " gap ".join(" ".join("?" if v is None else f"0x{v:04X}" for v in part) for part in got)
            self._add("MIL1553_CONTROLLER", f"the controller sends other words than expected in message {number}",
                      message.begin, self.rx, " gap ".join(" ".join(f"0x{v:04X}" for v in p) for p in want), shown)

    def _message(self, number: int, message: _Message, own: list[_Burst]) -> None:
        want = self.replies[number]
        if want is None:
            if own:
                self._add("MIL1553_UNWANTED", f"message {number} must get no answer", own[0].begin, self.tx,
                          "silence", "a transmission")
            elif number == len(self.replies) - 1 == len(self.messages) - 1 \
                    and self.last < message.end + self.limits.low["no_reply"]:
                self._add("MIL1553_TRUNCATED", f"the trace ends before an answer to message {number} could be seen",
                          self.last, self.tx, f"{self.limits.low['no_reply']} cycles after the message",
                          f"{self.last - message.end} cycles")
            return
        if not own:
            self._silent(number, message)
            return
        self._response_time(number, message, own[0])
        if len(own) > 1 and own[1].begin - own[0].end < self.limits.low["response"]:  # too soon to be a second answer
            self._add("MIL1553_WORD_GAP", f"a gap inside the answer to message {number}", own[0].end, self.tx,
                      "words without a gap", f"{own[1].begin - own[0].end} quiet cycles")
            return
        count = self._reply(number, own[0], want)
        if len(own) > 1 and count is not None and count < len(want):
            self._add("MIL1553_WORD_GAP", f"a gap inside the answer to message {number}", own[0].end, self.tx,
                      "words without a gap", f"{own[1].begin - own[0].end} quiet cycles")
        elif len(own) > 1:
            self._add("MIL1553_UNWANTED", f"a second answer to message {number}", own[1].begin, self.tx,
                      "one transmission", "two")
        elif count is not None and count != len(want):
            self._add("MIL1553_WORD_COUNT", f"wrong number of words in the answer to message {number}", own[0].end,
                      self.tx, f"{len(want)} words", f"{count} words")

    def _silent(self, number: int, message: _Message) -> None:
        deadline = message.end + self.limits.low["no_reply"]
        code = "MIL1553_NO_REPLY" if self.last >= deadline else "MIL1553_TRUNCATED"
        self._add(code, f"no answer to message {number}", min(self.last, deadline), self.tx, "a status word",
                  "silence")

    def _response_time(self, number: int, message: _Message, reply: _Burst) -> None:
        received, answered = message.last_middle(), reply.swaps()
        if received is None or not answered:
            return
        cycles = answered[0] - received
        if not self.limits.fits("response", cycles):
            self._add("MIL1553_RESPONSE_TIME", f"the response time to message {number} is outside 4 to 12 us",
                      answered[0], self.tx, self.limits.text("response"), f"{cycles} cycles")

    def _gap(self, number: int, own: list[_Burst]) -> None:
        """From the middle of the last parity bit, the answer included, to the mid sync of the next command."""
        if number + 1 >= len(self.messages):
            return
        middle = self.messages[number].last_middle()
        before = [*([] if middle is None else [middle]), *(s for b in own for s in b.swaps())]
        after = self.messages[number + 1].swaps()
        if before and after and not self.limits.fits("gap", after[0] - max(before)):
            self._add("MIL1553_GAP", f"the gap after message {number} is shorter than 4 us", after[0], self.rx,
                      self.limits.text("gap"), f"{after[0] - max(before)} cycles")

    def _reply(self, number: int, burst: _Burst, want: list[int]) -> int | None:
        """Check one transmission bit by bit. Returns the number of its words, or None if it could not be read."""
        what = f"in the answer to message {number}"
        if "B" in burst.levels:
            at = burst.begin + burst.levels.index("B")
            self._add("MIL1553_BOTH_HIGH", f"txp and txn are both 1 {what}", at, self.tx, "one line at 1", "two")
            return None
        if burst.end > self.last:
            self._add("MIL1553_TRUNCATED", f"the trace ends {what}", self.last, self.tx, "a whole transmission",
                      "a part")
            return None
        read = self._halves(burst, what)
        if read is None:
            return None
        halves, marks = read
        count = len(halves) // HALVES_PER_WORD
        for index in range(count):
            at = burst.begin + index * HALVES_PER_WORD * 30
            word = halves[index * HALVES_PER_WORD:][:HALVES_PER_WORD]
            if not self._word(index, word, want, at, what):
                return None
        if len(halves) % HALVES_PER_WORD:
            self._add("MIL1553_WORD_LENGTH", f"a word is not 20 bit times {what}", burst.end, self.tx,
                      f"{HALVES_PER_WORD} half bits", f"{len(halves) % HALVES_PER_WORD}")
            return None
        self._word_lengths(marks, count, what)
        return count

    def _word_lengths(self, marks: dict[int, int], count: int, what: str) -> None:
        """A word is 20 bit times from its mid-sync crossing to the next one. The drift rule does not say this."""
        middles = [marks[k * HALVES_PER_WORD + 3] for k in range(count)]
        for k, (one, two) in enumerate(zip(middles, middles[1:])):
            if not self.limits.fits("word", two - one):
                self._add("MIL1553_WORD_LENGTH", f"word {k} {what} is not 20 bit times long", two, self.tx,
                          self.limits.text("word"), f"{two - one} cycles")
                return

    def _halves(self, burst: _Burst, what: str) -> tuple[str, dict[int, int]] | None:
        """One letter for each half bit. Every stretch between two crossings is a whole number of half bits."""
        nominal = (self.limits.low["half"] + self.limits.high["half"]) // 2
        slack = self.limits.high["half"] - nominal
        out, total, marks = "", 0, {}  # marks: half bits so far -> cycle of the crossing that ends them
        for m in re.finditer(r"P+|N+", burst.levels):
            length, end = m.end() - m.start(), burst.begin + m.end()
            n = (length + nominal // 2) // nominal
            if n < 1 or abs(length - n * nominal) > slack:
                self._add("MIL1553_BIT_TIMING", f"a stretch of {length} cycles {what}", end, self.tx,
                          f"a multiple of {nominal} cycles, +-{slack}", f"{length} cycles")
                return None
            total += n
            drift = m.end() - total * nominal
            allowed = slack + floor(total * nominal * RATE)
            if abs(drift) > allowed:
                self._add("MIL1553_BIT_RATE", f"the crossings run away from the bit rate {what}", end, self.tx,
                          f"+-{allowed} cycles", f"{drift:+d} cycles")
                return None
            out += m.group()[0] * n
            marks[total] = end
        return out, marks

    def _word(self, index: int, halves: str, want: list[int], at: int, what: str) -> bool:
        name = f"word {index} {what}"
        sync = SYNC[index == 0]
        if len(halves) < HALVES_PER_WORD:
            return True  # reported as a wrong length
        if halves[:6] != sync:
            self._add("MIL1553_SYNC", f"wrong sync of {name}", at, self.tx, sync, halves[:6])
            return False
        bits = ""
        for k in range(17):
            pair = halves[6 + 2 * k:8 + 2 * k]
            if pair not in ("PN", "NP"):
                self._add("MIL1553_MANCHESTER", f"no transition in the middle of bit {k} of {name}",
                          at + (6 + 2 * k) * 30, self.tx, "PN or NP", pair)
                return False
            bits += "1" if pair == "PN" else "0"
        if bits.count("1") % 2 != 1:
            self._add("MIL1553_PARITY", f"the parity of {name} is not odd", at + 38 * 30, self.tx, "odd", "even")
            return False
        value = int(bits[:16], 2)
        if index < len(want) and value != want[index]:
            code = "MIL1553_STATUS" if index == 0 else "MIL1553_DATA"
            self._add(code, f"wrong value of {name}", at + 6 * 30, self.tx, f"0x{want[index]:04X}", f"0x{value:04X}")
            return False
        return True
