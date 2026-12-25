"""The host of the W12 scenarios: test.tb.loader with commands that find their addresses in the certificate of the program.

A scenario is fixed text, but where a program keeps its entries and its rates is the builder's choice. More commands for `plusargs: {host: "..."}`:

    entry T K        ENTRY of thread T := the K-th entry (from 0) of thread T in the certificate of `program`
    rate OLD NEW     before `load`: each `LDW ... in` whose value is k * OLD / 2 (rounded down, k = 1 to 24) is loaded with k * NEW / 2 instead
    patch OLD NEW    before `load`: each `LDW ... in` whose value is OLD is loaded with NEW instead
    line C LEVEL     ui_in[3] has this level from cycle C on
    frame C BIT BYTE STOP    ui_in[3] carries a start bit from cycle C on, 8 bits, LSB first, and the level STOP, for BIT cycles each; then it is 1

Like the loader it only drives pins, at cycles that are fixed before the simulation begins, and ends after `max_cycles` on any design. It judges nothing. If there is no
certificate yet, there is nothing to patch and each entry is 0.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))  # last, so that nothing in the root can hide a module of the tools
from test.tb.loader import PDATA, PPTR, REST, RESET_CYCLES, Host  # noqa: E402

RX_BIT = 3  # ui_in[3]: UART receive, spec/architecture.md section 6


def scaled(value: int, old: int, new: int) -> int | None:
    """The value for the rate `new` of an LDW that holds k half units of the rate `old`; None if it holds no such number."""
    return next((k * new // 2 for k in range(1, 25) if k * old // 2 == value), None)


def ranged(certificate: dict) -> dict[int, dict]:
    """The LDW that the host may change, by address: spec/isa.md section 7.6, `low` and `high` differ from each other."""
    return {p["address"]: p for t in certificate["threads"] for p in t["patches"] if p["low"] < p["high"]}


def patched(words: list[int], certificate: dict, change) -> list[int]:
    """The program with `change(value)` in each ranged LDW: the low byte in its first word, the high byte in its second. None leaves it alone."""
    words = list(words)
    for address, patch in ranged(certificate).items():
        value = change(patch["value"])
        if value is not None:
            at = address - certificate["base"]
            words[at] = words[at] & 0xFF00 | value & 0xFF
            words[at + 1] = words[at + 1] & 0xFF00 | value >> 8
    return words


class ProgramHost(Host):
    def __init__(self, script: str, root: Path, program: str, tap: bool = False):
        self.root, changes, commands, line = root, [], [], {}
        for part in filter(None, (p.split() for p in script.split(";"))):
            name, n = part[0], part[1:]
            if name == "entry":
                entries = [t["entry"] for t in self.certificate(program)["threads"] if t["thread"] == int(n[0])]
                commands.append(f"write {0x14 + int(n[0])} {entries[int(n[1])] if int(n[1]) < len(entries) else 0}")
            elif name == "rate":
                changes.append(lambda v, old=int(n[0]), new=int(n[1]): scaled(v, old, new))
            elif name == "patch":
                changes.append(lambda v, old=int(n[0]), new=int(n[1]): new if v == old else None)
            elif name == "line":
                line[int(n[0])] = int(n[1])
            elif name == "frame":
                at, bit, byte, stop = (int(x, 0) for x in n)
                for k, level in enumerate([0, *(byte >> i & 1 for i in range(8)), stop, 1]):
                    line[at + k * bit] = level
            else:
                commands.append(" ".join(part))
        self.changes = changes
        super().__init__("; ".join(commands), root, program, tap)
        for cycle, level in line.items():
            self.level(cycle, RX_BIT, level)

    def load(self, arguments: list[str]) -> None:
        certificate = self.certificate(self.program)
        words = [int(line, 16) for line in (self.root / self.program).read_text().split()]
        change = lambda value: next((new for c in self.changes if (new := c(value)) is not None), None)  # noqa: E731
        self.write(PPTR, [certificate["base"]])
        self.write(PDATA, patched(words, certificate, change))


def host_of(scenario: dict, root: Path) -> ProgramHost:
    options = scenario["plusargs"]
    host = ProgramHost(options["host"], root, scenario["program"], bool(options.get("tap")))
    last = max(host.at, *host.levels) + 3
    if last > scenario["max_cycles"]:
        raise ValueError(f"the host needs {last} cycles, max_cycles is {scenario['max_cycles']}")
    return host


try:
    import cocotb
    from cocotb.clock import Clock
    from cocotb.triggers import ClockCycles, Timer
except ImportError:  # the tests use this file without a simulator
    cocotb = None

if cocotb:
    from test.tb.loader import _play

    @cocotb.test()
    async def w12_host(dut) -> None:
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
