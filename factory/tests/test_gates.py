"""The gates against small inputs: verdicts, codes, and above all that nothing fails open.

The larger good and bad designs are in factory/fixtures/calibration.yaml.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from factory import calibrate, env, gates
from factory.gates import Context, acceptance, claims, common, flow, mutation, run_gates, sim, spec
from factory.gates.common import GateError, Report
from factory.result import ERROR, FAIL, PASS, GateResult

FIXTURES = env.REPO / "factory" / "fixtures"
SERIAL = FIXTURES / "designs" / "serial_player"
MACRO = "RM_IHPSG13_1P_256x16_c2_bm_bist"


@pytest.fixture
def serial(tmp_path: Path) -> Context:
    root = tmp_path / "root"
    shutil.copytree(SERIAL, root)
    return Context(root, tmp_path / "out", env.policy(), None, {"scenarios": ["scenarios/full.yaml"]})


def gate(name: str, ctx: Context) -> tuple[str, list[str]]:
    (result,) = run_gates([name], ctx)
    return result.status, [f.code for f in result.findings]


def design(tmp_path: Path, body: str, ports: str | None = None) -> Context:
    """A one-file project around `body`, the inside of a Tiny Tapeout top module."""
    root = tmp_path / "root"
    (root / "src").mkdir(parents=True, exist_ok=True)
    ports = ports or (
        "input wire [7:0] ui_in, output wire [7:0] uo_out, input wire [7:0] uio_in, output wire [7:0] uio_out,"
        " output wire [7:0] uio_oe, input wire ena, input wire clk, input wire rst_n"
    )
    (root / "src" / "top.v").write_text(f"`default_nettype none\nmodule tt_um_x ({ports});\n{body}\nendmodule\n")
    (root / "info.yaml").write_text(
        "project:\n  top_module: tt_um_x\n  source_files: [top.v]\n  tiles: 8x4\n  clock_hz: 60000000\n"
    )
    return Context(root, tmp_path / "out", env.policy())


QUIET_BIDIR = "assign uio_out = 8'd0; assign uio_oe = 8'd0; wire _unused = &{ena, uio_in, 1'b0};\n"


# --- run_gates --------------------------------------------------------------------------------------


def test_unknown_gate_and_crash_are_errors(serial: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(ctx: Context) -> GateResult:
        raise RuntimeError("boom")

    monkeypatch.setitem(gates.REGISTRY, "lint", explode)
    monkeypatch.setitem(gates.REGISTRY, "spec", lambda ctx: None)
    results = run_gates(["nonsense", "lint", "spec"], serial, fail_fast=False)
    assert [(r.status, r.findings[0].code) for r in results] == [
        (ERROR, "GATE_UNKNOWN"), (ERROR, "GATE_CRASH"), (ERROR, "GATE_CRASH")
    ]  # fmt: skip
    assert [r["status"] for r in json.loads((serial.out / "results.json").read_text())] == [ERROR] * 3
    assert ET.parse(serial.out / "results.xml").getroot().get("errors") == "3"


def test_fail_fast_stops(serial: Context) -> None:
    (serial.root / "src" / "top.v").write_text("module x; initial; endmodule")
    assert [r.status for r in run_gates(["hygiene", "lint"], serial)] == [FAIL]


@pytest.mark.parametrize("name", ["lint", "structure", "budget", "sim", "mutation"])
def test_missing_tool_is_an_error(serial: Context, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setattr(env, "tool", lambda tool: (_ for _ in ()).throw(env.ToolError(f"{tool} is not installed")))
    monkeypatch.setattr(env, "PYTHON", Path("/nonexistent/python"))
    assert gate(name, serial)[0] == ERROR


@pytest.mark.parametrize("name", ["lint", "structure", "budget", "sim", "formal"])
def test_empty_project_never_passes(tmp_path: Path, name: str) -> None:
    (tmp_path / "root").mkdir()
    assert gate(name, Context(tmp_path / "root", tmp_path / "out", env.policy()))[0] != PASS


def test_timeout_is_an_error(serial: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(env, "run", lambda *a, **k: env.Proc(-9, "", timed_out=True))
    for name in ("lint", "structure", "budget", "sim", "mutation"):
        assert gate(name, serial)[0] == ERROR, name


def test_silent_tools_do_not_pass(serial: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exit code 0 and no output is what a stubbed tool looks like."""
    monkeypatch.setattr(env, "run", lambda *a, **k: env.Proc(0, ""))
    for name in ("lint", "structure", "budget", "sim", "mutation"):
        assert gate(name, serial)[0] == ERROR, name


# --- lint, structure, budget ------------------------------------------------------------------------


def test_lint_takes_messages_from_each_tool(tmp_path: Path) -> None:
    ctx = design(tmp_path, QUIET_BIDIR + "reg [7:0] q; always @(posedge clk) q <= ui_in; assign uo_out = q;")
    assert gate("lint", ctx) == (FAIL, ["VERILATOR_UNUSEDSIGNAL"])  # rst_n
    ctx = design(tmp_path, "assign uo_out = ")
    status, codes = gate("lint", ctx)
    assert status == FAIL and {"VERILATOR_ERROR", "ICARUS_MESSAGE", "YOSYS_ERROR"} <= set(codes)


def test_lint_accepts_a_timescale(tmp_path: Path) -> None:
    """Neither the declaration of a macro nor a header above the directive has one. That changes nothing here."""
    ctx = design(tmp_path, MEMORY.replace("16'hFFFF", "ALL"))
    top = ctx.root / "src" / "top.v"
    top.write_text('`include "defs.vh"\n`timescale 1ns / 1ps\n' + top.read_text())
    (ctx.root / "src" / "defs.vh").write_text("localparam [15:0] ALL = 16'hFFFF;\n")
    assert [(r.gate, r.findings) for r in run_gates(["hygiene", "lint"], ctx) if not r.ok] == []


SYNCHRONISER = """reg meta, ready; reg [7:0] q; assign uo_out = q;
  always @(posedge clk or negedge rst_n) if (!rst_n) {ready, meta} <= 2'b00; else {ready, meta} <= {meta, 1'b1};
  always @(posedge clk or negedge ready) if (!ready) q <= 8'd0; else q <= ui_in;"""


def test_lint_explains_the_reset_synchroniser(tmp_path: Path) -> None:
    ctx = design(tmp_path, QUIET_BIDIR + SYNCHRONISER)
    assert [(r.gate, r.findings) for r in run_gates(["hygiene", "lint", "structure"], ctx) if not r.ok] == []
    chain = SYNCHRONISER.replace("reg meta, ready;", "reg [1:0] c;").replace("{ready, meta}", "c").replace("{meta, 1", "{c[0], 1")
    ctx = design(tmp_path, QUIET_BIDIR + chain.replace("negedge ready", "negedge c[1]").replace("!ready", "!c[1]"))
    (result,) = run_gates(["lint"], ctx)
    assert [f.code for f in result.findings] == ["VERILATOR_SYNCASYNCNET"]
    assert "two registers" in result.findings[0].message


