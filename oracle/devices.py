"""Devices for the surprise protocols: a 1-Wire sensor, an SWD target, a DALI gear and an NEC remote control.

Each device is a plain object. `step(levels)` gets the settled levels of cycle n and returns what the device drives in
cycle n + 1: 0, 1, or None to let go. So a test can run it without a simulator, and `run` plays it in one, as a peer
of oracle/peers.py. Cycle 0 is the first cycle in which `rst_n` is 1. Devices stimulate; they never judge.
"""
from __future__ import annotations

from collections.abc import Callable, Coroutine

from oracle.check import ConfigError, choice, fields, integer, items, words

Drives = dict[str, int | None]


async def run(pins, named: dict[str, str], device) -> None:
    """Play `device` in the simulator. `pins` is the _Pins of oracle/peers.py."""
    driven = device.rest()
    for role, level in driven.items():
        pins.drive(named[role], level)
    await pins.out_of_reset()  # the levels of cycle 0 are settled now
    while True:
        wanted = device.step({role: pins.read(named[role]) for role in device.reads})
        await pins.next_cycle()
        for role, level in wanted.items():
            if driven[role] != level:
                driven[role] = level
                pins.drive(named[role], level)
        await pins.settled()


def peer(make: Callable[[dict], object]) -> Callable[..., Coroutine]:
    """A factory for KINDS of oracle/peers.py. The config is checked before the simulation goes on."""
    return lambda pins, named, config: run(pins, named, make(config))


