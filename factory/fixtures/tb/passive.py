"""A test bench that only gives clock and reset, starts the peers, and waits `max_cycles` cycles.

It never stops early: a design that is silent may still be waiting, or send more than it should. The
oracle refuses a dump that is shorter. It judges nothing: the waveform goes to the oracle. The `sim`
gate passes the scenario by path in MODUS_SCENARIO and the clock in MODUS_CLOCK_HZ.
"""
from __future__ import annotations

import os
from pathlib import Path

import cocotb
import yaml
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Timer

RESET_CYCLES = 10


@cocotb.test()
async def passive(dut) -> None:
    scenario = yaml.safe_load(Path(os.environ["MODUS_SCENARIO"]).read_text())
    if scenario.get("program"):
        raise ValueError(
            "this test bench cannot load a program. The verifier of package W7 must provide a cocotb module"
            " below test/ that sends the .hex file through the pins of the host loader and then waits all of"
            " max_cycles as this one does; the scenario names it in `testbench`"
        )
    period_ps = 2 * round(1e12 / int(os.environ["MODUS_CLOCK_HZ"]) / 2)

    dut.rst_n.value = 0
    cocotb.start_soon(Clock(dut.clk, period_ps, unit="ps").start())
    if scenario.get("peers"):
        from oracle import peers

        await ClockCycles(dut.clk, 1)  # tb.v sets the inputs at time 0, and a peer keeps the bits that are not its own
        await peers.start(dut, scenario["peers"])
    await ClockCycles(dut.clk, RESET_CYCLES)
    dut.rst_n.value = 1
    # Half a cycle more, so that the last cycle is complete in the dump.
    await Timer(scenario["max_cycles"] * period_ps + period_ps // 2, unit="ps")
