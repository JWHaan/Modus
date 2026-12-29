"""./modus status: what waits for Han, at the top of the board."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from factory import planner
from factory.loop import board
from factory.loop.engine import sign_command
from factory.loop.project import Project
from factory.loop.workspace import git
from factory.tests.test_loop_support import GOOD, commit, edit, make_engine, repo, write

NOW = datetime(2026, 12, 29, tzinfo=timezone.utc)
BRANCH = "factory/P1-20261201-000000-cd34"


def waits(repo: Path, now: datetime = NOW) -> list[str]:
    """The lines under the heading, without the indent."""
    head = board.render(Project(repo), now).split("\n\n", 1)[0]
    return [line.strip() for line in head.splitlines()[1:]]


def run_record(repo: Path, name: str, **fields: object) -> None:
    record = {"package": "W16", "role": "builder", "status": "running", "pid": os.getpid(), "attempts": 1, "cost_usd": 0.0, **fields}
    write(repo, f".factory/runs/{name}/run.json", json.dumps(record))


def branch(repo: Path, name: str, when: str) -> None:
    """A branch with one commit, which main does not contain, made at a given date."""
    git(repo, "switch", "-q", "-c", name)
    write(repo, f"work/{name.replace('/', '_')}.txt", "x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Work", env={"GIT_COMMITTER_DATE": when, "GIT_AUTHOR_DATE": when})
    git(repo, "switch", "-q", "main")


def close_every_gate(repo: Path) -> None:
    gates = {name: {"title": name, "due": "2027-01-09", "accepted": True, "date": "2026-12-20", "note": None} for name in ("G1", "G2")}
    write(repo, "factory/human_gates.yaml", yaml.safe_dump(gates, sort_keys=False))


def test_a_live_run_says_not_to_commit(repo: Path) -> None:
    run_record(repo, "r1")
    assert waits(repo)[0] == "W16 is working: do not commit on main now"


def test_a_dead_run_is_stopped_not_finished(repo: Path) -> None:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    run_record(repo, "r1", pid=proc.pid)
    lines = waits(repo)
    assert "W16 stopped, not finished: run r1" in lines and not any("is working" in line for line in lines)


def test_a_run_without_a_pid_is_taken_as_working(repo: Path) -> None:
    run_record(repo, "r1", pid=None)
    assert "W16 is working: do not commit on main now" in waits(repo)


def test_a_finished_run_waits_for_nobody(repo: Path) -> None:
    run_record(repo, "r1", status="accepted", pid=None)
    assert not any("W16" in line for line in waits(repo))


def test_an_unmerged_builder_branch_gets_its_merge_command(repo: Path) -> None:
    branch(repo, BRANCH, "2026-12-01T00:00:00Z")
    run_record(repo, "20261201-000000-cd34", status="accepted", pid=None, package="P1", commit=git(repo, "rev-parse", BRANCH).strip())
    assert f"{BRANCH} is not on main, 28 days old: merge it: git merge --no-ff -S {BRANCH}" in waits(repo)


def test_a_branch_changed_after_its_review_gets_no_merge_command(repo: Path) -> None:
    outcome = make_engine(repo, GOOD).run("P1")
    assert f"merge it: git merge --no-ff -S {outcome.branch}" in next(line for line in waits(repo) if line.startswith(outcome.branch))
    git(repo, "switch", "-q", outcome.branch)
    write(repo, "tools/a.py", "nobody reviewed this\n")
    git(repo, "commit", "-q", "-a", "--amend", "--no-edit")
    git(repo, "switch", "-q", "main")
    assert board.dashboard(Project(repo))["packages"]["P1"]["state"] == "accepted branch changed"
    line = next(line for line in waits(repo) if line.startswith(outcome.branch))
    assert "changed after its review" in line and f"git diff {outcome.commit[:12]} {outcome.branch}" in line
    assert "git merge" not in line


@pytest.mark.parametrize("fields", [None, {"status": "accepted"}, {"status": "blocked", "commit": "tip"}, {"status": "running", "commit": "tip"}])
def test_a_branch_that_no_record_accepts_gets_no_merge_command(repo: Path, fields: dict | None) -> None:
    """No record, a record from before runs stored their commit, and a run that did not end as accepted."""
    branch(repo, BRANCH, "2026-12-01T00:00:00Z")
    if fields:
        commit = {"commit": git(repo, "rev-parse", BRANCH).strip()} if "commit" in fields else {}
        run_record(repo, "20261201-000000-cd34", **{"package": "P1", **fields, **commit})
    line = next(line for line in waits(repo) if line.startswith(BRANCH))
    assert "no record here says that this commit was accepted" in line and "git merge" not in line


def test_signing_keeps_the_advice_for_a_verifier_branch_and_other_content_ends_it(repo: Path) -> None:
    outcome = make_engine(repo, edit("test/p3/test_b.py", "def test_b(): assert 0\n")).run("P3", "verifier")

    def advice() -> str:
        return next(line for line in waits(repo) if line.startswith(outcome.branch))

    assert sign_command(outcome.branch) in advice()
    git(repo, "switch", "-q", outcome.branch)
    git(repo, "commit", "-q", "--amend", "--no-edit", "--date=2026-12-01T00:00:00Z")  # as signing does: a new commit, the same files
    assert sign_command(outcome.branch) in advice()
    write(repo, "test/p3/test_b.py", "def test_b(): pass\n")
    git(repo, "commit", "-q", "-a", "--amend", "--no-edit")
    git(repo, "switch", "-q", "main")
    assert "changed after its review" in advice() and "commit --amend" not in advice()


def test_a_merged_branch_is_not_listed(repo: Path) -> None:
    branch(repo, BRANCH, "2026-12-01T00:00:00Z")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge", BRANCH)
    assert not any(BRANCH in line for line in waits(repo))


def test_a_squash_merged_branch_is_not_listed(repo: Path) -> None:
    """Git still calls such a branch unmerged: only the run named in the commit on main shows that it landed."""
    branch(repo, BRANCH, "2026-12-01T00:00:00Z")
    git(repo, "merge", "-q", "--squash", BRANCH)
    git(repo, "commit", "-q", "-m", "Work\n\nFactory-Run: 20261201-000000-cd34")
    assert BRANCH in git(repo, "branch", "--no-merged=main")
    assert not any(BRANCH in line for line in waits(repo))


def test_a_verifier_branch_says_how_to_sign_it(repo: Path) -> None:
    run_record(repo, "20261201-000000-cd34", status="needs_human", role="verifier", pid=None, package="P1")
    branch(repo, BRANCH, "2026-12-01T00:00:00Z")
    line = next(line for line in waits(repo) if line.startswith(BRANCH))
    assert line == f"{BRANCH} is not on main, 28 days old: it waits for your signature: {sign_command(BRANCH)}"
    assert "git switch factory/P1-20261201-000000-cd34 && git commit --amend --no-edit -S" in line


def test_commits_of_main_that_origin_lacks_are_counted_locally(repo: Path) -> None:
    commit(repo, "second")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    assert "main has 1 commit(s) that origin/main does not have: push them when they are ready" in waits(repo)


def test_a_missing_origin_main_is_said_not_guessed(repo: Path) -> None:
    assert "origin/main is not known here, so the commits on main cannot be compared with it" in waits(repo)


def test_the_next_open_gate_counts_days_left(repo: Path) -> None:
    assert "next open gate: G1 Gate G1, due 2027-01-09, 11 days left" in waits(repo)
    later = datetime(2027, 1, 12, tzinfo=timezone.utc)
    assert "next open gate: G1 Gate G1, due 2027-01-09, 3 days overdue" in waits(repo, later)


def test_nothing_waits_and_the_board_says_so(repo: Path) -> None:
    close_every_gate(repo)
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    text = board.render(Project(repo), NOW)
    assert text.startswith("Nothing waits for Han.\n\nID ")


def test_the_waiting_section_is_on_top(repo: Path) -> None:
    assert board.render(Project(repo), NOW).startswith("Waits for Han:\n  ")


@pytest.mark.parametrize(("name", "role", "step"), [("P1", None, GOOD), ("P3", "verifier", edit("test/p3/test_b.py", "def test_b(): assert 0\n"))])
def test_the_run_names_its_commit_in_run_json(repo: Path, name: str, role: str | None, step) -> None:
    outcome = make_engine(repo, step).run(name, role)
    record = json.loads((outcome.run_dir / "run.json").read_text())
    assert record["commit"] == outcome.commit == git(repo, "rev-parse", outcome.branch).strip()


def test_the_run_names_its_process_in_run_json(repo: Path) -> None:
    outcome = make_engine(repo, GOOD).run("P1")
    assert json.loads((outcome.run_dir / "run.json").read_text())["pid"] == os.getpid()


@pytest.mark.parametrize("how", ["merge", "squash", "amend"])
def test_landed_tests_make_the_package_ready(repo: Path, how: str) -> None:
    """The verifier's record says needs_human for ever. Once its run is on main, only the package's state counts.

    Another run has landed before, as on the real main: only this run may count.
    """
    commit(repo, "Other work\n\nFactory-Run: 20261101-000000-ab12")
    outcome = make_engine(repo, edit("test/p3/test_b.py", "def test_b(): assert 0\n")).run("P3", "verifier")
    assert outcome.status == "needs_human", outcome.reason

    def look() -> tuple[str, bool, str | None]:
        snapshot = board.dashboard(Project(repo))
        task = next(t for t in planner.priorities(snapshot, NOW) if t["package"] == "P3")
        return snapshot["packages"]["P3"]["state"], task["dispatchable"], task["role"]

    assert look() == ("needs human review", False, None)
    if how == "amend":  # as Han does to sign it: a new commit with the same trailers
        git(repo, "switch", "-q", outcome.branch)
        git(repo, "commit", "-q", "--amend", "--no-edit", "--date=2026-12-01T00:00:00Z")
        git(repo, "switch", "-q", "main")
        assert look() == ("needs human review", False, None)
    if how == "squash":
        git(repo, "merge", "-q", "--squash", outcome.branch)
        git(repo, "commit", "-q", "-m", f"Tests\n\nFactory-Run: {outcome.run_dir.name}")
    else:
        git(repo, "merge", "-q", "--no-ff", "-m", "Land the tests", outcome.branch)
    assert look() == ("ready", True, None)
