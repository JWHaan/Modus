"""The other side of the CAN scenarios: the transceiver of the design, the bus and one more node.

Like the devices of oracle/devices.py it is a plain object: `step(levels)` gets the settled levels of cycle n and returns
what it drives in cycle n + 1. It stimulates and never judges. It imports nothing from the judge.
"""
from __future__ import annotations

from oracle.check import ConfigError, choice, fields, integer, words

SAMPLE = 90  # cycles into a bit at which this node looks, 75 % of 120


def checksum(bits: list[int]) -> int:
    """CRC-15 of CAN as a long division by x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1."""
    value = int("".join(map(str, bits)) or "0", 2) << 15
    for k in range(len(bits) - 1, -1, -1):
        if value >> (k + 15) & 1:
            value ^= 0xC599 << k
    return value


def wire(identifier: int, data: list[int], crc_xor: int = 0) -> tuple[list[int], list[int]]:
    """The stuffed bits from the start of frame to the CRC, and the places of the stuff bits."""
    text = f"0{identifier:011b}000{len(data):04b}" + "".join(f"{byte:08b}" for byte in data)
    crc = checksum([int(c) for c in text]) ^ crc_xor
    bits: list[int] = []
    stuffed: list[int] = []
    for bit in (int(c) for c in text + f"{crc:015b}"):
        bits.append(bit)
        if len(bits) >= 5 and len(set(bits[-5:])) == 1:
            stuffed.append(len(bits))
            bits.append(1 - bit)
    return bits, stuffed


def _frame_fields(given: object, what: str, required: tuple, optional: dict) -> dict:
    f = fields(given, what, ("id", "data", *required), optional)
    integer(f["id"], f"{what}.id", 0, 0x7FF)
    if f["data"] != [] and len(words(f["data"], f"{what}.data", 8)) > 8:
        raise ConfigError(f"{what}.data has more than 8 bytes")
    return f


class _Sent:
    """A frame of this node on the bus: its level in any cycle."""

    def __init__(self, begin: int, bits: list[int], period: float, late: int) -> None:
        self.begin, self.bits, self.period, self.late = begin, bits, period, late
        self.edges = [round(k * period) for k in range(len(bits) + 1)]

    def level(self, cycle: int) -> int:
        offset = cycle - self.begin
        if offset < 0 or offset >= self.edges[-1]:
            return 1
        k = min(int(offset / self.period), len(self.bits) - 1)
        while offset < self.edges[k]:
            k -= 1
        while offset >= self.edges[k + 1]:
            k += 1
        # A slow edge to recessive: the dominant level stays on for `late` cycles.
        if self.bits[k] and k and not self.bits[k - 1] and offset - self.edges[k] < self.late:
            return 0
        return self.bits[k]


class _Heard:
    """A frame of the design, followed bit by bit, to know when to acknowledge it."""

    def __init__(self, begin: int) -> None:
        self.begin, self.k = begin, 0
        self.plain: list[int] = []
        self.run, self.last, self.size = 0, None, None
        self.slot: int | None = None  # number of the ACK slot on the wire
        self.good = False

    def take(self, bit: int) -> None:
        if self.slot is None:
            if self.run == 5:
                self.run, self.last = 1, bit
            else:
                self.run = self.run + 1 if bit == self.last else 1
                self.last = bit
                self.plain.append(bit)
            if len(self.plain) == 19:
                self.size = 34 + 8 * min(int("".join(map(str, self.plain[15:])), 2), 8)
            if len(self.plain) == self.size and self.run < 5:
                self.slot = self.k + 2  # after the CRC delimiter
                sent = int("".join(map(str, self.plain[-15:])), 2)
                self.good = checksum(self.plain[:-15]) == sent
        self.k += 1