def test_icarus_message_alone_blocks(serial: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    from factory.gates import lint

    monkeypatch.setattr(lint, "_verilator", lambda *a: [])
    (serial.root / "src" / "top.v").write_text(
        (serial.root / "src" / "top.v").read_text().replace(".rst_n(rst_n),", "")
    )
    status, codes = gate("lint", serial)
    assert status == FAIL and codes[0] == "ICARUS_MESSAGE"


@pytest.mark.parametrize("body, code", [
    ("reg [7:0] q; always @(posedge clk) q <= rst_n ? ui_in : 8'd0; assign uo_out = q;", None),
    ("reg [7:0] q; always @(posedge clk or negedge rst_n) if (!rst_n) q <= 8'd0; else q <= ui_in; assign uo_out = q;", None),
    ("assign uo_out = 8'hA5;", None),
    ("assign uo_out = ui_in;", "OUTPUT_COMBINATIONAL"),
    ("reg [7:0] q; always @(posedge clk) q <= ui_in; assign uo_out = ~q;", "OUTPUT_COMBINATIONAL"),
    ("reg [7:0] q; always @(negedge clk) q <= ui_in; assign uo_out = q;", "OUTPUT_CLOCK"),
    ("reg [7:0] q; always @(posedge ui_in[0]) q <= ui_in; assign uo_out = q;", "OUTPUT_CLOCK"),
    ("reg [7:0] q; always @(posedge clk or posedge ui_in[1]) if (ui_in[1]) q <= 8'd0; else q <= ui_in; assign uo_out = q;", "OUTPUT_ASYNC"),
    ("reg [7:0] q; always @* if (ena) q = ui_in; assign uo_out = q;", "LATCH"),
    ("assign uo_out[6:0] = 7'd0;", "NO_DRIVER"),
    ("(* init = 1 *) reg q; always @(posedge clk) q <= ui_in[0]; assign uo_out = {7'd0, q};", "INITIAL_VALUE"),
])  # fmt: skip
def test_structure(tmp_path: Path, body: str, code: str | None) -> None:
    status, codes = gate("structure", design(tmp_path, QUIET_BIDIR + body))
    assert (status, code in codes) == ((FAIL, True) if code else (PASS, False)), codes


def test_structure_ports(tmp_path: Path) -> None:
    ctx = design(tmp_path, "assign uo_out = 4'd0;", ports="output wire [3:0] uo_out, input wire clk")
    status, codes = gate("structure", ctx)
    assert status == FAIL and codes.count("TOP_PORTS") == 7


MEMORY = f"""reg [15:0] q; wire [15:0] d;
  {MACRO} sram (
    .A_CLK(clk), .A_MEN(1'b1), .A_WEN(ui_in[7]), .A_REN(~ui_in[7]), .A_ADDR({{2'd0, ui_in[5:0]}}),
    .A_DIN({{8'd0, uio_in}}), .A_DLY(1'b1), .A_DOUT(d), .A_BM(16'hFFFF), .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0),
    .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0), .A_BIST_ADDR(8'd0), .A_BIST_DIN(16'd0),
    .A_BIST_BM(16'd0));
  always @(posedge clk) if (!rst_n) q <= 16'd0; else q <= d;
  assign uo_out = q[7:0]; assign uio_out = 8'd0; assign uio_oe = 8'd0;
  wire _unused = &{{ena, ui_in[6], q[15:8], 1'b0}};"""


def test_macro_takes_its_share_of_the_budget(tmp_path: Path) -> None:
    ctx = design(tmp_path, MEMORY)
    ctx.policy["chip"].update(max_cells=32000, die_area_um2=1_000_000, macros={MACRO: {"area_um2": 25_000}})
    lint, structure, budget = run_gates(["lint", "structure", "budget"], ctx)
    assert lint.ok and structure.ok and budget.ok, budget.findings
    assert budget.metrics["macros"] == 1
    assert budget.metrics["max_cells"] == 31200
    # A stub of the candidate is ignored in favour of the trusted one.
    declaration = re.sub(r"/\*.*?\*/|//.*", "", common.macro_file("stub", MACRO).read_text())
    (ctx.root / "src" / "ram.v").write_text(declaration)
    info = ctx.root / "info.yaml"
    info.write_text(info.read_text().replace("[top.v]", "[top.v, ram.v]"))
    assert [r.status for r in run_gates(["hygiene", "lint", "structure", "budget"], ctx)] == [PASS] * 4


# A chip in which nothing reaches a pin yet: the memory and the only block hang on constants and `_unused`.
UNCONNECTED = f"""wire [7:0] y; wire [15:0] d; reg meta, ready;
  always @(posedge clk or negedge rst_n) if (!rst_n) meta <= 1'b0; else meta <= 1'b1;
  always @(posedge clk or negedge rst_n) if (!rst_n) ready <= 1'b0; else ready <= meta;
  block u_block (.clk(clk), .rst_n(ready), .go(1'b0), .x(d[7:0]), .y(y));
  {MACRO} sram (
    .A_CLK(clk), .A_MEN(1'b1), .A_WEN(1'b0), .A_REN(1'b1), .A_ADDR(y), .A_DIN(16'd0), .A_DLY(1'b1), .A_DOUT(d),
    .A_BM(16'hFFFF), .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0),
    .A_BIST_ADDR(8'd0), .A_BIST_DIN(16'd0), .A_BIST_BM(16'd0));
  assign uo_out = 8'd0; assign uio_out = 8'd0; assign uio_oe = 8'd0;
  wire _unused = &{{ena, ui_in, uio_in, d[15:8], 1'b0}};
endmodule
module block (input wire clk, input wire rst_n, input wire go, input wire [7:0] x, output reg [7:0] y);
  always @(posedge clk or negedge rst_n) if (!rst_n) y <= 8'd0; else if (go) y <= y + x;"""


def test_unconnected_chip_is_empty_only_until_the_package_that_connects_it(tmp_path: Path) -> None:
    ctx = design(tmp_path, UNCONNECTED)
    for package, verdict in [
        ({"id": "W5", "landed": ["W1"]}, (PASS, [])),
        ({"id": "design", "landed": ["W5", "W6"]}, (PASS, [])),
        ({"id": "W7", "landed": ["W5", "W6"]}, (FAIL, ["EMPTY_DESIGN"])),
        ({"id": "W8", "landed": ["W5", "W6", "W7"]}, (FAIL, ["EMPTY_DESIGN"])),
        ({"id": "W6", "landed": None}, (PASS, [])),  # `./modus gate budget --package W6` without --landed
        (None, (FAIL, ["EMPTY_DESIGN"])),
    ]:
        ctx.package = package
        assert gate("budget", ctx) == verdict, package
    ctx = design(tmp_path / "bare", QUIET_BIDIR + "assign uo_out = 8'd0; wire _u = &{clk, rst_n, ui_in};")
    ctx.package = {"id": "W5", "landed": []}
    assert gate("budget", ctx) == (FAIL, ["EMPTY_DESIGN"])  # there is no block either


def test_unconnected_block_is_measured(tmp_path: Path) -> None:
    ctx = design(tmp_path, UNCONNECTED)
    ctx.package = {"id": "W5", "landed": []}
    (result,) = run_gates(["budget"], ctx)
    assert result.metrics["cells"] == 0 and result.metrics["blocks"]["block"] > 8
    ctx.policy["chip"]["max_cells"] = result.metrics["blocks"]["block"] - 1
    assert gate("budget", ctx) == (FAIL, ["OVER_BUDGET"])
    ctx = design(tmp_path / "hollow", UNCONNECTED.replace("y <= y + x", "y <= 8'd0"))
    ctx.package = {"id": "W5", "landed": []}
    assert gate("budget", ctx) == (FAIL, ["EMPTY_BLOCK"])


@pytest.mark.parametrize("find, replace, codes", [
    ("", "", []),
    ("y <= y + x", "y <= y + {x[7:1], clk}", ["CLOCK"]),
    ("else if (go)", "else if (go & clk)", ["CLOCK"]),
    ("block u_block (.clk(clk)", "block u_block (.clk(ena)", ["CLOCK"]),
    (".rst_n(ready), .go", ".rst_n(ena), .go", ["ASYNC_RESET"]),
    ("always @(posedge clk or negedge rst_n) if (!rst_n) y", "always @(negedge clk or negedge rst_n) if (!rst_n) y", ["CLOCK"]),
    ("always @(posedge clk or negedge rst_n) if (!rst_n) y", "always @(posedge x[0] or negedge rst_n) if (!rst_n) y", ["CLOCK"]),
    ("always @(posedge clk or negedge rst_n) if (!rst_n) y", "wire r = rst_n & ~x[0];\n  always @(posedge clk or negedge r) if (!r) y", ["ASYNC_RESET"]),
    (".A_DLY(1'b1)", ".A_DLY(1'b0)", ["MACRO_TIE"]),
    (".A_CLK(clk)", ".A_CLK(ena)", ["CLOCK"]),
])  # fmt: skip
def test_unconnected_registers_are_judged(tmp_path: Path, find: str, replace: str, codes: list[str]) -> None:
    """Nothing in this chip reaches a pin, so a netlist without unused cells would hold nothing to judge.
    And with `go` tied to 0 its logic disappears, so the block is also judged with open inputs."""
    assert not find or UNCONNECTED.count(find) == 1
    assert gate("structure", design(tmp_path, UNCONNECTED.replace(find, replace) if find else UNCONNECTED)) == (FAIL if codes else PASS, codes)


@pytest.mark.parametrize("find, replace, code", [
    (".A_DLY(1'b1)", ".A_DLY(1'b0)", "MACRO_TIE"),
    (".A_DLY(1'b1)", ".A_DLY(ena)", "MACRO_TIE"),
    (".A_DLY(1'b1), ", "", "MACRO_TIE"),
    (".A_BIST_EN(1'b0)", ".A_BIST_EN(1'b1)", "MACRO_TIE"),
    (".A_BIST_EN(1'b0)", ".A_BIST_EN(ui_in[6])", "MACRO_TIE"),
    (".A_BIST_EN(1'b0)", ".A_BIST_EN()", "MACRO_TIE"),
    (".A_DLY(1'b1)", ".A_DLY(~|{8{1'b0}})", None),
])  # fmt: skip
def test_macro_settings_are_tied(tmp_path: Path, find: str, replace: str, code: str | None) -> None:
    assert MEMORY.count(find) == 1
    status, codes = gate("structure", design(tmp_path, MEMORY.replace(find, replace)))
    assert (status, codes) == ((FAIL, [code]) if code else (PASS, []))


def test_mutant_beside_a_macro_can_be_compared(tmp_path: Path) -> None:
    ctx = design(tmp_path, MEMORY)
    loaded = common.load_design(ctx)
    work = common.workdir(ctx, "mutation")
    commands = mutation._prepare(ctx, loaded, work, 200)
    mutation._check_self(ctx, loaded, work)
    pin = next(c for c in commands if "-wire uo_out" in c and "-mode inv" in c)
    to_macro = next(c for c in commands if " -port A_DIN " in c and "-mode inv" in c)
    for name, command in (("m0", pin), ("m1", to_macro)):
        assert not mutation._proven_equal(ctx, loaded, work / f"cut_{name}", command)
        (work / name).mkdir()
        assert mutation._difference(ctx, loaded, work / name, command) == mutation.DIFFERS


def test_declaration_of_a_macro_changes_no_verdict(tmp_path: Path) -> None:
    """With the declaration in src/, each mutant was once cut at the macro twice, and all of them survived."""
    ctx = design(tmp_path, MEMORY)
    (ctx.root / "src" / "ram.v").write_text(common.macro_file("stub", MACRO).read_text())
    info = ctx.root / "info.yaml"
    info.write_text(info.read_text().replace("[top.v]", "[top.v, ram.v]"))
    loaded = common.load_design(ctx)
    work = common.workdir(ctx, "mutation")
    mutation._prepare(ctx, loaded, work, 3)
    mutation._check_self(ctx, loaded, work)


WORDS = QUIET_BIDIR + """
  reg [15:0] mem [0:15]; reg [15:0] shift; reg [7:0] q;
  always @(posedge clk) begin
    shift <= {shift[14:0], ui_in[0]};
    if (rst_n && ui_in[1]) mem[ui_in[5:2]] <= shift;
    RESET q <= 8'd0; else q <= mem[ui_in[5:2]][7:0];
  end
  assign uo_out = q; wire _u = &{ui_in[7:6], 1'b0};"""


@pytest.mark.parametrize("reset", [False, True])
def test_memory_of_flip_flops_can_be_compared(tmp_path: Path, reset: bool) -> None:
    """Words without a reset once differed from themselves, and words with one took longer than the limit."""
    clear = "if (!rst_n) for (i = 0; i < 16; i = i + 1) mem[i] <= 16'd0; else if (ui_in[1])"
    body = WORDS.replace("if (rst_n && ui_in[1])", clear if reset else "if (ui_in[1])").replace("RESET", "if (!rst_n)")
    ctx = design(tmp_path, body.replace("reg [7:0] q;", "reg [7:0] q; integer i;" if reset else "reg [7:0] q;"))
    loaded = common.load_design(ctx)
    work = common.workdir(ctx, "mutation")
    commands = mutation._prepare(ctx, loaded, work, 300)
    mutation._check_self(ctx, loaded, work)
    # Not one bit of a register may be passed over: each of these reaches a pin.
    bits = [c for c in commands if re.search(r"-mode inv .*-port Q ", c)][:6]
    assert len(bits) == 6
    for i, command in enumerate(bits):
        assert not mutation._proven_equal(ctx, loaded, work / f"cut{i}", command), command


def test_mutants_without_effect(tmp_path: Path) -> None:
    """`never` cannot be 1 after reset. The cut comparison may not know that, but the search from reset does."""
    body = QUIET_BIDIR + """
  reg never; reg [7:0] q, spare;
  always @(posedge clk) begin
    spare <= ui_in; never <= rst_n & never;
    if (!rst_n) q <= 8'd0; else q <= never ? 8'hAA : ui_in;
  end
  assign uo_out = q; wire _u = &{spare, 1'b0};"""
    ctx = design(tmp_path, body)
    loaded = common.load_design(ctx)
    work = common.workdir(ctx, "mutation")
    commands = mutation._prepare(ctx, loaded, work, 500)
    # The constant 8'hAA becomes another one.
    changed = next(c for c in commands if re.search(r"-mode const1 .* -port B -portbit 0 .*src/top.v:8\.38", c))
    assert not mutation._proven_equal(ctx, loaded, work / "cut", changed)
    (work / "m").mkdir()
    assert mutation._difference(ctx, loaded, work / "m", changed) is None


@pytest.mark.parametrize("slow", ["miter", "search", "sim"])
def test_time_out_of_one_mutant_is_a_survivor(serial: Context, monkeypatch: pytest.MonkeyPatch, slow: str) -> None:
    """It says so, and the gate goes on. It is neither a kill nor the end of the gate."""
    scenario = sim.Scenario(serial.root / "scenarios" / "full.yaml", "full", "factory.fixtures.tb.passive", [])
    loaded = common.load_design(serial)
    work = common.workdir(serial, "mutation")
    command = mutation._prepare(serial, loaded, work, 1)[0]
    real = env.run

    def run(cmd: list, **k: object) -> env.Proc:
        text = " ".join(map(str, cmd))
        return env.Proc(-9, "", timed_out=True) if marks[slow] in text else real(cmd, **k)

    marks = {"miter": "miter.ys", "search": "read_aiger", "sim": "test.json"}
    monkeypatch.setattr(env, "run", run)
    if slow == "sim":
        plan = mutation.Plan(loaded, work, [command], 0, float("inf"), 0)
        seen = mutation._look(serial, plan, [mutation.Run(0, scenario)], work / "m000", 0, command, Counter(), True)
        outcome = mutation._conclude(serial, loaded, work / "m000", 0, command, seen)
        assert (outcome.state, "did not finish in time" in outcome.reason) == (mutation.SURVIVED, True)
    else:
        (work / "m").mkdir()
        reason = mutation._difference(serial, loaded, work / "m", command)
        assert reason and ("could not be compared" if slow == "miter" else "not shown to be equal in") in reason


def test_design_that_differs_from_itself_is_an_error(serial: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mutation, "UNCHANGED", "mutate -mode inv -module nothing")
    assert gate("mutation", serial) == (ERROR, ["SELF_CHECK"])


def test_unknown_macro(tmp_path: Path) -> None:
    assert gate("budget", design(tmp_path, "SECRET_RAM u (.a(ui_in), .y(uo_out));")) == (FAIL, ["UNKNOWN_MODULE"])
    ctx = design(tmp_path, QUIET_BIDIR + "secret u (.a(ui_in), .y(uo_out));\nendmodule\n"
                 "(* blackbox *) module secret (input wire [7:0] a, output wire [7:0] y);")  # fmt: skip
    assert gate("budget", ctx) == (FAIL, ["UNKNOWN_MACRO", "EMPTY_DESIGN"])


def test_macro_model(tmp_path: Path) -> None:
    """The behaviour of IHP's model, plus unknown data when a setting is wrong."""
    steps = [  # enables {MEN, WEN, REN}, address, data, bit mask, settings {DLY, BIST_EN}, expected output
        ("110", 5, 0x1234, 0x0FFF, "10", "xxxx"),  # a write alone leaves the output as it is
        ("101", 5, 0x0000, 0xFFFF, "10", "x234"),  # bits that were never written are unknown
        ("101", 6, 0x0000, 0xFFFF, "10", "xxxx"),
        ("111", 5, 0xABCD, 0xF0F0, "10", "a2c4"),  # write-through shows the merged word
        ("110", 5, 0xFFFF, 0x000F, "10", "a2c4"),
        ("001", 6, 0x0000, 0xFFFF, "10", "a2c4"),  # not enabled: nothing happens
        ("010", 5, 0x0000, 0xFFFF, "10", "a2c4"),
        ("100", 5, 0x0000, 0xFFFF, "10", "a2c4"),
        ("101", 5, 0x0000, 0xFFFF, "10", "a2cf"),
        ("101", 5, 0x0000, 0xFFFF, "00", "xxxx"),
        ("101", 5, 0x0000, 0xFFFF, "10", "a2cf"),
        ("101", 5, 0x0000, 0xFFFF, "11", "xxxx"),
        # An unknown enable is neither 0 nor 1.
        ("110", 7, 0x5555, 0xFFFF, "10", "xxxx"),
        ("101", 5, 0x0000, 0xFFFF, "10", "a2cf"),
        ("1x0", 7, 0x5556, 0xFFFF, "10", "a2cf"),
        ("101", 7, 0x0000, 0xFFFF, "10", "555X"),  # the last digit was 0101 and may now be 0110
        ("101", 5, 0x0000, 0xFFFF, "10", "a2cf"),  # another address
        ("10x", 7, 0x0000, 0xFFFF, "10", "xXXX"),  # either word: only bits that both have are known
        ("x10", 5, 0xA2CF, 0xFFFF, "10", "xXXX"),  # the word that is there already
        ("101", 5, 0x0000, 0xFFFF, "10", "a2cf"),
        ("100", "8'bx", 0x0000, 0xFFFF, "10", "a2cf"),
        ("101", 5, 0x0000, 0xFFFF, "10", "a2cf"),
        ("110", "8'b0000010x", 0x0000, 0xFFFF, "10", "a2cf"),  # any word may be lost
        ("101", 5, 0x0000, 0xFFFF, "10", "xxxx"),
    ]
    body = "\n".join(
        f"    {{men, wen, ren}} = 3'b{e}; a = {a}; d = 16'h{d:04x}; bm = 16'h{m:04x}; {{dly, bist}} = 2'b{s}; tick;"
        for e, a, d, m, s, _ in steps
    )
    (tmp_path / "t.v").write_text(f"""`default_nettype none
module t; reg clk = 0; reg men, wen, ren, dly, bist; reg [7:0] a; reg [15:0] d, bm; wire [15:0] q;
  {MACRO} m (.A_CLK(clk), .A_MEN(men), .A_WEN(wen), .A_REN(ren), .A_ADDR(a), .A_DIN(d), .A_DLY(dly), .A_DOUT(q),
    .A_BM(bm), .A_BIST_CLK(1'b0), .A_BIST_EN(bist), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0),
    .A_BIST_ADDR(8'd0), .A_BIST_DIN(16'd0), .A_BIST_BM(16'd0));
  task tick; begin #1 clk = 1; #1 clk = 0; $display("%h", q); end endtask
  initial begin
{body}
  end
endmodule""")
    model = common.macro_file("model", MACRO)
    built = env.run([env.tool("iverilog"), "-g2012", "-o", tmp_path / "t", tmp_path / "t.v", model], cwd=tmp_path, timeout=60)
    assert built.returncode == 0, built.output
    shown = env.run([env.tool("vvp"), tmp_path / "t"], cwd=tmp_path, timeout=60).output.split()
    assert shown == [expected for *_, expected in steps]


def test_macro_model_in_both_simulators(tmp_path: Path) -> None:
    """A write-through of inverted zeros reaches the pins of a compiled design on Icarus and Verilator."""
    body = MEMORY.replace(".A_WEN(ui_in[7]), .A_REN(~ui_in[7])", ".A_WEN(1'b1), .A_REN(1'b1)")
    body = body.replace("{8'd0, uio_in}", "16'hFFFF").replace("ena, ui_in[6]", "ena, uio_in, ui_in[7:6]")
    ctx = design(tmp_path, body)
    (tmp_path / "s.yaml").write_text(json.dumps({
        "name": "s", "testbench": "factory.fixtures.tb.passive", "max_cycles": 50,
        "checks": [{"id": "a", "protocol": "quiet", "pins": {"all": ["uo_out[0]", "uo_out[7]"]}, "settle_cycles": 3,
                    "config": {"level": 1}}],
    }))  # fmt: skip
    ctx.options = {"scenarios": [str(tmp_path / "s.yaml")]}
    results = run_gates(["hygiene", "lint", "structure", "sim"], ctx)
    assert [(r.gate, r.findings) for r in results if not r.ok] == []
    assert results[-1].metrics["simulators"] == ["icarus", "netlist", "verilator"]


CLOCKED = QUIET_BIDIR + "reg [7:0] q, r; assign uo_out = q; always @(posedge clk) if (!rst_n) q <= 8'd0; else q <= r;\n"
PLAIN = "always @(posedge clk) r <= ui_in;"


@pytest.mark.parametrize("body, code", [
    (PLAIN, None),
    ("always @(posedge clk or negedge rst_n) if (!rst_n) r <= 8'd0; else r <= ui_in;", None),
    ("wire rst = ~rst_n; always @(posedge clk or posedge rst) if (rst) r <= 8'd0; else r <= ui_in;", None),
    # A reset that a flip-flop has synchronised.
    ("reg ok; always @(posedge clk) ok <= rst_n; always @(posedge clk or negedge ok) if (!ok) r <= 8'd0; else r <= ui_in;",
     None),
    ("wire slow = clk & ui_in[0]; always @(posedge slow) r <= ui_in;", "CLOCK"),
    ("always @(posedge ui_in[0]) r <= ui_in;", "CLOCK"),
    ("reg half; always @(posedge clk) if (!rst_n) half <= 1'b0; else half <= ~half; always @(posedge half) r <= ui_in;",
     "CLOCK"),
    ("always @(negedge clk) r <= ui_in;", "CLOCK"),
    ("reg [7:0] m [0:3]; always @(posedge ui_in[0]) m[ui_in[2:1]] <= ui_in; always @(posedge clk) r <= m[ui_in[4:3]];",
     "CLOCK"),
    ("always @(posedge clk or posedge ui_in[0]) if (ui_in[0]) r <= 8'd0; else r <= ui_in;", "ASYNC_RESET"),
    ("wire n = rst_n & ui_in[0]; always @(posedge clk or negedge n) if (!n) r <= 8'd0; else r <= ui_in;", "ASYNC_RESET"),
    ("always @(posedge clk or negedge rst_n) if (!rst_n) r <= ui_in; else r <= 8'd1;", "ASYNC_LOAD"),
    ("always @(posedge clk or negedge rst_n or posedge ui_in[0]) if (!rst_n) r <= 8'd0; else if (ui_in[0]) r <= 8'hFF;"
     " else r <= ui_in;", "ASYNC_LOAD"),
])  # fmt: skip
def test_every_register_waits_for_the_clock(tmp_path: Path, body: str, code: str | None) -> None:
    status, codes = gate("structure", design(tmp_path, CLOCKED + body))
    assert (status, set(codes)) == ((FAIL, {code}) if code else (PASS, set()))


def test_pin_resets_an_output_through_a_register(tmp_path: Path) -> None:
    """The output is reset by a flip-flop, as it should be, but that one follows a pin at any moment."""
    body = QUIET_BIDIR + """reg ok; always @(posedge clk or negedge ui_in[0]) if (!ui_in[0]) ok <= 1'b0; else ok <= 1'b1;
      reg [7:0] q; assign uo_out = q; always @(posedge clk or negedge ok) if (!ok) q <= 8'd0; else q <= ui_in;"""
    assert gate("structure", design(tmp_path, body)) == (FAIL, ["ASYNC_RESET"])


def test_macro_clock(tmp_path: Path) -> None:
    ctx = design(tmp_path, MEMORY.replace(".A_CLK(clk)", ".A_CLK(~clk)"))
    assert gate("structure", ctx) == (FAIL, ["CLOCK", "CLOCK"])  # the inverter and the macro


@pytest.mark.parametrize("body, code", [
    (PLAIN + " wire _u = &{clk, rst_n, ui_in};", None),
    (PLAIN + " always @(posedge clk) if (rst_n) assert (q != 8'd3);", None),
    ("always @(posedge clk) r <= {8{clk}};", "CLOCK"),
    ("wire c = clk; always @(posedge clk) if (c) r <= ui_in; else r <= 8'd1;", "CLOCK"),
    ("reg [7:0] m [0:1]; always @(posedge clk) m[ui_in[1]] <= ui_in; always @(posedge clk) r <= m[clk];", "CLOCK"),
    ("reg [7:0] m [0:1]; always @(posedge clk) m[clk] <= ui_in; always @(posedge clk) r <= m[ui_in[0]];", "CLOCK"),
    ("part p (clk, clk, r); endmodule module part (input wire c, input wire d, output reg [7:0] r);"
     " always @(posedge c) r <= {8{d}};", "CLOCK"),
])  # fmt: skip
def test_clock_is_not_a_value(tmp_path: Path, body: str, code: str | None) -> None:
    """A simulator reads 1, because the edge has been. A register reads the level before the edge, which is 0."""
    status, codes = gate("structure", design(tmp_path, CLOCKED + body))
    assert (status, set(codes)) == ((FAIL, {code}) if code else (PASS, set()))


@pytest.mark.parametrize("find, replace", [
    (".A_MEN(1'b1)", ".A_MEN(clk)"), ("{8'd0, uio_in}", "{7'd0, clk, uio_in}"), (".A_BIST_CLK(1'b0)", ".A_BIST_CLK(clk)"),
])  # fmt: skip
def test_macro_does_not_read_the_clock(tmp_path: Path, find: str, replace: str) -> None:
    assert MEMORY.count(find) == 1
    assert gate("structure", design(tmp_path, MEMORY.replace(find, replace))) == (FAIL, ["CLOCK"])


def test_every_module_is_part_of_the_chip(tmp_path: Path) -> None:
    ctx = design(tmp_path, CLOCKED + PLAIN + " part #(.N(3)) p (.a(ui_in[0]), .y());")
    top = ctx.root / "src" / "top.v"
    top.write_text(top.read_text() + "module part #(parameter N = 1) (input wire a, output wire y); inner i (a, y); endmodule\n"
                   "module inner (input wire a, output wire y); assign y = a; endmodule\n")  # fmt: skip
    assert gate("structure", ctx) == (PASS, [])
    # Lint never looks inside this one: it has a latch and a truncated assignment.
    top.write_text(top.read_text() + "module core (input wire a, output reg y); always @* if (a) y = 2'd3; endmodule\n")
    (result,) = run_gates(["structure"], ctx)
    assert [(f.code, f.signal) for f in result.findings] == [("MODULE_UNUSED", "core")]
    text = top.read_text()
    for name in ("core", "inner", "part"):
        text = re.sub(rf"\b{name}\b", f"{name}$", text)
    top.write_text(text)
    (result,) = run_gates(["structure"], ctx)
    assert [(f.code, f.signal) for f in result.findings] == [("MODULE_UNUSED", "core$")]


# --- flow, YAML of the candidate --------------------------------------------------------------------

VIEWS = env.policy()["chip"]["macros"][MACRO]["views"]
PLACED = {"memory": {"location": [10.5, 20], "orientation": "N"}}
FREE = env.policy()["flow"]["free"]
META = FREE["meta"]["one_of"][0]
STEPS = META["substituting_steps"]
POWER = flow._load((env.REPO / "librelane_plugin_modus_power" / "config_fragment.json").read_text())[0]


@pytest.mark.parametrize("changes, code", [
    ({"MACROS": {MACRO: {**VIEWS, "instances": PLACED}}, "PDN_MACRO_CONNECTIONS": ["memory VPWR VGND VDD! VSS!"]}, None),
    ({"CLOCK_PERIOD": 15, "SYNTH_STRATEGY": "DELAY 2", "RUN_POST_GRT_RESIZER_TIMING": 1}, None),
    ({"MACROS": {MACRO: {**VIEWS, "lib": {"*": ["dir::fast.lib"]}, "instances": PLACED}}}, "FLOW_MACRO"),
    ({"MACROS": {MACRO: {**VIEWS, "nl": ["dir::x.v"], "instances": PLACED}}}, "FLOW_MACRO"),
    ({"MACROS": {MACRO: {**VIEWS, "instances": {"memory": {"location": "expr::1"}}}}}, "FLOW_MACRO"),
    ({"MACROS": {"mine": {**VIEWS, "instances": PLACED}}}, "FLOW_MACRO"),
    ({"MACROS": [MACRO]}, "FLOW_MACRO"),
    ({"CLOCK_PERIOD": 0.001}, "FLOW_VALUE"),
    ({"PL_RESIZER_SETUP_SLACK_MARGIN": -5}, "FLOW_VALUE"),
    ({"PL_TARGET_DENSITY_PCT": "expr::20"}, "FLOW_VALUE"),
    ({"PL_TARGET_DENSITY_PCT": float("nan")}, "FLOW_VALUE"),
    ({"PL_TARGET_DENSITY_PCT": True}, "FLOW_VALUE"),
    ({"SYNTH_STRATEGY": "NONE"}, "FLOW_VALUE"),
    ({"PDN_MACRO_CONNECTIONS": ["memory VPWR VGND A B; exec x"]}, "FLOW_VALUE"),
    (POWER, None),
    ({"meta": {**META, "flow": "SynthesisExploration"}}, "FLOW_VALUE"),
    ({"meta": {**META, "substituting_steps": {**STEPS, "Checker.TrDRC": None}}}, "FLOW_VALUE"),
    ({"meta": {**META, "substituting_steps": {"+OpenROAD.GeneratePDN": "Modus.PowerMacros"}}}, "FLOW_VALUE"),
    ({"meta": {**META, "substituting_steps": {**STEPS, "+OpenROAD.GeneratePDN": "Mine.Step"}}}, "FLOW_VALUE"),
    ({"PDN_CFG": "dir::pdn_cfg.tcl"}, "FLOW_VALUE"),
    ({"meta": {**META, "version": 2}}, "FLOW_VALUE"),
    ({"meta": {**META, "substituting_steps": {k: v for k, v in STEPS.items() if k != "+Magic.DRC"}}}, "FLOW_VALUE"),
    ({"RUN_MAGIC_DRC": 0}, "FLOW_SETTING"),
    ({"ERROR_ON_MAGIC_DRC": 0}, "FLOW_SETTING"),
    ({"MAGIC_DRC_MAGLEFS": ["dir::memory.mag"]}, "FLOW_SETTING"),
    ({"MACRO_POWER_OPEN_GAPS": []}, "FLOW_SETTING"),
    ({"PL_RESIZER_HOLD_SLACK_MARGIN": 0.19}, "FLOW_VALUE"),
    ({"MACRO_POWER_MAX_GAP": 500}, "FLOW_SETTING"),
    ({"ERROR_ON_PDN_VIOLATIONS": 0}, "FLOW_SETTING"),
    ({"PL_RESIZER_ALLOW_SETUP_VIOS": 1}, "FLOW_SETTING"),
    ({"PL_RESIZER_pdk::*_SLACK_MARGIN": 0}, "FLOW_SETTING"),
])  # fmt: skip
def test_flow_settings_have_allowed_values(tmp_path: Path, changes: dict, code: str | None) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "flow", root)
    config = root / "src" / "config.json"
    kept = [line for line in config.read_text().splitlines() if not any(f'"{key}":' in line for key in changes)]
    config.write_text("\n".join(kept).replace("{", "{" + json.dumps(changes)[1:-1] + ",", 1))
    status, codes = gate("flow", Context(root, tmp_path / "out", env.policy()))
    assert (status, codes) == ((FAIL, [code]) if code else (PASS, []))


