"""Trusted test of the acceptance fixture. Not collected on its own: the name has no test_ prefix."""
from factory.testing import candidate_root, run_tool


def test_adds():
    done = run_tool(candidate_root(), ["tools/adder.py", "2", "40"])
    assert (done.returncode, done.stdout) == (0, "42\n")
