"""The passive test bench runs for all of max_cycles, however long the design is silent."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from factory.gates import run_gates
from factory.result import FAIL, PASS
from factory.tests.test_gates import QUIET_BIDIR, design
from oracle.trace import PinTrace

# uo_out[0] sends 0x00 at 6250 clocks per bit (9600 baud): 56,250 clocks without a change.
# uo_out[1] sends 0xFF at 100 clocks per bit, and once more after 50,000 clocks of silence.
SLOW_AND_REPEATING = QUIET_BIDIR + """
reg [16:0] t; reg slow, fast;
always @(posedge clk)
  if (!rst_n) begin t <= 17'd0; slow <= 1'b1; fast <= 1'b1; end
  else begin
    if (t != 17'h1FFFF) t <= t + 17'd1;
    slow <= t < 17'd100 || t >= 17'd56350;
    fast <= !(t >= 17'd100 && t < 17'd200) && !(t >= 17'd51000 && t < 17'd51100);
  end
assign uo_out = {6'd0, fast, slow}; wire _ui = &{ui_in, 1'b0};
"""


@pytest.mark.parametrize("pin, cycles_per_bit, data, max_cycles, code", [
    (0, 6250, [0x00], 65_000, None), (0, 6250, [0x01], 65_000, "UART_DATA"),
    (1, 100, [0xFF], 50_000, None), (1, 100, [0xFF], 60_000, "UART_EXTRA_DATA"),
])  # fmt: skip
def test_silence_does_not_end_the_simulation(
    tmp_path: Path, pin: int, cycles_per_bit: int, data: list[int], max_cycles: int, code: str | None
) -> None:
    ctx = design(tmp_path, SLOW_AND_REPEATING)
    (tmp_path / "s.yaml").write_text(json.dumps({
        "name": "s", "testbench": "factory.fixtures.tb.passive", "max_cycles": max_cycles,
        "checks": [{"id": "a", "protocol": "uart", "pins": {"data": f"uo_out[{pin}]"}, "expect": {"bytes": data},
                    "config": {"cycles_per_bit": cycles_per_bit, "idle_cycles": [101]}}],
    }))  # fmt: skip
    ctx.options = {"scenarios": [str(tmp_path / "s.yaml")]}
    (result,) = run_gates(["sim"], ctx)
    assert (result.status, [f.code for f in result.findings]) == (FAIL if code else PASS, [code] if code else [])
    trace = PinTrace.from_vcd(ctx.out / "sim" / "icarus" / "run0" / "dump.vcd")
    assert trace.levels("rst_n").count("1") == max_cycles


# The host link of a chip on ui_in[6:4], which no peer drives, and a line that a peer drives on ui_in[3].
SEES_INPUTS = QUIET_BIDIR + """
reg [7:0] seen;
always @(posedge clk) if (!rst_n) seen <= 8'd0; else seen <= ui_in;
assign uo_out = seen;
"""


def test_a_peer_leaves_the_other_input_pins_defined(tmp_path: Path) -> None:
    """At time 0 all of ui_in is x. A peer that starts then must not keep seven bits undefined for the whole run."""
    ctx = design(tmp_path, SEES_INPUTS)
    (tmp_path / "s.yaml").write_text(json.dumps({
        "name": "s", "testbench": "factory.fixtures.tb.passive", "max_cycles": 1300,
        "peers": [{"kind": "uart_sender", "pins": {"data": "ui_in[3]"}, "config": {"cycles_per_bit": 100, "bytes": [0x55]}}],
        "checks": [{"id": "others", "protocol": "quiet", "pins": {"all": [f"uo_out[{n}]" for n in range(8) if n != 3]},
                    "config": {"level": 0}}],
    }))  # fmt: skip
    ctx.options = {"scenarios": [str(tmp_path / "s.yaml")]}
    (result,) = run_gates(["sim"], ctx)
    assert (result.status, result.findings) == (PASS, [])
    trace = PinTrace.from_vcd(ctx.out / "sim" / "icarus" / "run0" / "dump.vcd")
    assert {trace.level("ui_in[3]", c) for c in range(trace.n_cycles - 1200, trace.n_cycles)} == {"0", "1"}
