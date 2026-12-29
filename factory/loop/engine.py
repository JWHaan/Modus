"""The loop: isolated attempts, path guard, gates, independent review, and a local branch at the end."""
from __future__ import annotations

import contextlib
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from string import Template
from typing import TypeVar

from factory.env import ToolError
from factory.loop import checkpoint, freeze
from factory.loop import packet as packets
from factory.loop.checks import REGRESSION, run_checks, tests_at_fault
from factory.loop.guard import check_diff
from factory.loop.project import AI_LOG, MAIN, PACKAGE_TRAILER, RUN_TRAILER, TESTS_TRAILER, VERIFIER, Plan, Project
from factory.loop.review import MAX_DIFF_CHARS, Review, Reviewer, build_prompt, is_picture, judge
from factory.loop.runner import ERROR as SESSION_ERROR, KIT, USAGE_LIMIT, Generator, GeneratorResult, Limits
from factory.loop.workspace import Diff, Workspace, covers, export, git, overlay, remove, tree_paths, write_tree
from factory.result import ERROR, FAIL, Finding, GateResult, verdict

ACCEPTED = "accepted"
NEEDS_HUMAN = "needs_human"
REJECTED = "rejected"
BLOCKED = "blocked"

USAGE_POLL_S = 600  # a session that the plan refuses costs nothing
OUTSIDE = ("sim", REGRESSION)  # gates that need src/, which an agent with src/ hidden does not have
Answer = TypeVar("Answer", GeneratorResult, Review)

GateRunner = Callable[[list[str], Path, Path, dict, dict], list[GateResult]]


class UsageLimitError(ToolError):
    """The plan refused sessions for longer than the policy allows a run to wait."""


@dataclass
class Outcome:
    status: str
    reason: str
    run_dir: Path | None = None
    branch: str | None = None
    commit: str | None = None  # what the branch held when it was made


@dataclass
class Record:
    """Written to run.json after every step, so that a crash leaves a true account."""

    run_id: str
    package: str
    role: str
    base: str
    started: str
    status: str = "running"
    reason: str = ""
    cost_usd: float = 0.0
    models: list[str] = field(default_factory=list)
    history: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)  # the same without any text from the candidate
    attempts: int = 0
    gates: list[dict] = field(default_factory=list)
    branch: str | None = None
    pid: int | None = None  # the ./modus process that runs it: ./modus status checks that it lives
    phase: str = "starting"
    checkpoint: str = ""
    budget_cap: float | None = None
    commit: str | None = None  # made from exactly what the gates and the reviewer passed


