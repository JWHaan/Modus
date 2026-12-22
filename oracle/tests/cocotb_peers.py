"""Runs inside the simulator: plays the design's side of a bus against the peers. Judges nothing."""
import json
import os
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

from oracle import peers

CASE = json.loads(Path(os.environ["PEER_CASE"]).read_text())
SCL, SDA = 2, 3


async def begin(dut):
    dut.rst_n.value = 0
    cocotb.start_soon(Clock(dut.clk, 16_666, unit="ps").start())
    if "ui_in" in CASE:
        dut.ui_in.value = CASE["ui_in"]
    await peers.start(dut, CASE["peers"])
    await ClockCycles(dut.clk, 4)
    dut.rst_n.value = 1


@cocotb.test()
async def play(dut):
    """Open loop: output levels per cycle, as {signal: [vector per cycle]}."""
    dut.uio_oe.value = CASE["uio_oe"][0]
    dut.uio_out.value = CASE["uio_out"][0]
    await begin(dut)
    for oe, out in zip(CASE["uio_oe"], CASE["uio_out"]):
        await RisingEdge(dut.clk)
        dut.uio_oe.value, dut.uio_out.value = oe, out
    await ClockCycles(dut.clk, CASE["tail"])


@cocotb.test()
async def i2c_controller(dut):
    """Closed loop fast-mode controller at 60 MHz that waits for a stretched SCL.

    Its times are those of EXACT in test_peers.py. Seeing the level of SCL or SDA takes one cycle.
    """
    low, high = 78, 72
    pulled = {SCL: False, SDA: False}

    async def wait(cycles):
        for _ in range(cycles):
            await RisingEdge(dut.clk)

    def line(pin, level):
        pulled[pin] = level == 0
        dut.uio_oe.value = sum(1 << p for p, down in pulled.items() if down)

    async def level(pin):
        await FallingEdge(dut.clk)
        value = str(dut.pad.value)[7 - pin]
        await RisingEdge(dut.clk)
        return int(value)

    async def clock(bit):
        line(SCL, 0)
        await wait(low // 2)
        line(SDA, bit)
        await wait(low - low // 2)
        line(SCL, 1)
        while not await level(SCL):
            pass
        await wait(high // 2 - 1)
        got = await level(SDA)
        await wait(high - high // 2 - 1)
        return got

    async def edge(before, after):
        line(SCL, 0)
        await wait(low // 2)
        line(SDA, before)
        await wait(low - low // 2)
        line(SCL, 1)
        while not await level(SCL):
            pass
        await wait(high - 1)
        line(SDA, after)
        await wait(low if after else high)

    await begin(dut)
    await wait(20)
    started = False
    for t in CASE["transactions"]:
        if not started:
            line(SDA, 0)
            await wait(high)
        for bit in f"{t['address']:07b}{int(t['rw'] == 'read')}":
            await clock(int(bit))
        acked = await clock(1) == 0
        for i, byte in enumerate(t["data"]):
            if not acked:
                break
            if t["rw"] == "read":
                for _ in range(8):
                    await clock(1)
                await clock(0 if i < len(t["data"]) - 1 else 1)
            else:
                for bit in f"{byte:08b}":
                    await clock(int(bit))
                acked = await clock(1) == 0
        started = t["end"] == "restart"
        await edge(*((1, 0) if started else (0, 1)))
    await wait(200)
