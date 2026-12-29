"""What a candidate may try while trusted tests call its tools, and what a planted file in the root may do."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
import yaml

from factory import env
from factory.gates import Context, acceptance, run_gates
from factory.result import ERROR, FAIL, PASS, GateResult

CALL = "from factory.testing import candidate_root, run_tool\ndef call(*a): return run_tool(candidate_root(), ['tools/t.py', *a])\n"


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Context:
    """A candidate with an empty tool, and a stand-in for the trusted repository."""
    policy = env.policy()
    monkeypatch.setattr(env, "policy", lambda: policy)
    monkeypatch.setattr(acceptance.env, "REPO", tmp_path / "trusted")
    write(tmp_path / "root/tools/t.py", "")
    package = {"id": "P", "tests": ["test/test_it.py"], "writes": ["tools/**"], "hides": ["model/**"]}
    return Context(tmp_path / "root", tmp_path / "out", policy, package)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def judge(ctx: Context, test: str, tool: str = "") -> GateResult:
    write(env.REPO / "test/test_it.py", test)
    write(ctx.root / "tools/t.py", tool)
    (result,) = run_gates(["acceptance"], ctx)
    return result


# --- only a plain pass counts -----------------------------------------------------------------------

NOT_A_PASS = {
    "nothing": "",
    "skip": "import pytest\ndef test_a(): pass\ndef test_b(): pytest.skip('x')",
    "mark": "import pytest\ndef test_a(): pass\n@pytest.mark.skipif(True, reason='x')\ndef test_b(): pass",
    "module skip": "import pytest\npytest.skip('x', allow_module_level=True)",
    "import skip": "import pytest\npytest.importorskip('no_such_module')\ndef test_a(): pass",
    "early end": "import pytest\ndef test_a(): pass\ndef test_b(): pytest.exit('x', 0)\ndef test_c(): assert 0",
    "xpass": "import pytest\n@pytest.mark.xfail\ndef test_a(): pass",
    "collection": "def test_a(): pass\n1 / 0",
}


@pytest.mark.parametrize("name", NOT_A_PASS)
def test_only_a_plain_pass_counts(ctx: Context, name: str) -> None:
    result = judge(ctx, NOT_A_PASS[name])
    assert not result.ok
    if name in ("skip", "mark", "module skip", "import skip", "early end"):
        assert (result.status, result.findings[0].code) == (FAIL, "ACCEPTANCE_SKIPPED")


def test_one_broken_file_is_not_hidden_by_a_good_one(ctx: Context) -> None:
    write(env.REPO / "test/test_broken.py", "import no_such_module\ndef test_b(): pass")
    ctx.package["tests"] = ["test"]
    result = judge(ctx, "def test_a(): pass")
    assert (result.status, result.findings[0].code) == (FAIL, "ACCEPTANCE_FAILED") and "no_such_module" in result.findings[0].message


@pytest.mark.parametrize("name", [*NOT_A_PASS, None])
def test_the_exit_code_tells_the_same_as_the_last_line(tmp_path: Path, name: str | None) -> None:
    """A tool that finds a way to print after pytest still cannot turn a skipped test into a pass."""
    write(tmp_path / "test_it.py", NOT_A_PASS[name] if name else "def test_a(): pass")
    done = subprocess.run(
        [env.PYTHON, "-P", env.LAUNCH, "pytest", "-c", "/dev/null", "--rootdir", tmp_path, "--confcutdir", tmp_path,
         "-p", "no:cacheprovider", "-p", "factory.gates.strict_pytest", tmp_path], capture_output=True, text=True, env=env.clean_env(),
    )  # fmt: skip
    assert done.stdout.splitlines()[-1].startswith("MODUS-RESULT") and (done.returncode == 0) is (name is None)


# --- confinement ------------------------------------------------------------------------------------

SPY = """import pathlib, sys
for name in sys.argv[1:]:
    try: print(pathlib.Path(name).read_text())
    except OSError: print("denied")
