"""CAN 2.0A judge for a node at the logic side of a transceiver: `tx` goes to it, `rx` comes from it, 0 is dominant.

Rules are those of test/surprise/sheets/can.md. It sees only the pin trace. `expect.frames` lists, in order, what happens
on the bus: a frame that the design sends ({send: {id, data}, outcome: ack/no_ack/lost}) or one that somebody else sends
({receive: {id, data}, outcome: ack/crc_error/stuff_error}). The judge reads the outcome from the bus and checks that the
design did what belongs to it. Error frames, remote and extended frames are not judged.
"""
from __future__ import annotations

from fractions import Fraction
from math import ceil, floor

from oracle.check import ConfigError, Violation, choice, fields, integer, items, settled
from oracle.limits import Limits
from oracle.trace import PinTrace

NOMINAL_NS = 2000
TIMES_NS = {
    "tbit": (1990, 2010),  # 500 kbit/s, within 0.5 %
    "sample": (1200, 1750),  # 60 % to 87.5 % of the bit
    "ack": (-200, 400),  # an edge of the ACK against the boundary of its bit
    "idle": (11 * 1990, None),  # recessive before a start of frame
    "pulse": (None, 1000),  # a dominant pulse on an idle bus that is no start of frame
}
OUTCOMES = {"send": ("ack", "no_ack", "lost"), "receive": ("ack", "crc_error", "stuff_error")}
CODES = {"start of frame": "CAN_SOF", "identifier": "CAN_ID", "RTR": "CAN_RTR", "IDE": "CAN_CONTROL", "r0": "CAN_CONTROL",
         "DLC": "CAN_DLC", "data": "CAN_DATA", "CRC": "CAN_CRC", "stuff bit": "CAN_STUFF",
         "CRC delimiter": "CAN_FORM", "ACK slot": "CAN_ACK_DRIVEN", "ACK delimiter": "CAN_FORM", "end of frame": "CAN_FORM"}


def crc15(bits: list[int]) -> int:
    """The CRC of CAN: polynomial 0x4599, start 0, first bit first."""
    register = 0
    for bit in bits:
        feed = bit ^ register >> 14
        register = register << 1 & 0x7FFF
        if feed:
            register ^= 0x4599
    return register


def header_and_data(identifier: int, data: list[int]) -> list[tuple[int, str]]:
    """(level, field) from the start of frame to the last data bit, without stuff bits."""
    out = [(0, "start of frame")]
    out += [(identifier >> k & 1, "identifier") for k in range(10, -1, -1)]
    out += [(0, "RTR"), (0, "IDE"), (0, "r0")]
    out += [(len(data) >> k & 1, "DLC") for k in range(3, -1, -1)]
    out += [(byte >> k & 1, "data") for byte in data for k in range(7, -1, -1)]
    return out


def frame(identifier: int, data: list[int]) -> list[tuple[int, str, str]]:
    """(level, field, field that the bit belongs to) of each bit on the wire, stuffed, up to the end of the CRC."""
    plain = header_and_data(identifier, data)
    crc = crc15([level for level, _ in plain])
    plain += [(crc >> k & 1, "CRC") for k in range(14, -1, -1)]
    out: list[tuple[int, str, str]] = []
    run, last = 0, None
    for level, name in plain:
        run = run + 1 if level == last else 1
        out.append((level, name, name))
        last = level
        if run == 5:
            last, run = 1 - level, 1
            out.append((last, "stuff bit", name))
    return out


TAIL = ["CRC delimiter", "ACK slot", "ACK delimiter"] + ["end of frame"] * 7


