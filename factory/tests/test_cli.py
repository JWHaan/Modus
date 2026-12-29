"""The command line: exit codes and fail-closed behaviour."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from factory import cli, env
from factory.loop import doctor, engine
from factory.loop.workspace import git
from factory.result import ERROR, FAIL, PASS, Finding, GateResult
from factory.tests.test_loop_clean import GONE, landed, make_run
from factory.tests.test_loop_support import commit, repo, write


CODE = Path(cli.__file__).parents[1]


@pytest.fixture
def here(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the command at a throwaway project."""
    monkeypatch.setattr(env, "REPO", repo)
    monkeypatch.setattr(env, "STATE", repo / ".factory")
    return repo


def gates_return(monkeypatch: pytest.MonkeyPatch, *results: GateResult) -> list:
    import factory.gates

    seen = []

    def run_gates(names, ctx, fail_fast=True):
        seen.append((names, ctx))
        return list(results)

    monkeypatch.setattr(factory.gates, "run_gates", run_gates)
    return seen


def test_status(here: Path, capsys: pytest.CaptureFixture) -> None:
    assert cli.main(["status"]) == 0
    assert "Deadline 2027-01-19 11:59 UTC" in capsys.readouterr().out


def test_status_starts_with_what_waits_for_han(here: Path, capsys: pytest.CaptureFixture) -> None:
    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out.startswith(("Waits for Han:\n", "Nothing waits for Han.\n"))


def test_clean_lists_by_default_and_deletes_only_with_yes(here: Path, capsys: pytest.CaptureFixture) -> None:
    run = make_run(here / ".factory/runs", here.parent)
    landed(here)
    assert cli.main(["clean"]) == 0
    assert "Would delete" in capsys.readouterr().out and all(os.path.lexists(run / rel) for rel in GONE)
    assert cli.main(["clean", "--yes"]) == 0
    assert "Deleted" in capsys.readouterr().out and not any(os.path.lexists(run / rel) for rel in GONE)


def test_clean_refuses_a_linked_runs_folder(here: Path, capsys: pytest.CaptureFixture) -> None:
    (here / ".factory").mkdir()
    (here / ".factory/runs").symlink_to(here.parent / "elsewhere")
    assert cli.main(["clean", "--yes"]) == 2
    assert "is a link" in capsys.readouterr().err


def test_status_does_not_load_the_gates() -> None:
    code = "import sys; from factory import cli; cli.main(['status']); sys.exit('factory.gates' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=env.REPO, capture_output=True).returncode == 0


@pytest.mark.parametrize(
    ("results", "code"),
    [
        ([GateResult("lint", PASS)], 0),
        ([GateResult("lint", FAIL, [Finding("X", "wrong", file="src/a.v", line=3, window="a\nb")])], 1),
        ([GateResult("lint", ERROR)], 2),
        ([], 2),
        ([GateResult("sim", PASS)], 2),
    ],
)
def test_gate_exit_codes(here: Path, monkeypatch: pytest.MonkeyPatch, results: list, code: int) -> None:
    gates_return(monkeypatch, *results)
    assert cli.main(["gate", "lint", "--root", str(here)]) == code


