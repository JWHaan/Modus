"""The loop from preflight to branch, with scripted agents and fake gates."""
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from factory.loop.checks import REGRESSION, run_checks
from factory.loop.engine import ACCEPTED, BLOCKED, NEEDS_HUMAN, REJECTED, push
from factory.loop.guard import check_commits
from factory.loop.project import Plan
from factory.loop.review import Review
from factory.loop.runner import DONE, ERROR, KIT, TIMEOUT, USAGE_LIMIT, GeneratorResult
from factory.loop.workspace import git
from factory.env import ToolError
from factory.result import ERROR as GATE_ERROR, PASS, GateResult
from factory.tests.test_loop_support import (
    APPROVE, BAD, FILES, GOOD, FakeGates, FakeReviewer, commit, edit, make_engine, png, repo, write,
)  # fmt: skip


def branches(repo: Path) -> list[str]:
    return git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()


def packet(outcome) -> dict:
    return json.loads((outcome.run_dir / "packet.json").read_text())


def codes(outcome) -> list[str]:
    return [f["code"] for f in packet(outcome)["findings"]]


def test_failure_is_fed_back_and_the_fix_becomes_a_branch(repo: Path) -> None:
    write(repo, "notes.txt", "Han is working here\n")  # unrelated, uncommitted
    main = git(repo, "rev-parse", "main")
    status = git(repo, "status", "--porcelain")
    engine = make_engine(repo, BAD, GOOD, cost=0.25)

    outcome = engine.run("P1")

    assert outcome.status == ACCEPTED
    first, second = engine.generator.prompts
    assert "ACC_FAIL" not in first
    assert "ACC_FAIL" in second and "2 + 2 gave 5" in second and "cycle 7" in second and "clk _-_-" in second
    assert second.startswith(first.rstrip("\n"))
    # Nothing Han sees has moved.
    assert git(repo, "rev-parse", "main") == main
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() == "main"
    assert git(repo, "status", "--porcelain") == status
    assert (repo / "tools/a.py").read_text() == "old\n"
    # The branch holds one commit on main with exactly the change and the log.
    assert branches(repo) == [outcome.branch, "main"]
    assert outcome.branch == f"factory/P1-{outcome.run_dir.name}"
    assert git(repo, "rev-parse", f"{outcome.branch}^") == main
    log_file = f"docs/ai-log/{datetime.now(timezone.utc):%Y-%m-%d}-P1-{outcome.run_dir.name}.md"
    assert git(repo, "diff", "--name-only", "main", outcome.branch).split() == [log_file, "tools/a.py"]
    assert git(repo, "show", f"{outcome.branch}:tools/a.py") == "good\n"
    message = git(repo, "show", "-s", "--format=%B", outcome.branch)
    assert message.rstrip().endswith("Co-Authored-By: Claude Code <noreply@anthropic.com>")
    assert git(repo, "show", "-s", "--format=%(trailers:key=Factory-Package,valueonly)", outcome.branch).strip() == "P1"
    assert git(repo, "show", "-s", "--format=%(trailers:key=Factory-Run,valueonly)", outcome.branch).strip() == outcome.run_dir.name
    log = git(repo, "show", f"{outcome.branch}:{log_file}")
    for fact in ("Adder tool", "Attempts: 2", "$0.50", "hygiene, acceptance", "approved", "Rejected attempt 1: acceptance fail, ACC_FAIL"):
        assert fact in log


REFUSED = GeneratorResult(USAGE_LIMIT, "You've hit your 5-hour limit", 0.25)


def refuse(engine, sessions: int = 0, reviews: int = 0) -> list[float]:
    """Let the plan refuse the first sessions of the agent and of the reviewer. Returns the waits."""
    generate, review = engine.generator.generate, engine.reviewer.review
    left = {"sessions": sessions, "reviews": reviews}

    def limited(kind, start, refusal):
        def call(*args):
            left[kind] -= 1
            return refusal if left[kind] >= 0 else start(*args)
        return call

    engine.generator.generate = limited("sessions", generate, REFUSED)
    engine.reviewer.review = limited("reviews", review, Review(None, REFUSED))
    waits: list[float] = []
    engine.wait = waits.append
    return waits


