"""./modus status: what waits for Han, then where every package stands."""
from __future__ import annotations

import json
import math
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path

from factory.loop.clean import landed_runs
from factory.loop.engine import ACCEPTED, sign_command
from factory.loop.project import MAIN, VERIFIER, Project
from factory.loop import freeze
from factory.loop.workspace import git

DEADLINE = datetime(2027, 1, 19, 11, 59, tzinfo=timezone.utc)
RUN_SUFFIX = re.compile(r"-(\d{8}-\d{6}-[0-9a-f]{4})$")  # every factory branch ends with its run's name
NO_COMMIT = "accepted, but its run names no commit"  # a run from before run.json stored it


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


def records(repo: Path) -> tuple[dict, list[str]]:
    latest, warnings = {}, []
    for path in sorted((repo / ".factory" / "runs").glob("*/run.json")):
        try:
            record = json.loads(path.read_text())
            if not all(isinstance(record[key], str) for key in ("package", "status", "role")):
                raise ValueError()
            if not isinstance(record["attempts"], int) or not isinstance(record["cost_usd"], (float, int)):
                raise ValueError()
            if not math.isfinite(record["cost_usd"]) or record["cost_usd"] < 0:
                raise ValueError()
            if any(record.get(k) is not None and not isinstance(record[k], str) for k in ("branch", "base", "commit", "phase", "reason")):
                raise ValueError()
            if not isinstance(record.get("models", []), list):
                raise ValueError()
            latest[record["package"]] = {**record, "run_id": path.parent.name}
        except (OSError, ValueError, KeyError, TypeError):
            warnings.append(path.parent.name)
    return latest, warnings


def summary(record: dict) -> str:
    return (f"{record['status']} ({record['role']}, {record['attempts']} attempts, "
            f"${record['cost_usd']:.2f}) {record['run_id']}")


def last_runs(repo: Path) -> dict[str, str]:
    latest, warnings = records(repo)
    return {**{key: summary(r) for key, r in latest.items()}, **dict.fromkeys(warnings, "unreadable run.json")}


def activity(name: str, current: str, r: dict, commit: str, branches: dict, landed: set[str]) -> str:
    """What a package is doing now. `landed` holds the names of the runs whose work is on main."""
    if current in ("landed", "frozen by G2"):
        return current
    if r.get("status") == "running":
        if not _alive(r.get("pid")):
            return "stopped, incomplete"
        phase = r.get("phase") or ("review" if any("reviewer:" in str(m) for m in r.get("models", []) or []) else "run")
        return f"waiting for {phase}" if str(r.get("reason")).startswith("waiting:") else f"running ({phase})"
    if r.get("status") == "accepted":
        if r.get("branch") not in branches:
            return "accepted branch missing"
        if r.get("base") != commit:
            return "recheck on new base"
        tip, *origin = branches[r["branch"]]
        if origin != [commit, name, r["run_id"]]:
            return "accepted branch changed"
        if not r.get("commit"):
            return NO_COMMIT
        if tip != r["commit"]:
            return "accepted branch changed"
        return "awaiting integration"
    if r.get("status") == "needs_human" and r["run_id"] not in landed:
        return "needs human review"
    return current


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
    if type(pid) is not int or not 0 < pid < 2**31:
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
    rows = git(repo, "for-each-ref", f"--no-merged={MAIN}", "--format=%(refname:short) %(objectname) %(committerdate:unix)",
               "refs/heads/factory/")
    lines = []
    for row in rows.splitlines():
        branch, tip, stamp = row.rsplit(" ", 2)
        age = (now - datetime.fromtimestamp(int(stamp), timezone.utc)).days
        match = RUN_SUFFIX.search(branch)
        if match and match.group(1) in landed:
            continue
        record = _read(repo / ".factory" / "runs" / match.group(1) / "run.json") if match else None
        lines.append(f"{branch} is not on {MAIN}, {age} days old: {_advice(repo, branch, tip, record or {})}")
    return lines


def _advice(repo: Path, branch: str, tip: str, record: dict) -> str:
    """What to do with an unmerged branch. A command that lands work is given only for what the run passed."""
    commit, verifier = record.get("commit"), record.get("role") == VERIFIER
    if not isinstance(commit, str):
        commit = None
    # Signing a verifier's branch makes a new commit with the same files.
    if commit and tip != commit and not (verifier and _files(repo, tip) == _files(repo, commit)):
        return f"it changed after its review: read git diff {commit[:12]} {branch} before you sign or merge anything"
    if verifier:
        return f"it waits for your signature: {sign_command(branch)}"
    if commit and record.get("status") == ACCEPTED:
        return f"merge it: git merge --no-ff -S {branch}"
    return f"no record here says that this commit was accepted: read git show {branch} before you decide"