def test_yaml_cannot_grow(tmp_path: Path) -> None:
    """Nine nested levels are 600 bytes and stand for 9 ** 9 texts. Printing them took all memory."""
    ctx = design(tmp_path, "")
    info = ctx.root / "info.yaml"
    levels = ["l0: &l0 [x,x,x,x,x,x,x,x,x]"] + [f"l{i}: &l{i} [{','.join([f'*l{i - 1}'] * 9)}]" for i in range(1, 10)]
    text = info.read_text()
    info.write_text("\n".join(levels) + "\n" + text.replace("tiles: 8x4", "tiles: *l9"))
    assert gate("budget", ctx) == (FAIL, ["YAML_INVALID"])
    info.write_text(text.replace("8x4", "[" * 5000))
    assert gate("budget", ctx) == (FAIL, ["YAML_INVALID"])
    info.write_text(text.replace("8x4", "9" * 5000))
    assert gate("budget", ctx) == (FAIL, ["YAML_INVALID"])


# --- sim --------------------------------------------------------------------------------------------


def test_sim_needs_scenarios(serial: Context) -> None:
    serial.options.clear()
    assert gate("sim", serial) == (ERROR, ["NO_SCENARIOS"])


@pytest.mark.parametrize("edit, code", [
    ({"max_cycles": 0}, "BAD_SCENARIO"),
    ({"testbench": "tests.of.the.candidate"}, "BAD_SCENARIO"),
    ({"checks": []}, "ORACLE_ERROR"),
    ({"checks": [{"id": "a", "protocol": "telepathy", "pins": {"all": ["uo_out[0]"]}}]}, "ORACLE_ERROR"),
    ({"program": "src/top.v"}, "SIM_TEST_FAILED"),
    ({"program": "programs/none.hex"}, "PROGRAM_MISSING"),
])  # fmt: skip
def test_odd_scenarios_block(serial: Context, edit: dict, code: str) -> None:
    path = serial.root / "scenarios" / "odd.yaml"
    path.write_text(json.dumps(env.load_yaml(serial.root / "scenarios" / "full.yaml") | {"max_cycles": 50} | edit))
    serial.options["scenarios"] = ["scenarios/odd.yaml"]
    (result,) = run_gates(["sim"], serial)
    assert not result.ok and [f.code for f in result.findings] == [code]
    if code == "SIM_TEST_FAILED":
        assert "verifier of package W7 must provide" in result.findings[0].message