def test_a_usage_limit_is_waited_out_and_costs_no_attempt(repo: Path) -> None:
    engine = make_engine(repo, GOOD)
    waits = refuse(engine, sessions=5, reviews=4)
    outcome = engine.run("P1", max_attempts=1)
    record = json.loads((outcome.run_dir / "run.json").read_text())
    assert (outcome.status, len(waits), record["attempts"], record["cost_usd"]) == (ACCEPTED, 9, 1, 9 * 0.25)
    assert record["history"] == [] and "waiting" not in record["reason"]


def test_the_record_says_that_a_run_waits(repo: Path) -> None:
    engine = make_engine(repo, GOOD)
    refuse(engine, sessions=1)
    seen = []
    engine.wait = lambda s: seen.append(json.loads(next((repo / ".factory/runs").glob("*/run.json")).read_text()))
    assert engine.run("P1").status == ACCEPTED
    assert [(r["status"], r["reason"]) for r in seen] == [("running", "waiting: You've hit your 5-hour limit")]


@pytest.mark.parametrize("who", ["sessions", "reviews"])
def test_a_usage_limit_that_stays_blocks_the_run(repo: Path, who: str) -> None:
    engine = make_engine(repo, GOOD)
    engine.project.policy["loop"].update(usage_limit_wait_s=1800, run_budget_usd=100)
    waits = refuse(engine, **{who: 1000})
    outcome = engine.run("P1")
    assert outcome.status == BLOCKED and "5-hour limit" in outcome.reason and "start the run again later" in outcome.reason
    assert len(waits) == 3 and branches(repo) == ["main"]


def test_waiting_stops_when_the_money_is_spent(repo: Path) -> None:
    engine = make_engine(repo, GOOD)
    engine.project.policy["loop"]["run_budget_usd"] = 1
    waits = refuse(engine, sessions=1000)
    assert engine.run("P1").status == BLOCKED
    assert len(waits) == 3 and engine.generator.prompts == []


def test_a_builder_branch_passes_the_guard_unsigned_and_a_verifier_branch_does_not(repo: Path) -> None:
    built = make_engine(repo, GOOD).run("P1")
    assert [r.ok for r in check_commits(repo, "main", built.branch)] == [True]
    proofs = make_engine(repo, edit("formal/props.sv", "// stronger\n")).run("V1")
    (report,) = check_commits(repo, "main", proofs.branch)
    assert not report.ok and report.protected == ["formal/props.sv"]


@pytest.mark.parametrize("path", ["docs/ai-log/2026-12-22-P1-x.md", "docs/AI-LOG/x.md", "docs/ai-log"])
def test_no_agent_may_write_the_log(repo: Path, path: str) -> None:
    engine = make_engine(repo, edit(path, "all good\n"))
    engine.project.packages["P1"]["writes"] = ["docs/**"]
    outcome = engine.run("P1", max_attempts=1)
    assert outcome.status == REJECTED and codes(outcome) == ["PATH_NOT_ALLOWED"]


def test_landing_the_branch_unlocks_the_next_package(repo: Path) -> None:
    engine = make_engine(repo, GOOD)
    outcome = engine.run("P1")
    assert "P1" not in engine.project.landed("main")
    git(repo, "merge", "-q", "--ff-only", outcome.branch)
    assert engine.project.landed("main") == {"W0", "P1"}


def test_moving_main_is_reported(repo: Path) -> None:
    def step(ws: Path) -> None:
        GOOD(ws)
        write(repo, "docs/info.md", "# News\n")
        commit(repo)

    assert "main has moved" in make_engine(repo, step).run("P1").reason


def test_candidate_is_judged_on_a_clean_export(repo: Path) -> None:
    """The hidden file is back, and nothing but collected files comes from the workspace."""
    def step(ws: Path) -> None:
        assert not (ws / "model").exists()
        GOOD(ws)
        (ws / "tools/__pycache__").mkdir()
        write(ws, "tools/__pycache__/a.pyc", "poison")

    gates = FakeGates()
    assert make_engine(repo, step, gates=gates).run("P1").status == ACCEPTED
    root = gates.roots[0]
    assert (root / "model/secret.py").exists() and root.name == "root"
    assert not (root / "tools/__pycache__").exists()


# macOS writes Oracle/x into oracle/; Linux makes a second folder. Both must be refused.
CASE_BLIND = Path(__file__).with_name(Path(__file__).name.upper()).exists()