def _files(repo: Path, commit: str) -> str:
    """The tree of a commit. A commit that is gone gives its own name, which equals no tree."""
    return git(repo, "rev-parse", "-q", "--verify", "--end-of-options", f"{commit}^{{tree}}", ok=(0, 1, 128)).strip() or commit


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


def dashboard(project: Project) -> dict:
    commit = project.commit()
    landed = project.landed(commit)
    latest, warnings = records(project.repo)
    runs = landed_runs(project.repo)
    fmt = ("%(refname:strip=2)%00%(objectname)%00%(parent)%00%(trailers:key=Factory-Package,valueonly,separator=%2C)"
           "%00%(trailers:key=Factory-Run,valueonly,separator=%2C)")
    branches = {}
    for line in git(project.repo, "for-each-ref", f"--format={fmt}", "refs/heads").splitlines():
        branch, *values = line.split("\0")
        branches[branch] = values
    rows = {}
    for n, package in project.packages.items():
        r = latest.pop(n, {})
        current = state(project, package, commit, landed)
        writes = package.get("writes", [])
        if current != "landed" and freeze.active(project.human_gates) and writes and all(map(freeze.locked, writes)):
            current = "frozen by G2"
        status = activity(n, current, r, commit, branches, runs)
        rows[n] = {"title": package["title"], "state": status, "eligibility": current,
                   "run": {k: r[k] for k in ("run_id", "branch", "base", "commit", "status", "role", "phase", "reason",
                                              "attempts", "cost_usd") if k in r}}
    return {"main": commit, "head": project.commit("HEAD"), "packages": rows, "human_gates": project.human_gates,
            "freeze": freeze.inventory(project.repo, commit), "deadline": DEADLINE.isoformat(),
            "warnings": [*(f"run {n}: unreadable run.json" for n in warnings), *(f"unknown package {n}" for n in latest)],
            "protected_changes": project.changed_protected(commit)}


def render(project: Project, now: datetime, data: dict | None = None) -> str:
    data = data or dashboard(project)
    commit = data["main"]
    landed = {n for n, p in data["packages"].items() if p["state"] == "landed"}
    waits = waiting(project, now)
    head = ["Waits for Han:", *(f"  {line}" for line in waits)] if waits else ["Nothing waits for Han."]
    rows = [("ID", "PACKAGE", "STATE", "LAST RUN")]
    rows += [(n, p["title"], p["state"], summary(p["run"]) if p["run"] else "-") for n, p in data["packages"].items()]
    widths = [max(len(row[i]) for row in rows) for i in range(3)]
    lines = [*head, ""] + ["  ".join([*(cell.ljust(w) for cell, w in zip(row, widths)), row[3]]) for row in rows]
    lines += ["", *(f"warning: {message}" for message in data["warnings"])]
    for name, gate in project.human_gates.items():
        done = f"accepted {gate['date']}" if gate["accepted"] is True else f"open, due {gate['due']}"
        lines.append(f"{name} {gate['title']}: {done}")
    for name, sha, stray in project.claims(commit):
        if stray and name not in landed:
            lines += ["", f"warning: commit {sha[:12]} says that it is {name}, but it does not count: it changes {', '.join(stray[:3])}"]
    for n, p in data["packages"].items():
        if p["state"].startswith("waiting"):
            lines.append(f"{n} {p['run'].get('reason')}")
    if data["freeze"]["active"]:
        label = "signature verified" if data["freeze"]["signed"] else "signature unverified"
        lines.append(f"G2 baseline {data['freeze']['baseline'][:12]} ({label})")
    if data["freeze"].get("drift"):
        lines.append("G2 inputs changed: " + ", ".join(data["freeze"]["drift"]))
    changed = data["protected_changes"]
    if changed:
        lines += ["", f"warning: {len(changed)} protected files differ from main; ./modus run will not start until they are committed"]
    left = DEADLINE - now
    when = f"{left.days} days {left.seconds // 3600} hours left" if left.total_seconds() > 0 else "PASSED"
    lines += ["", f"Deadline {DEADLINE:%Y-%m-%d %H:%M} UTC: {when}"]
    return "\n".join(lines)
