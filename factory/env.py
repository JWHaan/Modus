"""Where the pinned tools live, and how gates start subprocesses."""
from __future__ import annotations

import functools
import os
import pwd
import shutil
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / ".tools"
SUITE = TOOLS / "oss-cad-suite"
SHIMS = TOOLS / "shims"
VENV = REPO / ".venv"
PYTHON = VENV / "bin" / "python"
STATE = REPO / ".factory"  # run records, never committed
SANDBOX = "/usr/bin/sandbox-exec"

# Only these reach a child process. Tokens, SSH agents and Claude session variables do not.
_KEEP = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "TERM", "DEVELOPER_DIR", "SDKROOT", "GITHUB_ACTIONS")


class ToolError(RuntimeError):
    """A check could not run. Callers report this as ERROR, never as a pass."""


def clean_env(**extra: str) -> dict[str, str]:
    env = {k: os.environ[k] for k in _KEEP if k in os.environ}
    path = [SHIMS, VENV / "bin", SUITE / "bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    env["PATH"] = ":".join(map(str, path))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    env.update(extra)
    return env


def tool(name: str) -> str:
    found = shutil.which(name, path=clean_env()["PATH"])
    if not found:
        raise ToolError(f"{name} is not installed; run scripts/setup.sh")
    return found


@dataclass
class Proc:
    returncode: int
    output: str
    timed_out: bool = False


def _profile(writable: list[Path]) -> str:
    paths = [str(p.resolve()) for p in writable]
    if bad := [p for p in paths if '"' in p or "\\" in p]:
        raise ToolError(f"cannot write a sandbox rule for {bad[0]!r}")
    allow = "".join(f'(subpath "{p}")' for p in paths)
    return (
        "(version 1)(allow default)(deny network*)(deny file-write*)"
        f'(allow file-write* {allow} (literal "/dev/null") (literal "/dev/stdout")'
        ' (literal "/dev/stderr") (literal "/dev/tty") (regex #"^/dev/fd/"))'
    )


@functools.cache
def inside_sandbox() -> bool:
    """True if this process is confined already, so that macOS lets it start no sandbox of its own.

    Found out by trying, not from a variable that somebody could set. A surrounding sandbox counts
    only if it keeps this process from writing to the home directory; otherwise ToolError.
    """
    if sys.platform != "darwin":
        return False
    probe = subprocess.run(
        [SANDBOX, "-p", "(version 1)(allow default)", "/usr/bin/true"], capture_output=True, text=True
    )
    if probe.returncode == 0:
        return False
    if "sandbox_apply: Operation not permitted" not in probe.stderr:
        raise ToolError(f"{SANDBOX} does not work: {probe.stderr.strip()[:200]}")
    if os.access(pwd.getpwuid(os.getuid()).pw_dir, os.W_OK):
        raise ToolError("cannot confine candidate code: a surrounding sandbox forbids ours but allows too much itself")
    print("note: already inside a sandbox, so candidate code relies on that one", file=sys.stderr)
    return True


_running: set[subprocess.Popen] = set()
_interrupted = threading.Event()


def interrupt() -> None:
    """End every child of every thread and refuse new ones. Only for a program that is stopping."""
    _interrupted.set()
    for proc in list(_running):
        _kill_group(proc)


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):  # nothing left; macOS says EPERM for a dead group
        pass


def run(
    cmd: list[str | Path],
    *,
    cwd: Path,
    timeout: float,
    writable: list[Path] | None = None,
    env: dict[str, str] | None = None,
    stdin: str | None = None,
) -> Proc:
    """Run a command. With `writable`, it gets no network and may write only there.

    On macOS that is enforced by sandbox-exec, or by the sandbox that already surrounds this process.
    In CI (GITHUB_ACTIONS) the throwaway runner is the sandbox. Anywhere else, asking for confinement
    that does not exist raises ToolError. Whatever the command leaves running is killed.
    """
    argv = [str(c) for c in cmd]
    full = dict(env or clean_env())
    if writable is not None:
        if not writable:
            raise ToolError("a confined command needs a directory that it may write to")
        if sys.platform == "darwin":
            full["TMPDIR"] = str(writable[0].resolve())
            if not inside_sandbox():
                argv = [SANDBOX, "-p", _profile(writable), *argv]
        elif os.environ.get("GITHUB_ACTIONS") != "true":
            raise ToolError("no sandbox available for candidate code on this platform")
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=full,
        stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        start_new_session=True,
    )
    _running.add(proc)
    try:
        if _interrupted.is_set():
            raise ToolError("interrupted")
        out, _ = proc.communicate(stdin, timeout=timeout)
        return Proc(proc.returncode, out)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        try:
            out, _ = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:  # something left the group and still holds the pipe
            out = ""
        return Proc(-9, out, timed_out=True)
    finally:
        _running.discard(proc)
        _kill_group(proc)
        proc.wait()


def load_yaml(path: Path) -> dict:
    data = yaml.safe_load(path.read_text())
    if not isinstance(data, dict):
        raise ToolError(f"{path} is not a mapping")
    return data


def policy() -> dict:
    return load_yaml(REPO / "factory" / "policy.yaml")
