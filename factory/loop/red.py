"""The check for a verifier's tests: they must run, and must fail while the implementation is absent."""
from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET

from factory import env
from factory.loop.workspace import hidden_from_tools
from factory.result import FAIL, PASS, Finding, GateResult

NAME = "tests_red"
_TIMEOUT_S = 900


def tests_red(root: Path, out: Path, package: dict) -> GateResult:
    """`root` is main plus the new tests, without the package's own files."""
    out.mkdir(parents=True, exist_ok=True)
    empty = [t for t in package["tests"] if not (root / t).exists()]
    if empty:
        return _fail("TESTS_MISSING", f"nothing was written at {', '.join(empty)}")
    paths = [root / t for t in package["tests"] if t.startswith("test/")]
    report = out / "tests_red.xml"
    report.unlink(missing_ok=True)
    # The same surroundings as the acceptance gate gives these tests later.
    options = ["-P", env.LAUNCH, "pytest", "-c", "/dev/null", f"--rootdir={root}", f"--confcutdir={root}", "--import-mode=importlib"]
    proc = env.run(
        [env.PYTHON, *options, "-q", "-p", "no:cacheprovider", f"--basetemp={out / 'tmp'}", f"--junitxml={report}", *paths],
        cwd=root,
        timeout=_TIMEOUT_S,
        writable=[out],
        hidden=hidden_from_tools(root, package),
        env=env.clean_env(MODUS_ROOT=str(root), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"),
    )
    log = out / "tests_red.log"
    log.write_text(proc.output)
    tail = proc.output[-1500:]
    if proc.timed_out:
        return _fail("TESTS_TIMEOUT", f"the tests did not finish in {_TIMEOUT_S} s", tail)
    if proc.returncode == 5:
        return _fail("TESTS_EMPTY", "pytest found no test", tail)
    if proc.returncode not in (0, 1) or not report.is_file():
        return _fail("TESTS_BROKEN", f"pytest could not run the tests (exit code {proc.returncode})", tail)
    cases = list(ET.parse(report).getroot().iter("testcase"))
    skipped = [_name(c) for c in cases if c.find("skipped") is not None]
    red = [c for c in cases if c.find("failure") is not None or c.find("error") is not None]
    if skipped:
        return _fail("TESTS_SKIPPED", f"skipped or expected-to-fail tests prove nothing: {', '.join(skipped[:5])}")
    if not red or proc.returncode != 1:
        return _fail("TESTS_VACUOUS", "every test passes although the implementation is absent, so they check nothing")
    green = [_name(c) for c in cases if c not in red]
    metrics = {"tests": len(cases), "failing": len(red), "passing_without_implementation": green[:20]}
    return GateResult(NAME, PASS, metrics=metrics, artifacts=[str(log)])


def _name(case: ET.Element) -> str:
    return f"{case.get('classname')}::{case.get('name')}"


def _fail(code: str, message: str, window: str | None = None) -> GateResult:
    return GateResult(NAME, FAIL, [Finding(code, message, window=window)])
