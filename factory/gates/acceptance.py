"""acceptance: run the package's trusted tests against the candidate.

The tests come from the trusted repository, never from the candidate tree. They run confined, with
the candidate root as working directory, and call candidate tools through `factory.testing.run_tool`.
The one exception is a verifier package, whose work product is the tests: those come from the
candidate, and the loop then holds the result for Han.

Pytest first collects every test id in one run. Then each test file runs in its own process, four at
a time. The ids must agree, so a test that nothing runs cannot hide behind the others.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from factory import env
from factory.gates import strict_pytest
from factory.gates.common import Context, GateError, Report, gate, parallel, workdir
from factory.loop.workspace import hidden_from_tools
from factory.result import Finding

TIMEOUT_S = 1800  # for the whole gate
PARALLEL = 4


@dataclass(frozen=True)
class Part:
    """One run of pytest: what its last line says, and how it ended."""

    ran: list[str]
    collected: list[str]
    failed: list[str]
    skipped: list[str]
    returncode: int
    output: str
    log: Path


def test_files(path: Path) -> list[Path]:
    """One test file, or every test_*.py below a folder."""
    return [path] if path.is_file() else sorted(path.rglob("test_*.py"))


def run_pytest(ctx: Context, source: Path, folders: list[Path], work: Path, deadline: float, targets: list[Path], *options: str) -> Part:
    """Run pytest confined to `work`, a new folder. A run without a valid last line is a GateError."""
    late = GateError("TESTS_TIMEOUT", f"acceptance tests did not finish in {TIMEOUT_S} s")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise late
    work.mkdir()
    config = work / "pytest.ini"
    config.write_text("[pytest]\naddopts =\ntmp_path_retention_policy = failed\n")
    proc = env.run(
        [
            # -P keeps the working directory, which is the candidate, off the import path.
            env.PYTHON, "-P", env.LAUNCH, "pytest", "-c", config, f"--rootdir={source}", "--import-mode=importlib",
            f"--confcutdir={os.path.commonpath(folders)}", "-p", "no:cacheprovider", "-p", "factory.gates.strict_pytest", "-q", "-ra",
            f"--basetemp={work / 'tmp'}", *options, *targets,
        ],
        cwd=ctx.root, timeout=remaining, writable=[work],
        readable=folders, hidden=hidden_from_tools(ctx.root, ctx.package),
        env=env.clean_env(MODUS_ROOT=str(ctx.root), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"),
    )  # fmt: skip
    log = work / "pytest.log"
    log.write_text(proc.output)
    if proc.timed_out:
        raise late

    last = (proc.output.strip().splitlines() or [""])[-1]
    try:
        results = json.loads(last.removeprefix(strict_pytest.RESULT)) if last.startswith(strict_pytest.RESULT) else None
    except ValueError:
        results = None
    if results is None:
        raise GateError("TESTS_NO_REPORT", f"pytest left no result: {proc.output[-600:]}")
    return Part(results["ran"], results["collected"], results["failed"], results["skipped"], proc.returncode, proc.output, log)


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    tests = (ctx.package or {}).get("tests")
    if not tests:
        raise GateError("NO_TESTS", "the package names no acceptance tests")
    source = ctx.root if ctx.package.get("role") == "verifier" else env.REPO
    missing = [t for t in tests if not (source / t).exists()]
    if missing:
        raise GateError("TESTS_MISSING", f"acceptance tests do not exist yet: {', '.join(missing)}")

    folders = [source / Path(t).parts[0] for t in tests]
    work = workdir(ctx, "acceptance")
    deadline = time.monotonic() + TIMEOUT_S
    targets = [source / t for t in tests]
    collection = run_pytest(ctx, source, folders, work / "collect", deadline, targets, "--collect-only")
    parts = []
    if not collection.failed:  # as pytest itself does: one file that cannot be collected stops all
        files = sorted({f for t in targets for f in test_files(t)})
        parts = parallel(
            lambda item: run_pytest(ctx, source, folders, work / f"part{item[0]}", deadline, [item[1]]),
            enumerate(files), PARALLEL,
        )  # fmt: skip
    runs = [collection, *parts]
    report.artifacts += [str(r.log) for r in runs]

    ran = sorted(test for p in parts for test in p.ran)
    failed = list(dict.fromkeys(text for r in runs for text in r.failed))
    skipped = list(dict.fromkeys(text for r in runs for text in r.skipped))  # collection and its part both name a skipped file
    report.metrics.update(tests=len(ran), failed=len(failed), skipped=len(skipped))
    findings = [Finding("ACCEPTANCE_FAILED", text) for text in failed]
    findings += [Finding("ACCEPTANCE_SKIPPED", f"a skipped test proves nothing: {text}") for text in skipped]
    if findings:
        return findings
    if not ran:
        raise GateError("NO_TESTS", "pytest collected no tests")
    if any(not p.ran for p in parts):
        raise GateError("NO_TESTS", "a test file ran no test")
    if ran != collection.collected:
        differ = sorted(set(ran) ^ set(collection.collected))
        raise GateError("TESTS_COUNT", f"pytest collected {len(collection.collected)} tests, but the files ran {len(ran)}: {', '.join(differ)[:600]}")
    for r in runs:
        if r.returncode != 0:
            raise GateError("TESTS_CRASH", f"pytest exited with {r.returncode}: {r.output[-600:]}")
    return []
