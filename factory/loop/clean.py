"""./modus clean: give back the disk space of finished runs. Logs and records stay."""
from __future__ import annotations

import json
from pathlib import Path

from factory.env import ToolError
from factory.loop.project import MAIN, RUN_TRAILER
from factory.loop.runner import KIT
from factory.loop.workspace import git

FINISHED = ("accepted", "needs_human")  # the only statuses whose run may be cleaned
DUMP_BYTES = 1_000_000  # a waveform this large or smaller is kept
RUN_TMP = ("cargo", "target")  # in a run's tmp/: these and every gate* entry go; the agent's own files stay
ATTEMPTS = ("attempt-", "resume-")  # a resumed review has a folder of its own, with the same contents
ATTEMPT_DIRS = ("root", "tmp")  # in each of these: the judged tree and scratch
OUT_DIRS = ("build", "sim_build", "obj_dir", "tmp", ".pytest_cache")  # simulator builds and pytest scratch in out/
DUMPS = (".vcd", ".fst")
RECORDS = {  # small files that tell what a run did; they stay wherever they are
    "run.json", "prompt.md", "commit-message.txt", "ESCALATION.md", "packet.json", "session.json",
    "review.json", "review-session.json", "candidate.diff", "results.json", "results.xml",
}


def clean(repo: Path, delete: bool) -> str:
    """List what would go, with sizes, or delete it. Returns the text to print."""
    lines, total = [], 0
    for name, status, plan in _candidates(repo):
        lines.append(f"{name} ({status})")
        for root, files in plan:
            size = sum(path.lstat().st_size for path in files)
            total += size
            lines.append(f"  {_human(size):>9}  {root.relative_to(repo)}")
            if delete:
                _delete(root, files)
    if not lines:
        return "Nothing to clean: no finished run on main has files to remove."
    if delete:
        return "\n".join([*lines, f"Deleted {_human(total)}."])
    return "\n".join([*lines, f"Would delete {_human(total)}. Run ./modus clean --yes to delete them."])


def _candidates(repo: Path) -> list[tuple[str, str, list[tuple[Path, list[Path]]]]]:
    runs = _runs_folder(repo)
    if runs is None:
        return []
    landed = landed_runs(repo)
    found = []
    for run in sorted(runs.iterdir()):
        if not _real_dir(run):
            continue
        record = _record(run)
        if record is None or record.get("status") not in FINISHED or run.name not in landed:
            continue
        plan = _plan(run)
        if plan:
            found.append((run.name, record["status"], plan))
    return found


def _runs_folder(repo: Path) -> Path | None:
    factory = repo / ".factory"
    for path in (factory, factory / "runs"):
        if path.is_symlink():
            raise ToolError(f"{path} is a link; refusing to clean through a link")
    runs = factory / "runs"
    return runs if runs.is_dir() else None


def landed_runs(repo: Path) -> set[str]:
    """The run names in a Factory-Run trailer of any commit on main."""
    found = git(repo, "log", f"--format=%(trailers:key={RUN_TRAILER},valueonly)", MAIN)
    return {line.strip() for line in found.splitlines() if line.strip()}


def _record(run: Path) -> dict | None:
    path = run / "run.json"
    if path.is_symlink() or not path.is_file():
        return None
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _plan(run: Path) -> list[tuple[Path, list[Path]]]:
    """Each folder or dump that goes, with the files under it that go."""
    roots = [run / KIT, *_run_tmp(run / "tmp")]
    for attempt in sorted(run.iterdir()):
        if attempt.name.startswith(ATTEMPTS) and _real_dir(attempt):
            roots += [attempt / name for name in ATTEMPT_DIRS]
            if _real_dir(attempt / "out"):
                roots += _out_roots(attempt / "out")
    plan = [(root, _doomed(root)) for root in roots]
    return [(root, files) for root, files in plan if files]


def _run_tmp(folder: Path) -> list[Path]:
    """Only entries named gate*, cargo and target in a run's tmp/. Anything else there is the agent's own work."""
    if not _real_dir(folder):
        return []
    return [path for path in sorted(folder.iterdir()) if path.name.startswith("gate") or path.name in RUN_TMP]


def _out_roots(folder: Path) -> list[Path]:
    """Build and scratch folders, and dumps over DUMP_BYTES, in out/. Everything else in out/ stays."""
    found = []
    for path in sorted(folder.iterdir()):
        if path.is_symlink():
            continue
        if path.is_dir():
            found += [path] if path.name in OUT_DIRS else _out_roots(path)
        elif path.suffix in DUMPS and path.stat().st_size > DUMP_BYTES:
            found.append(path)
    return found


def _doomed(path: Path) -> list[Path]:
    """The files under a path that go. Records and *.log files stay. A link goes as itself, its target never."""
    if not path.is_symlink() and not path.exists():
        return []
    if path.name in RECORDS or path.name.endswith(".log"):
        return []
    if path.is_symlink() or not path.is_dir():
        return [path]
    return [found for child in sorted(path.iterdir()) for found in _doomed(child)]


def _delete(root: Path, files: list[Path]) -> None:
    for path in files:
        path.unlink()
    _prune(root)


def _prune(path: Path) -> None:
    """Remove the folders that are empty now. A folder with a kept file stays, and a link is never entered."""
    if not _real_dir(path):
        return
    for child in sorted(path.iterdir()):
        _prune(child)
    if not any(path.iterdir()):
        path.rmdir()


def _real_dir(path: Path) -> bool:
    return not path.is_symlink() and path.is_dir()


def _human(size: float) -> str:
    for unit in ("B", "KB", "MB"):
        if size < 1000:
            return f"{size:.1f} {unit}"
        size /= 1000
    return f"{size:.1f} GB"
