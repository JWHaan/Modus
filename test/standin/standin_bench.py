"""Runs the stand-in inside a simulator, in the place of the chip, under the bench of the scenarios (test_standin.py)."""
import os
from pathlib import Path

import cocotb
import yaml
from cocotb.triggers import FallingEdge, RisingEdge

from test.standin.standin import Chip
from test.surprise.w13_host import host_of, play


async def chip(dut, scenario) -> None:
    dut.uo_out.value = 0xFF
    one = Chip(Path(scenario["program"]).stem, host_of(scenario, Path(os.environ["MODUS_ROOT"])).speed)
    await FallingEdge(dut.clk)
    while str(dut.rst_n.value) != "1":
        await FallingEdge(dut.clk)
    n = 0
    old = None
    while True:
        ui, pad = (int(v.value) for v in (dut.ui_in, dut.pad))
        new = tuple(sum(b << k for k, b in enumerate(bits)) for bits in one.step(n, [ui >> k & 1 for k in range(8)], [pad >> k & 1 for k in range(8)]))
        await RisingEdge(dut.clk)
        if new != old:
            old = new
            dut.uo_out.value, dut.uio_out.value, dut.uio_oe.value = new
        n += 1
        await FallingEdge(dut.clk)


@cocotb.test()
async def standin(dut) -> None:
    scenario = yaml.safe_load(Path(os.environ["MODUS_SCENARIO"]).read_text())
    cocotb.start_soon(chip(dut, scenario))
    await play(dut)
