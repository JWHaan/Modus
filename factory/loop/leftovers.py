"""Finds and stops what a session or a confined command left running, and no other process of the user."""
from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

MARKER = "MODUS_SESSION"  # set to a random value for each session, and inherited by its children
_PATIENCE_S = 10.0


def sandbox_name(token: str) -> str:
    """A service that does not exist. Our own macOS sandboxes forbid it by name, which marks their processes."""
    return f"modus.{token}"


def stop(token: str, writable: Path | None = None, forbidden: Path | None = None) -> list[int]:
    """Kill the surviving processes. Returns those that would not die.

    The sandbox of an agent's session is not ours and carries no name. It is known by `writable`, the
    session's own directory, and `forbidden`, its parent, where it may not write. Killing is repeated because a process can fork while it is being looked for.
    """
    give_up = time.monotonic() + _PATIENCE_S
    while found := _find(token, writable, forbidden):
        if time.monotonic() > give_up:
            return found
        for pid in found:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.05)
    return []


def _find(token: str, writable: Path | None, forbidden: Path | None) -> list[int]:
    environments = _linux_environments() if sys.platform == "linux" else _mac_environments()
    mark = f"{MARKER}={token}"
    return [
        pid for pid, words in environments.items()
        if pid != os.getpid() and (mark in words or _in_sandbox(pid, token, writable, forbidden))
    ]  # fmt: skip


def _linux_environments() -> dict[int, list[str]]:
    found = {}
    for folder in Path("/proc").glob("[0-9]*"):
        try:
            found[int(folder.name)] = (folder / "environ").read_bytes().decode(errors="replace").split("\0")
        except OSError:  # gone, or another user's
            continue
    return found


def _mac_environments() -> dict[int, list[str]]:
    """This user's processes. macOS hides the environment of its own programs, such as /bin/sleep."""
    cmd = ["/bin/ps", "-U", str(os.getuid()), "-E", "-ww", "-o", "pid=,command="]
    listing = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=60, check=True).stdout
    rows = [line.split() for line in listing.splitlines()]  # ps prints a line break in a value as \\012
    return {int(row[0]): row[1:] for row in rows if row}


def _in_sandbox(pid: int, token: str, writable: Path | None, forbidden: Path | None) -> bool:
    """Whether macOS confines the process to the sandbox that is looked for.

    Children inherit the sandbox and cannot leave it, so this also finds a process that cleared its
    environment and changed directory. An ordinary process may do everything that is asked about here,
    and another sandbox differs in one of the two answers.
    """
    if sys.platform != "darwin":
        return False
    library = ctypes.CDLL("/usr/lib/libSystem.dylib")
    check = library.sandbox_check
    check.argtypes, check.restype = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int], ctypes.c_int
    by_path, by_name = (kind | ctypes.c_int.in_dll(library, "SANDBOX_CHECK_NO_REPORT").value for kind in (1, 2))

    def denied(what: bytes, kind: int, target: str) -> int:
        return check(pid, what, kind, ctypes.c_char_p(os.fsencode(target)))

    names = (sandbox_name(token), sandbox_name("other"))
    if [denied(b"mach-lookup", by_name, name) for name in names] == [1, 0]:
        return True
    if writable is None or forbidden is None:
        return False
    return [denied(b"file-write-data", by_path, str(p.resolve())) for p in (writable, forbidden)] == [0, 1]
