"""./modus ci-tests: the command is the job's own, and the clone runs the suites in parts whose counts add up."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from factory import ci_tests, cli, env
from factory.env import ToolError
from factory.loop.workspace import git
from factory.tests.test_loop_support import commit, write


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    write(root, "factory/launch.py", (env.REPO / "factory/launch.py").read_text())
    write(root, "factory/pytest.ini", (env.REPO / "factory/pytest.ini").read_text())
    write(root, "factory/tests/test_a.py", "def test_a(): pass\n\ndef test_b(): pass\n")
    write(root, "factory/tests/test_b.py", "def test_c(): pass\n")
    write(root, "oracle/tests/test_c.py", "def test_d(): pass\n\ndef test_e(): pass\n\ndef test_f(): pass\n")
    git(root, "init", "-q", "-b", "main")
    for key, value in {"user.name": "Test", "user.email": "test@example.com", "commit.gpgSign": "false", "core.hooksPath": "/dev/null"}.items():
        git(root, "config", key, value)
    commit(root, "start")
    return root


def test_the_command_is_the_one_the_factory_job_runs() -> None:
    steps = yaml.safe_load((env.REPO / ".github/workflows/gates.yaml").read_text())["jobs"]["gates"]["steps"]
    (step,) = [s for s in steps if "pytest" in s.get("run", "")]
    assert step["run"] == ci_tests.COMMAND and step["if"] == "matrix.part == 'factory'"


def test_the_clone_passes_and_counts_every_test(project: Path, capsys: pytest.CaptureFixture) -> None:
    assert ci_tests.run(project) == 0
    out = capsys.readouterr().out
    assert "ci-tests passed: all 6 tests" in out and "FAIL" not in out


def test_a_test_that_imports_the_package_test_fails(project: Path, capsys: pytest.CaptureFixture) -> None:
    write(project, "oracle/tests/test_bad.py", "from test.something import helper\n\ndef test_g(): pass\n")
    commit(project, "a test that loads only on some computers")
    assert ci_tests.run(project) == 1
    assert "No module named 'test.something'" in capsys.readouterr().out


def test_the_command_line_runs_it(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(env, "REPO", project)
    assert cli.main(["ci-tests"]) == 0


def test_uncommitted_work_is_refused(project: Path) -> None:
    write(project, "factory/tests/test_a.py", "def test_a(): assert 0\n")
    with pytest.raises(ToolError, match="not clean"):
        ci_tests.run(project)


def test_the_links_to_the_environment_do_not_make_the_tree_dirty(project: Path) -> None:
    (project / ".venv").symlink_to(env.VENV)
    assert ci_tests.run(project) == 0


def test_the_clone_links_to_the_real_tools(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Bug: a link to a link. The sandbox closes the one between, so 211 tests of the factory failed in the clone."""
    real = tmp_path / "real"
    real.mkdir()
    for name in ("VENV", "TOOLS"):
        (tmp_path / name).symlink_to(real)
        monkeypatch.setattr(env, name, tmp_path / name)
    clone = ci_tests._clone(project, tmp_path / "clone")
    assert [(clone / name).readlink() for name in ci_tests.LINKS] == [real.resolve()] * 2


@pytest.mark.parametrize(
    ("text", "code", "count"),
    [
        ("3043 passed, 2 warnings in 9.00s\n", 0, 3043),
        ("1 failed, 9 passed in 1.00s\n", 1, 10),
        ("no tests ran in 0.10s\n", ci_tests.NO_TESTS, 0),
        ("Traceback (most recent call last):\n", 3, None),
    ],
)
def test_a_part_reports_what_it_ran(monkeypatch: pytest.MonkeyPatch, text: str, code: int, count: int | None) -> None:
    monkeypatch.setattr(ci_tests, "_pytest", lambda clone, args: subprocess.CompletedProcess(args, code, text, ""))
    part = ci_tests._run_part(Path("."), ci_tests.Part(["x.py"]))
    assert (part.returncode, part.count) == (code, count)


def test_the_counts_of_the_parts_must_add_up_to_the_collection() -> None:
    parts = [ci_tests.Part(["a.py"], 0, 3), ci_tests.Part(["b.py"], 0, 4)]
    assert ci_tests._verdict(7, parts) == []
    assert ci_tests._verdict(8, parts) == ["the parts ran 7 tests, but --collect-only found 8"]
    assert ci_tests._verdict(7, [ci_tests.Part(["a.py"], 2, None)])[0] == "part 1 did not finish: exit 2, no summary line"
    assert ci_tests._verdict(3, [ci_tests.Part(["a.py"], 1, 3)]) == ["part 1 has 3 tests and exit 1"]


def test_every_test_file_goes_to_exactly_one_part(tmp_path: Path) -> None:
    names = [f"factory/tests/test_{i}.py" for i in range(9)]
    for i, name in enumerate(names):
        write(tmp_path, name, "x" * (i + 1))
    groups = ci_tests._split(tmp_path, names)
    assert sorted(name for group in groups for name in group) == names and 1 < len(groups) <= ci_tests.PARTS