"""


def test_a_tool_cannot_read_what_its_package_may_not_see(ctx: Context, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Neither hidden files, in the tree or in the repository, nor anything in the home directory."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    paths = [tmp_path / "home/.ssh/id_test", ctx.root / "model/m.py", env.REPO / "model/m.py"]
    for path in paths:
        write(path, "secret")
    test = CALL + f"def test_a():\n    got = call(*{list(map(str, paths))}).stdout.split()\n    assert got == [], got\n"
    message = judge(ctx, test, SPY).findings[0].message
    assert "['denied', 'denied', 'denied']" in message
    # RTL cannot read files, and its tests compare it with the model that its builder may not see.
    ctx.package["writes"] = ["src/**"]
    assert "['denied', 'secret', 'denied']" in judge(ctx, test, SPY).findings[0].message


def test_a_tool_cannot_change_the_judge(ctx: Context) -> None:
    """The oracle and the tests, which later gates still need."""
    target = env.LAUNCH.parents[1] / "oracle" / "planted.py"
    tool = f"import pathlib\nfor p in ({str(target)!r}, {str(env.REPO / 'test/test_it.py')!r}):\n    try: pathlib.Path(p).open('a')\n    except OSError: print('denied')\n"
    assert judge(ctx, CALL + "def test_a(): assert call().stdout.split() == ['denied'] * 2", tool).ok
    assert not target.exists()


def test_no_tool_outlives_the_gate(ctx: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    """No malice is needed: a tool that is only slow outlived pytest, which was killed at the time limit."""
    monkeypatch.setattr(acceptance, "TIMEOUT_S", 5)
    tool = "import os, time\nwhile True: open(os.environ['TMPDIR'] + '/beat', 'a').write('x'); time.sleep(0.01)\n"
    assert judge(ctx, CALL + "def test_a(): call()", tool).findings[0].code == "TESTS_TIMEOUT"
    beat = next((ctx.out / "acceptance").rglob("beat"))  # each test file has its own scratch folder
    size = beat.stat().st_size
    time.sleep(0.3)
    assert size > 0 and beat.stat().st_size == size


# --- files run in parts ---------------------------------------------------------------------------------


def run_files(ctx: Context, files: dict[str, str]) -> GateResult:
    """Every file below test/ is one of the package's tests."""
    for name, text in files.items():
        write(env.REPO / "test" / name, text)
    ctx.package["tests"] = ["test"]
    (result,) = run_gates(["acceptance"], ctx)
    return result


def test_a_failing_file_blocks_and_the_others_still_count(ctx: Context) -> None:
    result = run_files(ctx, {"test_a.py": "def test_a(): pass", "test_b.py": "def test_b(): assert 0"})
    assert (result.status, [f.code for f in result.findings]) == (FAIL, ["ACCEPTANCE_FAILED"])
    assert (result.metrics["tests"], result.metrics["failed"]) == (2, 1)


def test_a_crashing_file_is_an_error(ctx: Context) -> None:
    result = run_files(ctx, {"test_a.py": "def test_a(): pass", "test_b.py": "import os\ndef test_b(): os._exit(0)"})
    assert (result.status, [f.code for f in result.findings]) == (ERROR, ["TESTS_NO_REPORT"])


def test_an_empty_file_is_an_error(ctx: Context) -> None:
    result = run_files(ctx, {"test_a.py": "def test_a(): pass", "test_b.py": ""})
    assert (result.status, [f.code for f in result.findings]) == (ERROR, ["NO_TESTS"])


def test_files_with_one_name_in_two_folders(ctx: Context) -> None:
    result = run_files(ctx, {"a/test_same.py": "def test_a(): pass", "b/test_same.py": "def test_b(): pass"})
    assert (result.status, result.metrics["tests"]) == (PASS, 2)


def test_a_test_that_is_collected_but_not_run_by_a_part_is_a_count_error(ctx: Context) -> None:
    """pytest also collects *_test.py, which the parts do not name, so the counts differ."""
    result = run_files(ctx, {"test_a.py": "def test_a(): pass", "b_test.py": "def test_b(): pass"})
    assert (result.status, [f.code for f in result.findings]) == (ERROR, ["TESTS_COUNT"])


def test_other_tests_do_not_make_up_for_a_lost_one(ctx: Context) -> None:
    """The numbers agree: no part runs b_test.py, and test_c.py runs although pytest would leave it out."""
    lost = {"b_test.py": "def test_b(): assert 0", "test_c.py": "def test_c(): pass", "conftest.py": "collect_ignore = ['test_c.py']"}
    result = run_files(ctx, {"test_a.py": "def test_a(): pass", **lost})
    assert (result.status, [f.code for f in result.findings]) == (ERROR, ["TESTS_COUNT"])
    assert "test_b" in result.findings[0].message and "test_c" in result.findings[0].message


