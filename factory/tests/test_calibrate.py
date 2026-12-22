"""The calibration itself must notice a gate that is broken in either direction."""
from __future__ import annotations

from pathlib import Path

import pytest

from factory import calibrate, gates
from factory.fixtures import tables
from factory.gates.common import GateError
from factory.result import ERROR, FAIL, PASS, Finding, GateResult

CHEAP = [
    "good_spec", "good_writeup", "good_layout", "warning_silenced", "differs_in_simulation", "protocol_block",
    "lint_warning", "latch", "combinational_output", "overlapping_encodings", "corner_not_reported",
    "protocol_block_in_camel_case", "assembler_with_a_dependency", "memory_setting_not_tied", "encoding_typed_by_hand",
    "program_differs_by_one_word", "assembler_with_a_warning",
]  # fmt: skip


def test_fixture_tables_are_up_to_date() -> None:
    for design, (table, width) in tables.TABLES.items():
        written = (tables.DESIGNS / design / "src" / "pin_table.v").read_text()
        assert written == tables.verilog(table(), width)


def test_every_gate_has_a_good_and_a_bad_case() -> None:
    assert calibrate.uncovered_gates(calibrate.load_cases().values()) == set()


def test_cheap_cases(tmp_path: Path) -> None:
    results = calibrate.run_calibration(tmp_path / "out", CHEAP)
    assert [r["name"] for r in results if not r["ok"]] == []
    assert {r["name"] for r in results} == set(CHEAP)


def test_one_simulated_good_and_bad_design(tmp_path: Path) -> None:
    results = calibrate.run_calibration(tmp_path / "out", ["good_two_wire", "one_cycle_late"])
    assert [(r["name"], r["problem"]) for r in results] == [("good_two_wire", None), ("one_cycle_late", None)]


def test_a_gate_that_always_passes_is_noticed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(gates.REGISTRY, "hygiene", lambda ctx: GateResult("hygiene", PASS))
    (result,) = calibrate.run_calibration(tmp_path / "out", ["protocol_block"])
    assert not result["ok"]


def test_a_gate_that_always_fails_is_noticed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(gates.REGISTRY, "spec", lambda ctx: GateResult("spec", FAIL, [Finding("ISA_OVERLAP", "no")]))
    good, bad = calibrate.run_calibration(tmp_path / "out", ["good_spec", "undefined_operand"])
    assert not good["ok"] and not bad["ok"]


def test_expensive_cases_wait_for_the_cheap_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mutation is not even started when a cheap case fails, and that counts as failed, not as passed."""
    started = []

    def fake(name: str, case: dict, out: Path) -> dict:
        started.append(name)
        return calibrate._result(name, case, "broken" if name == "good_spec" else None, [], 0)

    monkeypatch.setattr(calibrate, "run_case", fake)
    results = calibrate.run_calibration(tmp_path / "out", ["mutation_full_scenario", "good_formal", "good_spec", "latch"])
    assert sorted(started) == ["good_spec", "latch"]
    assert {r["name"]: r["ok"] for r in results} == {
        "good_spec": False, "latch": True, "good_formal": False, "mutation_full_scenario": False,
    }  # fmt: skip


BAD_CASE = {"base": "x", "gates": ["hygiene", "lint", "sim"], "expect": {"gate": "lint", "code": "W"}}


@pytest.mark.parametrize("results, ok", [
    ([("hygiene", PASS, None), ("lint", FAIL, "W")], True),
    ([("hygiene", PASS, None), ("lint", FAIL, "OTHER")], False),
    ([("hygiene", PASS, None), ("lint", ERROR, "W")], False),
    ([("hygiene", FAIL, "W")], False),
    ([("lint", FAIL, "W")], False),
    ([("hygiene", PASS, None), ("lint", PASS, None), ("sim", FAIL, "W")], False),
    ([("hygiene", PASS, None), ("lint", PASS, None), ("sim", PASS, None)], False),
])  # fmt: skip
def test_judge(results: list[tuple], ok: bool) -> None:
    made = [GateResult(g, s, [Finding(c, "m")] if c else []) for g, s, c in results]
    assert (calibrate.judge(BAD_CASE, made) is None) == ok


def test_judge_of_a_good_case_needs_every_gate() -> None:
    case = {"base": "x", "gates": ["hygiene", "lint"], "expect": "pass"}
    assert calibrate.judge(case, [GateResult("hygiene", PASS)])
    assert calibrate.judge(case, [GateResult("hygiene", PASS), GateResult("lint", PASS)]) is None


def test_stale_patch_is_a_failure(tmp_path: Path) -> None:
    case = {"base": "spec/valid", "gates": ["spec"], "expect": {"gate": "spec", "code": "ISA_OVERLAP"},
            "patch": [{"file": "spec/isa.yaml", "find": "not in the file", "replace": "x"}]}  # fmt: skip
    assert not calibrate.run_case("stale", case, tmp_path)["ok"]


def test_nothing_to_run_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(GateError):
        calibrate.run_calibration(tmp_path / "out", ["no_such_case"])
    monkeypatch.setattr(calibrate, "load_cases", lambda: {})
    with pytest.raises(GateError):
        calibrate.run_calibration(tmp_path / "out")


@pytest.mark.parametrize("text", [
    "{}", "a: 1", "a: {base: x, gates: [lint]}", "a: {base: x, gates: [], expect: pass}",
    "a: {base: x, gates: [lint], expect: {gate: sim, code: X}}", "a: {base: x, gates: [lint], expect: maybe}",
    "a: {base: x, gates: [lint], expect: pass, patch: [{file: a, find: b, replace: c}]}",
    "a: {base: x, gates: [lint], expect: pass, note: hi}",
])  # fmt: skip
def test_malformed_cases(tmp_path: Path, text: str) -> None:
    (tmp_path / "c.yaml").write_text(text)
    if text == "{}":
        assert calibrate.load_cases(tmp_path / "c.yaml") == {}
    else:
        with pytest.raises(GateError):
            calibrate.load_cases(tmp_path / "c.yaml")
