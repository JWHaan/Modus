import json

import pytest

from factory.loop import checkpoint
from factory.loop.engine import ACCEPTED, BLOCKED
from factory.loop.runner import GeneratorResult, USAGE_LIMIT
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
    assert json.loads((folder / "run.json").read_text())["cost_usd"] == .75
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
