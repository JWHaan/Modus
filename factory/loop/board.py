"""./modus status: where every package stands."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from factory.loop.project import Project

DEADLINE = datetime(2027, 1, 19, 11, 59, tzinfo=timezone.utc)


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


def render(project: Project, now: datetime) -> str:
    commit = project.commit()
    landed = project.landed(commit)
    runs = last_runs(project.repo)
    rows = [("ID", "PACKAGE", "STATE", "LAST RUN")]
    rows += [(n, p["title"], state(project, p, commit, landed), runs.pop(n, "-")) for n, p in project.packages.items()]
    widths = [max(len(row[i]) for row in rows) for i in range(3)]
    lines = ["  ".join([*(cell.ljust(w) for cell, w in zip(row, widths)), row[3]]) for row in rows]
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
