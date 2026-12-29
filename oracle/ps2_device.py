"""The other side of PS/2 (test/surprise/sheets/ps2.md): the host, a PC. It never makes the clock; it only stops the device or asks to send.

In the style of oracle/devices.py: `step(levels)` gets the levels of cycle n and returns what is driven in cycle n + 1. It pulls a line
low or lets it go, and waits for edges of the device, so it follows any legal speed. It stimulates; it never judges.
"""
from __future__ import annotations

from collections.abc import Generator

from oracle.check import ConfigError, choice, fields, integer, items

Drives = dict[str, int | None]
Steps = Generator[None, None, None]


class Ps2Host:
    """Plays `script`, one step after the other. Falls are falling edges of CLK that the device makes, counted from the begin of the step.

    `{wait: n}`: n cycles. `{until: n}`: until cycle n after the end of reset. `{take: n}`: n whole frames of the device, 11 clocks each.
    `{stop: {falls, delay, length}}`: after so many falls (0: at once) and `delay` more cycles CLK goes low for `length` cycles.
    `{send: {byte, falls, delay, length, wrong_parity, low_stop, stop_falls, stop_delay, stop_length}}`: the same stop, but DATA goes low `data_cycles` before
    CLK is let go; then the bits follow, each `hold_cycles` after a fall. More than the low half: DATA moves after the rising edge.
    With `low_stop: n` DATA stays low for n clocks more before the stop bit. With `stop_falls` the host stops its own byte: CLK goes low
    `stop_delay` cycles after the bit that follows this fall was put out.
    """

    reads = ("clk",)

    def __init__(self, config: dict) -> None:
        c = fields(config, "ps2_host config", ("script",), {"data_cycles": 60, "hold_cycles": 60})
        self.data_cycles = integer(c["data_cycles"], "data_cycles", 1)
        self.hold = integer(c["hold_cycles"], "hold_cycles", 1)
        self.now, self.falls = -1, 0
        self.clk: int | None = None  # what this side does to the lines
        self.data: int | None = None
        self.line = 1
        self.task = self._play([self._step(op, i) for i, op in enumerate(items(c["script"], "script"))])

    def _step(self, op: object, i: int) -> Steps:
        if not isinstance(op, dict) or len(op) != 1:
            raise ConfigError(f"script[{i}] must be one step, not {op!r}")
        (kind, value), = op.items()
        if kind in ("wait", "until", "take"):
            integer(value, kind, 1)
            return {"wait": self._wait, "until": self._until, "take": self._take}[kind](value)
        stop = {"falls": 0, "delay": 0}
        if kind == "stop":
            f = fields(value, kind, ("length",), stop)
        elif kind == "send":
            f = fields(value, kind, ("byte", "length"), {**stop, "wrong_parity": False, "low_stop": 0, "stop_falls": None, "stop_delay": 0, "stop_length": None})
            integer(f["byte"], "byte", 0, 0xFF)
            choice(f["wrong_parity"], "wrong_parity", (True, False))
            integer(f["stop_delay"], "stop_delay", 0)
            integer(f["low_stop"], "low_stop", 0)
            if (f["stop_falls"] is None) != (f["stop_length"] is None):
                raise ConfigError("stop_falls and stop_length belong together")
            if f["stop_falls"] is not None:
                integer(f["stop_falls"], "stop_falls", 1, 10 + f["low_stop"])
                integer(f["stop_length"], "stop_length", 1)
            if f["length"] <= self.data_cycles:
                raise ConfigError("DATA must go low while CLK is low")
        else:
            raise ConfigError(f"script[{i}]: unknown step {kind!r}")
        integer(f["falls"], "falls", 0)
        integer(f["delay"], "delay", 0)
        integer(f["length"], "length", 1)
        return self._stop(f) if kind == "stop" else self._send(f)

    def rest(self) -> Drives:
        return {"clk": None, "data": None}

    def step(self, levels: dict[str, int | None]) -> Drives:
        self.now += 1
        line = 1 if levels["clk"] is None else levels["clk"]
        if line == 0 and self.line == 1 and self.clk is None:
            self.falls += 1
        self.line = line
        next(self.task)
        return {"clk": self.clk, "data": self.data}

    def _play(self, steps: list[Steps]) -> Steps:
        for step in steps:
            self.falls = 0
            yield from step
        while True:
            yield

    def _wait(self, cycles: int) -> Steps:
        yield from self._until(self.now + cycles)

    def _until(self, cycle: int) -> Steps:
        while self.now < cycle:
            yield

    def _after(self, falls: int) -> Steps:
        while self.falls < falls:
            yield

    def _take(self, frames: int) -> Steps:
        yield from self._after(11 * frames)
        while not self.line:
            yield

    def _hold_clock(self, falls: int, delay: int, length: int) -> Steps:
        yield from self._after(falls)
        yield from self._wait(delay)
        self.clk = 0
        yield from self._wait(length)

    def _stop(self, f: dict) -> Steps:
        yield from self._hold_clock(f["falls"], f["delay"], f["length"])
        self.clk = None
        yield

    def _send(self, f: dict) -> Steps:
        yield from self._hold_clock(f["falls"], f["delay"], f["length"] - self.data_cycles)
        self.data = 0
        yield from self._wait(self.data_cycles)
        self.clk = None
        self.falls = 0
        yield  # the line is still low in this cycle
        byte = f["byte"]
        parity = 1 - byte.bit_count() % 2 ^ int(f["wrong_parity"])
        bits = [*(byte >> k & 1 for k in range(8)), parity, *[0] * f["low_stop"], 1]
        for k, bit in enumerate(bits, 1):
            yield from self._after(k)
            yield from self._wait(self.hold)
            self.data = None if bit else 0
            if k == f["stop_falls"]:
                yield from self._wait(f["stop_delay"])
                self.clk = 0
                yield from self._wait(self.data_cycles)
                self.data = None
                yield from self._wait(f["stop_length"] - self.data_cycles)
                self.clk = None
                yield
                return
        yield from self._after(len(bits) + 1)
        while not self.line:
            yield