class OneWireDevice:
    """A temperature sensor of the DS18B20 type with a supply of its own (test/surprise/sheets/onewire.md).

    All times are in cycles of the simulation; the defaults are typical ones at 60 MHz. `rom` and `scratchpad` are sent
    as they are, so a wrong CRC is a wrong last byte. After a conversion, which lasts `busy_slots` status slots,
    `converted` takes the place of `scratchpad`. `present: false` is a line without a sensor, for `glitches` alone.
    A glitch pulls the line low for `length` cycles, `delay` cycles after the end of reset pulse number `reset`, after the
    beginning of slot number `slot` since the last reset pulse of at least `reset_cycles` or after cycle 0 if it names neither.
    `one_high_cycles` is the time from the beginning of a read slot until a 1 is really high, like a slow pull-up.
    """

    reads = ("dq",)

    def __init__(self, config: dict) -> None:
        c = fields(config, "onewire_device config", ("rom",), {
            "scratchpad": [0x50, 0x05, 0x4B, 0x46, 0x7F, 0xFF, 0x0C, 0x10, 0x1C], "converted": None, "busy_slots": 0,
            "present": True, "reset_cycles": 28800, "presence_delay_cycles": 1800, "presence_low_cycles": 7200,
            "sample_cycles": 1800, "hold_cycles": 1800, "one_high_cycles": 0, "glitches": []})
        for key, size in (("rom", 8), ("scratchpad", 9), ("converted", 9)):
            if c[key] is not None and len(words(c[key], key, 8)) != size:
                raise ConfigError(f"{key} needs {size} bytes")
        choice(c["present"], "present", (True, False))
        for key in ("reset_cycles", "presence_delay_cycles", "presence_low_cycles", "sample_cycles", "hold_cycles"):
            integer(c[key], key, 1)
        integer(c["busy_slots"], "busy_slots", 0)
        integer(c["one_high_cycles"], "one_high_cycles", 0)
        self.glitches = []
        for given in items(c["glitches"], "glitches") if c["glitches"] != [] else []:
            g = fields(given, "glitch", ("delay", "length"), {"reset": None, "slot": None})
            integer(g["delay"], "delay", 1)
            integer(g["length"], "length", 1)
            if (g["reset"] is None) + (g["slot"] is None) == 0:
                raise ConfigError("a glitch follows a reset or a slot, not both")
            self.glitches.append(g)
        self.c = c
        self.scratchpad = list(c["scratchpad"])
        self.now = -1
        self.line = 1
        self.fell = None  # cycle of the last falling edge
        self.pulses = self.slots = 0  # reset pulses so far; slots since the last one
        self.lows: list[tuple[int, int]] = []  # [begin, end) of the low levels that this side makes
        self.sample_at = None
        self.deaf = True  # until the next reset
        self.bits: list[int] = []  # received since the last complete byte
        self.sending: list[int] = []
        self.busy = 0
        self.await_rom = True
        self.match: list[int] | None = None  # bytes of a Match ROM so far
        self.writing: int | None = None  # next scratchpad byte of a Write Scratchpad
        self.own = False
        self._glitches(None, None, 0)

    def rest(self) -> Drives:
        return {"dq": None}

    def _glitches(self, reset: int | None, slot: int | None, at: int) -> None:
        for g in self.glitches:
            if (g["reset"], g["slot"]) == (reset, slot):
                self.lows.append((at + g["delay"], at + g["delay"] + g["length"]))

    def step(self, levels: dict[str, int | None]) -> Drives:
        self.now += 1
        line = 1 if levels["dq"] is None else levels["dq"]
        if line == 0 and self.line == 1 and not self.own:
            self._fall()
        elif line == 1 and self.line == 0:
            self._rise()
        self.line = line
        if self.sample_at == self.now:
            self.sample_at = None
            self._bit(line)
        following = self.now + 1
        if self.lows:
            self.lows = [(a, b) for a, b in self.lows if b > following]
        self.own = any(a <= following for a, _ in self.lows)
        return {"dq": 0 if self.own else None}

    def _fall(self) -> None:
        """The host begins a slot or a reset pulse. Which of the two shows only later."""
        self.fell = self.now
        self._glitches(None, self.slots, self.now)
        self.slots += 1
        if self.deaf or not self.c["present"]:
            return
        if self.busy:
            self.busy -= 1
            self._send(0)
            if not self.busy:
                self.scratchpad = list(self.c["converted"] or self.scratchpad)
                self.sending = [1] * 4096  # ready: every further status slot reads 1
        elif self.sending:
            self._send(self.sending.pop(0))
        else:
            self.sample_at = self.now + self.c["sample_cycles"]

    def _send(self, bit: int) -> None:
        self.lows.append((self.now + 1, self.now + self.c["one_high_cycles" if bit else "hold_cycles"]))

    def _rise(self) -> None:
        fell, self.fell = self.fell, None
        if fell is None or self.now - fell < self.c["reset_cycles"]:
            return
        self._glitches(self.pulses, None, self.now)
        self.pulses += 1
        self.slots = 0
        self.sample_at, self.bits, self.sending, self.busy = None, [], [], 0
        self.await_rom, self.match, self.writing, self.deaf = True, None, None, not self.c["present"]
        if self.c["present"]:
            begin = self.now + self.c["presence_delay_cycles"]
            self.lows.append((begin, begin + self.c["presence_low_cycles"]))

    def _bit(self, bit: int) -> None:
        self.bits.append(bit)
        if len(self.bits) < 8:
            return
        byte = sum(b << i for i, b in enumerate(self.bits))
        self.bits = []
        if self.match is not None:
            self.match.append(byte)
            if len(self.match) == 8:
                self.deaf, self.match = self.match != self.c["rom"], None
        elif self.await_rom:
            self.await_rom = False
            if byte == 0x33:
                self.sending = _bits(self.c["rom"])
            elif byte == 0x55:
                self.match = []
            elif byte != 0xCC:
                self.deaf = True
        elif self.writing is not None:
            self.scratchpad[self.writing] = byte
            self.scratchpad[8] = _crc8(self.scratchpad[:8])  # the sensor computes it anew
            self.writing = self.writing + 1 if self.writing < 4 else None
        elif byte == 0x44:
            self.busy = self.c["busy_slots"]
            if not self.busy:
                self.scratchpad = list(self.c["converted"] or self.scratchpad)
                self.sending = [1] * 4096
        elif byte == 0xBE:
            self.sending = _bits(self.scratchpad)
        elif byte == 0x4E:
            self.writing = 2
        else:
            self.deaf = True


def _bits(values: list[int]) -> list[int]:
    """Bits in the order on the wire: each byte least significant bit first."""
    return [v >> i & 1 for v in values for i in range(8)]


def _crc8(values: list[int]) -> int:
    register = 0
    for bit in _bits(values):
        register = register >> 1 ^ (0x8C if (register ^ bit) & 1 else 0)
    return register


