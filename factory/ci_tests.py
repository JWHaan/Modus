"""./modus ci-tests: the tests of the job `factory` in gates.yaml, run the same way in a clean clone of HEAD.

A test file that was not committed, or that cannot be loaded there, for example because `test` is also the name of a package in the
Python installation, shows up here before a push. The job runs the same command, split into parts that run side by side.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from factory import env
from factory.env import ToolError
from factory.loop.workspace import git

PASSED, REJECTED = 0, 1
PYTEST = ".venv/bin/python -I factory/launch.py pytest -c factory/pytest.ini -q"
SUITES = ("factory/tests", "oracle/tests")
COMMAND = f"{PYTEST} {' '.join(SUITES)}"  # gates.yaml has this line; a test compares them
PARTS = 4
NO_TESTS = 5  # pytest's exit code for a part whose files hold no test
LINKS = (".venv", ".tools")  # shared with the clone, not copied: the tools are large and pinned
_DROPPED = ("PYTHONPATH", "MODUS_ROOT")  # the clone must import only what its own files name
_COLLECTED = re.compile(r"^(\d+) tests? collected", re.M)
_COUNTED = re.compile(r"\b(\d+) (passed|failed|errors?|skipped|xfailed|xpassed)\b")


@dataclass
class Part:
    files: list[str]
    returncode: int = 0
    count: int | None = None  # tests that ran; None when no summary line came out
    output: str = ""


@dataclass
class Report:
    total: int | None = None  # tests that --collect-only found
    parts: list[Part] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def run(root: Path) -> int:
    """Exit code: 0 when the clone passes, 1 when a test fails or the counts differ, 2 when it cannot check."""
    _refuse_if_dirty(root)
    with tempfile.TemporaryDirectory(prefix="modus-ci-") as scratch:
        report = check(_clone(root, Path(scratch) / "clone"))
    for number, part in enumerate(report.parts, 1):
        print(f"part {number}: {len(part.files)} files, {part.count} tests ran, exit {part.returncode}")
        if part.count is None or part.returncode not in (0, NO_TESTS):
            print("\n".join(part.output.splitlines()[-30:]))
    for problem in report.problems:
        print(f"FAIL: {problem}")
    if report.problems:
        return REJECTED
    print(f"ci-tests passed: all {report.total} tests, in {len(report.parts)} parts")
    return PASSED


def check(clone: Path) -> Report:
    """Collects once, runs the test files in parts, and compares the counts. Reports every problem it finds."""
    report = Report()
    collected = _pytest(clone, ["--collect-only", *SUITES])
    found = _COLLECTED.search(collected.stdout + collected.stderr)
    if collected.returncode or not found:
        report.problems.append(f"collection failed, exit {collected.returncode}:\n{collected.stdout[-2000:]}{collected.stderr[-2000:]}")
        return report
    report.total = int(found[1])
    report.parts = [Part(group) for group in _split(clone, _test_files(clone))]
    with ThreadPoolExecutor(max_workers=PARTS) as pool:
        report.parts = list(pool.map(lambda part: _run_part(clone, part), report.parts))
    report.problems = _verdict(report.total, report.parts)
    return report


def _verdict(total: int, parts: list[Part]) -> list[str]:
    problems = []
    for number, part in enumerate(parts, 1):
        if part.count is None:
            problems.append(f"part {number} did not finish: exit {part.returncode}, no summary line")
        elif part.returncode not in (0, NO_TESTS):
            problems.append(f"part {number} has {part.count} tests and exit {part.returncode}")
    ran = sum(part.count or 0 for part in parts)
    if ran != total:
        problems.append(f"the parts ran {ran} tests, but --collect-only found {total}")
    return problems


def _run_part(clone: Path, part: Part) -> Part:
    done = _pytest(clone, part.files)
    part.returncode = done.returncode
    part.output = done.stdout + done.stderr
    summaries = [line for line in part.output.splitlines() if _COUNTED.search(line)]
    if summaries:
        part.count = sum(int(n) for n, _ in _COUNTED.findall(summaries[-1]))
    elif done.returncode == NO_TESTS:
        part.count = 0
    return part


def _split(clone: Path, files: list[str]) -> list[list[str]]:
    """Largest files first, each to the part with the fewest bytes so far, so the parts take about equally long."""
    groups: list[list[str]] = [[] for _ in range(PARTS)]
    load = [0] * PARTS
    for name in sorted(files, key=lambda f: (-(clone / f).stat().st_size, f)):
        lightest = load.index(min(load))
        groups[lightest].append(name)
        load[lightest] += (clone / name).stat().st_size
    return [sorted(group) for group in groups if group]


def _test_files(clone: Path) -> list[str]:
    found = {p.relative_to(clone).as_posix() for suite in SUITES for pattern in ("test_*.py", "*_test.py") for p in (clone / suite).rglob(pattern)}
    return sorted(found)


def _pytest(clone: Path, args: list[str]) -> subprocess.CompletedProcess:
    variables = {k: v for k, v in os.environ.items() if k not in _DROPPED}
    return subprocess.run([*PYTEST.split(), *args], cwd=clone, env=variables, capture_output=True, text=True)


def _clone(root: Path, target: Path) -> Path:
    head = git(root, "rev-parse", "--verify", "HEAD^{commit}").strip()
    git(root, "clone", "-q", "--no-checkout", root, target)
    git(target, "checkout", "-q", "--detach", head)
    git(target, "branch", "-f", "main", head)
    for name, source in ((".venv", env.VENV), (".tools", env.TOOLS)):
        if source.exists():
            (target / name).symlink_to(source.resolve())  # the sandbox closes a link that lies between
    return target


def _refuse_if_dirty(root: Path) -> None:
    """Uncommitted work would not be in the clone. The factory's own links to .venv and .tools do not count."""
    lines = git(root, "status", "--porcelain", "--untracked-files=all").splitlines()
    dirty = [line for line in lines if not (line.startswith("?? ") and line[3:] in LINKS and (root / line[3:]).is_symlink())]
    if dirty:
        raise ToolError(f"the work tree is not clean, commit or remove first: {dirty[0]}")