class CanNode:
    """A transceiver with its loop delay, and a second node (test/surprise/sheets/can.md). `tx` is the design's output.

    What the design sends: it is acknowledged if its CRC is right and `ack` says so (a list is used frame by frame), from
    `ack_begin_cycles` after the beginning of the slot to `ack_end_cycles` after its end. `join` lists frames that start
    together with start of frame number `sof` of the design, `delay_cycles` later on the bus, and take part in arbitration.
    Such a frame that wins is acknowledged, unless its `ack` is false.
    What this node sends: `frames`, each `{at, id, data}` with `bit_cycles` (may be a fraction), `crc_xor` (a wrong CRC),
    `stuff_error` (one stuff bit has the wrong level: number `stuff_bit`, 0 is the first) and `recessive_late_cycles`. Noise: `pulses` are [cycle, length]
    dominant on the bus; `bit_pulses` are [sof, bit, offset, length] the same, counted on the bus inside a frame of the design.
    Cycles count from the end of reset.
    """

    reads = ("tx",)

    def __init__(self, config: dict) -> None:
        c = fields(config, "can_node config", (), {
            "loop_delay_cycles": 8, "ack": True, "ack_begin_cycles": 0, "ack_end_cycles": 0, "frames": [], "join": [],
            "pulses": [], "bit_cycles": 120, "bit_pulses": []})
        self.delay = integer(c["loop_delay_cycles"], "loop_delay_cycles", 1, 100)
        self.ack = c["ack"] if isinstance(c["ack"], list) else [c["ack"]]
        if not self.ack:
            raise ConfigError("ack must not be an empty list")
        for given in self.ack:
            choice(given, "ack", (True, False))
        self.ack_begin = integer(c["ack_begin_cycles"], "ack_begin_cycles", -60, 119)
        self.ack_end = integer(c["ack_end_cycles"], "ack_end_cycles", -119, 60)
        self.bit = integer(c["bit_cycles"], "bit_cycles", 40)
        self.sent = [self._own(given, i) for i, given in enumerate(c["frames"])]
        self.join = {}
        for given in c["join"]:
            f = _frame_fields(given, "join", ("sof",), {"delay_cycles": 0, "ack": True})
            choice(f["ack"], "join.ack", (True, False))
            integer(f["delay_cycles"], "delay_cycles", 0, self.bit)
            self.join[integer(f["sof"], "sof", 0)] = f
        self.pulses = [self._ranges(p, "pulses", 2) for p in c["pulses"]]
        self.bit_pulses = [self._ranges(p, "bit_pulses", 4) for p in c["bit_pulses"]]
        self.now, self.tx = -1, 1
        self.history: dict[int, int] = {}  # TX on its way through the transceiver
        self.sofs = 0
        self.heard: _Heard | None = None
        self.rival: _Sent | None = None
        self.busy_until = 0  # no new start of frame of the design before this
        self.drives: list[tuple[int, int]] = []  # [begin, end) of further dominant levels

    @staticmethod
    def _ranges(given: object, what: str, size: int) -> list[int]:
        if not isinstance(given, list) or len(given) != size:
            raise ConfigError(f"{what} needs lists of {size} numbers, not {given!r}")
        return [integer(v, what, 0) for v in given]

    def _own(self, given: object, i: int) -> _Sent:
        f = _frame_fields(given, f"frames[{i}]", ("at",), {
            "bit_cycles": 120, "crc_xor": 0, "stuff_error": False, "stuff_bit": 0, "recessive_late_cycles": 0})
        period = f["bit_cycles"]
        if type(period) not in (int, float) or not 40 <= period <= 1000:
            raise ConfigError(f"frames[{i}].bit_cycles must be a number from 40 to 1000")
        integer(f["crc_xor"], "crc_xor", 0, 0x7FFF)
        integer(f["recessive_late_cycles"], "recessive_late_cycles", 0, 60)
        choice(f["stuff_error"], "stuff_error", (True, False))
        integer(f["stuff_bit"], "stuff_bit", 0)
        bits, stuffed = wire(f["id"], f["data"], f["crc_xor"])
        if f["stuff_error"]:
            if f["stuff_bit"] >= len(stuffed):
                raise ConfigError(f"frames[{i}] has no stuff bit number {f['stuff_bit']} that could be wrong")
            bits[stuffed[f["stuff_bit"]]] ^= 1
        bits += [1] * 10  # CRC delimiter, ACK slot, ACK delimiter, end of frame
        return _Sent(integer(f["at"], f"frames[{i}].at", 1), bits, period, f["recessive_late_cycles"])

    def rest(self) -> dict[str, int | None]:
        return {"rx": 1}

    def step(self, levels: dict[str, int | None]) -> dict[str, int | None]:
        self.now += 1
        tx = 1 if levels["tx"] is None else levels["tx"]
        self.history[self.now + self.delay] = tx
        if self.tx == 1 and tx == 0 and self.heard is None and self.now >= self.busy_until:
            self._design_starts()
        self.tx = tx
        if self.heard is not None:
            self._listen(tx)
        following = self.now + 1
        level = self.history.pop(following, 1)
        for sent in self.sent:
            level &= sent.level(following)
        if self.rival is not None:
            level &= self.rival.level(following)
        if any(a <= following < b for a, b in self.drives):
            level = 0
        if any(a <= following < a + length for a, length in self.pulses):
            level = 0
        return {"rx": level}

    def _design_starts(self) -> None:
        number, self.sofs = self.sofs, self.sofs + 1
        self.heard, self.rival = _Heard(self.now), None
        if number in self.join:
            f = self.join[number]
            bits, _ = wire(f["id"], f["data"])
            self.rival = _Sent(self.now + self.delay + f["delay_cycles"], bits + [1] * 10, self.bit, 0)
        for sof, bit, offset, length in self.bit_pulses:
            if sof == number:
                begin = self.now + self.delay + bit * self.bit + offset
                self.drives.append((begin, begin + length))

    def _listen(self, tx: int) -> None:
        heard = self.heard
        offset = self.now - heard.begin - heard.k * self.bit
        if offset != SAMPLE:
            return
        if self.rival is not None and heard.slot is None:
            other = self.rival.bits[heard.k]
            if tx < other:  # this node's rival loses and stops
                self.rival = None
            elif tx > other:  # the design loses and will stop: nothing more to hear
                self.busy_until = self.rival.begin + self.rival.edges[-1]
                if self.join[self.sofs - 1]["ack"]:  # somebody receives the winner's frame and acknowledges it
                    slot = self.rival.begin + self.rival.edges[len(self.rival.bits) - 9]
                    self.drives.append((slot, slot + self.bit))
                self.heard = None
                return
        heard.take(tx)
        if heard.slot is not None and heard.k == heard.slot - 1:
            self._acknowledge(heard)
        if heard.slot is not None and heard.k == heard.slot + 9:
            self.busy_until, self.heard, self.rival = self.now, None, None

    def _acknowledge(self, heard: _Heard) -> None:
        number = self.sofs - 1
        if heard.good and self.ack[min(number, len(self.ack) - 1)]:
            slot = heard.begin + self.delay + heard.slot * self.bit
            self.drives.append((slot + self.ack_begin, slot + self.bit + self.ack_end))
