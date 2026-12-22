"""test/ is the smoke test that GitHub runs with `make`, on the RTL and on the netlist of a chip build."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from factory import env
from factory.gates.common import apply_patch

FIXTURES = env.REPO / "factory" / "fixtures"
MACRO = "RM_IHPSG13_1P_256x16_c2_bm_bist"


@pytest.fixture
def chip(tmp_path: Path) -> Path:
    """The repository as GitHub checks it out, with a chip of three files and another name."""
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "designs" / "serial_player", root)
    shutil.copytree(env.REPO / "test", root / "test", ignore=shutil.ignore_patterns("sim_build", "__pycache__", "results.xml", "*.fst"))
    shutil.copytree(FIXTURES / "macros", root / "factory" / "fixtures" / "macros")
    return root


def make(root: Path, *settings: str) -> tuple[bool, str]:
    """What the test workflow and the gl_test action of Tiny Tapeout do."""

    def run(*command: str | Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(command, cwd=root / "test", env=env.clean_env(), capture_output=True, text=True, timeout=300)

    run("make", "clean")
    made = run("make", *settings)
    judged = run(env.PYTHON, "-m", "cocotb_tools.check_results", "results.xml")
    return made.returncode == judged.returncode == 0, made.stdout + made.stderr


def test_the_chip_of_this_repository(chip: Path) -> None:
    shutil.rmtree(chip / "src")
    shutil.copytree(env.REPO / "src", chip / "src")
    shutil.copy(env.REPO / "info.yaml", chip)
    passed, output = make(chip)
    assert passed, output


def test_any_other_chip(chip: Path) -> None:
    passed, output = make(chip)
    assert passed, output


def test_an_undefined_output_is_noticed(chip: Path) -> None:
    apply_patch(chip, "src/pin_player.v", "      pins <= IDLE;\n", "")
    passed, output = make(chip)
    assert not passed and "uo_out is" in output


def test_a_broken_info_file_stops_make(chip: Path) -> None:
    (chip / "info.yaml").write_text("project: {}\n")
    passed, output = make(chip)
    assert not passed and "cannot read top_module" in output


def use_macro(chip: Path) -> None:
    apply_patch(chip, "src/top.v", "  assign uo_out  = {3'd0, tx, 4'd0};", f"""
  wire [15:0] word;
  reg         started;
  reg         seen;
  {MACRO} memory (
      .A_CLK(clk), .A_MEN(1'b1), .A_WEN(!started), .A_REN(started), .A_ADDR(8'd0), .A_DIN(16'd1),
      .A_DLY(1'b1), .A_DOUT(word), .A_BM(16'hFFFF), .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0),
      .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0), .A_BIST_ADDR(8'd0), .A_BIST_DIN(16'd0), .A_BIST_BM(16'd0));
  reg [1:0] wait_for_word;
  always @(posedge clk) begin
    started       <= rst_n;
    wait_for_word <= {{wait_for_word[0], started}} & {{2{{rst_n}}}};
    seen          <= &wait_for_word & word[0];
  end
  assign uo_out  = {{3'd0, tx, 3'd0, seen}};""")  # fmt: skip


def test_a_chip_with_the_memory_macro(chip: Path) -> None:
    use_macro(chip)
    passed, output = make(chip)
    assert passed, output
    passed, output = make(chip, "MACRO_MODELS=/no/models")
    assert not passed and MACRO in output


@pytest.mark.parametrize("broken", [False, True])
def test_the_netlist(chip: Path, broken: bool) -> None:
    """The real cells need the PDK, so Yosys's own cells stand in for them, at the paths of the PDK."""
    if broken:
        apply_patch(chip, "src/pin_player.v", "      pins <= IDLE;\n", "")
    sources = " ".join(str(p) for p in sorted((chip / "src").glob("*.v")))
    netlist = f"read_verilog -sv {sources}; synth -flatten -top tt_um_serial_player; write_verilog -noattr -noexpr {chip}/test/gate_level_netlist.v"
    subprocess.run([env.tool("yosys"), "-q", "-p", netlist], env=env.clean_env(), check=True)
    shutil.rmtree(chip / "src")  # nothing may come from the RTL
    libraries = chip / "pdk" / "ihp-sg13cmos5l" / "libs.ref"
    for library in ("io", "stdcell"):
        path = libraries / f"sg13cmos5l_{library}" / "verilog" / f"sg13cmos5l_{library}.v"
        path.parent.mkdir(parents=True)
        path.write_text("")
    shutil.copy(env.SUITE / "share" / "yosys" / "simcells.v", path)
    passed, output = make(chip, "GATES=yes", f"PDK_ROOT={chip}/pdk", "PDK=ihp-sg13cmos5l")
    assert passed is not broken, output
    assert ("uo_out is" in output) is broken