class SwdTarget:
    """A debug port of the SW-DP kind (test/surprise/sheets/swd.md), with the registers DPIDR, CTRL/STAT, SELECT and RDBUFF.

    It answers only after a line reset, and first only a read of DPIDR. `answers` replaces the answer to request number n:
    "ok", "wait", "fault" or "none"; "none" also means that it is lost until the next line reset, like after a request with wrong
    parity. `wrong_parity` lists the reads (counted from 0, only those with data) whose parity bit is wrong. It changes SWDIO
    `delay_cycles` after a rising edge. `ap` holds the words that reads of an access port give, each one read later (posted).
    With `jtag: true` it needs the select sequence 0xE79E after 50 ones first. `spikes` are [clock, delay, length]: in the clock
    with this number since the end of reset the target drives the wrong level for a moment, if it drives at all.
    """

    reads = ("swclk", "swdio")

    def __init__(self, config: dict) -> None:
        c = fields(config, "swd_target config", ("dpidr",), {"answers": [], "wrong_parity": [], "delay_cycles": 1, "ap": [], "jtag": False,
                                                             "spikes": []})
        integer(c["dpidr"], "dpidr", 0, 0xFFFFFFFF)
        integer(c["delay_cycles"], "delay_cycles", 1)
        choice(c["jtag"], "jtag", (True, False))
        for given in c["answers"]:
            choice(given, "answers", ("ok", "wait", "fault", "none"))
        for given in c["spikes"]:
            if not isinstance(given, list) or len(given) != 3:
                raise ConfigError("a spike is [clock, delay, length]")
        self.c, self.asleep = c, c["jtag"]
        self.answers = list(c["answers"])
        self.wrong = set(c["wrong_parity"])
        self.ap = words(c["ap"], "ap", 32) if c["ap"] else []
        self.now, self.clocks, self.requests, self.replies = -1, -1, 0, 0
        self.clk = 1
        self.history = ""  # the last levels at rising edges
        self.state = self._lost
        self.plan: list[tuple[int, int | None]] = []  # (cycle, level)
        self.level: int | None = None
        self.spike: tuple[int, int] | None = None
        self.bits = ""
        self.control = self.select = self.buffer = self.last = 0
        self.fresh = True  # after a line reset only DPIDR may be read
        self.fault = False

    def rest(self) -> Drives:
        return {"swdio": None}

    def step(self, levels: dict[str, int | None]) -> Drives:
        self.now += 1
        clk = self.clk if levels["swclk"] is None else levels["swclk"]
        if clk and not self.clk:
            self.clocks += 1
            self._clock("0" if levels["swdio"] == 0 else "1")
            for at, delay, length in self.c["spikes"]:
                if at == self.clocks:
                    self.spike = (self.now + delay, self.now + delay + length)
        self.clk = clk
        while self.plan and self.plan[0][0] <= self.now + 1:
            self.level = self.plan.pop(0)[1]
        if self.spike and self.level is not None and self.spike[0] <= self.now + 1 < self.spike[1]:
            return {"swdio": 1 - self.level}
        return {"swdio": self.level}

    def _show(self, level: int | None) -> None:
        self.plan.append((self.now + self.c["delay_cycles"], level))

    def _clock(self, bit: str) -> None:
        self.history = (self.history + bit)[-68:]
        if self.asleep:
            if self.history.endswith("1" * 50 + f"{0xE79E:016b}"[::-1]):
                self.asleep, self.history = False, ""
            return
        if self.history.endswith("1" * 50 + "00") and self.level is None:
            self.state, self.bits, self.fresh = self._idle, "", True
            return
        self.state(bit)

    def _lost(self, bit: str) -> None:
        """Waits for a line reset."""

    def _idle(self, bit: str) -> None:
        if bit == "1":
            self.bits, self.state = "1", self._request

    def _request(self, bit: str) -> None:
        self.bits += bit
        if len(self.bits) < 8:
            return
        ap, read, a2, a3 = (int(b) for b in self.bits[1:5])
        good = self.bits[1:6].count("1") % 2 == 0 and self.bits[6:] == "01"
        self.address, self.is_read, self.is_ap = a2 * 4 + a3 * 8, read, ap
        if not good or (self.fresh and (ap, read, self.address) != (0, 1, 0)):
            self.state = self._lost
            return
        number, self.requests = self.requests, self.requests + 1
        allowed = not ap and (self.address == 0 or (read and self.address == 4))  # these work while an error flag is set
        usual = "fault" if self.fault and not allowed else "ok"
        answer = self.answers[number] if number < len(self.answers) else usual
        if answer == "none":
            self.state = self._lost
            return
        self.fresh = False
        self.queue = {"ok": "100", "wait": "010", "fault": "001"}[answer]
        self.after_ack = answer
        self.state = self._reply
        if answer == "ok" and read:
            data = self._read()
            parity = data.bit_count() % 2 ^ int(self.replies in self.wrong)
            self.replies += 1
            self.queue += "".join(str(data >> k & 1) for k in range(32)) + str(parity)

    def _reply(self, bit: str) -> None:
        """Called for the turnaround clock, then for each clock in which the host looks at a bit."""
        if self.queue:
            self._show(int(self.queue[0]))
            self.queue = self.queue[1:]
            return
        self._show(None)
        self.state, self.bits = self._idle_after_turn, ""

    def _idle_after_turn(self, bit: str) -> None:
        self.state = self._write if self.after_ack == "ok" and not self.is_read else self._idle

    def _write(self, bit: str) -> None:
        self.bits += bit
        if len(self.bits) < 33:
            return
        self.state = self._idle
        if self.bits.count("1") % 2:
            self.fault = True
            return
        data = int(self.bits[31::-1], 2)
        if self.is_ap:
            return
        if self.address == 0 and data & 8:  # ABORT.WDERRCLR
            self.fault = False
        elif self.address == 4:
            self.control = data
        elif self.address == 8:
            self.select = data

    def _read(self) -> int:
        if self.is_ap:
            posted, self.buffer = self.buffer, self.ap.pop(0) if self.ap else 0
            self.last = posted
            return posted
        if self.address == 0:
            return self.c["dpidr"]
        if self.address == 4:  # the power-up requests in bits 28 and 30 are acknowledged in 29 and 31
            return self.control | (self.control & 0x5000_0000) << 1 | int(self.fault) << 7
        if self.address == 12:
            self.last = self.buffer
        return self.last  # address 8 is RESEND: the last result once more