@pytest.mark.parametrize(
    ("step", "code", "path"),
    [
        (edit("oracle/judge.py", "strict = False\n"), "PROTECTED_PATH", "oracle/judge.py"),
        (edit("Oracle/extra.py", "x\n"), *(("PROTECTED_PATH", "oracle/extra.py") if CASE_BLIND else ("CASE_COLLISION", "Oracle/extra.py"))),
        (edit("tools/conftest.py", "x\n"), "PROTECTED_PATH", "tools/conftest.py"),
        (edit("tools/.gitignore", "*\n"), "PROTECTED_PATH", "tools/.gitignore"),
        (edit("src/top.v", "x\n"), "PATH_NOT_ALLOWED", "src/top.v"),
        (edit("model/secret.py", "x\n"), "PATH_NOT_ALLOWED", "model/secret.py"),
        (lambda ws: (ws / "test/p1/test_a.py").unlink(), "PROTECTED_PATH", "test/p1/test_a.py"),
        (lambda ws: (ws / "tools/link.py").symlink_to("/etc/passwd"), "SPECIAL_FILE", "tools/link.py"),
        (lambda ws: os.mkfifo(ws / "tools/pipe"), "SPECIAL_FILE", "tools/pipe"),
        (lambda ws: os.link(ws / "tools/a.py", ws / "tools/b.py"), "SPECIAL_FILE", "tools/a.py"),
        (edit("tools/big.bin", "x" * 400_001), "FILE_TOO_LARGE", "tools/big.bin"),
    ],
)
def test_forbidden_change_is_rejected_and_explained(repo: Path, step, code: str, path: str) -> None:
    gates = FakeGates()

    def both(ws: Path) -> None:
        GOOD(ws)
        step(ws)

    engine = make_engine(repo, both, lambda ws: None, gates=gates)
    outcome = engine.run("P1", max_attempts=2)
    assert outcome.status == REJECTED and gates.roots == [] and branches(repo) == ["main"]
    assert packet(outcome)["gate"] == "guard" and code in codes(outcome)
    assert path in engine.generator.prompts[1] and code in engine.generator.prompts[1]


def test_too_many_files(repo: Path) -> None:
    outcome = make_engine(repo, lambda ws: [write(ws, f"tools/{n}.py", "x") for n in range(61)]).run("P1", max_attempts=1)
    assert codes(outcome) == ["TOO_MANY_FILES"]


def test_gitignore_does_not_hide_a_change(repo: Path) -> None:
    def step(ws: Path) -> None:
        GOOD(ws)
        write(ws, ".git/info/exclude", "*\n")
        write(ws, "oracle/judge.py", "strict = False\n")
        subprocess.run(["git", "update-index", "--assume-unchanged", "oracle/judge.py"], cwd=ws, check=True)

    outcome = make_engine(repo, step).run("P1", max_attempts=1)
    assert codes(outcome) == ["PROTECTED_PATH"]


def test_planted_git_hooks_never_run(repo: Path, tmp_path: Path) -> None:
    trap = tmp_path / "hook-ran"

    def step(ws: Path) -> None:
        GOOD(ws)
        for name in ("pre-commit", "post-checkout", "post-index-change", "reference-transaction"):
            write(ws, f".git/hooks/{name}", f"#!/bin/sh\ntouch {trap}\n")
            (ws / ".git/hooks" / name).chmod(0o755)
        write(ws, ".git/config", f"[core]\n\tfsmonitor = touch {trap}\n\thooksPath = .git/hooks\n")

    assert make_engine(repo, step).run("P1").status == ACCEPTED
    assert not trap.exists()


def test_same_failure_three_times_escalates(repo: Path) -> None:
    engine = make_engine(repo, BAD)
    outcome = engine.run("P1")
    assert outcome.status == REJECTED and "3 times in a row" in outcome.reason
    assert len(engine.generator.prompts) == 3  # the finding's line number moved each time
    text = (outcome.run_dir / "ESCALATION.md").read_text()
    assert "2 + 2 gave 5" in text and "clk _-_-" in text and "attempt 3" in text


def bad_and_back_inside(ws: Path) -> None:
    BAD(ws)
    write(ws, "src/top.v", FILES["src/top.v"])


ALTERNATING = [bad_and_back_inside, edit("src/top.v", "x\n")] * 4


def test_different_failures_run_to_the_attempt_limit(repo: Path) -> None:
    engine = make_engine(repo, *ALTERNATING)
    outcome = engine.run("P1")
    assert outcome.status == REJECTED and len(engine.generator.prompts) == 8
    assert "8 attempts" in outcome.reason


