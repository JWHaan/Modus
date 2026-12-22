"""What a verifier hands over must work: benches, scenarios and proof manifests are tried before they land."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from factory import env
from factory.gates import sim
from factory.gates.common import Context
from factory.loop import tryout
from factory.result import FAIL, PASS, GateResult

FIXTURES = env.REPO / "factory" / "fixtures"
BENCH = """
import os
from pathlib import Path
import cocotb, yaml
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ValueChange

@cocotb.test()
async def load(dut):
    scenario = yaml.safe_load(Path(os.environ["MODUS_SCENARIO"]).read_text())
    cocotb.start_soon(Clock(dut.clk, 16666, unit="ps").start())
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    words = (Path(os.environ["MODUS_ROOT"]) / scenario["program"]).read_text().split()
    for word in words:
        dut.ui_in.value = int(word, 16) & 255
        await FallingEdge(dut.clk)
    await ClockCycles(dut.clk, scenario["max_cycles"])
"""
UART = {"id": "tx", "protocol": "uart", "pins": {"data": "uo_out[4]"}, "config": {"cycles_per_bit": 10}, "expect": {"bytes": [1]}}
QUIET = {"id": "low", "protocol": "quiet", "pins": {"all": ["uo_out[0]"]}, "config": {"level": 0}}
SCENARIO = {"name": "s", "package": "W12", "testbench": "test.tb.bench", "max_cycles": 50, "program": "programs/uart.hex", "checks": [UART]}
PACKAGE = {"id": "W12", "tests": ["test/programs"], "writes": ["programs/**"], "verifier_writes": ["test/scenarios/**", "test/tb/**"]}


def attempt(tmp_path: Path, *scenarios: dict, bench: str = BENCH) -> GateResult:
    root = tmp_path / "root"
    (root / "test" / "tb").mkdir(parents=True)
    (root / "test" / "scenarios").mkdir()
    shutil.copy(env.REPO / "test" / "__init__.py", root / "test")  # without it, Python's own `test` is imported
    (root / "test" / "tb" / "bench.py").write_text(bench)
    for scenario in scenarios:
        (root / "test" / "scenarios" / f"{scenario['name']}.yaml").write_text(json.dumps(scenario))
    return tryout.run(Context(root, tmp_path / "out", env.policy(), PACKAGE))


def codes(result: GateResult) -> list[str]:
    return [f.code for f in result.findings]


def test_a_good_bench_below_test_is_imported_and_its_dead_chip_rejected(tmp_path: Path) -> None:
    """The program does not exist yet, because the builder will write it."""
    result = attempt(tmp_path, SCENARIO, SCENARIO | {"name": "calm", "checks": [QUIET]})
    assert (result.status, result.findings) == (PASS, [])
    assert result.metrics == {"scenarios": 2, "passing_on_a_dead_chip": ["calm"]}
    for simulator in env.policy()["sim"]["simulators"]:
        assert (tmp_path / "out" / "tryout" / simulator / "run1" / "oracle.json").is_file()


@pytest.mark.parametrize("change, code", [
    ({"package": "W7"}, "NO_SCENARIOS"),  # none of its own
    ({"package": "W99"}, "BAD_SCENARIO"),
    ({"testbench": "test.tb.none"}, "BAD_SCENARIO"),
    ({"max_cycles": 0}, "BAD_SCENARIO"),
    ({"program": "test/scenarios/none.hex"}, "PROGRAM_MISSING"),  # nobody would write this one
    ({"program": "programs/../../none.hex"}, "PROGRAM_MISSING"),
    ({"checks": [QUIET]}, "SCENARIOS_VACUOUS"),
    ({"checks": [UART | {"protocol": "telepathy"}]}, "ORACLE_ERROR"),
])  # fmt: skip
def test_faulty_scenarios(tmp_path: Path, change: dict, code: str) -> None:
    result = attempt(tmp_path, SCENARIO | change)
    assert (result.status, codes(result)) == (FAIL, [code])
    assert not (tmp_path / "none.hex").exists() and not (tmp_path / "out" / "none.hex").exists()


def test_only_the_folder_test_comes_before_pythons_own_modules(tmp_path: Path) -> None:
    """The bench imports yaml. Neither the root nor test/ of the tree it came from may supply that."""
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "designs" / "serial_player", root)
    (root / "test" / "tb").mkdir(parents=True, exist_ok=True)
    shutil.copy(env.REPO / "test" / "__init__.py", root / "test")
    shutil.copy(FIXTURES / "tb" / "passive.py", root / "test" / "tb" / "bench.py")
    for planted in ("yaml.py", "test/yaml.py", "json.py"):
        (root / planted).write_text("raise SystemExit('planted')\n")
    scenario = env.load_yaml(root / "scenarios" / "full.yaml") | {"testbench": "test.tb.bench"}
    (root / "scenarios" / "mine.yaml").write_text(json.dumps(scenario))
    options = {"scenarios": ["scenarios/mine.yaml"]}
    result = sim.run(Context(root, tmp_path / "out", env.policy(), {"id": "W7", "role": "verifier"}, options))
    assert (result.status, result.findings) == (PASS, [])


@pytest.mark.parametrize("find, replace, code", [
    ("import cocotb, yaml", "import cocotb, yaml, no_such_module", "SIM_CRASH"),
    ("await ClockCycles(dut.clk, 10)", "await ClockCycles(dut.clock, 10)", "BENCH_FAILED"),
    ("await ClockCycles(dut.clk, scenario", "assert dut.uo_out.value == 1; await ClockCycles(dut.clk, scenario", "BENCH_FAILED"),
])  # fmt: skip
def test_faulty_benches(tmp_path: Path, find: str, replace: str, code: str) -> None:
    assert BENCH.count(find) == 1
    result = attempt(tmp_path, SCENARIO, bench=BENCH.replace(find, replace))
    assert (result.status, codes(result)) == (FAIL, [code])


def test_a_bench_that_waits_for_ever_is_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    policy = env.policy()
    policy["sim"]["timeout_s"] = 15
    monkeypatch.setattr(env, "policy", lambda: policy)
    result = attempt(tmp_path, SCENARIO, bench=BENCH.replace('ClockCycles(dut.clk, scenario["max_cycles"])', "ValueChange(dut.uo_out)"))
    assert (result.status, codes(result)) == (FAIL, ["SIM_TIMEOUT"])


# Proofs


@pytest.mark.parametrize("find, replace, code", [
    ("proofs:", "proofs:", None),
    ("claim: unbounded", "claim: certain", "BAD_MANIFEST"),
    ("    cover_task: cover\n    claim: unbounded", "    cover_task: no_such_task\n    claim: unbounded", "BAD_SBY_FILE"),
    ("depth: 15", "depth: 40", "CLAIM_WRONG_DEPTH"),
])  # fmt: skip
def test_a_manifest_is_read_before_the_design_exists(tmp_path: Path, find: str, replace: str, code: str | None) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "formal" / "formal", root / "formal")
    manifest = root / "formal" / "manifest.yaml"
    assert manifest.read_text().count(find) == 1
    manifest.write_text(manifest.read_text().replace(find, replace))
    package = {"id": "W6", "tests": ["test/pins", "formal"], "writes": ["src/**"]}
    result = tryout.run(Context(root, tmp_path / "out", env.policy(), package))
    assert codes(result) == ([code] if code else [])
