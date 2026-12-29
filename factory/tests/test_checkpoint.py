import json
from datetime import datetime, timezone

import pytest

from factory.env import ToolError
from factory.loop import board, checkpoint, engine
from factory.loop.engine import ACCEPTED, BLOCKED
from factory.loop.project import Project
from factory.loop.runner import GeneratorResult, USAGE_LIMIT
from factory.loop.workspace import git
from factory.tests.test_loop_support import FakeGates, FakeReviewer, GOOD, commit, make_engine, repo, write


def interrupted(repo, monkeypatch):
    monkeypatch.setattr(checkpoint, "tools", lambda: "original")
    reviewer = FakeReviewer(session=GeneratorResult(USAGE_LIMIT, cost_usd=0.25))
    def interrupt(_):
        raise KeyboardInterrupt("interrupted while waiting")
    loop = make_engine(repo, GOOD, cost=0.5, reviewer=reviewer, wait=interrupt)
    with pytest.raises(KeyboardInterrupt):
        loop.run("P1")
    return next((repo / ".factory/runs").iterdir())


def test_resume_only_review(repo, monkeypatch):
    folder = interrupted(repo, monkeypatch)
    gates, reviewer = FakeGates(), FakeReviewer()
    loop = make_engine(repo, reviewer=reviewer, gates=gates)
    with checkpoint.exclusive(folder):
        assert loop.resume(folder.name).status == BLOCKED
    result = loop.resume(folder.name)
    assert result.status == ACCEPTED, result.reason
    assert not gates.roots and len(reviewer.prompts) == 1
    data = json.loads((folder / "run.json").read_text())
    assert data["cost_usd"] == .75 and data["commit"] == git(repo, "rev-parse", result.branch).strip()
    assert loop.resume(folder.name).status == BLOCKED


def test_stale_inputs(repo, monkeypatch):
    folder = interrupted(repo, monkeypatch)
    reviewer = FakeReviewer()
    loop = make_engine(repo, reviewer=reviewer)
    monkeypatch.setattr(checkpoint, "tools", lambda: "different")
    assert loop.resume(folder.name).status == BLOCKED
    monkeypatch.setattr(checkpoint, "tools", lambda: "original")
    write(folder / "ws", "tools/a.py", "bad")
    assert loop.resume(folder.name).status == BLOCKED
    GOOD(folder / "ws")
    commit(repo)
    assert loop.resume(folder.name).status == BLOCKED
    assert not reviewer.prompts


def test_no_replay_of_billed_session_or_missing_checkpoint(repo, monkeypatch):
    folder = interrupted(repo, monkeypatch)
    data = json.loads((folder / "run.json").read_text())
    loop = make_engine(repo)
    for change in [{"phase": "review in flight"}, {"checkpoint": ""}, {"cost_usd": 9999}, {"gates": []}]:
        write(folder, "run.json", json.dumps({**data, **change}))
        assert loop.resume(folder.name).status == BLOCKED
    assert not loop.reviewer.prompts


def test_reviewer_can_still_reject(repo, monkeypatch):
    folder = interrupted(repo, monkeypatch)
    reviewer = FakeReviewer({"approve": False, "problems": [{"file": "tools/a.py", "problem": "Incorrect answer"}]})
    result = make_engine(repo, reviewer=reviewer).resume(folder.name)
    assert result.status == "rejected"
    assert not result.branch
    assert len(reviewer.prompts) == 1


@pytest.mark.parametrize("problem", [ToolError("git update-ref failed: disk full"), KeyboardInterrupt()])
def test_a_resume_that_fails_at_the_end_is_not_left_running(repo, monkeypatch, problem):
    folder = interrupted(repo, monkeypatch)
    loop = make_engine(repo)

    def fail(*_):
        raise problem

    monkeypatch.setattr(loop, "_finish", fail)
    if isinstance(problem, ToolError):
        result = loop.resume(folder.name)
        assert result.status == BLOCKED and "disk full" in result.reason
    else:
        with pytest.raises(KeyboardInterrupt):
            loop.resume(folder.name)
    data = json.loads((folder / "run.json").read_text())
    assert data["status"] == BLOCKED and data["phase"] == "reviewed" and not data["branch"]
    assert ("disk full" if isinstance(problem, ToolError) else "interrupted") in data["reason"]
    assert not any("working" in line for line in board.waiting(Project(repo), datetime.now(timezone.utc)))


