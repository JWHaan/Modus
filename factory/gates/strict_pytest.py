"""pytest plugin of the `acceptance` gate: only a plain pass counts, and results never touch a file.

A candidate tool runs below pytest and may write to the same scratch directory, so any report file
could be replaced. The outcome is kept in pytest's own memory and printed as its last line. It also
sets the exit code, which a tool that finds a way to print after pytest cannot change.

With --collect-only it reports the tests that were found, and what failed or was skipped on the way.
"""
from __future__ import annotations

import json
import sys

import pytest

RESULT = "MODUS-RESULT "
_ran: set[str] = set()
_collected: set[str] = set()  # only with --collect-only; never counts as run
_failed: dict[str, str] = {}
_skipped: dict[str, str] = {}


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    report = yield
    if hasattr(report, "wasxfail"):  # xfail and xpass: an expected failure is still a failure
        report.longrepr = f"xfail is not allowed in acceptance tests ({report.wasxfail})"
        report.outcome = "failed"
        del report.wasxfail
    return report


def _record(report: pytest.TestReport | pytest.CollectReport) -> None:
    crash = getattr(report.longrepr, "reprcrash", None)
    text = f"{report.nodeid} ({getattr(report, 'when', 'collect')}): {crash.message if crash else report.longrepr}"[:600]
    if report.failed:
        _failed.setdefault(report.nodeid, text)
    elif report.skipped:
        _skipped.setdefault(report.nodeid, text)


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if report.when == "teardown":  # pytest.exit() in a test leaves only the report of its setup
        _ran.add(report.nodeid)
    _record(report)


def pytest_collectreport(report: pytest.CollectReport) -> None:
    _record(report)


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session) -> None:
    collect_only = session.config.option.collectonly
    if collect_only:
        _collected.update(item.nodeid for item in session.items)
    elif not _failed:
        for item in session.items:  # pytest.exit() ends a run early, with an exit code of its choice
            if item.nodeid not in _ran:
                _skipped.setdefault(item.nodeid, f"{item.nodeid} was collected but never ran")
    if session.exitstatus == 0 and (_failed or _skipped or not (_collected if collect_only else _ran)):
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config: pytest.Config) -> None:
    result = {"tests": len(_ran), "ran": sorted(_ran), "collected": sorted(_collected), "failed": list(_failed.values()), "skipped": list(_skipped.values())}
    sys.__stdout__.write(f"\n{RESULT}{json.dumps(result)}\n")
    sys.__stdout__.flush()
