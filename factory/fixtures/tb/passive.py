"""A test bench that only gives clock and reset, starts the peers, and waits for silence.

It judges nothing: the waveform goes to the oracle. The `sim` gate passes the scenario by path in
MODUS_SCENARIO and the clock in MODUS_CLOCK_HZ.
"""
from __future__ import annotations

import os
from pathlib import Path

import cocotb
import yaml
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, First, Timer, ValueChange

RESET_CYCLES = 10
# Longer than the longest single deadline of the architecture (32,767 cycles), so that a design that
# is only waiting is not taken for one that has finished.
QUIET_CYCLES = 40_000


@cocotb.test()
async def passive(dut) -> None:
    scenario = yaml.safe_load(Path(os.environ["MODUS_SCENARIO"]).read_text())
    if scenario.get("program"):
        raise ValueError(
            "this test bench cannot load a program. The verifier of package W7 must provide a cocotb module"
            " below test/ that sends the .hex file through the pins of the host loader and then waits as this"
            " one does; the scenario names it in `testbench`"
        )
    period_ps = 2 * round(1e12 / int(os.environ["MODUS_CLOCK_HZ"]) / 2)

    dut.rst_n.value = 0
    cocotb.start_soon(Clock(dut.clk, period_ps, unit="ps").start())
    if scenario.get("peers"):
        from oracle import peers

        await peers.start(dut, scenario["peers"])
    await ClockCycles(dut.clk, RESET_CYCLES)
    dut.rst_n.value = 1

    end = cocotb.utils.get_sim_time("ps") + scenario["max_cycles"] * period_ps
    pins = [ValueChange(s) for s in (dut.uo_out, dut.uio_out, dut.uio_oe, dut.pad, dut.ui_in)]
    while (left := end - cocotb.utils.get_sim_time("ps")) > 0:
        silence = Timer(min(QUIET_CYCLES * period_ps, left), unit="ps")
        if await First(silence, *pins) is silence:
            break