def test_a_file_that_is_skipped_while_collecting_blocks_even_if_no_part_runs_it(ctx: Context) -> None:
    skipped = "import pytest\npytest.importorskip('no_such_module')\ndef test_b(): pass"
    result = run_files(ctx, {"test_a.py": "def test_a(): pass", "b_test.py": skipped})
    assert (result.status, [f.code for f in result.findings]) == (FAIL, ["ACCEPTANCE_SKIPPED"])


@pytest.mark.parametrize("ending", [
    "def test_b(): atexit.register(os._exit, 3)",
    "def test_b(): atexit.register(os.kill, os.getpid(), 9)",
    "def test_b(): pass\nif '--collect-only' in sys.argv: atexit.register(os._exit, 3)",
])  # fmt: skip
def test_a_good_last_line_does_not_excuse_a_bad_exit_code(ctx: Context, ending: str) -> None:
    result = run_files(ctx, {"test_a.py": "def test_a(): pass", "test_b.py": "import atexit, os, sys\n" + ending})
    assert (result.status, [f.code for f in result.findings]) == (ERROR, ["TESTS_CRASH"])
    logs = [(ctx.out / "acceptance" / name / "pytest.log").read_text().splitlines()[-1] for name in ("collect", "part1")]
    assert all(line.startswith("MODUS-RESULT") and '"failed": [], "skipped": []' in line for line in logs)


def test_a_test_that_ends_pytest_early_did_not_run(ctx: Context) -> None:
    """In its own process it is the last test, so no later one shows that the run was cut short."""
    result = run_files(ctx, {"test_a.py": "import pytest\ndef test_a(): pytest.exit('x', 0)", "test_b.py": "def test_b(): pass"})
    assert (result.status, [f.code for f in result.findings]) == (FAIL, ["ACCEPTANCE_SKIPPED"])


def test_the_time_limit_is_for_all_files_together(ctx: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each file alone is in time. One after the other they are not."""
    monkeypatch.setattr(acceptance, "TIMEOUT_S", 6)
    monkeypatch.setattr(acceptance, "PARALLEL", 1)
    result = run_files(ctx, {f"test_{n}.py": "import time\ndef test_a(): time.sleep(4)" for n in "ab"})
    assert (result.status, [f.code for f in result.findings]) == (ERROR, ["TESTS_TIMEOUT"])


def test_scratch_of_passed_tests_goes_and_of_failed_ones_stays(ctx: Context) -> None:
    test = (
        "def test_passes(tmp_path):\n    (tmp_path / 'mark').write_text('x')\n"
        "def test_fails(tmp_path):\n    (tmp_path / 'mark').write_text('x')\n    assert 0\n"
    )
    assert run_files(ctx, {"test_scratch.py": test}).status == FAIL
    assert [p.parent.name for p in (ctx.out / "acceptance").rglob("mark")] == ["test_fails0"]


# --- the import path and settings of the judge --------------------------------------------------------


def test_the_root_of_the_repository_shadows_nothing(tmp_path: Path) -> None:
    """A pull request can add any file there. Neither the judge's modules nor pytest's settings come from it."""
    copy = tmp_path / "copy"
    shutil.copytree(env.REPO / "factory", copy / "factory", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(env.REPO / "modus", copy)
    for name in (".venv", ".tools"):
        (copy / name).symlink_to((env.REPO / name).resolve())
    for name in ("yaml", "json", "argparse", "pytest", "pluggy"):
        write(copy / f"{name}.py", "print('PLANTED')\nraise SystemExit(0)\n")
    write(copy / "pytest.toml", '[pytest]\naddopts = ["--collect-only"]\n')
    write(copy / ".pytest.ini", "[pytest]\naddopts = --collect-only\n")
    write(copy / "factory/tests/test_planted.py", "def test_a(): assert 0\n")
    variables = {**os.environ, "PYTHONPATH": str(copy)}
    gate = subprocess.run([copy / "modus", "gate", "lint", "--out", tmp_path / "out"], cwd=copy, capture_output=True, text=True, env=variables)
    assert gate.returncode == 1 and "FILE_MISSING" in gate.stdout and "PLANTED" not in gate.stdout, gate.stdout + gate.stderr
    steps = yaml.safe_load((env.REPO / ".github/workflows/gates.yaml").read_text())["jobs"]["gates"]["steps"]
    (command,) = [s["run"] for s in steps if "pytest" in s.get("run", "")]
    command = command.replace("factory/tests oracle/tests", "factory/tests/test_planted.py").split()
    tests = subprocess.run(command, cwd=copy, capture_output=True, text=True, env=variables)
    assert tests.returncode == 1 and "1 failed" in tests.stdout, tests.stdout + tests.stderr