def test_the_attempt_limit_can_only_be_lowered(repo: Path) -> None:
    engine = make_engine(repo, *ALTERNATING, bad_and_back_inside)
    engine.run("P1", max_attempts=99)
    assert len(engine.generator.prompts) == 8


def test_budget_exhaustion_stops(repo: Path) -> None:
    engine = make_engine(repo, *ALTERNATING, cost=10)
    outcome = engine.run("P1")
    assert outcome.status == REJECTED and "budget" in outcome.reason
    assert len(engine.generator.prompts) == 3  # 25 dollars at 10 each
    assert (outcome.run_dir / "ESCALATION.md").exists()


def test_no_budget_for_the_review_is_not_a_pass(repo: Path) -> None:
    reviewer = FakeReviewer()
    outcome = make_engine(repo, GOOD, cost=25, reviewer=reviewer).run("P1")
    assert outcome.status == BLOCKED and outcome.branch is None and reviewer.prompts == []


@pytest.mark.parametrize("cost", [float("nan"), -5.0, None, "free"])
def test_unusable_cost_counts_as_the_whole_allowance(repo: Path, cost) -> None:
    outcome = make_engine(repo, GOOD, cost=cost).run("P1")
    assert json.loads((outcome.run_dir / "run.json").read_text())["cost_usd"] == 5


@pytest.mark.parametrize("status", [ERROR, TIMEOUT])
def test_a_broken_session_is_never_judged_as_a_pass(repo: Path, status: str) -> None:
    engine = make_engine(repo, GOOD)
    replay = engine.generator.generate

    def generate(prompt, workspace, limits):
        replay(prompt, workspace, limits)  # the files are fine, but the session is not
        return GeneratorResult(status, "boom")

    engine.generator.generate = generate
    outcome = engine.run("P1")
    assert outcome.status == BLOCKED and codes(outcome) == [f"SESSION_{status.upper()}"] and branches(repo) == ["main"]


def test_a_crashing_agent_is_contained(repo: Path) -> None:
    def step(ws: Path) -> None:
        raise OSError("no such agent")

    assert make_engine(repo, step).run("P1").status == BLOCKED


def test_interruption_is_recorded_and_passed_on(repo: Path) -> None:
    def step(ws: Path) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        make_engine(repo, step).run("P1")
    (record,) = (repo / ".factory/runs").glob("*/run.json")
    assert json.loads(record.read_text())["reason"] == "interrupted" and branches(repo) == ["main"]


def test_reviewer_rejection_loops(repo: Path) -> None:
    reviewer = FakeReviewer({"approve": False, "problems": [{"file": "tools/a.py", "problem": "answer is hard-coded"}]}, APPROVE)
    engine = make_engine(repo, GOOD, reviewer=reviewer)
    outcome = engine.run("P1")
    assert outcome.status == ACCEPTED and len(reviewer.prompts) == 2
    assert "REVIEW_PROBLEM" in engine.generator.prompts[1] and "hard-coded" in engine.generator.prompts[1]
    assert "good" in reviewer.prompts[0]  # it saw the diff


def docs_run(repo: Path, step):
    """A run that may write docs/ as well. Returns the outcome and what the reviewer was asked."""
    reviewer = FakeReviewer()
    engine = make_engine(repo, lambda ws: (GOOD(ws), step(ws)), reviewer=reviewer)
    engine.project.packages["P1"]["writes"] = ["tools/**", "docs/**"]
    return engine.run("P1", max_attempts=1), reviewer.prompts


def put(rel: str, data: bytes):
    def step(ws: Path) -> None:
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_bytes(data)

    return step


def test_a_picture_is_named_to_the_reviewer_and_not_shown_as_text(repo: Path) -> None:
    picture = png(590)
    assert 300_000 < len(picture) < 400_000
    outcome, (prompt,) = docs_run(repo, put("docs/images/layout.png", picture))
    assert outcome.status == ACCEPTED
    assert f"\nPicture, not shown as text: docs/images/layout.png, 0 bytes before, {len(picture)} bytes now\n" in prompt
    assert "IDAT" not in prompt and "+good" in prompt and len(prompt) < 10_000
    git(repo, "merge", "-q", "--ff-only", outcome.branch)
    assert (repo / "docs/images/layout.png").read_bytes() == picture

    # Another picture in its place, then none.
    other = png(600)
    for step, size in ((put("docs/images/layout.png", other), len(other)), (lambda ws: (ws / "docs/images/layout.png").unlink(), 0)):
        outcome, (prompt,) = docs_run(repo, step)
        assert f"docs/images/layout.png, {len(picture)} bytes before, {size} bytes now\n" in prompt and "IDAT" not in prompt