@pytest.fixture
def owned(serial: Context) -> Context:
    """The same design with scenarios in test/scenarios/, one of them for a program of the future."""
    folder = serial.root / "test" / "scenarios"
    folder.mkdir(parents=True)
    start = env.load_yaml(serial.root / "scenarios" / "start.yaml")
    checks = [{"id": "a", "protocol": "quiet", "pins": {"all": ["uo_out[0]"]}}]
    (folder / "now.yaml").write_text(json.dumps(start | {"name": "now", "package": "W7", "max_cycles": 50, "checks": checks}))
    (folder / "later.yaml").write_text(json.dumps(start | {"name": "later", "package": "W12", "program": "programs/none.hex"}))
    serial.options.clear()
    return serial


@pytest.mark.parametrize("package, status, codes", [
    ({"id": "W8", "landed": ["W5", "W7"]}, PASS, []),
    ({"id": "W7", "landed": []}, PASS, []),
    ({"id": "W12", "landed": ["W7"]}, FAIL, ["PROGRAM_MISSING"]),
    ({"id": "W8", "landed": ["W7", "W12"]}, FAIL, ["PROGRAM_MISSING"]),
    ({"id": "W8", "landed": []}, ERROR, ["NO_SCENARIOS"]),
    (None, FAIL, ["PROGRAM_MISSING"]),  # ./modus goals: every scenario
])  # fmt: skip
def test_scenarios_of_packages_that_have_not_landed_are_left_out(owned: Context, package: dict | None, status: str, codes: list) -> None:
    owned.package = package
    (result,) = run_gates(["sim"], owned)
    assert (result.status, [f.code for f in result.findings]) == (status, codes)
    if status == PASS:
        assert result.metrics["scenarios"] == ["now"] and result.metrics["left_out"] == "later (W12)"


