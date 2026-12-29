"""./modus status: what waits for Han, then where every package stands."""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path

from factory.loop.clean import landed_runs
from factory.loop.engine import sign_command
from factory.loop.project import MAIN, VERIFIER, Project
from factory.loop.workspace import git

DEADLINE = datetime(2027, 1, 19, 11, 59, tzinfo=timezone.utc)
RUN_SUFFIX = re.compile(r"-(\d{8}-\d{6}-[0-9a-f]{4})$")  # every factory branch ends with its run's name


def state(project: Project, package: dict, commit: str, landed: set[str]) -> str:
    if package["id"] in landed:
        return "landed"
    blockers = project.blockers(package, commit)
    if blockers:
        return "blocked: " + ", ".join(blockers)
    missing = project.missing_tests(package, commit)
    if missing:
        return f"needs tests at {', '.join(missing)} (--role verifier)"
    if project.lacks_scenarios(package, commit):
        return "needs a scenario in test/scenarios/"
    return "ready"


def last_runs(repo: Path) -> dict[str, str]:
    """The newest run of each package. Run names begin with their start time."""
    latest: dict[str, str] = {}
    for path in sorted((repo / ".factory" / "runs").glob("*/run.json")):
        try:
            record = json.loads(path.read_text())
            latest[record["package"]] = f"{record['status']} ({record['role']}, {record['attempts']} attempts, ${record['cost_usd']:.2f}) {path.parent.name}"
        except (OSError, ValueError, KeyError, TypeError):
            latest[path.parent.name] = "unreadable run.json"
    return latest


def waiting(project: Project, now: datetime) -> list[str]:
    """Each thing that needs Han's hand, as one line."""
    lines = _running(project.repo)
    lines += _unmerged(project.repo, now)
    lines += _unpushed(project.repo)
    return lines + _next_gate(project.human_gates, now)


def _running(repo: Path) -> list[str]:
    lines = []
    for path in sorted((repo / ".factory" / "runs").glob("*/run.json")):
        record = _read(path)
        if record is None or record.get("status") != "running":
            continue
        package = record.get("package", path.parent.name)
        if _alive(record.get("pid")):
            lines.append(f"{package} is working: do not commit on main now")
        else:
            lines.append(f"{package} stopped, not finished: run {path.parent.name}")
    return lines


def _alive(pid: object) -> bool:
    """A run with no usable pid, from before run.json named one, counts as working: the warning is the safe side."""
    if not isinstance(pid, int) or pid <= 0:
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # it exists, but belongs to another user
        return True
    return True


def _unmerged(repo: Path, now: datetime) -> list[str]:
    """Factory branches whose work is not on main, each with the command that finishes it.

    A squash merge leaves the branch itself outside main, so the run named in a commit on main counts as well.
    """
    landed = landed_runs(repo)
    rows = git(repo, "for-each-ref", f"--no-merged={MAIN}", "--format=%(refname:short) %(committerdate:unix)", "refs/heads/factory/")
    lines = []
    for row in rows.splitlines():
        branch, stamp = row.rsplit(" ", 1)
        age = (now - datetime.fromtimestamp(int(stamp), timezone.utc)).days
        match = RUN_SUFFIX.search(branch)
        if match and match.group(1) in landed:
            continue
        record = _read(repo / ".factory" / "runs" / match.group(1) / "run.json") if match else None
        if record is not None and record.get("role") == VERIFIER:
            action = f"it waits for your signature: {sign_command(branch)}"
        else:
            action = f"merge it: git merge --no-ff -S {branch}"
        lines.append(f"{branch} is not on {MAIN}, {age} days old: {action}")
    return lines


def _unpushed(repo: Path) -> list[str]:
    """Only local refs are compared, so this is as old as the last fetch."""
    if not git(repo, "rev-parse", "--verify", "-q", "refs/remotes/origin/main", ok=(0, 1)).strip():
        return ["origin/main is not known here, so the commits on main cannot be compared with it"]
    count = int(git(repo, "rev-list", "--count", f"refs/remotes/origin/main..refs/heads/{MAIN}").strip())
    return [f"{MAIN} has {count} commit(s) that origin/main does not have: push them when they are ready"] if count else []


def _next_gate(gates: dict, now: datetime) -> list[str]:
    open_gates = sorted((date.fromisoformat(str(g["due"])), name, g["title"]) for name, g in gates.items() if g.get("accepted") is not True)
    if not open_gates:
        return []
    due, name, title = open_gates[0]
    left = (due - now.date()).days
    when = f"{left} days left" if left >= 0 else f"{-left} days overdue"
    return [f"next open gate: {name} {title}, due {due:%Y-%m-%d}, {when}"]


def _read(path: Path) -> dict | None:
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def render(project: Project, now: datetime) -> str:
    commit = project.commit()
    landed = project.landed(commit)
    runs = last_runs(project.repo)
    waits = waiting(project, now)
    head = ["Waits for Han:", *(f"  {line}" for line in waits)] if waits else ["Nothing waits for Han."]
    rows = [("ID", "PACKAGE", "STATE", "LAST RUN")]
    rows += [(n, p["title"], state(project, p, commit, landed), runs.pop(n, "-")) for n, p in project.packages.items()]
    widths = [max(len(row[i]) for row in rows) for i in range(3)]
    lines = [*head, ""] + ["  ".join([*(cell.ljust(w) for cell, w in zip(row, widths)), row[3]]) for row in rows]
    lines += ["", *(f"warning: run {name}: {text}" for name, text in runs.items())]
    for name, gate in project.human_gates.items():
        done = f"accepted {gate['date']}" if gate["accepted"] is True else f"open, due {gate['due']}"
        lines.append(f"{name} {gate['title']}: {done}")
    for name, sha, stray in project.claims(commit):
        if stray and name not in landed:
            lines += ["", f"warning: commit {sha[:12]} says that it is {name}, but it does not count: it changes {', '.join(stray[:3])}"]
    changed = project.changed_protected(commit)
    if changed:
        lines += ["", f"warning: {len(changed)} protected files differ from main; ./modus run will not start until they are committed"]
    left = DEADLINE - now
    when = f"{left.days} days {left.seconds // 3600} hours left" if left.total_seconds() > 0 else "PASSED"
    lines += ["", f"Deadline {DEADLINE:%Y-%m-%d %H:%M} UTC: {when}"]
    return "\n".join(lines)