class DaliGear:
    """The bus and one control gear on it (test/surprise/sheets/dali.md). `rx` is the level of the bus: low if the design or the gear pulls.

    The gear answers the queries of `answers`, a map from command byte to answer, sent to its short `address` or to all. Its frame begins
    `delay_cycles` after the end of the forward frame. `half_cycles` is a list of lengths for the halves of its bits, used in turn: a half that begins
    a bit takes the first one. `raw` replaces answer number n (from 0) by [level, cycles] pairs: `{0: [[0, 500], [1, 500]]}`. `pulses` are [delay, length]: the bus goes low for a moment, counted
    from the end of each forward frame. `te_cycles` is what the gear expects of the design, within 20 percent.
    """

    reads = ("tx",)

    def __init__(self, config: dict) -> None:
        c = fields(config, "dali_gear config", ("te_cycles", "delay_cycles"), {"address": 0, "answers": {}, "half_cycles": None, "raw": {}, "pulses": [],
                                                                               "wire_delay_cycles": 1})
        for key in ("te_cycles", "delay_cycles", "wire_delay_cycles"):
            integer(c[key], key, 1)
        integer(c["address"], "address", 0, 63)
        if not isinstance(c["answers"], dict):
            raise ConfigError("answers must map command bytes to answers")
        for command, answer in c["answers"].items():
            integer(command, "command", 0, 255)
            integer(answer, "answer", 0, 255)
        if c["delay_cycles"] <= 6 * c["te_cycles"]:
            raise ConfigError("delay_cycles must be longer than the stop condition, which shows the gear the end of a frame")
        self.c, self.te = c, c["te_cycles"]
        if not isinstance(c["raw"], dict):
            raise ConfigError("raw must map the number of an answer to [level, cycles] pairs")
        self.replies = 0
        self.lengths = [integer(v, "half_cycles", 1) for v in c["half_cycles"] or [self.te]]
        self.now, self.line = -1, 1
        self.edges: list[int] = []  # of the frame that is coming in
        self.echo: dict[int, int] = {}
        self.bus = 1
        self.lows: list[tuple[int, int]] = []

    def rest(self) -> Drives:
        return {"rx": 1}

    def step(self, levels: dict[str, int | None]) -> Drives:
        self.now += 1
        tx = 1 if levels["tx"] is None else levels["tx"]
        if tx != self.line:
            self.line = tx
            self.edges.append(self.now)
            self.echo[self.now + self.c["wire_delay_cycles"]] = tx
        elif self.edges and tx and self.now - self.edges[-1] == 23 * self.te // 4:  # 2.4 ms
            self._received()
            self.edges = []
        following = self.now + 1
        self.bus = self.echo.pop(following, self.bus)
        if self.lows:
            self.lows = [(a, b) for a, b in self.lows if b > following]
        return {"rx": 0 if any(a <= following for a, _ in self.lows) else self.bus}

    def _received(self) -> None:
        levels, level = "", 0
        for a, b in zip(self.edges, self.edges[1:]):
            halves = round((b - a) / self.te)
            if halves not in (1, 2) or abs(b - a - halves * self.te) * 5 > halves * self.te:
                return
            levels += str(level) * halves
            level ^= 1
        end = self.edges[-1]
        if len(levels) % 2:  # the last bit is a 1
            levels, end = levels + "1", end + self.te
        pairs = [levels[k:k + 2] for k in range(0, len(levels), 2)]
        if len(pairs) != 17 or pairs[0] != "01" or not {"01", "10"} >= set(pairs):
            return
        value = int("".join("1" if p == "01" else "0" for p in pairs[1:]), 2)
        for delay, length in self.c["pulses"]:
            self.lows.append((end + delay, end + delay + length))
        address, command = value >> 8, value & 0xFF
        if address not in (self.c["address"] << 1 | 1, 0xFF) or command not in self.c["answers"]:
            return
        at = end + self.c["delay_cycles"]
        frame = self.c["raw"].get(self.replies)
        self.replies += 1
        if frame is None:
            bits = f"1{self.c['answers'][command]:08b}"
            both = "".join("01" if b == "1" else "10" for b in bits)
            frame = [(int(level), self.lengths[k % len(self.lengths)]) for k, level in enumerate(both)]
        for level, cycles in frame:
            if not level:
                self.lows.append((at, at + cycles))
            at += cycles


