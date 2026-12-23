# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0
"""Smoke test for any chip, on its RTL and on its gate-level netlist: no output is undefined after reset.

What the chip does is not tested here. The factory's `sim` gate judges that, with test/scenarios/.
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

RESET_CYCLES = 10
CYCLES = 1000


@cocotb.test()
async def outputs_are_defined_after_reset(dut):
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    # Far slower than the chip, so that no cell delay matters: timing is for the layout tools to judge.
    cocotb.start_soon(Clock(dut.clk, 10, unit="us").start())
    await ClockCycles(dut.clk, RESET_CYCLES)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1

    for cycle in range(CYCLES):
        for output in (dut.uo_out, dut.uio_out, dut.uio_oe):
            value = output.value
            assert value.is_resolvable, f"{output._name} is {value}, {cycle} cycles after reset"
        await FallingEdge(dut.clk)
