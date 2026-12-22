"""pytest plugin of the `acceptance` gate: only a plain pass counts, and the report is sealed.

A candidate tool runs below pytest and may write to the same scratch directory, so it could replace
the JUnit file. The last line on stdout, which only pytest itself can write, carries its hash.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

SEAL = "MODUS-JUNIT-SHA256 "


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    report = yield
    if hasattr(report, "wasxfail"):  # xfail and xpass: an expected failure is still a failure
        report.longrepr = f"xfail is not allowed in acceptance tests ({report.wasxfail})"
        report.outcome = "failed"
        del report.wasxfail
    return report


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config: pytest.Config) -> None:
    path = config.getoption("xmlpath")
    if path and Path(path).is_file():
        sys.__stdout__.write(f"\n{SEAL}{hashlib.sha256(Path(path).read_bytes()).hexdigest()}\n")
        sys.__stdout__.flush()
