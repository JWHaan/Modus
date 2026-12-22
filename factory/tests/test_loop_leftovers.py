"""Processes that outlive an agent's session are found and stopped, and nobody else's are."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from factory import env
from factory.loop import leftovers, runner
from factory.loop.runner import ERROR, DONE
from factory.tests.test_loop_units import OK, call, fake_claude

# Leaves the process group, forgets the environment if asked to, and writes its process number.
DETACH = """
import os, sys, time
if os.fork(): os._exit(0)
os.setsid()
if os.fork(): os._exit(0)
os.chdir('/')
open(sys.argv[1], 'w').write(str(os.getpid()))
sys.stdout.flush()
os.closerange(0, 3)
if sys.argv[2] == 'bare':
    os.execve('/bin/sleep', ['sleep', '60'], {})
time.sleep(60)
"""


def confined(writable: Path, token: str) -> list[str]:
    return [env.SANDBOX, "-p", env._profile(env.Box([], [], [writable], []), token)]


def wait_for(path: Path) -> int:
    for _ in range(200):
        if path.exists() and path.read_text():
            return int(path.read_text())
        time.sleep(0.05)
    raise AssertionError(f"{path} was never written")


def alive(pid: int) -> bool:
    shown = subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(shown) and not shown.startswith("Z")


def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, detached: list[list[str]]):
    """A stand-in for claude that starts the given commands and then ends normally."""
    starts = "\n".join(f"subprocess.run({argv!r}, check=True)" for argv in detached)
    fake_claude(tmp_path, monkeypatch, f"import subprocess\n{starts}\nprint(json.dumps({OK!r}))")
    return call(tmp_path / "ws")[0]


@pytest.fixture
def ws(tmp_path: Path) -> Path:
    (tmp_path / "ws").mkdir()
    return tmp_path / "ws"


def test_a_detached_process_ends_with_its_session(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pid_file = ws / "pid"
    result = session(tmp_path, monkeypatch, [[sys.executable, "-c", DETACH, str(pid_file), "plain"]])
    assert result.status == DONE
    assert not alive(wait_for(pid_file))


def test_a_confined_process_that_hides_its_origin_is_found(ws: Path) -> None:
    """No marker, another directory, another session: on macOS the sandbox still gives it away."""
    pid_file = ws / "pid"
    kind = "bare" if sys.platform == "darwin" else "plain"
    command = [sys.executable, "-c", DETACH, str(pid_file), kind]
    if sys.platform == "darwin":
        command = [*confined(ws, "somebody"), *command]
    subprocess.run(command, env={**os.environ, leftovers.MARKER: "token-1"}, check=True)
    pid = wait_for(pid_file)
    time.sleep(0.2)
    assert alive(pid)
    assert leftovers.stop("token-1", ws, ws.parent) == []
    assert not alive(pid)


def test_other_processes_are_left_alone(tmp_path: Path, ws: Path) -> None:
    """Another run's agent, another sandbox, the user's own program in the same folder."""
    other = tmp_path / "other"
    other.mkdir()
    sleep = [sys.executable, "-c", "import time; time.sleep(60)"]
    marked = {**os.environ, leftovers.MARKER: "token-2"}
    bystanders = [
        subprocess.Popen(sleep, env=marked, cwd=other),
        subprocess.Popen(sleep, cwd=ws),
        subprocess.Popen([*sleep, f"{leftovers.MARKER}=token-10"], cwd=ws),
    ]
    if sys.platform == "darwin":
        for writable in (other, tmp_path):  # a different session, and a sandbox around everything
            bystanders.append(subprocess.Popen([*confined(writable, "token-10"), *sleep], cwd=ws))
    time.sleep(0.5)
    try:
        assert leftovers.stop("token-1", ws, tmp_path) == leftovers.stop("token-1") == []
        assert all(p.poll() is None for p in bystanders)
    finally:
        for p in bystanders:
            p.kill()
            p.wait()


def test_a_process_that_cannot_be_stopped_fails_the_session(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner.leftovers, "stop", lambda *a: [4242])
    result = session(tmp_path, monkeypatch, [])
    assert result.status == ERROR and "4242" in result.summary and result.cost_usd == 2.0


def test_stop_gives_up_after_a_while(ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(leftovers, "_PATIENCE_S", 0.2)
    monkeypatch.setattr(leftovers, "_find", lambda *a: [4242])
    monkeypatch.setattr(leftovers.os, "kill", lambda *a: None)
    assert leftovers.stop("token-1", ws, ws.parent) == [4242]
