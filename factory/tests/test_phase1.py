import json

import pytest
import yaml

from factory.env import ToolError
from factory.loop import board, freeze
from factory.loop.guard import check_commits, check_diff
from factory.loop.project import Project
from factory.loop.workspace import Diff, git
from factory.tests.test_loop_support import commit, repo, write


def accept(repo):
    gates = Project(repo).human_gates
    gates["G2"]["accepted"] = True
    write(repo, freeze.GATES, yaml.safe_dump(gates))
    return commit(repo)


def test_freeze_stops_builder_and_unsigned_commit(repo):
    base = accept(repo)
    project = Project(repo)
    with pytest.raises(ToolError, match="frozen"):
        project.plan(project.package("P2"), None, base)
    project.plan(project.package("P1"), None, base)
    write(repo, "src/top.v", "changed")
    head = commit(repo)
    assert not check_commits(repo, base, head)[0].ok
    result = freeze.inventory(repo, head)
    assert result["baseline"] == base
    assert result["drift"] == ["src/top.v"]


@pytest.mark.parametrize("diff", [Diff(changed=["src/config.json"]), Diff(added=["src/isa_defs.vh"]),
                                  Diff(deleted=["src/core.v"]), Diff(deleted=["src/a.v"], added=["src/b.v"]),
                                  Diff(changed=["info.yaml"]), Diff(added=["SRC/TOP.V"])])
def test_guard_freeze(diff):
    assert check_diff(diff, ["**"], [], [], verifier=True, frozen=True).findings[0].code == "RTL_FROZEN"
    assert check_diff(Diff(added=["programs/a.asm"]), ["**"], [], [], verifier=False, frozen=True).ok


def test_activity(repo):
    base = commit(repo)
    git(repo, "switch", "-qc", "candidate")
    tip = commit(repo, "test\n\nFactory-Package: P1\nFactory-Run: P1")
    git(repo, "switch", "-q", "main")
    for name, status in [("W0", "needs_human"), ("P1", "accepted"), ("P3", "running")]:
        record = dict(package=name, status=status, role="builder", base=base, attempts=1, cost_usd=1,
                      branch="candidate", commit=tip, phase="review", reason="waiting: quota")
        write(repo, f".factory/runs/{name}/run.json", json.dumps(record))
    project = Project(repo)
    rows = board.dashboard(project)["packages"]
    assert rows["W0"]["state"] == "landed"
    assert rows["P1"]["state"] == "awaiting integration"
    assert rows["P3"]["state"] == "waiting for review"
    commit(repo)
    assert board.dashboard(project)["packages"]["P1"]["state"] == "recheck on new base"
    git(repo, "branch", "-D", "candidate")
    assert board.dashboard(project)["packages"]["P1"]["state"] == "accepted branch missing"


def test_ci_reasons():
    from factory.ci_health import classify

    failure = {"conclusion": "failure"}
    assert classify({}, []) == "unrun"
    assert classify({"status": "queued"}, []) == "pending"
    assert classify(failure, []) == "unknown failure"
    assert classify(failure, ["recent account payments have failed"]) == "quota blocked"
    assert classify({**failure, "steps": [failure]}, []) == "step failed"
    assert classify({"conclusion": "success"}, []) == "passed"


def test_reports(repo, monkeypatch, capsys):
    from factory import cli, env, goals
    monkeypatch.setattr(env, "REPO", repo)
    monkeypatch.setattr(env, "STATE", repo / ".factory")
    assert cli.main(["dashboard", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["main"] == Project(repo).commit()

    def fake(root, evidence, health_only):
        return {} if health_only else {"programs": ["PROGRAM_MISSING"]}

    monkeypatch.setattr(goals, "check", fake)
    assert cli.main(["health", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["blockers"] == []
    assert cli.main(["readiness", "--json"]) == 1
    assert "programs: PROGRAM_MISSING" in json.loads(capsys.readouterr().out)["blockers"]


def test_freeze_mid_push(repo):
    before = commit(repo)
    accept(repo)
    write(repo, "src/top.v", "unsigned RTL")
    head = commit(repo)
    assert check_commits(repo, before, head)[-1].protected == ["src/top.v"]


def test_offline_stays_open(repo, monkeypatch):
    from factory import goals
    def unavailable(*args):
        raise ToolError("offline")

    monkeypatch.setattr(goals, "_runs", unavailable)
    evidence = []
    results = goals.check(repo, evidence, health_only=True)
    assert results["ci"] == ["could not check: offline"]
    assert any(r["name"] == "ci" and r["state"] == "unavailable" for r in evidence)


def test_inventory_does_not_confuse_missing_can_with_uart(repo):
    from factory.goals import program_inventory
    for owner, name in [("W12", "uart"), ("W18", "can_receive")]:
        write(repo, f"test/scenarios/{name}.yaml", f"package: {owner}\nprogram: programs/{name}.hex\n")
    write(repo, "programs/uart.hex", "1234")
    assert program_inventory(repo) == {"W12": {"programs/uart.hex": "present"},
                                       "W18": {"programs/can_receive.hex": "missing"}}