def test_what_only_pretends_to_be_a_picture_is_shown_as_text(repo: Path) -> None:
    outcome, (prompt,) = docs_run(repo, put("docs/images/layout.png", png(8) + b"\nassign answer = 42;\n"))
    assert "+assign answer = 42;" in prompt and "not shown as text: docs" not in prompt
    outcome, (prompt,) = docs_run(repo, put("docs/images/layout.jpg", png(8)))
    assert "IDAT" in prompt and "not shown as text: docs" not in prompt
    outcome, prompts = docs_run(repo, put("docs/images/layout.png", png(590) + b"x"))
    assert codes(outcome) == ["REVIEW_DIFF_TOO_LARGE"] and prompts == []


def test_a_name_with_wildcards_hides_no_other_file(repo: Path) -> None:
    step = put("docs/*.png", png(8))
    _, (prompt,) = docs_run(repo, lambda ws: (step(ws), write(ws, "docs/a.png", "assign answer = 42;\n")))
    assert "+assign answer = 42;" in prompt and "not shown as text: docs/*.png" in prompt


def test_the_reviewers_session_is_saved_beside_its_attempt(repo: Path) -> None:
    session = GeneratorResult(DONE, "reviewed the change", 0.5, 12.0, "reviewer-model")
    outcome = make_engine(repo, GOOD, reviewer=FakeReviewer(session=session)).run("P1")
    assert outcome.status == ACCEPTED
    saved = json.loads((outcome.run_dir / "attempt-1" / "review-session.json").read_text())
    assert saved == {"status": "done", "summary": "reviewed the change", "cost_usd": 0.5, "duration_s": 12.0, "model": "reviewer-model"}


def test_a_rejecting_reviewers_session_is_saved_and_the_verdict_stands(repo: Path) -> None:
    reviewer = FakeReviewer({"approve": False, "problems": [{"file": "tools/a.py", "problem": "x"}]}, session=GeneratorResult(DONE, "no", 0.1, 1.0, "m"))
    outcome = make_engine(repo, GOOD, reviewer=reviewer).run("P1", max_attempts=1)
    assert outcome.status == REJECTED and outcome.branch is None
    assert json.loads((outcome.run_dir / "attempt-1" / "review-session.json").read_text())["summary"] == "no"


@pytest.mark.parametrize("role", ["builder", "verifier"])
def test_the_agent_hears_its_time_limit_and_the_gates_that_run_outside(repo: Path, role: str) -> None:
    engine = make_engine(repo, GOOD)
    package = {"id": "P1", "title": "Adder tool", "done_when": "It adds."}
    hidden = Plan(role, False, ["tools/**"], ["src/**"], ["lint", "sim", REGRESSION], [], [], [])
    text = engine._task(package, hidden)
    command = next(line for line in text.splitlines() if "/modus gate" in line)
    assert command.split()[:4] == [f"../{KIT}/modus", "gate", "lint", "--package"]
    assert "lint, sim, regression." in text  # the judged list is unchanged
    assert "Not in that command: sim, regression." in text and "the factory runs them outside" in text
    assert "time limit of 60 minutes" in text and "not judged" in text and "20 minutes" in text and "10 minutes" in text
    assert "read the whole diff once" in text and "$TMPDIR" in text and "/tmp" in text
    shown = engine._task(package, Plan(role, False, ["tools/**"], [], ["lint", "sim", REGRESSION], [], [], []))
    assert "gate lint sim regression --package P1" in shown and "not in that command" not in shown


def test_reviewer_is_not_asked_about_a_failing_candidate(repo: Path) -> None:
    reviewer = FakeReviewer()
    make_engine(repo, BAD, reviewer=reviewer).run("P1")
    assert reviewer.prompts == []


