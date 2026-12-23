"""Confinement and clean-up of the commands that gates start."""
from __future__ import annotations

import os
import pwd
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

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
import os, socket, sys
open("inside", "w").write("x")
for name, attempt in {{
    "write": lambda: open({str(HOME / '.modus-escape-test')!r}, "w"),
    "network": lambda: socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=2),
    **{{path: (lambda path=path: open(path).read()) for path in sys.argv[2:]}},
}}.items():
    try:
        print(name, "ESCAPED" if attempt() else "denied")  # on Linux a hidden file may also look empty
    except OSError:
        print(name, "denied")
"""


@pytest.fixture
def server():
    with socket.create_server(("127.0.0.1", 0)) as listening:
        yield str(listening.getsockname()[1])


def test_confined_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, server: str) -> None:
    """No writing outside, no network, no reading of keys, of the repository or of what a package may not see."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    work = tmp_path / "work"
    secrets = [tmp_path / "home/.ssh/id_test", tmp_path / "other", work / "model/secret.py", work / "BRIEF.md"]
    for path in (*secrets, work / "e.py"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(ESCAPES)
    closed = [*secrets, env.REPO / "HANDOFF.md"]
    hidden = [work / "model", work / "BRIEF.md", work / "absent"]
    # The code goes in by standard input, so that the command line names none of the files.
    proc = env.run([env.PYTHON, "-", server, *(os.path.relpath(p, work) for p in closed)], cwd=work, timeout=60,
                   writable=[work], hidden=hidden, stdin=ESCAPES)  # fmt: skip
    assert proc.output.count("denied") == 2 + len(closed) and "ESCAPED" not in proc.output, proc.output
    assert (work / "inside").is_file() and proc.returncode == 0
    named = env.run(["/bin/cat", tmp_path / "other"], cwd=work, timeout=60, writable=[work])
    more = env.run(["/bin/sh", "-c", "cat ../other"], cwd=work, timeout=60, writable=[work], readable=[tmp_path / "other"])
    assert named.output == more.output == ESCAPES  # what the caller names is open


def test_home_and_repository_are_closed_whatever_the_variables_say(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    box = env.Box.around(["/bin/ls"], tmp_path, [tmp_path], [], [])
    for path in (pwd.getpwuid(os.getuid()).pw_dir, tmp_path, env.REPO / ".git", env.REPO / "model"):
        assert any(Path(path).resolve().is_relative_to(p) for p in box.private), path
        assert Path(path) not in box.readable or path == tmp_path
    assert {env.VENV.resolve(), env.TOOLS.resolve(), env.REPO / "oracle"} <= {*box.readable}


NESTED = """
import sys
from pathlib import Path
from factory import env
here = Path.cwd()
print("inside", env.inside_sandbox())
print(env.run([env.PYTHON, "e.py", sys.argv[1]], cwd=here, timeout=60, writable=[here / "work"]).output)
"""


def test_inside_our_own_sandbox(tmp_path: Path, server: str) -> None:
    """An acceptance test that starts a confined command: the outer sandbox still holds."""
    (tmp_path / "work").mkdir()
    (tmp_path / "e.py").write_text(ESCAPES)
    (tmp_path / "nested.py").write_text(NESTED)
    proc = env.run([env.PYTHON, "nested.py", server], cwd=tmp_path, timeout=60, writable=[tmp_path],
                   env=env.clean_env(PYTHONPATH=str(env.REPO)))  # fmt: skip
    assert "inside True" in proc.output and "already inside a sandbox" in proc.output
    assert "write denied" in proc.output and "network denied" in proc.output and "ESCAPED" not in proc.output


def test_surrounding_sandbox_that_allows_too_much(tmp_path: Path) -> None:
    """It stops our own sandbox from starting, but does not protect the home directory."""
    if not ON_MACOS:
        return
    loose = '(version 1)(allow default)(deny file-write* (subpath "/nonexistent"))'
    code = "from pathlib import Path\nfrom factory import env\nenv.run(['/usr/bin/true'], cwd=Path('.'), timeout=9, writable=[Path('.')])"
    proc = python(tmp_path, code, [env.SANDBOX, "-p", loose])
    assert proc.returncode != 0 and "allows too much" in proc.stderr


@pytest.fixture
def linux(monkeypatch: pytest.MonkeyPatch):
    """Pretend to be on Linux, outside every sandbox. What bwrap itself does only shows on a real one."""
    monkeypatch.setattr(env.sys, "platform", "linux")
    env.inside_sandbox.cache_clear()
    yield
    env.inside_sandbox.cache_clear()


def test_no_sandbox_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linux: None) -> None:
    """Also on a GitHub machine."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(env, "BWRAP", str(tmp_path / "bwrap"))
    with pytest.raises(env.ToolError, match="no sandbox.*install bubblewrap"):
        env.run(["/usr/bin/touch", tmp_path / "ran"], cwd=tmp_path, timeout=9, writable=[tmp_path])
    (tmp_path / "bwrap").write_text("#!/bin/sh\necho 'setting up uid map: Permission denied' >&2\nexit 1\n")
    (tmp_path / "bwrap").chmod(0o755)
    with pytest.raises(env.ToolError, match="uid map"):
        env.run(["/usr/bin/touch", tmp_path / "ran"], cwd=tmp_path, timeout=9, writable=[tmp_path])
    monkeypatch.setattr(env.sys, "platform", "win32")
    with pytest.raises(env.ToolError, match="win32"):
        env.run(["/usr/bin/touch", tmp_path / "ran"], cwd=tmp_path, timeout=9, writable=[tmp_path])
    assert not (tmp_path / "ran").exists() and "GITHUB_ACTIONS" not in env.clean_env()


def test_the_linux_sandbox(tmp_path: Path) -> None:
    """Closed folders first, then what is open in them, then what stays hidden; read-only where nothing else is said."""
    root, out = tmp_path / "root", tmp_path / "root" / "out"
    (root / "model").mkdir(parents=True)
    (root / "BRIEF.md").touch()
    home = Path("/home/runner")
    box = env.Box([home, Path("/tmp")], [home / "tools", root], [out], [root / "model", root / "BRIEF.md", root / "absent"])
    assert env._bwrap(box, root) == [
        "/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
        "--tmpfs", "/home/runner", "--tmpfs", "/tmp",
        "--ro-bind", "/home/runner/tools", "/home/runner/tools", "--ro-bind", f"{root}", f"{root}",
        "--bind", f"{out}", f"{out}",
        "--tmpfs", f"{root}/model", "--ro-bind", "/dev/null", f"{root}/BRIEF.md",
        "--remount-ro", "/home/runner", "--remount-ro", "/tmp", "--remount-ro", f"{root}/model",
        "--chdir", f"{root.resolve()}",
    ]  # fmt: skip


def test_linux_sandbox_never_mounts_on_a_symlink(tmp_path: Path) -> None:
    tools, python = tmp_path / "tools", tmp_path / "python"
    tools.mkdir()
    python.write_text("")
    inside, alone = tools / "python", tmp_path / "alone"
    inside.symlink_to(python)
    alone.symlink_to("python")
    assert list(env._shown([alone, python, tools, inside])) == [
        ("--symlink", "python", alone), ("--ro-bind", python, python), ("--ro-bind", tools, tools),
    ]  # fmt: skip


def test_linux_commands_start_below_the_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linux: None) -> None:
    fake = tmp_path / "bwrap"
    fake.write_text('#!/bin/sh\necho "$@"\n')
    fake.chmod(0o755)
    monkeypatch.setattr(env, "BWRAP", str(fake))
    shown = env.run(["/bin/echo", "hello"], cwd=tmp_path, timeout=9, writable=[tmp_path]).output
    assert shown.startswith("--unshare-all --die-with-parent") and shown.endswith(f"--chdir {tmp_path.resolve()} /bin/echo hello\n")
    assert f"--bind {tmp_path.resolve()} {tmp_path.resolve()}" in shown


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


# Two sessions away, without environment and open files, in another directory. It writes as long as it lives.
HIDER = """
import os, sys, time
beat = os.path.abspath("beat")
if os.fork() == 0:
    os.setsid()
    if os.fork(): os._exit(0)
    os.chdir("/")
    os.closerange(0, 3)
    os.execve(sys.executable, [sys.executable, "-c", "import sys, time\\nwhile True: open(sys.argv[1], 'a').write('x'); time.sleep(0.01)", beat], {})
while not os.path.exists(beat): time.sleep(0.01)
time.sleep(float(sys.argv[1]))
"""


@pytest.mark.parametrize("ending", ["normal", "timeout", "interrupt"])
def test_nothing_outlives_a_confined_command(tmp_path: Path, ending: str) -> None:
    beat = tmp_path / "beat"
    if ending == "interrupt":
        threading.Thread(target=lambda: (wait_for(beat), os.kill(os.getpid(), signal.SIGINT))).start()
    try:
        proc = env.run([env.PYTHON, "-c", HIDER, "0" if ending == "normal" else "60"], cwd=tmp_path,
                       timeout=3 if ending == "timeout" else 60, writable=[tmp_path])  # fmt: skip
        assert ending != "interrupt" and proc.timed_out is (ending == "timeout"), proc.output
    except KeyboardInterrupt:
        assert ending == "interrupt"
    size = beat.stat().st_size
    time.sleep(0.3)
    assert size > 0 and beat.stat().st_size == size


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


# --- YAML -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "checks: [1]\nname: x\nchecks: [2]\n",
    "a:\n  - {bytes: [1], bytes: [2]}\n",
    "1: a\n0x1: b\n",
    "a: &x [1]\nb: *x\n",
    "a: &x {b: 1}\nc: {<<: *x}\n",
    "a: &x [*x]\n",
])  # fmt: skip
def test_repeated_keys_and_aliases_are_refused(tmp_path: Path, text: str) -> None:
    (tmp_path / "a.yaml").write_text(text)
    with pytest.raises(yaml.YAMLError, match="written twice|aliases"):
        env.load_yaml(tmp_path / "a.yaml")


def test_other_yaml_is_read_as_before(tmp_path: Path) -> None:
    for path in (env.REPO / "factory").glob("*.yaml"):
        assert env.load_yaml(path) == yaml.safe_load(path.read_text())
    (tmp_path / "a.yaml").write_text("a: {b: 1}\nc: {b: 1}\nd: [{b: 1}, {b: 2}]\n")
    assert env.load_yaml(tmp_path / "a.yaml") == {"a": {"b": 1}, "c": {"b": 1}, "d": [{"b": 1}, {"b": 2}]}
    (tmp_path / "a.yaml").write_text("- 1\n")
    with pytest.raises(env.ToolError, match="not a mapping"):
        env.load_yaml(tmp_path / "a.yaml")
