"""A test bench that is the host: it loads programs through HCS_N, HSCK and HMOSI (spec/architecture.md section 7), starts them and moves data.

It only drives pins, at cycles that are fixed before the simulation begins, so it does the same with any design and always ends after `max_cycles`.
It judges nothing. The peers of the scenario run beside it; they may use every ui_in pin except 4 to 6 (and 0, 1 with `tap`).

What the host does stands in `plusargs: {host: "..."}`, commands separated by `;`. Numbers may be decimal or 0x hexadecimal.

    load [FILE] [@BASE]     PPTR := BASE, then all words of the hex file to PDATA. FILE is relative to the root; without it, the scenario's `program`.
                            Without @BASE it is `base` of the certificate beside the file (NAME.cert.json), or 0 if there is none.
    start                   ENTRY of each thread in the certificate of `program`, then RUN with one bit for each of them
    write REG WORD ...      one write frame;  tx T WORD ...  is the same for TX of thread T
    read REG COUNT          one read frame of COUNT words
    wait N                  no frame for N cycles;  at C  waits until cycle C, counted as in section 3 of the architecture
    low N                   from here on HSCK is low for N cycles between two bits, 8 or more, instead of 8. For write frames: checks of read frames want 8
    rest N                  from here on HSCK rests N cycles longer between the command byte and the first word of a write frame, 0 at the start
    cut N COMMAND WORD      a frame that ends after N bits, 23 at most, of the command byte (with bit 7 for a read) and the word. `tap` does not copy it

Without `host` the script is "load; start". HSCK is high and low for 8 cycles each, and HCS_N keeps 8 cycles before, after and between frames.

`plusargs: {tap: 1}` copies HCS_N and HSCK of the read frames only to ui_in[0] and ui_in[1]. HMISO is not fixed during a write frame, so a check on the host pins
themselves could not judge it. With `cs: ui_in[0]`, `sck: ui_in[1]`, `miso: uo_out[5]`, mode 0, a read of COUNT words is a frame of the bytes FF, then FF, high, low for
each word: HMISO is 1 during command and dummy bits. HMISO changes 4 cycles after the falling edge, so `min_setup_cycles` is 4 and `min_hold_cycles` 8.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import yaml

RESET_CYCLES = 10
HALF = 8  # the shortest that section 7 allows, for the levels of HSCK and for the pauses of HCS_N
TAP_CS, TAP_SCK, CS, SCK, MOSI = 0, 1, 4, 5, 6
REST = 0b1101_1101  # HCS_N and the free inputs are 1, HSCK and its copy are 0
PPTR, PDATA, RUN, ENTRY, TX = 0x04, 0x05, 0x01, 0x14, 0x18


class Host:
    """Turns the script into levels: `levels` maps a cycle to {bit of ui_in: level}. `edges` has, for each frame, the cycle of the last rising edge of each word."""

    def __init__(self, script: str, root: Path, program: str | None, tap: bool = False):
        self.root, self.program, self.tap = root, program, tap
        self.at = 8
        self.low, self.rest = HALF, 0
        self.levels: dict[int, dict[int, int]] = {}
        self.edges: list[list[int]] = []
        for command in filter(None, (part.split() for part in script.split(";"))):
            name, arguments = command[0], command[1:]
            if name == "load":
                self.load(arguments)
            elif name == "start":
                threads = self.certificate(program)["threads"]
                for item in threads:
                    self.write(ENTRY + item["thread"], [item["entry"]])
                self.write(RUN, [sum(1 << thread for thread in {item["thread"] for item in threads})])
            else:
                numbers = [int(a, 0) for a in arguments]
                if name == "write" and len(numbers) > 1:
                    self.write(numbers[0], numbers[1:])
                elif name == "tx" and len(numbers) > 1:
                    self.write(TX + numbers[0], numbers[1:])
                elif name == "read" and len(numbers) == 2:
                    self.read(*numbers)
                elif name == "cut" and len(numbers) == 3 and 0 < numbers[0] < 24:
                    self.frame([((numbers[1] << 16 | numbers[2]) >> 24 - numbers[0], numbers[0])], False)
                elif name == "low" and len(numbers) == 1 and numbers[0] >= HALF:
                    self.low = numbers[0]
                elif name == "rest" and len(numbers) == 1 and numbers[0] >= 0:
                    self.rest = numbers[0]
                elif name == "wait" and len(numbers) == 1:
                    self.at += numbers[0]
                elif name == "at" and len(numbers) == 1 and numbers[0] >= self.at:
                    self.at = numbers[0]
                else:
                    raise ValueError(f"host script: cannot do {' '.join(command)!r} in cycle {self.at}")

    def certificate(self, file: str) -> dict:
        path = (self.root / file).with_suffix(".cert.json")
        return json.loads(path.read_text()) if path.is_file() else {"base": 0, "threads": []}

    def load(self, arguments: list[str]) -> None:
        files = [a for a in arguments if not a.startswith("@")] or [self.program]
        bases = [int(a[1:], 0) for a in arguments if a.startswith("@")] or [self.certificate(files[0])["base"]]
        self.write(PPTR, bases[:1])
        self.write(PDATA, [int(line, 16) for line in (self.root / files[0]).read_text().split()])

    def write(self, register: int, words: list[int]) -> None:
        self.frame([(register, 8), *((word, 16) for word in words)], False, self.rest)

    def read(self, register: int, count: int) -> None:
        self.frame([(0x80 | register, 8), *[(0, 24)] * count], self.tap)

    def level(self, cycle: int, bit: int, value: int) -> None:
        self.levels.setdefault(cycle, {})[bit] = value

    def frame(self, parts: list[tuple[int, int]], tap: bool, rest: int = 0) -> None:
        def both(bit: int, copy: int, value: int) -> None:
            self.level(self.at, bit, value)
            if tap:
                self.level(self.at, copy, value)

        both(CS, TAP_CS, 0)
        ends = []
        for n, (value, count) in enumerate(parts):
            self.at += rest * (n == 1)
            for i in reversed(range(count)):
                self.level(self.at, MOSI, value >> i & 1)  # with the falling edge, or with HCS_N
                self.at += self.low
                both(SCK, TAP_SCK, 1)
                rise = self.at
                self.at += HALF
                both(SCK, TAP_SCK, 0)
            ends.append(rise)
        self.edges.append(ends[1:])
        self.at += HALF
        both(CS, TAP_CS, 1)
        self.at += HALF


def host_of(scenario: dict, root: Path) -> Host:
    options = scenario.get("plusargs") or {}
    host = Host(options.get("host", "load; start"), root, scenario.get("program"), bool(options.get("tap")))
    if host.at + 3 > scenario["max_cycles"]:
        raise ValueError(f"the host needs {host.at + 3} cycles, max_cycles is {scenario['max_cycles']}")
    return host


try:
    import cocotb
    from cocotb.clock import Clock
    from cocotb.triggers import ClockCycles, ReadWrite, Timer
except ImportError:  # `Host` is also useful without a simulator
    cocotb = None

if cocotb:

    @cocotb.test()
    async def loader(dut) -> None:
        scenario = yaml.safe_load(Path(os.environ["MODUS_SCENARIO"]).read_text())
        host = host_of(scenario, Path(os.environ["MODUS_ROOT"]))
        period_ps = 2 * round(1e12 / int(os.environ["MODUS_CLOCK_HZ"]) / 2)

        dut.rst_n.value = 0
        cocotb.start_soon(Clock(dut.clk, period_ps, unit="ps").start())
        await ClockCycles(dut.clk, 1)  # tb.v sets the inputs at time 0
        dut.ui_in.value = REST
        if scenario.get("peers"):
            from oracle import peers

            await peers.start(dut, scenario["peers"])
        await ClockCycles(dut.clk, RESET_CYCLES)
        dut.rst_n.value = 1
        cocotb.start_soon(_play(dut, host.levels))
        # Half a cycle more, so that the last cycle is complete in the dump.
        await Timer(scenario["max_cycles"] * period_ps + period_ps // 2, unit="ps")

    async def _play(dut, levels: dict[int, dict[int, int]]) -> None:
        settle = 1 if cocotb.SIM_NAME.lower().startswith("verilator") else 2
        now = -2  # rst_n rises in this cycle: cycle 0 of the architecture is two later
        for cycle in sorted(levels):
            await ClockCycles(dut.clk, cycle - now)
            now = cycle
            # A peer changes its own bits of ui_in right after the same edge. Let that settle first, or one of the two changes would be lost.
            # Icarus shows a written value only in the second of these phases; in Verilator the second one is no longer at the clock edge.
            for _ in range(settle):
                await ReadWrite()
            value = int(dut.ui_in.value)
            for bit, level in levels[cycle].items():
                value = value & ~(1 << bit) | level << bit
            dut.ui_in.value = value
