"""Where the pinned tools live, and how gates start subprocesses."""
from __future__ import annotations

import functools
import os
import pwd
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import yaml

from factory.loop import leftovers

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / ".tools"
SUITE = TOOLS / "oss-cad-suite"
SHIMS = TOOLS / "shims"
VENV = REPO / ".venv"
PYTHON = VENV / "bin" / "python"
STATE = REPO / ".factory"  # run records, never committed
LAUNCH = REPO / "factory" / "launch.py"  # starts trusted Python code with a safe import path
SANDBOX = "/usr/bin/sandbox-exec"  # macOS
BWRAP = "/usr/bin/bwrap"  # Linux

# Only these reach a child process. Tokens, SSH agents and Claude session variables do not.
_KEEP = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "TERM", "DEVELOPER_DIR", "SDKROOT")


class ToolError(RuntimeError):
    """A check could not run. Callers report this as ERROR, never as a pass."""


def clean_env(**extra: str) -> dict[str, str]:
    env = {k: os.environ[k] for k in _KEEP if k in os.environ}
    path = [SHIMS, VENV / "bin", SUITE / "bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    env["PATH"] = ":".join(map(str, path))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"  # personal settings change results, and git fails where the sandbox hides them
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


@dataclass(frozen=True)
class Box:
    """What a confined command may reach. A path further down in this list wins over one further up."""

    private: list[Path]  # closed, except for:
    readable: list[Path]
    writable: list[Path]
    hidden: list[Path]  # closed in any case

    @classmethod
    def around(cls, argv: list[str], cwd: Path, writable: Iterable[Path], readable: Iterable[Path], hidden: Iterable[Path]) -> "Box":
        """Close every place with somebody's files: home, this repository and shared scratch folders.

        The command gets back our own code and tools, its working directory, what its command line
        names, and `readable`.
        """
        repo = LAUNCH.parents[1]
        shared = ("/private/tmp", "/private/var/folders") if sys.platform == "darwin" else ("/tmp", "/var/tmp", "/run")
        homes = {pwd.getpwuid(os.getuid()).pw_dir, os.environ.get("HOME", "/")} - {"/"}
        closed = {Path(p).resolve() for p in (*homes, *shared, repo) if Path(p).is_dir()}
        private = sorted(p for p in closed if not closed & set(p.parents))
        ours = [LAUNCH.parent, repo / "oracle", TOOLS, VENV, Path(sys.base_prefix), *_rust_folders()]
        named = [Path(a) for a in argv if a.startswith("/")]
        writable = [p.resolve() for p in writable]
        # Both names of a symlink: the link itself, and what it stands for.
        wanted = {name for p in (*ours, *named, cwd, *readable) for name in (p.parent.resolve() / p.name, p.resolve())}
        opened = sorted(p for p in wanted if p.exists() and any(p.is_relative_to(q) for q in private))
        return cls(private, opened, writable, sorted(p.resolve() for p in hidden))


def _rust_folders() -> set[Path]:
    """The compiler behind the shims. rustup keeps it in the home directory."""
    shims = [SHIMS / name for name in ("cargo", "rustc")]
    found = [re.search(r'^exec "(.+?)"', shim.read_text(), re.M) for shim in shims if shim.is_file()]
    return {Path(match[1]).parent.parent for match in found if match}


def _profile(box: Box, token: str) -> str:
    """The macOS sandbox. The last rule that matches decides. `token` lets leftovers.py find its processes."""

    def rule(action: str, kind: str, found: Iterable[Path]) -> str:
        names = [str(p) for p in found]
        if bad := [n for n in names if '"' in n or "\\" in n]:
            raise ToolError(f"cannot write a sandbox rule for {bad[0]!r}")
        return f"({action} " + "".join(f'({kind} "{n}")' for n in names) + ")" if names else ""

    repo = [LAUNCH.parents[1]]
    opened = [*box.readable, *box.writable]
    above = sorted({parent for p in opened for parent in p.parents})  # to walk to the open folders
    rules = [
        "(version 1)(allow default)(deny network*)",
        f'(deny mach-lookup (global-name "{leftovers.sandbox_name(token)}"))',
        rule("deny file-read*", "subpath", box.private),
        rule("allow file-read-metadata", "literal", above),
        # Python lists the repository to import from it, and pytest looks at what kind of file each name is.
        rule("allow file-read-data", "literal", repo),
        rule("allow file-read-metadata", "subpath", repo),
        rule("allow file-read*", "subpath", opened),
        "(deny file-write*)",
        '(allow file-write* (literal "/dev/null") (literal "/dev/stdout") (literal "/dev/stderr") (literal "/dev/tty") (regex #"^/dev/fd/"))',
        rule("allow file-write*", "subpath", box.writable),
        rule("deny file-read* file-write*", "subpath", box.hidden),
    ]
    return "".join(rules)


# No network, no other processes in sight, and everything that was started ends with bwrap itself.
_BWRAP_BASE = ["--unshare-all", "--die-with-parent", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]


def _bwrap(box: Box, cwd: Path) -> list[str]:
    """The Linux sandbox: the arguments that come before the command. Later mounts cover earlier ones."""
    hidden = [p for p in box.hidden if p.exists()]
    empty = [*box.private, *(p for p in hidden if p.is_dir())]
    mounts: list[tuple[object, ...]] = [
        *(("--tmpfs", p) for p in box.private),
        *_shown(box.readable),
        *(("--bind", p, p) for p in box.writable),
        *(("--tmpfs", p) if p.is_dir() else ("--ro-bind", "/dev/null", p) for p in hidden),
        *(("--remount-ro", p) for p in empty),
        ("--chdir", cwd.resolve()),
    ]
    return [BWRAP, *_BWRAP_BASE, *(str(part) for mount in mounts for part in mount)]


def _shown(readable: list[Path]) -> Iterator[tuple[object, ...]]:
    """Nothing can be mounted on a symlink: it comes with its folder, or else it is made again."""
    for path in readable:
        if any(folder in readable and not folder.is_symlink() for folder in path.parents):
            continue
        yield ("--symlink", os.readlink(path), path) if path.is_symlink() else ("--ro-bind", path, path)


@functools.cache
def inside_sandbox() -> bool:
    """False if a sandbox of our own can be started; True if this process is confined already.

    macOS allows no second sandbox inside the first, and Linux may forbid it, so candidate code then
    relies on the surrounding one. That is found out by trying, or from what the kernel says about this
    process, never from a variable that somebody could set. A surrounding sandbox counts only if it
    keeps this process from writing to the home directory. Anything else is a ToolError.
    """
    if sys.platform == "darwin":
        probe = _probe([SANDBOX, "-p", "(version 1)(allow default)"])
        if probe.returncode != 0 and "sandbox_apply: Operation not permitted" not in probe.stderr:
            raise ToolError(f"{SANDBOX} does not work: {probe.stderr.strip()[:200]}")
        surrounded = probe.returncode != 0
    elif sys.platform == "linux":
        first = Path("/proc/1/comm")  # the name of the first process that can be seen from here
        surrounded = first.is_file() and first.read_text().strip() == "bwrap" and [n for _, n in socket.if_nameindex()] == ["lo"]
        if not surrounded and (probe := _probe([BWRAP, *_BWRAP_BASE])).returncode != 0:
            raise ToolError(f"{BWRAP} does not work, perhaps because user namespaces are forbidden: {probe.stderr.strip()[:200]}")
    else:
        raise ToolError(f"no sandbox for candidate code on {sys.platform}")
    if not surrounded:
        return False
    if os.access(pwd.getpwuid(os.getuid()).pw_dir, os.W_OK):
        raise ToolError("cannot confine candidate code: a surrounding sandbox forbids ours but allows too much itself")
    print("note: already inside a sandbox, so candidate code relies on that one", file=sys.stderr)
    return True


def _probe(sandbox: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run([*sandbox, "/usr/bin/true"], capture_output=True, text=True, timeout=60)
    except OSError as exc:
        hint = "; install it with: sudo apt-get install bubblewrap" if sandbox[0] == BWRAP else ""
        raise ToolError(f"no sandbox for candidate code: {exc}{hint}") from exc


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
    readable: Iterable[Path] = (),
    hidden: Iterable[Path] = (),
    env: dict[str, str] | None = None,
    stdin: str | None = None,
) -> Proc:
    """Run a command. With `writable`, it gets no network, may write only there, and `Box` says what it may read.

    `readable` is what it needs besides its working directory and the paths on its command line, and
    `hidden` is closed even inside those. A sandbox that cannot be started is a ToolError. Whatever a
    confined command leaves running is killed, however it hides; of other commands, their process group.
    """
    argv = [str(c) for c in cmd]
    full = dict(env or clean_env())
    token = ""
    if writable is not None:
        if not writable:
            raise ToolError("a confined command needs a directory that it may write to")
        full["TMPDIR"] = str(writable[0].resolve())
        if not inside_sandbox():
            box = Box.around(argv, cwd, writable, readable, hidden)
            if sys.platform == "darwin":
                full[leftovers.MARKER] = token = secrets.token_hex(16)
                argv = [SANDBOX, "-p", _profile(box, token), *argv]
            else:
                argv = [*_bwrap(box, cwd), *argv]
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

    def end() -> None:
        _kill_group(proc)
        proc.wait()
        if token and (left := leftovers.stop(token)):
            raise ToolError(f"processes {left} of {cmd[0]} could not be stopped")

    _running.add(proc)
    try:
        if _interrupted.is_set():
            raise ToolError("interrupted")
        out, _ = proc.communicate(stdin, timeout=timeout)
        return Proc(proc.returncode, out)
    except subprocess.TimeoutExpired:
        end()
        try:
            out, _ = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:  # something left the group and still holds the pipe
            out = ""
        return Proc(-9, out, timed_out=True)
    finally:
        _running.discard(proc)
        end()


class _StrictLoader(yaml.SafeLoader):
    """Refuses what a reader of the file would miss: a key written twice, of which YAML keeps the last,
    and aliases, with which a few lines can stand for gigabytes."""

    def compose_node(self, parent: yaml.Node | None, index: object) -> yaml.Node | None:
        if self.check_event(yaml.AliasEvent):
            raise yaml.composer.ComposerError(None, None, "aliases are not allowed", self.peek_event().start_mark)
        return super().compose_node(parent, index)

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        seen: list[object] = []
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=True)
            if key in seen:
                raise yaml.constructor.ConstructorError(None, None, f"the key {key!r} is written twice", key_node.start_mark)
            seen.append(key)
        return super().construct_mapping(node, deep)


def parse_yaml(text: str) -> object:
    """Like yaml.safe_load, but a repeated key or an alias is a YAMLError."""
    return yaml.load(text, _StrictLoader)


def load_yaml(path: Path) -> dict:
    data = parse_yaml(path.read_text())
    if not isinstance(data, dict):
        raise ToolError(f"{path} is not a mapping")
    return data


def policy() -> dict:
    return load_yaml(REPO / "factory" / "policy.yaml")
