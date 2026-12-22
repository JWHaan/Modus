"""The gates against small inputs: verdicts, codes, and above all that nothing fails open.

The larger good and bad designs are in factory/fixtures/calibration.yaml.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from factory import env, gates
from factory.gates import Context, acceptance, claims, common, mutation, run_gates, sim, spec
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
    (ctx.root / "src" / "ram.v").write_text(f"`default_nettype none\n(* blackbox *) module {MACRO}; endmodule\n")
    info = ctx.root / "info.yaml"
    info.write_text(info.read_text().replace("[top.v]", "[top.v, ram.v]"))
    assert [r.status for r in run_gates(["hygiene", "lint", "structure", "budget"], ctx)] == [PASS] * 4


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
    pin = next(c for c in commands if "-wire uo_out" in c and "-mode inv" in c)
    to_macro = next(c for c in commands if " -port A_DIN " in c and "-mode inv" in c)
    for name, command, equal in (("m0", pin, False), ("m1", to_macro, False), ("m2", "mutate -mode none", True)):
        (work / name).mkdir()
        assert mutation._no_difference(ctx, loaded, work / name, command) is equal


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
    assert results[-1].metrics["simulators"] == ["icarus", "verilator"]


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
    """Icarus shows x. Verilator has no x, so the start value must at least be random, not 0 or 1."""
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

    trace = PinTrace.from_vcd(ctx.out / "sim" / simulator / "run0" / "dump.vcd")
    assert {trace.level(f"uo_out[{i}]", 15) for i in range(8)} == {"0", "1"}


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
    ("design__die__area,31318.4", "klayout__drc_error__count,3", FAIL, "DRC_ERRORS"),
    ("route__drc_errors,0", "route__drc_errors,7", FAIL, "DRC_ERRORS"),
    ("antenna__violating__nets,0", "antenna__violating__nets,1", FAIL, "ANTENNA_VIOLATIONS"),
    ("antenna__violating__nets,0\n", "", FAIL, "METRIC_MISSING"),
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


def test_gds_check_without_a_report(tmp_path: Path) -> None:
    assert gate("gds_check", Context(tmp_path, tmp_path / "out", env.policy())) == (ERROR, ["NO_METRICS"])