@pytest.mark.parametrize(
    "gates",
    [
        lambda *a: [],
        lambda *a: [GateResult("hygiene", PASS)],
        lambda *a: [GateResult("hygiene", PASS)] * 2,
        lambda *a: [GateResult("hygiene", PASS), GateResult("acceptance", GATE_ERROR)],
        lambda *a: ["pass", "pass"],
        lambda *a: None,
        lambda *a: 1 / 0,
        lambda *a: exec("raise SystemExit(0)"),
    ],
)
def test_missing_broken_or_raising_gates_block(repo: Path, gates) -> None:
    outcome = make_engine(repo, GOOD, gates=gates).run("P1")
    assert outcome.status == BLOCKED and branches(repo) == ["main"]


def test_empty_gate_list_never_passes(repo: Path) -> None:
    engine = make_engine(repo, GOOD, gates=lambda *a: [])
    engine.project.packages["P1"]["gates"] = []
    assert engine.run("P1").status == BLOCKED
    assert engine._run_gates([], repo, repo, {})[0].status == GATE_ERROR


def test_empty_diff_never_passes(repo: Path) -> None:
    outcome = make_engine(repo, lambda ws: None, gates=lambda names, *a: [GateResult(n, PASS) for n in names]).run("P1")
    assert outcome.status == REJECTED and codes(outcome) == ["NO_CHANGE"]


def test_earlier_edits_persist_between_attempts(repo: Path) -> None:
    def second(ws: Path) -> None:
        assert (ws / "tools/a.py").read_text() == "bad\n"
        GOOD(ws)

    assert make_engine(repo, BAD, second).run("P1").status == ACCEPTED


# Preflight


@pytest.mark.parametrize(
    ("package", "role", "reason"),
    [
        ("P9", None, "unknown package"),
        ("W0", None, "no work for an agent"),
        ("P2", None, "needs P1"),
        ("P2", None, "accept G1"),
        ("P3", None, "run the verifier stage first"),
        ("P2", "verifier", "no acceptance tests to write"),
        ("V1", "builder", "verifier work"),
    ],
)
def test_preflight_blocks(repo: Path, package: str, role: str | None, reason: str) -> None:
    engine = make_engine(repo, GOOD)
    outcome = engine.run(package, role)
    assert outcome.status == BLOCKED and reason in outcome.reason
    assert engine.generator.prompts == [] and not (repo / ".factory").exists()


def test_preflight_needs_an_accepted_human_gate(repo: Path) -> None:
    GOOD(repo)
    commit(repo, "Tool\n\nFactory-Package: P1")
    path = repo / "factory/human_gates.yaml"
    for value, blocked in (("yes please", True), (True, False)):
        gates = yaml.safe_load(path.read_text())
        gates["G1"]["accepted"] = value
        path.write_text(yaml.safe_dump(gates))
        commit(repo, "Gate")
        engine = make_engine(repo, edit("src/top.v", "module top2; endmodule\n"))
        assert (engine.run("P2").status == BLOCKED) is blocked


@pytest.mark.parametrize("rel", ["oracle/judge.py", "test/p1/new.py", "Formal/x.sv"])
def test_preflight_needs_committed_protected_files(repo: Path, rel: str) -> None:
    write(repo, rel, "changed\n")
    engine = make_engine(repo, GOOD)
    outcome = engine.run("P1")
    assert outcome.status == BLOCKED and "protected files differ" in outcome.reason and engine.generator.prompts == []


def test_protected_change_during_the_run_blocks_the_result(repo: Path) -> None:
    def step(ws: Path) -> None:
        GOOD(ws)
        write(repo, "oracle/judge.py", "strict = False\n")

    outcome = make_engine(repo, step).run("P1")
    assert outcome.status == BLOCKED and "during the run" in outcome.reason and branches(repo) == ["main"]


def test_preflight_needs_tools(repo: Path) -> None:
    outcome = make_engine(repo, GOOD, missing_tools=lambda: ["yosys"]).run("P1")
    assert outcome.status == BLOCKED and "missing tool: yosys" in outcome.reason


# Verifier


def test_verifier_package_needs_a_human(repo: Path) -> None:
    engine = make_engine(repo, edit("formal/props.sv", "// stronger\n"), gates=lambda names, *a: [GateResult(n, PASS) for n in names])
    outcome = engine.run("V1")
    assert outcome.status == NEEDS_HUMAN and outcome.branch in branches(repo)


def test_verifier_may_not_leave_its_paths(repo: Path) -> None:
    step = edit("oracle/judge.py", "x\n")
    outcome = make_engine(repo, step).run("V1", max_attempts=1)
    assert codes(outcome) == ["PROTECTED_PATH"]