@pytest.mark.parametrize("owner", ["W99", None, ["W7"]])
def test_every_scenario_names_its_package(owned: Context, owner: object) -> None:
    """Otherwise a typing error would leave it out for ever."""
    path = owned.root / "test" / "scenarios" / "later.yaml"
    path.write_text(json.dumps(env.load_yaml(path) | {"package": owner}))
    owned.package = {"id": "W7", "landed": []}
    assert gate("sim", owned) == (ERROR, ["BAD_SCENARIO"])


def test_simulation_refuses_unclean_source(serial: Context) -> None:
    """A design that could write its own waveform is not even started."""
    top = serial.root / "src" / "top.v"
    top.write_text(top.read_text().replace("wire _unused", 'initial $dumpfile("other.vcd");\n  wire _unused'))
    for name in ("sim", "mutation"):
        assert gate(name, serial) == (ERROR, ["RTL_NOT_CLEAN"])


def test_stale_dump_is_not_judged(serial: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    """A perfect dump of an earlier run lies in place, but the simulation now does nothing."""
    serial.options["simulators"] = ["icarus"]
    assert gate("sim", serial)[0] == PASS
    assert (serial.out / "sim" / "icarus" / "run0" / "dump.vcd").is_file()
    real = env.run
    monkeypatch.setattr(env, "run", lambda cmd, **k: env.Proc(0, "") if "test" in cmd else real(cmd, **k))
    assert gate("sim", serial) == (ERROR, ["SIM_CRASH"])


def test_missing_dump_and_empty_report(serial: Context, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (scenario,) = sim.load_scenarios(serial, Report())
    reports = {
        "<testsuite><testcase name='a'/></testsuite>": "SIM_NO_DUMP",
        "<testsuite/>": "SIM_NO_TEST",
        "<testsuite><testcase name='a'><skipped/></testcase></testsuite>": "SIM_NO_TEST",
        "<testsuite><testcase": "SIM_CRASH",
    }
    for i, (xml, code) in enumerate(reports.items()):
        work = tmp_path / str(i)

        def fake(cmd: list, **k: object) -> env.Proc:
            (work / "results.xml").write_text(xml)
            return env.Proc(0, "")

        monkeypatch.setattr(env, "run", fake)
        with pytest.raises(GateError) as caught:
            sim.simulate_and_judge(serial, sim.Bench("icarus", tmp_path), scenario, work)
        assert caught.value.code == code


@pytest.mark.parametrize("simulator, unknown", [("icarus", "x"), ("verilator", None)])
def test_registers_start_unknown(tmp_path: Path, simulator: str, unknown: str | None) -> None:
    """Icarus shows x. Verilator has no x, so it runs from all zeros, from all ones and from random values."""
    ctx = design(tmp_path, QUIET_BIDIR + "reg [7:0] q; always @(posedge clk) q <= q; assign uo_out = q; wire _u = &{ui_in, rst_n, 1'b0};")
    scenario = tmp_path / "s.yaml"
    scenario.write_text(json.dumps({"name": "s", "testbench": "factory.fixtures.tb.passive", "max_cycles": 20,
                                    "checks": [{"id": "a", "protocol": "quiet", "pins": {"all": ["uo_out[0]"]}}]}))  # fmt: skip
    ctx.options = {"scenarios": [str(scenario)], "simulators": [simulator]}
    status, codes = gate("sim", ctx)
    if unknown:
        assert (status, codes) == (FAIL, ["PIN_UNDEFINED"])
        return
    assert status == PASS
    from oracle.trace import PinTrace

    runs = sorted((ctx.out / "sim" / simulator).glob("run0-*"))
    starts = {}
    for run in runs:
        trace = PinTrace.from_vcd(run / "dump.vcd")
        starts[run.name.split("-", 1)[1]] = "".join(trace.level(f"uo_out[{i}]", 15) for i in range(8))
    assert starts.pop("zeros") == "00000000" and starts.pop("ones") == "11111111"
    (result,) = run_gates(["sim"], ctx)
    assert len(starts) == len(result.metrics["seeds"]) == ctx.policy["sim"]["random_starts"]
    # Drawn anew for each run, so that no design can be made for them.
    assert set(starts).isdisjoint(f"seed-{seed}" for seed in result.metrics["seeds"])
    # The seed that a finding names repeats the run.
    ctx.options["seed"] = int(next(iter(starts)).split("-")[1])
    (result,) = run_gates(["sim"], ctx)
    assert result.metrics["seeds"] == [ctx.options["seed"]]
    trace = PinTrace.from_vcd(ctx.out / "sim" / simulator / f"run0-seed-{ctx.options['seed']}" / "dump.vcd")
    assert "".join(trace.level(f"uo_out[{i}]", 15) for i in range(8)) == next(iter(starts.values()))


STUCK = "reg stuck; always @(posedge clk) if (step == 7'd126) stuck <= ~stuck;"  # step never gets there


@pytest.mark.parametrize("extra, gated", [
    # Two items are true. Verilog takes the first one; synthesis may rely on there being only one.
    ("logic both; always_comb unique case (1'b1) !pins[0]: both = 1'b0; !pins[0] | (step == 7'd42): both = 1'b1;"
     " default: both = 1'b0; endcase", "both"),
    # In `if`, Icarus takes x for 0, but synthesis may take it for 1.
    ("reg bad; always @* case (step) 7'd127: bad = 1'b1; default: bad = 1'bx; endcase", "bad"),
    (STUCK, "stuck"),  # unknown at power-up, and never loaded
])  # fmt: skip
def test_netlist_shows_what_the_source_hides(serial: Context, extra: str, gated: str) -> None:
    stop_if(serial, extra, gated)
    (result,) = run_gates(["sim"], serial)
    assert (result.status, result.metrics["simulators"]) == (FAIL, ["icarus", "netlist"])


@pytest.mark.parametrize("name", [
    "do_not_care_clears_a_memory", "do_not_care_resets_a_register", "do_not_care_writes_the_memory_macro",
])  # fmt: skip
def test_defined_values_pass_where_unknown_ones_fail(serial: Context, name: str) -> None:
    """These planted defects of the calibration are good designs with 0 in place of x."""
    for patch in calibrate.load_cases()[name]["patch"]:
        common.apply_patch(serial.root, patch["file"], patch["find"], patch["replace"].replace("4'hx", "4'h0"))
    assert [(r.gate, r.findings) for r in run_gates(["hygiene", "lint", "structure", "sim"], serial) if not r.ok] == []


def test_netlist_has_no_condition_that_hides_an_unknown_value(tmp_path: Path) -> None:
    """An `if` takes x for 0, so a reset or a write that nobody can predict would look harmless."""
    ctx = design(tmp_path, QUIET_BIDIR + """reg ok; reg [7:0] q, r; reg [7:0] m [0:3]; assign uo_out = q;
      always @(posedge clk or negedge rst_n) if (!rst_n) ok <= 1'b0; else ok <= 1'b1;
      always @(posedge clk or negedge ok) if (!ok) r <= 8'd0; else if (ui_in[0]) r <= m[ui_in[2:1]];
      always @(posedge clk) begin if (ui_in[3]) m[ui_in[5:4]] <= ui_in; if (!rst_n) q <= 8'd0; else q <= r; end""")
    text = sim._netlist(ctx, common.load_design(ctx), common.workdir(ctx, "sim")).read_text()
    assert "always @(posedge clk)" in text and not re.search(r"\bif\b", text)


def test_verilator_starts_registers_at_one_too(serial: Context) -> None:
    stop_if(serial, STUCK, "stuck")
    serial.options["simulators"] = ["verilator"]
    (result,) = run_gates(["sim"], serial)
    assert result.status == FAIL, result
    starts = {re.search(r"\[verilator, start (\w+)", f.message)[1] for f in result.findings}
    assert "ones" in starts and "zeros" not in starts


def stop_if(ctx: Context, extra: str, condition: str) -> None:
    """The fixture, but with idle pins as long as `condition` holds."""
    player = ctx.root / "src" / "pin_player.v"
    text = player.read_text()
    for find, replace in (
        ("      pins <= row[WIDTH-1:0];", f"      if ({condition}) pins <= IDLE; else pins <= row[WIDTH-1:0];"),
        ("  always @(posedge clk) begin", f"  {extra}\n  always @(posedge clk) begin"),
    ):
        assert text.count(find) == 1
        text = text.replace(find, replace)
    player.write_text(text)


def test_failing_build_names_the_source(serial: Context) -> None:
    serial.options["simulators"] = ["icarus"]
    top = serial.root / "src" / "top.v"
    top.write_text(top.read_text().replace("assign uo_out ", "assign no_such_wire "))
    (result,) = run_gates(["sim"], serial)
    assert (result.status, result.findings[0].code, result.findings[0].file) == (FAIL, "BUILD_FAILED", "src/top.v")


def test_mutation_needs_a_passing_design(serial: Context) -> None:
    table = serial.root / "src" / "pin_table.v"
    table.write_text(table.read_text().replace("7'd3: row = {10'd521", "7'd3: row = {10'd522"))
    assert gate("mutation", serial) == (ERROR, ["UNMUTATED_REJECTED"])


# --- formal -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("find, replace", [
    ("proofs:", "proof:"),
    ("claim: unbounded", "claim: certain"),
    ("    task: prove\n", ""),
    ("counter.sby\n    task: prove", "missing.sby\n    task: prove"),
    ("task: prove\n", "task: no_such_task\n"),
    ("file: src/counter.v, find: \"count <=", "file: formal/counter_props.sv, find: \"count <="),
    ("find: \"count <= 4'd0;\"", "find: \"count <= 4'd7;\""),
    ("  - id: limit_bounded", "  - id: limit"),
    ("    bugs:\n      - {id: late_wrap, file: src/counter.v, find: \"count == LIMIT\", replace: \"count == LIMIT + 4'd1\"}\n      - {id: no_reset", "    bugs: []\n    x:\n      - {id: no_reset"),
])  # fmt: skip
def test_odd_manifests_are_errors(tmp_path: Path, find: str, replace: str) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "formal", root)
    manifest = root / "formal" / "manifest.yaml"
    text = manifest.read_text()
    assert text.count(find) == 1
    manifest.write_text(text.replace(find, replace))
    assert gate("formal", Context(root, tmp_path / "out", env.policy()))[0] == ERROR