def test_gate_takes_names_and_tests_from_the_package(here: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = gates_return(monkeypatch)
    cli.main(["gate", "--package", "P1"])
    names, ctx = seen[0]
    assert names == ["hygiene", "acceptance"] and ctx.package["tests"] == ["test/p1"] and ctx.root == here


@pytest.mark.parametrize("argv", [["gate"], ["gate", "lint", "--root", "/no/such/dir"], ["gate", "--package", "P9"], ["gate", "lint", "--design"],
                                  ["gate", "lint", "--only", "lint"], ["gate", "--design", "--without", "fromal"]])  # fmt: skip
def test_gate_that_cannot_run(here: Path, argv: list[str]) -> None:
    assert cli.main(argv) == 2


def test_design_gates_follow_what_has_landed(here: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = gates_return(monkeypatch)
    assert cli.main(["gate", "--design"]) == 0 and seen == []
    write(here, "tools/a.py", "new\n")
    commit(here, "Tool\n\nFactory-Package: P1")
    assert cli.main(["gate", "--design"]) == 2  # the stand-in returned nothing
    assert set(seen[0][0]) == {"hygiene", "acceptance"} and seen[0][1].package["tests"] == ["test/p1"]


def test_design_gates_in_two_parts_leave_nothing_out(here: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    write(here, "tools/a.py", "new\n")
    commit(here, "Tool\n\nFactory-Package: P1")
    seen = gates_return(monkeypatch)
    cli.main(["gate", "--design", "--only", "acceptance"])
    cli.main(["gate", "--design", "--without", "acceptance"])
    assert [names for names, _ in seen] == [["acceptance"], ["hygiene"]] and "NOT RUN HERE: acceptance" in capsys.readouterr().out
    assert cli.main(["gate", "--design", "--only", "formal"]) == 0 and len(seen) == 2  # no landed package asks for it


@pytest.mark.parametrize(("name", "command"), [("mutation", "./modus mutate"), ("gds_check", "./modus gds-check")])
def test_design_does_not_pass_a_gate_that_it_never_runs(here: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, name: str, command: str) -> None:
    seen = gates_return(monkeypatch)
    assert cli.main(["gate", "--design", "--only", name]) == 2 and seen == []
    assert command in capsys.readouterr().err


def test_guard_exit_codes(here: Path) -> None:
    write(here, "tools/a.py", "new\n")
    commit(here)
    assert cli.main(["guard", "--base", "HEAD~1", "--head", "HEAD"]) == 0
    write(here, "oracle/judge.py", "new\n")
    commit(here)
    assert cli.main(["guard", "--base", "HEAD~1", "--head", "HEAD"]) == 1
    assert cli.main(["guard", "--base", "nonsense", "--head", "HEAD"]) == 2


def test_dry_run_spends_nothing(here: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setattr("factory.loop.runner.call_claude", lambda *a: pytest.fail("a session was started"))
    monkeypatch.setattr(doctor, "missing_tools", lambda *a: [])
    assert cli.main(["run", "P1", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Do P1." in out and "hidden files: 1" in out and git(here, "branch", "--list", "factory/*") == ""
    assert cli.main(["run", "P3", "--dry-run"]) == 2
    assert "a real run would stop: no committed tests" in capsys.readouterr().out


def test_blocked_run_is_not_a_pass(here: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor, "missing_tools", lambda *a: [])
    assert cli.main(["run", "P2"]) == 2
    assert cli.main(["run", "P1", "--dry-run", "--role", "verifier"]) == 0


@pytest.mark.parametrize("argv", [["packet", "nope"], ["packet", ".."]])
def test_unknown_packet(here: Path, argv: list[str]) -> None:
    (here / ".factory/runs").mkdir(parents=True)
    assert cli.main(argv) == 2


def test_packet_shows_why_the_last_attempt_failed(here: Path, capsys: pytest.CaptureFixture) -> None:
    write(here, ".factory/runs/r1/packet.json", '{"gate": "lint"}\n')
    assert cli.main(["packet", "r1"]) == 0 and capsys.readouterr().out == '{"gate": "lint"}\n'


def test_doctor_fails_on_a_wrong_version(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    rules = env.policy()
    monkeypatch.setattr(env, "policy", lambda: rules)
    rules["toolchain"]["oss_cad_suite"] = "2020-01-01"
    assert cli.main(["doctor", "--ci"]) == 2
    assert "FAIL  oss-cad-suite" in capsys.readouterr().out


@pytest.mark.parametrize("version", ["1.10", "2.100", "1.1000"])
def test_doctor_fails_on_another_rust(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, version: str) -> None:
    rules = env.policy()
    monkeypatch.setattr(env, "policy", lambda: rules)
    rules["toolchain"]["rust"] = version
    assert cli.main(["doctor", "--ci"]) == 2
    out = capsys.readouterr().out
    assert "FAIL  cargo:" in out and "FAIL  rustc:" in out


def test_doctor_fails_without_the_cargo_shim(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setattr(env, "SHIMS", tmp_path)
    assert cli.main(["doctor", "--ci"]) == 2
    assert "FAIL  cargo shim: " in capsys.readouterr().out


def test_goals_reports_the_result_of_the_checks(here: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for code in (0, 1):
        monkeypatch.setattr("factory.goals.main", lambda: code)
        assert cli.main(["goals"]) == code


def test_gen_writes_and_checks_the_tables(here: Path, capsys: pytest.CaptureFixture) -> None:
    shutil.copytree(CODE / "factory/fixtures/spec/valid/spec", here / "spec")
    assert cli.main(["gen", "--check"]) == 1
    assert "out of date: docs/isa-table.md" in capsys.readouterr().out and not (here / "docs/isa-table.md").exists()
    assert cli.main(["gen"]) == 0
    assert "wrote: docs/isa-table.md" in capsys.readouterr().out and (here / "docs/isa-table.md").exists()
    assert cli.main(["gen", "--check"]) == 0
    write(here, "docs/isa-table.md", "by hand\n")
    assert cli.main(["gen", "--check"]) == 1


def test_gen_without_a_usable_specification(here: Path) -> None:
    assert cli.main(["gen"]) == 2
    write(here, "spec/isa.yaml", "word_bits: 12\n")
    assert cli.main(["gen", "--check"]) == 2


def test_regression_runs_the_given_tests_and_counts(here: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = gates_return(monkeypatch, GateResult("acceptance", FAIL, [Finding("ACC", "broken")]))
    assert cli.main(["gate", "regression", "--package", "P1", "--earlier", "test/old"]) == 1
    assert seen[0][0] == ["acceptance"] and seen[0][1].package["tests"] == ["test/old"]
    assert cli.main(["gate", "regression"]) == 2


@pytest.mark.parametrize(("package", "status", "signature"), [("P1", "accepted", False), ("V1", "needs_human", True)])
def test_run_asks_for_a_signature_only_when_one_is_needed(
    here: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, package: str, status: str, signature: bool
) -> None:
    monkeypatch.setattr(engine.Engine, "run", lambda *a: engine.Outcome(status, "why", here, f"factory/{package}-x"))
    assert cli.main(["run", package]) == (2 if signature else 0)
    assert ("commit --amend" in capsys.readouterr().out) is signature


@pytest.mark.parametrize(("status", "pushes"), [("accepted", 1), ("needs_human", 1), ("blocked", 0)])
def test_a_blocked_run_is_not_pushed_even_if_it_names_a_branch(here: Path, monkeypatch: pytest.MonkeyPatch, status: str, pushes: int) -> None:
    """A run whose last record could not be written is blocked, although its branch exists."""
    write(here, "commit-message.txt", "Title\n\nBody\n")
    pushed = []
    monkeypatch.setattr(engine.Engine, "run", lambda *a: engine.Outcome(status, "why", here, "factory/P1-x"))
    monkeypatch.setattr(engine, "push", lambda *a: pushed.append(a) or "url")
    cli.main(["run", "P1", "--push"])
    assert len(pushed) == pushes


def test_launcher_runs_its_own_factory_from_anywhere(tmp_path: Path) -> None:
    write(tmp_path, "factory/__init__.py", "raise SystemExit('the wrong factory ran')\n")
    proc = subprocess.run([env.REPO / "modus", "status"], cwd=tmp_path, capture_output=True, text=True)
    assert proc.returncode == 0 and "Deadline" in proc.stdout, proc.stderr
