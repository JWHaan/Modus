"""The host of the W13 scenarios: test.programs.w12_host with two more commands for `plusargs: {host: "..."}`:

    speed N          before `load`: each `LDW ... in` of the program is loaded with its value divided by N. This is an error unless N divides it
    load FILE @A     as in test.tb.loader; `load` alone loads `program` at the base of its certificate, with the changed values

It drives pins at cycles that are fixed before the simulation begins, and ends after `max_cycles` on any design. It judges nothing.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))  # last, so that nothing in the root can hide a module of the tools
from test.programs.w12_host import ProgramHost, ranged  # noqa: E402
from test.tb.loader import REST, RESET_CYCLES, Host  # noqa: E402


class SurpriseHost(ProgramHost):
    def __init__(self, script: str, root: Path, program: str, tap: bool = False) -> None:
        self.speed = 1
        rest = []
        for part in filter(None, (p.split() for p in script.split(";"))):
            if part[0] == "speed":
                self.speed = int(part[1])
            else:
                rest.append(" ".join(part))
        super().__init__("; ".join(rest), root, program, tap)

    def load(self, arguments: list[str]) -> None:
        if arguments:
            Host.load(self, arguments)
            return
        if self.speed != 1:
            self.changes = [self._divided]
            for patch in ranged(self.certificate(self.program)).values():
                if patch["value"] % self.speed:
                    raise ValueError(f"the LDW at address {patch['address']} holds {patch['value']}, no multiple of {self.speed}")
        super().load(arguments)

    def _divided(self, value: int) -> int:
        return value // self.speed


def host_of(scenario: dict, root: Path) -> SurpriseHost:
    options = scenario["plusargs"]
    host = SurpriseHost(options["host"], root, scenario["program"], bool(options.get("tap")))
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


async def play(dut) -> None:
    from oracle import peers
    from test.tb.loader import _play

    scenario = yaml.safe_load(Path(os.environ["MODUS_SCENARIO"]).read_text())
    host = host_of(scenario, Path(os.environ["MODUS_ROOT"]))
    period_ps = 2 * round(1e12 / int(os.environ["MODUS_CLOCK_HZ"]) / 2)
    dut.rst_n.value = 0
    cocotb.start_soon(Clock(dut.clk, period_ps, unit="ps").start())
    await ClockCycles(dut.clk, 1)  # tb.v sets the inputs at time 0
    dut.ui_in.value = REST
    if scenario.get("peers"):
        await peers.start(dut, scenario["peers"])
    await ClockCycles(dut.clk, RESET_CYCLES)
    dut.rst_n.value = 1
    cocotb.start_soon(_play(dut, host.levels))
    # Half a cycle more, so that the last cycle is complete in the dump.
    await Timer(scenario["max_cycles"] * period_ps + period_ps // 2, unit="ps")


if cocotb:
    @cocotb.test()
    async def w13_host(dut) -> None:
        await play(dut)