@pytest.mark.parametrize("resumed", [True, False])
@pytest.mark.parametrize("full", ["once", "from then on"])
def test_a_last_save_that_fails_leaves_a_blocked_record_with_its_branch(repo, monkeypatch, resumed, full):
    """The branch exists by then. The record must name it and must not count as a run that still works."""
    name = interrupted(repo, monkeypatch).name if resumed else None
    save, failed = engine._save, []

    def disk_full(folder, record):
        if record.status == ACCEPTED or failed and full != "once":
            failed.append(record.status)
            raise OSError("disk full")
        save(folder, record)

    monkeypatch.setattr(engine, "_save", disk_full)
    loop = make_engine(repo, GOOD)
    result = loop.resume(name) if resumed else loop.run("P1")
    assert failed and result.status == BLOCKED
    assert git(repo, "rev-parse", result.branch).strip() == result.commit
    assert "disk full" in result.reason
    data = json.loads((result.run_dir / "run.json").read_text())
    assert (data["status"], data["branch"], data["commit"]) == (BLOCKED, result.branch, result.commit) and data["reason"]
    lines = board.waiting(Project(repo), datetime.now(timezone.utc))
    assert not any("is working" in line or "git merge" in line for line in lines)
    assert board.dashboard(Project(repo))["packages"]["P1"]["run"]["status"] == BLOCKED


@pytest.mark.parametrize("resumed", [True, False])
def test_a_branch_that_cannot_be_made_is_not_named(repo, monkeypatch, resumed):
    name = interrupted(repo, monkeypatch).name if resumed else None
    real = engine.git

    def refuse(root, *args, **options):
        if args[0] == "update-ref":
            raise ToolError("git update-ref failed: disk full")
        return real(root, *args, **options)

    monkeypatch.setattr(engine, "git", refuse)
    loop = make_engine(repo, GOOD)
    result = loop.resume(name) if resumed else loop.run("P1")
    data = json.loads((result.run_dir / "run.json").read_text())
    assert result.status == data["status"] == BLOCKED and "disk full" in data["reason"]
    assert result.branch is data["branch"] is data["commit"] is None


def test_a_resume_can_wait_for_quota_twice(repo, monkeypatch):
    folder = interrupted(repo, monkeypatch)
    loop = make_engine(repo, reviewer=FakeReviewer(session=GeneratorResult(USAGE_LIMIT)), wait=lambda _: None)
    result = loop.resume(folder.name)
    data = json.loads((folder / "run.json").read_text())
    assert result.status == data["status"] == BLOCKED and data["phase"] == "review" and data["checkpoint"]
    assert make_engine(repo).resume(folder.name).status == ACCEPTED


def test_a_run_killed_inside_a_paid_review_cannot_be_resumed(repo, monkeypatch):
    """The provider may have charged for the session, so nothing may ask for it a second time."""
    monkeypatch.setattr(checkpoint, "tools", lambda: "original")
    saved = {}

    class Killed(FakeReviewer):
        def review(self, prompt, root, limits):
            path = next((repo / ".factory/runs").glob("*/run.json"))
            saved[path] = path.read_text()  # what a kill at this moment leaves
            raise KeyboardInterrupt("killed")

    with pytest.raises(KeyboardInterrupt):
        make_engine(repo, GOOD, reviewer=Killed()).run("P1")
    (path, text), = saved.items()
    assert json.loads(text)["status"] == "running" and json.loads(text)["checkpoint"]
    loop = make_engine(repo)
    for left in (path.read_text(), text):  # stopped with Ctrl-C, and killed at once
        path.write_text(left)
        result = loop.resume(path.parent.name)
        assert (result.status, result.reason) == (BLOCKED, "no reusable review checkpoint")
    assert not loop.reviewer.prompts


def test_a_run_owns_its_directory_while_it_works(repo):
    refused = []

    def step(ws):
        GOOD(ws)
        with pytest.raises(ToolError, match="another process owns this run"):
            with checkpoint.exclusive(ws.parent):
                pass
        refused.append(ws.parent)

    outcome = make_engine(repo, step).run("P1")
    assert outcome.status == ACCEPTED and refused == [outcome.run_dir], outcome.reason