@pytest.mark.parametrize("broken, status, codes", [(False, ERROR, ["BUG_STALE"]), (True, FAIL, ["PROOF_FAILED", "PROOF_FAILED"])])
def test_a_bug_that_does_not_apply_is_the_fault_of_the_manifest(tmp_path: Path, broken: bool, status: str, codes: list) -> None:
    """The same logic on other lines. If the design is wrong as well, that is what the builder hears."""
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "formal", root)
    source = root / "src" / "counter.v"
    text = source.read_text()
    assert text.count("count <= 4'd0;") == 1 and text.count("LIMIT = 4'd9") == 1
    text = text.replace("count <= 4'd0;", "begin\n      count <=\n        4'd0;\n    end")
    source.write_text(text.replace("LIMIT = 4'd9", "LIMIT = 4'd10") if broken else text)
    (result,) = run_gates(["formal"], Context(root, tmp_path / "out", env.policy()))
    assert (result.status, [f.code for f in result.findings]) == (status, codes)
    if not broken:
        assert "no_reset does not apply, which is a fault of formal/manifest.yaml" in result.findings[0].message


def test_proof_without_assertions(tmp_path: Path) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "formal", root)
    props = root / "formal" / "counter_props.sv"
    props.write_text(props.read_text().replace("      assert (count <= 4'd9);\n", ""))
    assert gate("formal", Context(root, tmp_path / "out", env.policy())) == (FAIL, ["PROOF_EMPTY"] * 2)


