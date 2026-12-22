"""Confinement and clean-up of the commands that gates start."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from factory import env
from factory.gates.common import parallel

ON_MACOS = sys.platform == "darwin"
HOME = Path.home()


def dead(pid: int) -> bool:
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


def wait_for(path: Path) -> str:
    for _ in range(500):
        if path.is_file() and path.read_text().strip():
            return path.read_text()
        time.sleep(0.01)
    raise AssertionError(f"{path} was never written")


def python(tmp_path: Path, code: str, prefix: list[str] = []) -> subprocess.CompletedProcess[str]:
    """Run code in a fresh interpreter, so that nothing about the sandbox is remembered."""
    script = tmp_path / "script.py"
    script.write_text(code)
    return subprocess.run(
        [*prefix, env.PYTHON, script], cwd=tmp_path, capture_output=True, text=True, timeout=60,
        env=env.clean_env(PYTHONPATH=str(env.REPO)),
    )  # fmt: skip


# --- confinement ------------------------------------------------------------------------------------


ESCAPES = f"""
import os, socket
open("inside", "w").write("x")
for name, attempt in {{
    "write": lambda: open({str(HOME / '.modus-escape-test')!r}, "w"),
    "network": lambda: socket.create_connection(("127.0.0.1", 9), timeout=2),
}}.items():
    try:
        attempt()
        print(name, "ESCAPED")
    except OSError as exc:
        print(name, exc.errno)
"""


def test_confined_command(tmp_path: Path) -> None:
    (tmp_path / "e.py").write_text(ESCAPES)
    proc = env.run([env.PYTHON, "e.py"], cwd=tmp_path, timeout=60, writable=[tmp_path])
    assert (tmp_path / "inside").is_file() and proc.returncode == 0
    if ON_MACOS:
        assert proc.output.split() == ["write", "1", "network", "1"]


NESTED = """
from pathlib import Path
from factory import env
here = Path.cwd()
print("inside", env.inside_sandbox())
print(env.run([env.PYTHON, "e.py"], cwd=here, timeout=60, writable=[here / "work"]).output)
"""


def test_inside_our_own_sandbox(tmp_path: Path) -> None:
    """An acceptance test that starts a confined command: the outer sandbox still holds."""
    (tmp_path / "work").mkdir()
    (tmp_path / "e.py").write_text(ESCAPES)
    (tmp_path / "nested.py").write_text(NESTED)
    proc = env.run([env.PYTHON, "nested.py"], cwd=tmp_path, timeout=60, writable=[tmp_path],
                   env=env.clean_env(PYTHONPATH=str(env.REPO)))  # fmt: skip
    if ON_MACOS:
        assert "inside True" in proc.output and "already inside a sandbox" in proc.output
        assert "write 1" in proc.output and "network 1" in proc.output and "ESCAPED" not in proc.output


def test_surrounding_sandbox_that_allows_too_much(tmp_path: Path) -> None:
    """It stops our own sandbox from starting, but does not protect the home directory."""
    if not ON_MACOS:
        return
    loose = '(version 1)(allow default)(deny file-write* (subpath "/nonexistent"))'
    code = "from pathlib import Path\nfrom factory import env\nenv.run(['/usr/bin/true'], cwd=Path('.'), timeout=9, writable=[Path('.')])"
    proc = python(tmp_path, code, [env.SANDBOX, "-p", loose])
    assert proc.returncode != 0 and "allows too much" in proc.stderr


def test_no_sandbox_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(env.sys, "platform", "linux")
    with pytest.raises(env.ToolError, match="no sandbox"):
        env.run(["/usr/bin/touch", tmp_path / "ran"], cwd=tmp_path, timeout=9, writable=[tmp_path])
    assert not (tmp_path / "ran").exists()


@pytest.mark.parametrize("stderr", ["no such option", "sandbox_apply: something else"])
def test_broken_sandbox_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stderr: str) -> None:
    broken = tmp_path / "sandbox-exec"
    broken.write_text(f"#!/bin/sh\necho '{stderr}' >&2\nexit 71\n")
    broken.chmod(0o755)
    monkeypatch.setattr(env, "SANDBOX", str(broken))
    monkeypatch.setattr(env.sys, "platform", "darwin")
    env.inside_sandbox.cache_clear()
    with pytest.raises(env.ToolError, match="does not work"):
        env.run(["/usr/bin/touch", tmp_path / "ran"], cwd=tmp_path, timeout=9, writable=[tmp_path])
    env.inside_sandbox.cache_clear()
    assert not (tmp_path / "ran").exists()


def test_nothing_writable_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(env.ToolError):
        env.run(["/usr/bin/true"], cwd=tmp_path, timeout=9, writable=[])


# --- clean-up ---------------------------------------------------------------------------------------


def test_interrupt_ends_the_command(tmp_path: Path) -> None:
    script = "sleep 60 & echo $$ $! > pids; wait"

    def press_ctrl_c() -> None:
        wait_for(tmp_path / "pids")
        os.kill(os.getpid(), signal.SIGINT)

    threading.Thread(target=press_ctrl_c).start()
    with pytest.raises(KeyboardInterrupt):
        env.run(["/bin/sh", "-c", script], cwd=tmp_path, timeout=60)
    assert all(dead(int(pid)) for pid in (tmp_path / "pids").read_text().split())


def test_timeout_and_leftovers(tmp_path: Path) -> None:
    start = time.monotonic()
    assert env.run(["/bin/sleep", "60"], cwd=tmp_path, timeout=0.3).timed_out
    proc = env.run(["/bin/sh", "-c", "sleep 60 >/dev/null 2>&1 & echo $!"], cwd=tmp_path, timeout=30)
    assert proc.returncode == 0 and dead(int(proc.output))
    assert time.monotonic() - start < 20


def test_interrupt_reaches_the_commands_of_other_threads(tmp_path: Path) -> None:
    """Ctrl-C only interrupts the main thread, which waits for the pool."""
    process = subprocess.Popen(
        [env.PYTHON, "-c", (
            "from pathlib import Path\nfrom factory import env\nfrom factory.gates.common import parallel\n"
            "def work(i):\n    return env.run(['/bin/sh', '-c', f'echo $$ > pid{i}; exec sleep 60'], cwd=Path('.'), timeout=60)\n"
            "parallel(work, range(6), 2)\n"
        )],
        cwd=tmp_path, env=env.clean_env(PYTHONPATH=str(env.REPO)), stderr=subprocess.PIPE, text=True,
    )  # fmt: skip
    pids = [int(wait_for(tmp_path / f"pid{i}")) for i in range(2)]
    process.send_signal(signal.SIGINT)
    _, stderr = process.communicate(timeout=20)
    assert "KeyboardInterrupt" in stderr and all(dead(pid) for pid in pids)
    assert not (tmp_path / "pid5").exists()


def test_parallel_keeps_order_and_reports_errors() -> None:
    assert parallel(lambda i: i * i, range(20), 4) == [i * i for i in range(20)]
    with pytest.raises(ZeroDivisionError):
        parallel(lambda i: 1 // i, range(3), 2)


# --- tools ------------------------------------------------------------------------------------------


def test_rust_comes_from_the_shims() -> None:
    for name in ("cargo", "rustc"):
        assert Path(env.tool(name)).parent == env.SHIMS
    assert "homebrew" not in env.clean_env()["PATH"]


def test_missing_tool() -> None:
    with pytest.raises(env.ToolError, match="setup.sh"):
        env.tool("no-such-tool")