class Engine:
    def __init__(
        self,
        repo: Path,
        generator: Generator,
        reviewer: Reviewer,
        gate_runner: GateRunner = run_checks,
        missing_tools: Callable[[], list[str]] = lambda: [],
        wait: Callable[[float], None] = time.sleep,
    ) -> None:
        self.repo = repo
        self.project = Project(repo)
        self.generator = generator
        self.reviewer = reviewer
        self.gate_runner = gate_runner
        self.missing_tools = missing_tools
        self.wait = wait

    # Before any money is spent

    def problems(self, package: dict, plan: Plan, base: str) -> list[str]:
        """Everything that must be put right before this run may start."""
        found = self.project.blockers(package, base)
        if not plan.writes_tests_for_builder:
            missing = self.project.missing_tests(package, base)
            if missing:
                found.append(f"no committed tests at {', '.join(missing)}: run the verifier stage first (./modus run {package['id']} --role verifier)")
            if self.project.lacks_scenarios(package, base):
                found.append("the sim gate needs a committed scenario in test/scenarios/")
            if "generated" in plan.gates:
                found += self._stale_tables(plan, base)
        changed = self.project.changed_protected(base)
        if changed:
            more = f" and {len(changed) - 5} more" if len(changed) > 5 else ""
            found.append(f"protected files differ from {MAIN}: {', '.join(changed[:5])}{more}; commit or restore them first")
        found += [f"missing tool: {name}" for name in self.missing_tools()]
        return found

    def _stale_tables(self, plan: Plan, base: str) -> list[str]:
        """Tables that the `generated` gate will reject and that this package may not write itself."""
        from factory.generate import generate  # late, like the gates

        if covers(plan.allowed, "spec/isa.yaml"):
            return []  # they follow from this package's own work, and the gate judges them after it
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "root"
            export(self.repo, base, root)
            try:
                stale = [name for name in generate(root, write=False) if not covers(plan.allowed, name)]
            except Exception as exc:
                return [f"the tables made from spec/isa.yaml cannot be checked: {exc}"]
        return [f"out of date: {', '.join(stale)}; run ./modus gen and commit the result first"] if stale else []

    def prepare(self, package: dict, plan: Plan, base: str) -> tuple[Path, Workspace, str]:
        """Create the run directory, the workspace and the first prompt."""
        run_dir = _new_run_dir(self.repo / ".factory" / "runs")
        workspace = Workspace(self.repo, base, run_dir / "ws", plan.hidden)
        kit = run_dir / KIT
        export(self.repo, base, kit)
        remove(kit, plan.hidden)
        for name in (".tools", ".venv"):
            (kit / name).symlink_to(self.repo / name)
        prompt = self._task(package, plan)
        (run_dir / "prompt.md").write_text(prompt)
        return run_dir, workspace, prompt

    def _task(self, package: dict, plan: Plan) -> str:
        template = (self.repo / "factory" / "prompts" / f"{plan.role}.md").read_text()
        outside = [g for g in plan.gates if g in OUTSIDE] if "src/**" in plan.hidden else []
        names = [g for g in plan.gates if g not in outside]
        command = f'../{KIT}/modus gate {" ".join(names)} --package {package["id"]} --root . --out ../tmp/gates'
        skipped = f"Not in that command: {', '.join(outside)}. `src/` is hidden here, and the factory runs them outside." if outside else ""
        minutes = self.project.policy["loop"]["attempt_timeout_s"] / 60
        budget = (
            f"Your session has a time limit of {minutes:g} minutes. A session that hits it is not judged. The full command can take "
            "20 minutes. While you work, run one gate at a time by naming it in the command, and run the slow ones once near the end. "
            "Finish with 10 minutes of the limit left."
        )
        gates = ", ".join(plan.gates)
        if plan.earlier_tests:
            command += f" --earlier {' '.join(plan.earlier_tests)}"
            gates += f" ({REGRESSION}: the tests of packages that landed before must still pass)"
        if plan.landed:
            command += f" --landed {' '.join(plan.landed)}"
        job = f"Do {package['id']}."
        if plan.writes_tests_for_builder:
            job = f"Write the acceptance tests for {package['id']}. Another agent will implement it later and cannot change your tests."
        return Template(template).substitute(
            package=package["id"],
            title=package["title"],
            job=job,
            done_when=package["done_when"],
            allowed="\n".join(f"- `{p}`" for p in plan.allowed),
            tests=", ".join(f"`{t}`" for t in plan.tests) or "none; the gates judge it directly",
            hidden=", ".join(f"`{p}`" for p in plan.hidden) or "nothing",
            gates=gates,
            command=command,
            outside=skipped,
            budget=budget,
            kit=KIT,
        )

    # The loop

    def run(self, name: str, role: str | None = None, max_attempts: int | None = None) -> Outcome:
        try:
            package = self.project.package(name)
            base = self.project.commit()
            plan = self.project.plan(package, role, base)
            problems = self.problems(package, plan, base)
            if problems:
                return Outcome(BLOCKED, "; ".join(problems))
            run_dir, workspace, task = self.prepare(package, plan, base)
        except (ToolError, OSError) as exc:
            return Outcome(BLOCKED, str(exc))
        with checkpoint.exclusive(run_dir):
            return self._owned(package, plan, base, run_dir, workspace, task, max_attempts)

    def _owned(self, package, plan, base, run_dir, workspace, task, max_attempts):
        name = package["id"]
        record = Record(run_dir.name, name, plan.role, base, datetime.now(timezone.utc).isoformat(timespec="seconds"), pid=os.getpid(),
                        budget_cap=self.project.policy["loop"]["run_budget_usd"])
        try:
            outcome = self._attempts(package, plan, run_dir, workspace, task, record, max_attempts)
        except (ToolError, OSError, subprocess.SubprocessError) as exc:
            outcome = Outcome(BLOCKED, f"{type(exc).__name__}: {exc}", run_dir)
        except BaseException:
            record.status, record.reason = BLOCKED, "interrupted"
            _save(run_dir, record)
            raise
        return _close(run_dir, record, outcome)

    def resume(self, run_id: str) -> Outcome:
        """Recheck the original workspace, then request independent review of the exact checked tree."""
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{4}", run_id):
            return Outcome(BLOCKED, "invalid run ID")
        directory = self.repo / ".factory" / "runs" / run_id
        try:
            if any(p.is_symlink() for p in (directory.parent.parent, directory.parent, directory, directory / "ws")):
                return Outcome(BLOCKED, "invalid run directory")
            with checkpoint.exclusive(directory):
                record = Record(**json.loads((directory / "run.json").read_text()))
                if (record.run_id != run_id or not record.checkpoint or record.branch
                        or record.phase != "review" or record.status not in (BLOCKED, "running")):
                    return Outcome(BLOCKED, "no reusable review checkpoint", directory)
                if self.project.commit() != record.base:
                    return Outcome(BLOCKED, "main changed, rerun the gates", directory)
                package = self.project.package(record.package)
                plan = self.project.plan(package, record.role, record.base)
                problems = self.problems(package, plan, record.base)
                if problems:
                    return Outcome(BLOCKED, "; ".join(problems), directory)
                if not math.isfinite(record.cost_usd) or record.cost_usd < 0 or self._remaining(record) <= 0:
                    return Outcome(BLOCKED, "no remaining budget", directory)
                attempt = directory / ("resume-" + secrets.token_hex(6))
                attempt.mkdir()
                with tempfile.TemporaryDirectory(dir=attempt) as tmp:
                    workspace = Workspace(self.repo, record.base, Path(tmp) / "baseline", plan.hidden)
                workspace.root = directory / "ws"
                rules = self.project.policy["loop"]
                diff = workspace.collect(attempt / "candidate", rules["max_changed_files"], rules["max_file_bytes"])
                guard = check_diff(diff, plan.allowed, self.project.policy["protected"], tree_paths(self.repo, record.base),
                                   verifier=plan.role == VERIFIER, frozen=freeze.active(self.project.human_gates))
                if not guard.ok:
                    return Outcome(BLOCKED, "workspace no longer passes guard", directory)
                tree = write_tree(self.repo, record.base, diff, attempt / "index")
                expected = checkpoint.fingerprint(record, tree, self.generator.name, self.reviewer.name, checkpoint.tools())
                gates = [GateResult.from_dict(row) for row in record.gates]
                if expected != record.checkpoint or not verdict(gates, plan.gates):
                    return Outcome(BLOCKED, "checkpoint inputs changed, rerun the gates", directory)
                root = attempt / "root"
                export(self.repo, record.base, root)
                overlay(root, diff)
                if plan.writes_tests_for_builder and package["id"] in self.project.landed(record.base):
                    remove(root, package["writes"])
                record.pid = os.getpid()
                record.status, record.reason = "running", ""
                _save(directory, record)
                try:
                    review = self._review(package, plan, diff, gates, root, attempt, record)
                    record.checkpoint = ""
                    record.gates = [g.to_dict() for g in [guard, *gates, review]]
                    record.phase = "reviewed"
                    _save(directory, record)
                    if review.ok:
                        outcome = self._finish(package, plan, diff, directory, record)
                    else:
                        outcome = Outcome(REJECTED if review.status == FAIL else BLOCKED, "review did not pass", directory)
                except (ToolError, OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError) as exc:
                    outcome = Outcome(BLOCKED, f"{type(exc).__name__}: {exc}", directory)
                except BaseException:
                    record.status, record.reason = BLOCKED, "interrupted"
                    _save(directory, record)
                    raise
                return _close(directory, record, outcome)
        except (ToolError, OSError, ValueError, TypeError, KeyError) as exc:
            return Outcome(BLOCKED, str(exc), directory)

    def _attempts(
        self, package: dict, plan: Plan, run_dir: Path, workspace: Workspace, task: str, record: Record, max_attempts: int | None
    ) -> Outcome:
        rules = self.project.policy["loop"]
        allowed_attempts = min(max_attempts or rules["max_attempts"], rules["max_attempts"])
        prompt, last, last_signature, repeats, fault = task, None, None, 0, None
        reason = f"no accepted result after {allowed_attempts} attempts"
        for attempt in range(1, allowed_attempts + 1):
            if self._remaining(record) <= 0:
                reason = f"the run budget of ${rules['run_budget_usd']} is spent"
                break
            record.checkpoint = ""
            record.phase = "generation"
            record.attempts = attempt
            _save(run_dir, record)
            directory = run_dir / f"attempt-{attempt}"
            directory.mkdir()
            (directory / "prompt.md").write_text(prompt)
            session = self._patiently(lambda: self._generate(prompt, workspace, record), run_dir, record)
            (directory / "session.json").write_text(json.dumps(session.__dict__, indent=1) + "\n")
            record.phase = "checks"
            _save(run_dir, record)
            results, diff = self._evaluate(package, plan, workspace, session, directory, record)
            record.gates = [r.to_dict() for r in results]
            if results and all(r.ok for r in results):
                return self._finish(package, plan, diff, run_dir, record)
            last = packets.build(record.package, attempt, allowed_attempts - attempt, results, record.history)
            for target in (directory, run_dir):
                (target / "packet.json").write_text(json.dumps(last, indent=1) + "\n")
            record.history.append(packets.history_line(last))
            record.rejected.append(packets.log_line(last))
            fault = None if plan.role == VERIFIER else tests_at_fault(results)
            if fault:
                reason = fault
                break
            repeats = repeats + 1 if last["signature"] == last_signature else 1
            last_signature = last["signature"]
            if repeats >= rules["same_failure_limit"]:
                reason = f"the same failure {repeats} times in a row"
                break
            prompt = packets.next_prompt(task, last)
        text = packets.escalation(record.package, record.run_id, reason, last, record.history)
        (run_dir / "ESCALATION.md").write_text(text)
        # A check that could not run, or a gap in the tests, says nothing about the candidate.
        undecided = fault is not None or (last is not None and last["status"] == ERROR)
        return Outcome(BLOCKED if undecided else REJECTED, f"{reason}; see {run_dir / 'ESCALATION.md'}", run_dir)

    def _remaining(self, record: Record) -> float:
        budget = self.project.policy["loop"]["run_budget_usd"]
        if record.budget_cap is not None:
            budget = min(record.budget_cap, budget)
        return budget - record.cost_usd

    def _limits(self, record: Record) -> Limits:
        rules = self.project.policy["loop"]
        return Limits(rules["attempt_timeout_s"], min(rules["attempt_budget_usd"], self._remaining(record)))

    def _patiently(self, start: Callable[[], Answer], run_dir: Path, record: Record) -> Answer:
        """Start a session again while the Claude plan's usage limit refuses it. The edits so far stay in the workspace."""
        for _ in range(0, self.project.policy["loop"]["usage_limit_wait_s"], USAGE_POLL_S):
            answer = start()
            session = answer.session if isinstance(answer, Review) else answer
            if session.status != USAGE_LIMIT or self._remaining(record) <= 0:
                record.reason = ""
                return answer
            record.reason = f"waiting: {session.summary[:200]}"
            _save(run_dir, record)
            self.wait(USAGE_POLL_S)
        hint = f" or resume review with ./modus resume {record.run_id}" if record.checkpoint else ""
        raise UsageLimitError(f"{record.reason}. It did not pass in time; start the run again later{hint}")

    def _generate(self, prompt: str, workspace: Workspace, record: Record) -> GeneratorResult:
        limits = self._limits(record)
        try:
            session = self.generator.generate(prompt, workspace.root, limits)
        except Exception as exc:
            session = GeneratorResult(SESSION_ERROR, f"{type(exc).__name__}: {exc}", limits.budget_usd)
        _charge(record, session, limits, self.generator.name)
        return session

    # Judging one attempt

    def _evaluate(
        self, package: dict, plan: Plan, workspace: Workspace, session: GeneratorResult, directory: Path, record: Record
    ) -> tuple[list[GateResult], Diff]:
        """Everything that must pass, in order, up to the first check that blocks."""
        if not session.ok:
            message = f"the session ended early ({session.status}) and its work was not judged: {session.summary[:300]}"
            return [GateResult("session", ERROR, [Finding(f"SESSION_{session.status.upper()}", message)])], Diff()
        rules = self.project.policy["loop"]
        diff = workspace.collect(directory / "candidate", rules["max_changed_files"], rules["max_file_bytes"])
        base_paths = tree_paths(self.repo, record.base)
        guard = check_diff(diff, plan.allowed, self.project.policy["protected"], base_paths, verifier=plan.role == VERIFIER,
                           frozen=freeze.active(self.project.human_gates))
        if not guard.ok:
            return [guard], diff
        root = directory / "root"
        export(self.repo, record.base, root)
        overlay(root, diff)
        if plan.writes_tests_for_builder and package["id"] in self.project.landed(record.base):
            # Tests must fail without this package. Until it lands, main is already without it, and
            # what other packages put in the same folder stays.
            remove(root, package["writes"])
        tool_id = checkpoint.tools()
        gates = self._run_gates(plan.gates, root, directory / "out", plan.judged(package))
        if not verdict(gates, plan.gates):
            return [guard, *gates], diff
        record.phase = "review"
        record.gates = [g.to_dict() for g in gates]
        tree = write_tree(self.repo, record.base, diff, directory / "index")
        record.checkpoint = checkpoint.fingerprint(record, tree, self.generator.name, self.reviewer.name, tool_id)
        _save(directory.parent, record)
        return [guard, *gates, self._review(package, plan, diff, gates, root, directory, record)], diff

    def _run_gates(self, names: list[str], root: Path, out: Path, package: dict) -> list[GateResult]:
        """Gate results that cannot be mistaken for a pass: a crash or a missing gate adds an ERROR."""
        try:
            results = list(self.gate_runner(names, root, out, self.project.policy, package))
            complete = all(isinstance(r, GateResult) for r in results)
        except (Exception, SystemExit) as exc:
            return [GateResult("gates", ERROR, [Finding("GATE_CRASH", f"{type(exc).__name__}: {exc}")])]
        if not complete or (all(r.ok for r in results) and not verdict(results, names)):
            return [GateResult("gates", ERROR, [Finding("GATES_INCOMPLETE", f"expected a result from each of: {', '.join(names) or 'no gate'}")])]
        return results

    def _review(
        self, package: dict, plan: Plan, diff: Diff, gates: list[GateResult], root: Path, directory: Path, record: Record
    ) -> GateResult:
        text = self._diff_text(record.base, diff, directory)
        (directory / "candidate.diff").write_text(text)
        if len(text) > MAX_DIFF_CHARS:
            message = f"the change is {len(text)} characters; more than {MAX_DIFF_CHARS} cannot be reviewed in one session. Only a sound .png does not count"
            return GateResult("review", FAIL, [Finding("REVIEW_DIFF_TOO_LARGE", message)])
        if self._remaining(record) <= 0:
            return GateResult("review", ERROR, [Finding("REVIEW_NO_BUDGET", "no budget is left for the independent review")])
        template = (self.repo / "factory" / "prompts" / "reviewer.md").read_text()
        limits = self._limits(record)

        def ask() -> Review:
            nonlocal limits
            limits = self._limits(record)
            # An interruption during a billed call must never restore spent allowance.
            record.phase = "review in flight"
            _save(directory.parent, record)
            review = self.reviewer.review(build_prompt(template, package, plan.role, text, gates), root, limits)
            _charge(record, review.session, limits, f"{self.reviewer.name} reviewer")
            record.phase = "review" if review.session.status == USAGE_LIMIT else "reviewed"
            _save(directory.parent, record)
            return review

        try:
            review = self._patiently(ask, directory.parent, record)
            result = judge(review)
        except UsageLimitError:
            raise
        except Exception as exc:
            record.cost_usd += limits.budget_usd
            return GateResult("review", ERROR, [Finding("REVIEW_CRASH", f"{type(exc).__name__}: {exc}")])
        (directory / "review.json").write_text(json.dumps(review.verdict, indent=1, default=str) + "\n")
        (directory / "review-session.json").write_text(json.dumps(review.session.__dict__, indent=1) + "\n")
        return result

    def _diff_text(self, base: str, diff: Diff, directory: Path) -> str:
        """The change as text. A picture is only named, on a line that no author can write: theirs begin with + or -."""
        tree = write_tree(self.repo, base, diff, directory / "index")
        notes, rest = "", ["."]
        for path in (p for p in diff.paths if p.endswith(".png")):
            old = b"" if path in diff.added else git(self.repo, "cat-file", "blob", f"{base}:{path}").encode("utf-8", "surrogateescape")
            new = b"" if path in diff.deleted else (diff.snapshot / path).read_bytes()
            if all(is_picture(data) for data in (old, new) if data):
                notes += f"Picture, not shown as text: {path}, {len(old)} bytes before, {len(new)} bytes now\n"
                rest.append(f":(exclude,literal){path}")
        options = ("--text", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color")
        return notes + git(self.repo, "diff", *options, base, tree, "--", *rest).encode("utf-8", "replace").decode()

    # After acceptance

    def _finish(self, package: dict, plan: Plan, diff: Diff, run_dir: Path, record: Record) -> Outcome:
        """Commit the exact files that were judged to a new local branch, without touching a checkout."""
        changed = self.project.changed_protected(record.base)
        if changed:
            return Outcome(BLOCKED, f"protected files changed during the run: {', '.join(changed[:5])}", run_dir)
        log = f"{AI_LOG}/{record.started[:10]}-{package['id']}-{record.run_id}.md"
        tree = write_tree(self.repo, record.base, diff, run_dir / "index", {log: self._log_entry(package, plan, record).encode()})
        message = run_dir / "commit-message.txt"
        message.write_text(self._commit_message(package, plan, record))
        commit = git(self.repo, "commit-tree", tree, "-p", record.base, "-F", message).strip()
        branch = f"factory/{package['id']}-{record.run_id}"
        moved = self.project.commit() != record.base
        # On disk before the branch exists: if the last save fails, run.json still names the branch and does not say running.
        record.status, record.reason, record.branch, record.commit = BLOCKED, "stopped while it recorded its result", branch, commit
        _save(run_dir, record)
        git(self.repo, "update-ref", f"refs/heads/{branch}", commit, "0" * 40)
        if plan.role == VERIFIER:
            return Outcome(NEEDS_HUMAN, "tests and proofs wait for Han's review and signed commit", run_dir, branch, commit)
        reason = "all local gates and the independent review passed"
        if moved:
            reason += f". {MAIN} has moved since this run began, so merge it in and let CI judge the result before landing"
        return Outcome(ACCEPTED, reason, run_dir, branch, commit)

    def _commit_message(self, package: dict, plan: Plan, record: Record) -> str:
        what = "Tests for" if plan.writes_tests_for_builder else "Implement"
        trailer = TESTS_TRAILER if plan.writes_tests_for_builder else PACKAGE_TRAILER
        return (
            f"{what} {package['id']}: {package['title']}\n\n"
            f"Written by an AI agent in {record.attempts} attempt(s). Models: {'; '.join(record.models)}.\n"
            f"Passed: {', '.join(plan.gates)}, and a separate review session.\n\n"
            f"{trailer}: {package['id']}\n"
            f"{RUN_TRAILER}: {record.run_id}\n"
            "Co-Authored-By: Claude Code <noreply@anthropic.com>\n"
        )

    def _log_entry(self, package: dict, plan: Plan, record: Record) -> str:
        what = "tests for " if plan.writes_tests_for_builder else ""
        lines = [
            f"# {record.started[:10]}: {what}{package['id']}, {package['title']}",
            "",
            f"- Run: `{record.run_id}`, role {plan.role}, from commit `{record.base[:12]}`",
            f"- Agent: {self.generator.name}; reviewer: {self.reviewer.name}, in a separate session",
            f"- Models: {'; '.join(record.models)}",
            f"- Attempts: {record.attempts}; cost as reported by the agent: ${record.cost_usd:.2f}",
            f"- Gates passed: {', '.join(plan.gates)}",
            "- Reviewer verdict: approved, no open problems",
        ]
        if plan.earlier_tests:
            lines.append(f"- {REGRESSION} ran the tests of packages that landed before: {', '.join(plan.earlier_tests)}")
        if package.get("ci_only"):
            lines.append(f"- Not checked in this run, only in CI: {', '.join(package['ci_only'])}")
        lines += [f"- Rejected {line}" for line in record.rejected]
        lines.append("- Human review: none when this entry was written")
        return "\n".join(lines) + "\n"


def _charge(record: Record, session: GeneratorResult, limits: Limits, who: str) -> None:
    """An unusable cost counts as the whole allowance."""
    cost = session.cost_usd
    usable = isinstance(cost, (int, float)) and math.isfinite(cost) and cost >= 0
    record.cost_usd += cost if usable else limits.budget_usd
    model = f"{who}: {session.model}"
    if model not in record.models:
        record.models.append(model)


def _save(run_dir: Path, record: Record) -> None:
    """Replace run.json in one step: another ./modus may be reading it."""
    draft = run_dir / "run.json.new"
    draft.write_text(json.dumps(record.__dict__, indent=1) + "\n")
    draft.replace(run_dir / "run.json")


def _close(run_dir: Path, record: Record, outcome: Outcome) -> Outcome:
    """Record how the run ended. A result that cannot be recorded counts as blocked, and its branch is still named."""
    record.status, record.reason, record.branch, record.commit = outcome.status, outcome.reason, outcome.branch, outcome.commit
    try:
        _save(run_dir, record)
        return outcome
    except OSError as exc:
        reason = f"the run ended as {outcome.status} ({outcome.reason}), but run.json could not be written: {exc}"
    record.status, record.reason = BLOCKED, reason
    with contextlib.suppress(OSError):  # the cause may have been short; if not, the record from before the branch stays
        _save(run_dir, record)
    return Outcome(BLOCKED, reason, run_dir, outcome.branch, outcome.commit)


def _new_run_dir(runs: Path) -> Path:
    """A directory that no other run has: creating it is the claim on its name."""
    while True:
        path = runs / f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        try:
            path.mkdir(parents=True)
            return path
        except FileExistsError:
            continue


def sign_command(branch: str) -> str:
    """How a person signs a verifier's branch. The CLI and the board print this same text."""
    return f"git switch {branch} && git commit --amend --no-edit -S"


def push(repo: Path, branch: str, title: str, body: str) -> str:
    """Push one factory branch and open a pull request. Merging stays with a person."""
    if not branch.startswith("factory/"):
        raise ToolError(f"refusing to push {branch}: only factory/ branches are pushed")
    gh = shutil.which("gh")
    if not gh:
        raise ToolError("gh is not installed, so no pull request can be opened")
    git(repo, "push", "origin", f"refs/heads/{branch}:refs/heads/{branch}")
    cmd = [gh, "pr", "create", "--head", branch, "--base", MAIN, "--title", title, "--body", body]
    try:
        proc = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError(f"{branch} is pushed, but gh did not run: {exc}") from exc
    if proc.returncode != 0:
        raise ToolError(f"{branch} is pushed, but the pull request failed: {proc.stderr.strip()[:500]}")
    return proc.stdout.strip()