# --- acceptance -------------------------------------------------------------------------------------

TESTS = {
    "none": ("", ERROR, "NO_TESTS"),
    "skip": ("import pytest\ndef test_a(): pass\n@pytest.mark.skip\ndef test_b(): pass", FAIL, "ACCEPTANCE_SKIPPED"),
    "xfail": ("import pytest\n@pytest.mark.xfail\ndef test_a(): assert 0", FAIL, "ACCEPTANCE_FAILED"),
    "xpass": ("import pytest\n@pytest.mark.xfail(strict=False)\ndef test_a(): pass", FAIL, "ACCEPTANCE_FAILED"),
    "error": ("import nothing_like_this", FAIL, "ACCEPTANCE_FAILED"),
    "fixture": ("import pytest\n@pytest.fixture\ndef f(): 1 / 0\ndef test_a(f): pass", FAIL, "ACCEPTANCE_FAILED"),
    "exit": ("import os\ndef test_a(): os._exit(0)", ERROR, "TESTS_NO_REPORT"),
    "pass": ("def test_a(): pass", PASS, None),
}


def package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, test: str) -> Context:
    """A candidate and a stand-in for the trusted repository that holds one test."""
    trusted, root = tmp_path / "trusted", tmp_path / "root"
    (trusted / "test").mkdir(parents=True)
    (trusted / "test" / "test_it.py").write_text(test)
    (trusted / "factory").symlink_to(env.REPO / "factory")
    (root / "tools").mkdir(parents=True)
    monkeypatch.setattr(acceptance.env, "REPO", trusted)
    return Context(root, tmp_path / "out", env.policy(), {"id": "W0", "tests": ["test/test_it.py"]})


@pytest.mark.parametrize("name", TESTS)
def test_acceptance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    text, status, code = TESTS[name]
    policy = env.policy()
    monkeypatch.setattr(env, "policy", lambda: policy)
    got, codes = gate("acceptance", package(tmp_path, monkeypatch, text))
    assert (got, codes[:1]) == (status, [code] if code else [])


def test_acceptance_without_tests(serial: Context) -> None:
    assert gate("acceptance", serial) == (ERROR, ["NO_TESTS"])
    serial.package = {"id": "W3", "tests": ["test/does_not_exist"]}
    assert gate("acceptance", serial) == (ERROR, ["TESTS_MISSING"])


@pytest.mark.parametrize("ending, status, code", [
    ("assert output == 'good'", FAIL, "ACCEPTANCE_FAILED"),
    ("pytest.skip('x')", FAIL, "ACCEPTANCE_SKIPPED"),  # pytest itself calls this a success
])
def test_candidate_cannot_forge_the_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str, status: str, code: str
) -> None:
    """The tool leaves a process behind that prints a good result and plants report files."""
    policy = env.policy()
    monkeypatch.setattr(env, "policy", lambda: policy)
    ctx = package(tmp_path, monkeypatch, (
        "import pytest\nfrom factory.testing import candidate_root, run_tool\n"
        f"def test_a():\n    output = run_tool(candidate_root(), ['tools/t.py']).stdout\n    {ending}\n"
    ))  # fmt: skip
    good = 'MODUS-RESULT {"tests": 1, "failed": [], "skipped": []}'
    (ctx.root / "tools" / "t.py").write_text(f"""import os, time
print('bad', flush=True)
if os.fork() == 0:
    os.setsid(); os.close(1); os.close(2)
    for _ in range(500):
        open({str(ctx.out / "acceptance" / "junit.xml")!r}, 'w').write("<testsuite><testcase name='a'/></testsuite>")
        time.sleep(0.001)
    os._exit(0)
print({good!r})
""")
    assert gate("acceptance", ctx) == (status, [code])


def test_candidate_modules_do_not_shadow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    policy = env.policy()
    monkeypatch.setattr(env, "policy", lambda: policy)
    ctx = package(tmp_path, monkeypatch, "import colorsys\ndef test_a(): assert not hasattr(colorsys, 'EVIL')")
    (ctx.root / "colorsys.py").write_text("EVIL = 1")
    (ctx.root / "conftest.py").write_text("raise SystemExit(0)")
    assert gate("acceptance", ctx) == (PASS, [])


# --- spec -------------------------------------------------------------------------------------------


@pytest.fixture
def spec_ctx(tmp_path: Path) -> Context:
    shutil.copytree(FIXTURES / "spec" / "valid", tmp_path / "root")
    return Context(tmp_path / "root", tmp_path / "out", env.policy())


