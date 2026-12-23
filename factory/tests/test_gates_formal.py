"""The formal gate: engines that name no property, time limits, and whose fault a failure is."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from factory import env
from factory.gates import Context, formal, run_gates
from factory.loop.checks import tests_at_fault as at_fault
from factory.result import ERROR, FAIL, PASS, Finding, GateResult
from factory.tests.test_gates import FIXTURES


@pytest.fixture
def proofs(tmp_path: Path) -> Context:
    shutil.copytree(FIXTURES / "formal", tmp_path / "root")
    return Context(tmp_path / "root", tmp_path / "out", env.policy())


def run(ctx: Context) -> GateResult:
    return run_gates(["formal"], ctx)[0]


def edit(path: Path, find: str, replace: str) -> None:
    text = path.read_text()
    assert text.count(find) == 1
    path.write_text(text.replace(find, replace))


def test_a_proof_by_abc_counts(proofs: Context) -> None:
    """SBY names no property for these engines, so every such proof was once called empty."""
    edit(proofs.root / "formal/counter.sby", "[engines]\nsmtbmc yices\n",
         "[engines]\nprove: abc pdr\nbounded: abc bmc3\ncover: smtbmc yices\n")  # fmt: skip
    result = run(proofs)
    assert result.status == PASS and result.metrics["planted_bugs"] == 3
    edit(proofs.root / "formal/counter_props.sv", "      assert (count <= 4'd9);\n", "")
    result = run(proofs)
    # Without any assertion, bmc3 stops with an error of its own.
    assert (result.status, [f.code for f in result.findings]) == (FAIL, ["PROOF_EMPTY", "PROOF_FAILED"])


def test_one_entry_has_one_time_limit(proofs: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its tasks run one after the other, and each once had the whole limit for itself."""
    now, limits = [0.0], []
    real = env.run

    def slow(cmd: list, **k: object) -> env.Proc:
        if "-f" not in cmd:
            return real(cmd, **k)
        limits.append(k["timeout"])
        now[0] += 700
        return real(cmd, **k) if k["timeout"] > 700 else env.Proc(-9, "", timed_out=True)

    monkeypatch.setattr(env, "run", slow)
    monkeypatch.setattr(formal.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(formal, "load_manifest", lambda root, load=formal.load_manifest: load(root)[:1])
    result = run(proofs)
    assert limits == [1800, 1100, 400, 1]
    assert [f.code for f in result.findings] == ["PROOF_TIMEOUT"] * 2 and "planted bug late_wrap" in result.findings[0].message
    assert at_fault([result])


@pytest.mark.parametrize("status, codes, stops", [
    (ERROR, ["BUG_STALE"], True),
    (FAIL, ["BUG_NOT_CAUGHT"], True),
    (FAIL, ["PROOF_EMPTY"], True),
    (FAIL, ["PROOF_TIMEOUT", "BUG_STALE"], True),
    (FAIL, ["PROOF_FAILED"], False),
    (FAIL, ["BUG_NOT_CAUGHT", "PROOF_FAILED"], False),  # the design is wrong as well
    (FAIL, ["COVER_NOT_REACHED"], False),  # so it is for a design in which nothing happens
    (ERROR, ["SBY_UNREADABLE"], False),
    (ERROR, [], False),
])  # fmt: skip
def test_faults_that_no_change_of_the_design_can_cure(status: str, codes: list[str], stops: bool) -> None:
    result = GateResult("formal", status, [Finding(code, "look") for code in codes])
    assert bool(at_fault([GateResult("lint", PASS), result])) == stops
    assert at_fault([GateResult("lint", FAIL, [Finding("X", "no")]), result]) is None
