"""The other side of JTAG (test/surprise/sheets/jtag.md): one or more devices in a chain, each with its TAP controller.

In the style of oracle/devices.py: `step(levels)` gets the levels of cycle n and returns what is driven in cycle n + 1. It stimulates; it
never judges.
"""
from __future__ import annotations

from oracle.check import ConfigError, choice, fields, integer, items

Drives = dict[str, int | None]
# state: (next with TMS 0, next with TMS 1)
TAP = {
    "reset": ("idle", "reset"), "idle": ("idle", "select_dr"),
    "select_dr": ("capture_dr", "select_ir"), "capture_dr": ("shift_dr", "exit1_dr"), "shift_dr": ("shift_dr", "exit1_dr"),
    "exit1_dr": ("pause_dr", "update_dr"), "pause_dr": ("pause_dr", "exit2_dr"), "exit2_dr": ("shift_dr", "update_dr"),
    "update_dr": ("idle", "select_dr"),
    "select_ir": ("capture_ir", "reset"), "capture_ir": ("shift_ir", "exit1_ir"), "shift_ir": ("shift_ir", "exit1_ir"),
    "exit1_ir": ("pause_ir", "update_ir"), "pause_ir": ("pause_ir", "exit2_ir"), "exit2_ir": ("shift_ir", "update_ir"),
    "update_ir": ("idle", "select_dr"),
}


class _Device:
    """IDCODE is there after a reset, unless `idcode` is null: then it is BYPASS. All ones is BYPASS too, and so is any unknown instruction.
    `user` names an instruction with a data register of `user_bits`: it captures what was last updated, at first `user_value`."""

    def __init__(self, given: object, number: int) -> None:
        c = fields(given, f"device {number}", ("ir_bits",), {
            "idcode": None, "idcode_ir": 1, "capture_ir": 1, "user_ir": None, "user_bits": 8, "user_value": 0})
        self.ir_bits = integer(c["ir_bits"], "ir_bits", 2)
        most = (1 << self.ir_bits) - 1
        for key in ("idcode_ir", "capture_ir", "user_ir"):
            if c[key] is not None:
                integer(c[key], key, 0, most)
        if c["capture_ir"] & 3 != 1:
            raise ConfigError("the two lowest bits of capture_ir must be 01")
        if c["idcode"] is not None and not integer(c["idcode"], "idcode", 0, 0xFFFFFFFF) & 1:
            raise ConfigError("bit 0 of an idcode is 1")
        integer(c["user_bits"], "user_bits", 1)
        self.user = integer(c["user_value"], "user_value", 0, (1 << c["user_bits"]) - 1)
        self.c = c
        self.reset()
        self.shift, self.size = 0, 1

    def reset(self) -> None:
        self.instruction = self.c["idcode_ir"] if self.c["idcode"] is not None else (1 << self.ir_bits) - 1

    def capture(self, ir: bool) -> None:
        c = self.c
        if ir:
            self.shift, self.size = c["capture_ir"], self.ir_bits
        elif self.instruction == c["idcode_ir"] and c["idcode"] is not None:
            self.shift, self.size = c["idcode"], 32
        elif c["user_ir"] is not None and self.instruction == c["user_ir"]:
            self.shift, self.size = self.user, c["user_bits"]
        else:
            self.shift, self.size = 0, 1

    def clock(self, tdi: int) -> None:
        self.shift = self.shift >> 1 | tdi << self.size - 1

    def update(self, ir: bool) -> None:
        if ir:
            self.instruction = self.shift
        elif self.c["user_ir"] is not None and self.instruction == self.c["user_ir"]:
            self.user = self.shift


class JtagChain:
    """`devices` in the order from TDI to TDO: the bits of the last one come out first. An empty list is a board without a device.

    TDO moves `delay_cycles` after a falling edge of TCK, and with `hold_cycles` it has the inverse of the new bit from that many cycles after
    the edge until then. Outside the two shift states nobody drives TDO. `state` is the TAP state at the start. `spikes` are [clock,
    delay, length]: after the falling edge of the clock with this number since the end of reset TDO has the wrong level for a moment.
    """

    reads = ("tck", "tms", "tdi")

    def __init__(self, config: dict) -> None:
        c = fields(config, "jtag_chain config", ("devices",), {"delay_cycles": 1, "hold_cycles": None, "state": "reset", "spikes": []})
        self.devices = [_Device(d, k) for k, d in enumerate(items(c["devices"], "devices"))] if c["devices"] != [] else []
        self.delay = integer(c["delay_cycles"], "delay_cycles", 1)
        self.hold = None if c["hold_cycles"] is None else integer(c["hold_cycles"], "hold_cycles", 1, self.delay)
        self.state = choice(c["state"], "state", tuple(TAP))
        for given in c["spikes"]:
            if not isinstance(given, list) or len(given) != 3:
                raise ConfigError("a spike is [clock, delay, length]")
            for value in given:
                integer(value, "a spike", 1)
        self.spikes = c["spikes"]
        self.now, self.clocks, self.tck = -1, 0, None
        self.plan: list[tuple[int, int | None]] = []
        self.wrong: list[tuple[int, int]] = []
        self.tdo: int | None = None

    def rest(self) -> Drives:
        return {"tdo": None}

    def step(self, levels: dict[str, int | None]) -> Drives:
        self.now += 1
        tck = self.tck if levels["tck"] is None else levels["tck"]
        if self.tck is not None and tck != self.tck:
            if tck:
                self._rise(0 if levels["tms"] == 0 else 1, 0 if levels["tdi"] == 0 else 1)
            else:
                self._fall()
        self.tck = tck
        while self.plan and self.plan[0][0] <= self.now + 1:
            self.tdo = self.plan.pop(0)[1]
        spike = any(a <= self.now + 1 < b for a, b in self.wrong)
        return {"tdo": 1 - self.tdo if spike and self.tdo is not None else self.tdo}

    def _rise(self, tms: int, tdi: int) -> None:
        self.clocks += 1
        kind = self.state[-2:]
        if self.state.startswith("capture"):
            for device in self.devices:
                device.capture(kind == "ir")
        elif self.state.startswith("shift"):
            for device in self.devices:
                out = device.shift & 1
                device.clock(tdi)
                tdi = out
        self.state = TAP[self.state][tms]

    def _fall(self) -> None:
        if self.state == "reset":
            for device in self.devices:
                device.reset()
        elif self.state.startswith("update"):
            for device in self.devices:
                device.update(self.state == "update_ir")
        shifting = self.state.startswith("shift") and self.devices
        level = self.devices[-1].shift & 1 if shifting else None
        if self.hold is not None and self.hold < self.delay:
            self.plan.append((self.now + self.hold, None if level is None else 1 - level))
        self.plan.append((self.now + self.delay, level))
        self.wrong += [(self.now + delay, self.now + delay + length) for clock, delay, length in self.spikes if clock == self.clocks]