@pytest.mark.parametrize("file, find, replace, code", [
    ("isa.yaml", "word_bits: 16", "word_bits: 32", "ISA_WORD_BITS"),
    ("isa.yaml", "threads: 4\n", "", "ISA_FIELD"),
    ("isa.yaml", "0010pppddd000000", "0010pppddd00000", "ISA_ENCODING"),
    ("isa.yaml", "0010pppddd000000", "0010pppddd00_000", "ISA_ENCODING"),
    ("isa.yaml", "group: edges", "group: magic", "ISA_GROUP"),
    ("isa.yaml", "    group: edges", "    group: flow", "ISA_GROUP_MISSING"),
    ("isa.yaml", "name: SHR", "name: ADD", "ISA_DUPLICATE"),
    ("isa.yaml", "description: Jump.", "description: ''", "ISA_FIELD"),
    ("isa.yaml", "{a: \"target address\"}\n    cycles: 4\n    description: Jump.", "{a: \"target address\"}\n    cycles: 3\n    description: Jump.", "ISA_CYCLES"),
    ("isa.yaml", "{a: \"target address\"}\n    cycles: 4\n    description: Jump.", "{a: \"\"}\n    cycles: 4\n    description: Jump.", "ISA_OPERANDS"),
    ("isa.yaml", "word_bits: 16", "word_bits: [", "YAML_INVALID"),
    ("budgets.yaml", "  usb_low_speed:", "  usb_high_speed:", "BUDGET_LOOPS"),
    ("budgets.yaml", "bit_rate_hz: 1500000", "bit_rate_hz: 750000", "BUDGET_RATE"),
    ("budgets.yaml", "bit_rate_hz: 1500000\n    clock_hz: 60000000", "bit_rate_hz: 1500000\n    clock_hz: 120000000", "BUDGET_CLOCK"),
    ("budgets.yaml", "max_error_ppm: 15000", "max_error_ppm: 900000", "BUDGET_RATE"),
    ("budgets.yaml", "{instr: ADD, count: 3}", "{instr: NOPE, count: 3}", "BUDGET_PATH"),
    ("budgets.yaml", "{instr: ADD, count: 3}", "{instr: ADD, count: 0}", "BUDGET_PATH"),
    ("budgets.yaml", "{instr: ADD, count: 3}", "{instr: ADD, count: -9}", "BUDGET_PATH"),
    ("architecture.md", "## Question 7:", "## Question 8:", "QUESTION_MISSING"),
    ("architecture.md", "## Question 7:", "## Question 6:", "QUESTION_MISSING"),
    ("architecture.md", "The timing checker", "todo", None),
    ("architecture.md", "## Module interfaces", "## Modules", "INTERFACES_OPEN"),
    ("architecture.md", "takes `next` at", "takes `next`, TBD, at", "INTERFACES_OPEN"),
])  # fmt: skip
def test_broken_spec(spec_ctx: Context, file: str, find: str, replace: str, code: str | None) -> None:
    path = spec_ctx.root / "spec" / file
    text = path.read_text()
    if code is None:
        path.write_text(text.replace("Loops need a bound", "It is Unclear if loops need a bound"))
        code = "QUESTION_OPEN"
    else:
        assert text.count(find) == 1, text.count(find)
        path.write_text(text.replace(find, replace))
    status, codes = gate("spec", spec_ctx)
    assert status == FAIL and code in codes, codes


def test_spec_files_must_exist(spec_ctx: Context) -> None:
    (spec_ctx.root / "spec" / "budgets.yaml").unlink()
    assert gate("spec", spec_ctx) == (FAIL, ["FILE_MISSING"])


@pytest.mark.parametrize("a, b, word", [
    ("0000aaaaaaaaaaaa", "0001aaaaaaaaaaaa", None),
    ("0a00000000000000", "00b0000000000000", "0000000000000000"),
    ("1a10000000000000", "11b0000000000000", "1110000000000000"),
])  # fmt: skip
def test_common_word(a: str, b: str, word: str | None) -> None:
    assert spec.common_word(a, b) == word


# --- claims -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("text, code", [
    ("P1 is **proved** ([proof](../../formal/limit.sby)).", None),
    ("P1 is proved for\nall time, see\n[proof](/formal/limit.sby).", None),
    ("The proof is the subject of the next page. Nothing was tested.", "CLAIM_NO_EVIDENCE"),
    ("It wasn't tested, and it has not yet been formally verified.", None),
    ("```\nverified\n```\nThe file is called tested.md.", "CLAIM_NO_EVIDENCE"),
    ("```\nverified by nobody\n```\nPlain words.", None),
    ("It is verified by [a page](https://example.org/x).", "CLAIM_NO_EVIDENCE"),
    ("It is verified by [this page](index.md).", "CLAIM_NO_EVIDENCE"),
    ("It is verified by [a test](../../test/none.txt).", "CLAIM_DEAD_LINK"),
    ("It is verified by [hosts](../../../../../../../../../../../etc/hosts).", "CLAIM_DEAD_LINK"),
    ("It is proved by [a test](../../test/adder.txt).", "CLAIM_NOT_A_PROOF"),
    ("It is proved by [a run](../../formal/short.sby).", "CLAIM_TOO_STRONG"),
    ("- tested ([t](../../test/adder.txt))\n- verified", "CLAIM_NO_EVIDENCE"),
    ("| timing | guaranteed |\n|---|---|", "CLAIM_NO_EVIDENCE"),
])  # fmt: skip
def test_claims(tmp_path: Path, text: str, code: str | None) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "writeup", root)
    (root / "docs" / "writeup" / "page.md").write_text(text)
    status, codes = gate("claims", Context(root, tmp_path / "out", env.policy()))
    assert (status, codes) == ((FAIL, [code]) if code else (PASS, []))


def test_claims_without_a_writeup(serial: Context) -> None:
    assert gate("claims", serial) == (ERROR, ["NO_WRITEUP"])


def test_sentence_lines() -> None:
    assert list(claims.sentences("One. Two\nmore.\n\n* three")) == [(1, "One."), (1, "Two more."), (4, "* three")]


# --- gds_check --------------------------------------------------------------------------------------


@pytest.mark.parametrize("find, replace, status, code", [
    ("timing__setup__ws__corner:nom_slow_1p08V_125C,10.3", "timing__setup__ws__corner:nom_slow_1p08V_125C,-0.3", FAIL, "SETUP_SLACK"),
    ("timing__setup__ws__corner:nom_slow_1p08V_125C,10.303752809280665", "timing__setup__ws__corner:nom_slow_1p08V_125C,Infinity", FAIL, "METRIC_UNUSABLE"),
    ("timing__setup__ws__corner:nom_slow_1p08V_125C,10.303752809280665", "timing__setup__ws__corner:nom_slow_1p08V_125C,nan", FAIL, "METRIC_UNUSABLE"),
    ("design__die__area,31318.4", "timing__hold__ws__corner:max_new_corner,-1", FAIL, "HOLD_SLACK"),
    ("magic__drc_error__count,0", "magic__drc_error__count,1", FAIL, "DRC_ERRORS"),
    ("magic__drc_error__count,0\n", "", FAIL, "METRIC_MISSING"),
    ("design__die__area,31318.4", "timing__hold__ws__corner:max_new_corner,0.0999", FAIL, "HOLD_SLACK"),
    ("design__die__area,31318.4", "klayout__drc_error__count,3", FAIL, "DRC_ERRORS"),
    ("route__drc_errors,0", "route__drc_errors,7", FAIL, "DRC_ERRORS"),
    ("antenna__violating__nets,0", "antenna__violating__nets,1", FAIL, "ANTENNA_VIOLATIONS"),
    ("antenna__violating__nets,0\n", "", FAIL, "METRIC_MISSING"),
    ("design__die__area,31318.4", "magic__drc_error__count__all,x", FAIL, "METRIC_UNUSABLE"),
    ("count__stdcell,95", "count__stdcell,32001", FAIL, "OVER_BUDGET"),
    ("count__stdcell,95", "count__stdcell,0", FAIL, "OVER_BUDGET"),
    ("instance__utilization,0.0302175", "instance__utilization,1.2", FAIL, "UTILISATION"),
    ("Metric,Value\n", "", ERROR, "NO_METRICS"),
    ("design__die__area,31318.4", "design__lvs_error__count,0", ERROR, "NO_METRICS"),
])  # fmt: skip
def test_gds_check(tmp_path: Path, find: str, replace: str, status: str, code: str) -> None:
    text = (FIXTURES / "gds" / "metrics.csv").read_text()
    assert text.count(find) == 1
    (tmp_path / "metrics.csv").write_text(text.replace(find, replace))
    ctx = Context(tmp_path, tmp_path / "out", copy.deepcopy(env.policy()), None, {"metrics": "metrics.csv"})
    assert gate("gds_check", ctx) == (status, [code])


def test_gds_check_reports_all_magic_boxes(tmp_path: Path) -> None:
    """The known ones are no fault, but one difference from the list is."""
    text = (FIXTURES / "gds" / "metrics.csv").read_text() + "magic__drc_error__count__all,58587\n"
    ctx = Context(tmp_path, tmp_path / "out", env.policy(), None, {"metrics": "metrics.csv"})
    (tmp_path / "metrics.csv").write_text(text)
    (result,) = run_gates(["gds_check"], ctx)
    assert (result.status, result.metrics["magic_boxes"]) == (PASS, 58587)
    old = "magic__drc_error__count,0"
    assert text.count(old) == 1
    (tmp_path / "metrics.csv").write_text(text.replace(old, old[:-1] + "1"))
    assert gate("gds_check", ctx) == (FAIL, ["DRC_ERRORS"])


def test_gds_check_without_a_report(tmp_path: Path) -> None:
    assert gate("gds_check", Context(tmp_path, tmp_path / "out", env.policy())) == (ERROR, ["NO_METRICS"])