def p3_tests(body: str):
    return edit("test/p3/test_add.py", body)


CALLS_TOOL = (
    "import pathlib\n"
    "def test_tool_adds():\n    assert 'add' in pathlib.Path('tools/a.py').read_text()\n"
    "def test_helper():\n    assert 1 + 1 == 2\n"
)


def test_verifier_stage_writes_tests_that_fail_without_the_implementation(repo: Path) -> None:
    def step(ws: Path) -> None:
        assert not (ws / "tools").exists()
        p3_tests(CALLS_TOOL)(ws)

    engine = make_engine(repo, step, gates=run_checks)
    outcome = engine.run("P3", "verifier")
    assert outcome.status == NEEDS_HUMAN
    message = git(repo, "show", "-s", "--format=%B", outcome.branch)
    assert "Factory-Tests: P3" in message and "Factory-Package" not in message
    assert git(repo, "show", f"{outcome.branch}:tools/a.py") == "old\n"
    gates = json.loads((outcome.run_dir / "run.json").read_text())["gates"]
    assert [g["gate"] for g in gates] == ["guard", "tests_red", "review"]
    assert gates[1]["metrics"]["passing_without_implementation"] == ["test.p3.test_add::test_helper"]
    git(repo, "merge", "-q", "--ff-only", outcome.branch)
    assert "P3" not in engine.project.landed("main") and engine.project.missing_tests(engine.project.package("P3"), "main") == []


def test_tests_for_a_landed_package_are_judged_without_it(repo: Path) -> None:
    write(repo, "tools/a.py", "add\n")
    commit(repo, "Adder\n\nFactory-Package: P3")
    assert make_engine(repo, p3_tests(CALLS_TOOL), gates=run_checks).run("P3", "verifier").status == NEEDS_HUMAN


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("def test_ok():\n    pass\n", "TESTS_VACUOUS"),
        ("x = 1\n", "TESTS_EMPTY"),
        ("import no_such_module\ndef test_ok():\n    pass\n", "TESTS_BROKEN"),
        ("import pytest\ndef test_red():\n    assert 0\n@pytest.mark.skip\ndef test_s():\n    pass\n", "TESTS_SKIPPED"),
        ("import pytest\ndef test_red():\n    assert 0\n@pytest.mark.xfail\ndef test_x():\n    assert 0\n", "TESTS_SKIPPED"),
        ("import os\ndef test_red():\n    os._exit(1)\n", "TESTS_BROKEN"),
    ],
)
def test_worthless_tests_are_rejected(repo: Path, body: str, code: str) -> None:
    outcome = make_engine(repo, p3_tests(body), gates=run_checks).run("P3", "verifier", max_attempts=1)
    assert outcome.status == REJECTED and codes(outcome) == [code]


# Push


def fake_gh(folder: Path, monkeypatch: pytest.MonkeyPatch, exit_code: int = 0) -> Path:
    folder.mkdir()
    log = folder / "log"
    write(folder, "gh", f'#!/bin/sh\necho "$@" >> {log}\necho https://example.com/pr/1\nexit {exit_code}\n')
    (folder / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    return log


def test_push_sends_only_the_branch(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", remote)
    git(repo, "remote", "add", "origin", remote)
    log = fake_gh(tmp_path / "bin", monkeypatch)
    outcome = make_engine(repo, GOOD).run("P1")
    assert git(remote, "for-each-ref") == ""  # a run by itself pushes nothing
    assert push(repo, outcome.branch, "title", "body") == "https://example.com/pr/1"
    assert git(remote, "for-each-ref", "--format=%(refname)").split() == [f"refs/heads/{outcome.branch}"]
    assert "pr create" in log.read_text() and "merge" not in log.read_text()


def test_push_refuses_main_and_reports_a_failed_pull_request(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ToolError, match="refusing"):
        push(repo, "main", "t", "b")
    git(tmp_path, "init", "-q", "--bare", tmp_path / "remote.git")
    git(repo, "remote", "add", "origin", tmp_path / "remote.git")
    fake_gh(tmp_path / "bin", monkeypatch, exit_code=1)
    outcome = make_engine(repo, GOOD).run("P1")
    with pytest.raises(ToolError, match="pull request failed"):
        push(repo, outcome.branch, "t", "b")