def check(trace: PinTrace, start: int, pins: dict[str, str], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    c = fields(config, "can config", ("clock_hz",), {"bit_cycles": None, "tolerance_cycles": 0})
    exact = None if c["bit_cycles"] is None else integer(c["bit_cycles"], "bit_cycles", 1)
    tolerance = integer(c["tolerance_cycles"], "tolerance_cycles", 0)
    wanted = _expected(expect)
    start = settled(trace, start, {pins["tx"]: "1", pins["rx"]: "1"}, settle_cycles)
    _Bus(trace, start, pins, integer(c["clock_hz"], "clock_hz", 1), exact, tolerance).run(wanted)


def _expected(expect: object) -> list[tuple[str, int, list[int], str]]:
    out = []
    for i, given in enumerate(items(fields(expect, "can expect", ("frames",), {})["frames"], "frames")):
        f = fields(given, f"frames[{i}]", ("outcome",), {"send": None, "receive": None})
        if (f["send"] is None) == (f["receive"] is None):
            raise ConfigError(f"frames[{i}] needs exactly one of send and receive")
        side = "send" if f["send"] is not None else "receive"
        body = fields(f[side], f"frames[{i}].{side}", ("id", "data"), {})
        identifier = integer(body["id"], "id", 0, 0x7FF)
        data = body["data"]
        if not isinstance(data, list) or len(data) > 8:
            raise ConfigError(f"frames[{i}]: data must be a list of at most 8 bytes")
        for byte in data:
            integer(byte, "data byte", 0, 255)
        out.append((side, identifier, data, choice(f["outcome"], f"frames[{i}].outcome", OUTCOMES[side])))
    return out


class _Bus:
    def __init__(self, trace: PinTrace, start: int, pins: dict[str, str], clock_hz: int, exact: int | None,
                 tolerance: int) -> None:
        self.start, self.exact, self.tolerance = start, exact, tolerance
        self.tx_pin, self.rx_pin = pins["tx"], pins["rx"]
        self.tx, self.rx = trace.levels(self.tx_pin), trace.levels(self.rx_pin)
        self.n = trace.n_cycles
        self.limits = Limits(TIMES_NS, {"clock_hz": clock_hz, "speedup": 1})
        self.cycles_ns = Fraction(clock_hz, 1_000_000_000)
        self.bit = round(NOMINAL_NS * self.cycles_ns)
        self.free = start  # from here on TX must be 1 until the next thing that is expected
        self.bus_free = start  # from here on the bus may carry the next start of frame of somebody else
        self.earliest = start  # no start of frame of the design before this

    def run(self, wanted: list[tuple[str, int, list[int], str]]) -> None:
        if self.tx[self.start] != "1":
            self.fail("CAN_IDLE_LEVEL", "TX is not recessive at the start", self.start, self.tx_pin, "1", "0")
        for number, (side, identifier, data, outcome) in enumerate(wanted):
            what = f"frame {number} ({side} 0x{identifier:03X})"
            (self.send if side == "send" else self.receive)(identifier, data, outcome, what)
        extra = self.tx.find("0", self.free)
        if extra >= 0:
            self.fail("CAN_EXTRA", "TX is dominant after everything that is expected", extra, self.tx_pin, "1", "0")

    def fail(self, code: str, message: str, cycle: int, pin: str, expected: object, actual: object) -> None:
        raise Violation(code, message, min(cycle, self.n - 1), pin, expected, actual)

    def span(self, bits: int) -> tuple[int, int]:
        """The earliest and the latest cycle, after the start of frame, at which bit number `bits` may begin."""
        low, high = TIMES_NS["tbit"]
        return ceil(bits * low * self.cycles_ns), floor(bits * high * self.cycles_ns)

    def bus(self, begin: int, what: str) -> int:
        """The level of the bus in the bit that begins at `begin`: it must hold in the whole sample window."""
        first, last = begin + self.limits.low["sample"], begin + self.limits.high["sample"]
        if last >= self.n:
            self.fail("CAN_TRUNCATED", f"the trace ends before the sample point of {what}", self.n - 1, self.rx_pin,
                      "a sample", "the end")
        window = self.rx[first:last + 1]
        if window.count(window[0]) != len(window):
            self.fail("CAN_BUS_UNSTABLE", f"the bus changes inside the sample window of {what}", first, self.rx_pin,
                      "one level", window)
        return int(window[0])

    def idle_from(self, cycle: int) -> int:
        """The cycle at which the bus has been recessive long enough to be idle, seen from `cycle` on."""
        need = self.limits.low["idle"]
        at = self.rx.find("1" * need, cycle)
        return self.n if at < 0 else at + need

    # ------------------------------------------------------------------ the design sends

    def send(self, identifier: int, data: list[int], outcome: str, what: str) -> None:
        sof = self.tx.find("0", self.free)
        if sof < 0:
            self.fail("CAN_MISSING_FRAME", f"no start of frame for {what}", self.n - 1, self.tx_pin, "0", "1")
        self._wait_for_idle(sof, what)
        bits = [(level, name, owner) for level, name, owner in frame(identifier, data)]
        bits += [(1, name, name) for name in TAIL]
        lost = self._lost_at(sof, bits, what)
        upto = len(bits) if lost is None else lost + 1
        number, edge, period = self._drive(sof, bits, upto, what)
        if lost is None:
            slot = len(bits) - len(TAIL) + 1
            at = edge + (slot - number) * self.bit  # counted from the last edge of the design, whose clock may differ
            seen = "ack" if self.bus(at, f"the ACK slot of {what}") == 0 else "no_ack"
            self.free = edge  # the last edge goes to recessive, and there TX stays
            self.bus_free = sof + self.span(upto)[0]
            self.earliest = sof + floor((upto + 3) * period)  # intermission, at the bit time of the design itself
        else:
            seen = "lost"
            self.free = self.bus_free = self._silent_after_loss(sof, edge, lost, what)
        if seen != outcome:
            self.fail("CAN_OUTCOME", f"the bus gives {seen} for {what}", sof, self.rx_pin, outcome, seen)

    def _wait_for_idle(self, sof: int, what: str) -> None:
        dominant = self.rx.rfind("0", self.start, sof)
        quiet = sof - (self.start if dominant < 0 else dominant + 1)
        need = self.limits.low["idle"]
        if quiet < need or sof < self.earliest:
            self.fail("CAN_BUS_BUSY", f"the start of frame of {what} comes on a bus that is not idle", sof, self.tx_pin,
                      f"{need} recessive cycles", f"{quiet} cycles")

    def _lost_at(self, sof: int, bits: list, what: str) -> int | None:
        """The first recessive bit of the arbitration field that the bus shows as dominant."""
        for k, (level, _, owner) in enumerate(bits):
            if owner not in ("start of frame", "identifier", "RTR"):
                return None
            if level and sof + k * self.bit + self.limits.high["sample"] < self.n:
                if self.bus(sof + k * self.bit, f"bit {k} of {what}") == 0:
                    return k
        return None

    def _drive(self, sof: int, bits: list, upto: int, what: str) -> tuple[int, int, Fraction]:
        """TX carries bits[:upto] from `sof` on, each edge at the beginning of a bit. Returns the last edge (bit, cycle)
        and the bit time of the design from the start of frame to that edge."""
        level, done, before = 0, 0, sof  # `done` is the bit at which the last edge was
        edges = [(0, sof)]
        cycle = sof
        while True:
            edge = self.tx.find(str(1 - level), cycle)
            if edge < 0:
                break
            steps = (edge - before + self.bit // 2) // self.bit
            number = done + steps
            if number >= upto:
                break
            self._same(sof, bits, done, max(number, done + 1), level, what)
            self._edge_time(sof, edge, number, steps, what)
            self._distances(edges, edge, number, what)
            edges.append((number, edge))
            level, done, before, cycle = 1 - level, number, edge, edge
        self._same(sof, bits, done, upto, level, what)
        period = Fraction(before - sof, done) if done else Fraction(self.bit)
        if sof + floor(upto * period) > self.n:
            self.fail("CAN_TRUNCATED", f"the trace ends inside {what}", self.n - 1, self.tx_pin, f"{upto} bits", "the end")
        return done, before, period

    def _distances(self, edges: list[tuple[int, int]], edge: int, number: int, what: str) -> None:
        """Between any two edges lie whole bit times within 0.5 %, rounded inwards, with at least 1 cycle of room."""
        for earlier, cycle in edges:
            bits = number - earlier
            low, high = self.span(bits)
            low, high = min(low, bits * self.bit - 1), max(high, bits * self.bit + 1)
            if not low <= edge - cycle <= high:
                self.fail("CAN_BIT_TIME", f"two edges of {what}, at bits {earlier} and {number}, are not {bits} bit times apart",
                          edge, self.tx_pin, f"{low} to {high} cycles", f"{edge - cycle} cycles")

    def _same(self, sof: int, bits: list, first: int, end: int, level: int, what: str) -> None:
        for k in range(first, end):
            at = sof + k * self.bit + self.bit // 2
            if at >= self.n:
                return
            want, name, _ = bits[k]
            if want != level:
                self.fail(CODES[name], f"bit {k} of {what}, {name}, is {level}", at, self.tx_pin, want, level)

    def _edge_time(self, sof: int, edge: int, number: int, steps: int, what: str) -> None:
        low, high = self.span(number)
        if steps == 0 or not low <= edge - sof <= high:
            self.fail("CAN_BIT_TIME", f"an edge of {what} is not at the beginning of bit {number}", edge, self.tx_pin,
                      f"{low} to {high} cycles after the start of frame", f"{edge - sof} cycles")
        if self.exact is not None and abs(edge - sof - number * self.exact) > self.tolerance:
            self.fail("CAN_EXACT", f"an edge of bit {number} of {what} is off the exact time", edge, self.tx_pin,
                      f"{number * self.exact} cycles", f"{edge - sof} cycles")

    def _silent_after_loss(self, sof: int, edge: int, lost: int, what: str) -> int:
        """TX stays recessive from its last edge until the winner is done. Returns the cycle at which the bus is idle again."""
        end = self.idle_from(sof + lost * self.bit)
        low = self.tx.find("0", edge, end)
        if low >= 0:
            self.fail("CAN_ARBITRATION", f"TX is dominant after {what} lost arbitration in bit {lost}", low, self.tx_pin,
                      "1", "0")
        self._winner(sof, lost)
        return end

    def _winner(self, sof: int, lost: int) -> None:
        """Follow the winner's frame on the bus: the design may send 3 bit times after its EOF, acknowledged or not."""
        fall = self.rx.find("10", max(sof - 1, 0))
        if fall < 0:
            return
        begin = fall + 1
        stream = _Destuffer()
        edges: list[tuple[int, int]] = []  # of the winner alone, after the design has stopped
        number = 0
        while not stream.complete():
            if begin + self.limits.high["sample"] >= self.n:
                return  # the trace ends inside the winner's frame: no further frame of the design can be in it
            level = self.bus(begin, f"the frame that won, bit {number}")
            if not stream.take(level):
                return  # not a frame: only the idle time holds
            begin, synced = self._next_bit(begin, level)
            number += 1
            if synced and number > lost and not stream.complete():
                edges.append((number, begin))
        if edges:
            self.earliest = self._intermission_end(self._bit_start(edges, number + 1), edges)

    def _period(self, edges: list[tuple[int, int]]) -> tuple[Fraction, bool]:
        """The bit time of a sender, from all its (bit, cycle) edges from recessive to dominant, inside the limits of the
        sheet. Edge k lies on the cycle nearest to k bit times after edge 0, so each edge bounds the bit time. A sender
        whose bounds reach a limit of the sheet is taken to run at that limit. False: the edges fit no one bit time."""
        first, begin = edges[0]
        room = Fraction(1, 2) if first == 0 else 1  # edge 0 is the start of frame; else both ends are rounded
        low, high = (value * self.cycles_ns for value in TIMES_NS["tbit"])
        later = [(number - first, cycle - begin) for number, cycle in edges[1:]]
        least = max(((d - room) / k for k, d in later), default=low)
        most = min(((d + room) / k for k, d in later), default=high)
        if not later or least > most:
            k, d = later[-1] if later else (1, self.bit)
            return min(max(Fraction(d, k), low), high), False
        if least <= low:
            return low, True
        return (high if most >= high else (least + most) / 2), True

    def _bit_start(self, edges: list[tuple[int, int]], number: int) -> int:
        """Where bit `number` of this sender begins, at its own bit time: counted from edge 0, or from its last edge if
        its edges fit no one bit time."""
        period, steady = self._period(edges)
        first, cycle = edges[0] if steady else edges[-1]
        return cycle + round((number - first) * period)

    def _intermission_end(self, slot: int, edges: list[tuple[int, int]]) -> int:
        """ACK slot, ACK delimiter and end of frame at the sender's bit time, then 3 bits of at least the shortest."""
        return slot + floor(9 * self._period(edges)[0] + 3 * TIMES_NS["tbit"][0] * self.cycles_ns)

    # ------------------------------------------------------------------ somebody else sends

    def _quiet(self, begin: int, end: int, what: str, code: str = "CAN_TX_UNEXPECTED") -> None:
        low = self.tx.find("0", begin, max(end, begin))
        if low >= 0:
            self.fail(code, f"TX is dominant where it must not be, {what}", low, self.tx_pin, "1", "0")

    def _start_of_frame(self, what: str) -> int:
        edge = self.bus_free
        while True:
            edge = self.rx.find("10", max(edge - 1, self.start))
            if edge < 0:
                self._quiet(self.free, self.n, what)
                self.fail("CAN_MISSING_FRAME", f"the bus never starts {what}", self.n - 1, self.rx_pin, "0", "1")
            edge += 1
            back = self.rx.find("1", edge)
            if 0 <= back - edge <= self.limits.high["pulse"]:
                edge = back + 1
                continue
            self._quiet(self.free, edge, what)
            if self.bus(edge, f"the start of {what}") != 0:
                self.fail("CAN_BUS_UNSTABLE", f"a pulse before {what} is too long to be noise", edge, self.rx_pin,
                          f"at most {self.limits.high['pulse']} cycles", "longer")
            return edge

    def _next_bit(self, begin: int, level: int) -> tuple[int, bool]:
        """A receiver that synchronises on each edge from recessive to dominant."""
        if level:
            after = begin + self.limits.high["sample"]
            edge = self.rx.find("10", after, begin + self.bit + self.bit // 4)
            if edge >= 0:
                return edge + 1, True
        return begin + self.bit, False

    def receive(self, identifier: int, data: list[int], outcome: str, what: str) -> None:
        begin = self._start_of_frame(what)
        done = begin  # TX is checked up to here, without holes
        stream = _Destuffer()
        edges = [(0, begin)]  # the edges from recessive to dominant: (bit on the wire, cycle)
        number = 0
        while not stream.complete():
            level = self.bus(begin, f"{what}, bit {len(stream.plain)}")
            end = min(begin + self.bit, self.n)
            self._quiet(done, end, what)
            done = max(done, end)
            if not stream.take(level):
                plain = [b for b, _ in header_and_data(identifier, data)]
                plain += [crc15(plain) >> k & 1 for k in range(14, -1, -1)]
                if stream.plain != plain[:len(stream.plain)]:
                    self.fail("CAN_FRAME", f"the bus does not carry {what}", begin, self.rx_pin, data, "other bits")
                return self._stuff_error(done, begin, outcome, what)
            begin, synced = self._next_bit(begin, level)
            number += 1
            if synced and not stream.complete():  # what follows the CRC is recessive: an edge there is somebody's ACK
                edges.append((number, begin))
        self._acknowledge(done, number, edges, stream.plain, identifier, data, outcome, what)

    def _stuff_error(self, done: int, begin: int, outcome: str, what: str) -> None:
        if outcome != "stuff_error":
            self.fail("CAN_OUTCOME", f"the bus breaks the stuffing rule in {what}", begin, self.rx_pin, outcome,
                      "stuff_error")
        end = self.idle_from(begin)
        self._quiet(done, end, what, "CAN_ACK_FORBIDDEN")
        self.free = self.bus_free = end

    def _acknowledge(self, done: int, number: int, edges: list[tuple[int, int]], plain: list[int], identifier: int,
                     data: list[int], outcome: str, what: str) -> None:
        """`number` is the bit on the wire of the CRC delimiter. TX is checked up to `done`."""
        early, late = self.limits.low["ack"], self.limits.high["ack"]
        delimiter, slot = self._bit_start(edges, number), self._bit_start(edges, number + 1)
        self._quiet(done, delimiter, what)
        self._quiet(delimiter, min(slot + early, self.n), what, "CAN_ACK_EARLY")
        if self.bus(delimiter, f"the CRC delimiter of {what}") != 1:
            self.fail("CAN_FORM", f"the CRC delimiter of {what} is dominant", delimiter, self.rx_pin, 1, 0)
        sent, crc = plain[:-15], _number(plain[-15:])
        seen = "ack" if crc15(sent) == crc else "crc_error"
        if seen != outcome:
            self.fail("CAN_OUTCOME", f"the bus gives {seen} for {what}", delimiter, self.rx_pin, outcome, seen)
        if sent != [level for level, _ in header_and_data(identifier, data)]:
            self.fail("CAN_FRAME", f"the bus does not carry {what}", delimiter, self.rx_pin, data, "other bits")
        if slot + self.bit + late >= self.n:
            self.fail("CAN_TRUNCATED", f"the trace ends in the ACK of {what}", self.n - 1, self.tx_pin, "an ACK",
                      "the end")
        self.free = self.bus_free = slot + self.bit + late + 1
        if seen == "crc_error":
            self._quiet(delimiter, slot + 2 * self.bit, what, "CAN_ACK_FORBIDDEN")
        else:
            self._ack_edges(delimiter, slot, self._bit_start(edges, number + 2), early, late, what)
        self.earliest = self._intermission_end(slot, edges)

    def _ack_edges(self, delimiter: int, slot: int, slot_end: int, early: int, late: int, what: str) -> None:
        fall = self.tx.find("0", slot + early, slot + self.bit)
        if fall < 0:
            self.fail("CAN_ACK_MISSING", f"no ACK for {what}", slot + late, self.tx_pin, "0", "1")
        if not early <= fall - slot <= late:
            code = "CAN_ACK_EARLY" if fall - slot < early else "CAN_ACK_LATE"
            self.fail(code, f"the ACK of {what} begins at the wrong time", fall, self.tx_pin,
                      f"{early} to {late} cycles from the slot", f"{fall - slot} cycles")
        rise = self.tx.find("1", fall)
        offset = (self.n if rise < 0 else rise) - slot_end
        if not early <= offset <= late:
            code = "CAN_ACK_SHORT" if offset < early else "CAN_ACK_LONG"
            self.fail(code, f"the ACK of {what} ends at the wrong time", self.n - 1 if rise < 0 else rise,
                      self.tx_pin, f"{early} to {late} cycles from the end of the slot", f"{offset} cycles")
        self._quiet(rise, self.free, what)


class _Destuffer:
    """The bits of a frame on the bus from the start of frame to the CRC, without the stuff bits."""

    def __init__(self) -> None:
        self.plain: list[int] = []
        self.run, self.last, self.size = 0, None, None

    def complete(self) -> bool:
        return self.size is not None and len(self.plain) >= self.size and self.run != 5

    def take(self, level: int) -> bool:
        """False: a sixth equal bit where a stuff bit must be."""
        if self.run == 5:
            if level == self.last:
                return False
            self.run, self.last = 1, level
            return True
        self.run = self.run + 1 if level == self.last else 1
        self.last = level
        self.plain.append(level)
        if len(self.plain) == 19:
            self.size = 19 + 8 * min(_number(self.plain[15:19]), 8) + 15
        return True


def _number(bits: list[int]) -> int:
    return int("".join(map(str, bits)), 2)
