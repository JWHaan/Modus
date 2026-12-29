"""Python has a standard package named `test`. A test that imports it, or the folder test/ of this repository, loads only where
that package is the one it expects, so no test may do it by accident."""
from __future__ import annotations

import re

from factory import env

IMPORT = re.compile(r"^\s*(from test[. ]|import test\b)", re.M)


def test_the_pattern_sees_both_forms() -> None:
    assert IMPORT.search("from test.something import x\n") and IMPORT.search("    import test.support\n")
    assert not IMPORT.search("from testing import x\nimport tester\n")


def test_no_test_imports_the_package_named_test() -> None:
    files = [p for folder in ("oracle/tests", "factory/tests") for p in (env.REPO / folder).rglob("*.py") if "__pycache__" not in p.parts]
    assert [p.relative_to(env.REPO).as_posix() for p in files if IMPORT.search(p.read_text())] == []