class NecRemote:
    """A remote control seen through a receiver module (test/surprise/sheets/nec.md): `ir` is 0 in a burst.

    `signals` is a list of `{at: cycle, bytes: [..4]}`, `{at: cycle, repeat: true}` or `{at: cycle, levels: [cycles, ...]}`, where the lengths begin with a burst.
    `bits` ends a frame after so many bits. `unit_cycles` is T; `longer_cycles` is what the module adds to each burst and takes from the space
    after it, and may be negative. `pulses` are [cycle, length]: the line is inverted for a moment. Cycles count from the end of reset.
    """

    reads = ()

    def __init__(self, config: dict) -> None:
        c = fields(config, "nec_remote config", ("unit_cycles", "signals"), {"longer_cycles": 0, "pulses": []})
        unit = integer(c["unit_cycles"], "unit_cycles", 2)
        longer = c["longer_cycles"]
        if type(longer) is not int or abs(longer) >= unit:
            raise ConfigError("longer_cycles must be a number of cycles shorter than T")
        toggles: set[int] = set()
        end = 0
        for i, given in enumerate(c["signals"]):
            s = fields(given, f"signals[{i}]", ("at",), {"bytes": None, "repeat": False, "levels": None, "bits": 32})
            if (s["bytes"] is not None) + bool(s["repeat"]) + (s["levels"] is not None) != 1:
                raise ConfigError(f"signals[{i}] needs exactly one of bytes, repeat, levels")
            at = integer(s["at"], f"signals[{i}].at", 1)
            if at <= end:
                raise ConfigError(f"signals[{i}] begins inside the one before")
            if s["levels"] is not None:
                lengths = [integer(v, "levels", 1) for v in s["levels"]]
            elif s["repeat"]:
                lengths = [16 * unit, 4 * unit, unit]
            else:
                data = words(s["bytes"], f"signals[{i}].bytes", 8)
                bits = [b >> k & 1 for b in data for k in range(8)][:integer(s["bits"], "bits", 0, 32)]
                lengths = [16 * unit, 8 * unit, *(n for b in bits for n in (unit, 3 * unit if b else unit)), unit]
            if len(lengths) % 2 == 0:
                raise ConfigError(f"signals[{i}] must end with a burst")
            if s["levels"] is None:
                lengths = [n + (longer if k % 2 == 0 else -longer) for k, n in enumerate(lengths)]
            for n in [0, *lengths]:
                at += n
                toggles ^= {at}
            end = at
        for at, length in c["pulses"]:
            for n in (integer(at, "pulses", 1), at + integer(length, "pulses", 1)):
                toggles ^= {n}
        self.toggles, self.now, self.level = toggles, -1, 1

    def rest(self) -> Drives:
        return {"ir": 1}

    def step(self, levels: dict[str, int | None]) -> Drives:
        self.now += 1
        self.level ^= self.now + 1 in self.toggles
        return {"ir": self.level}
