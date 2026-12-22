"""Finds and stops what an agent's session left running. Never touches any other process of the user."""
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


def stop(token: str, writable: Path, forbidden: Path) -> list[int]:
    """Kill the session's surviving processes. Returns those that would not die.

    `writable` is the session's own directory and `forbidden` its parent, where its sandbox may not
    write. Killing is repeated because a process can fork while it is being looked for.
    """
    give_up = time.monotonic() + _PATIENCE_S
    while found := _find(f"{MARKER}={token}", writable, forbidden):
        if time.monotonic() > give_up:
            return found
        for pid in found:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.05)
    return []


def _find(mark: str, writable: Path, forbidden: Path) -> list[int]:
    environments = _linux_environments() if sys.platform == "linux" else _mac_environments()
    return [pid for pid, words in environments.items() if pid != os.getpid() and (mark in words or _in_sandbox(pid, writable, forbidden))]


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


def _in_sandbox(pid: int, writable: Path, forbidden: Path) -> bool:
    """Whether macOS confines the process to this session's directory.

    Children inherit the sandbox and cannot leave it, so this also finds a process that cleared its
    environment and changed directory. An ordinary process may write to both paths, and one in any
    other sandbox may not write to `writable`.
    """
    if sys.platform != "darwin":
        return False
    library = ctypes.CDLL("/usr/lib/libSystem.dylib")
    check = library.sandbox_check
    check.argtypes, check.restype = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int], ctypes.c_int
    by_path = 1 | ctypes.c_int.in_dll(library, "SANDBOX_CHECK_NO_REPORT").value

    def denied(path: Path) -> int:
        return check(pid, b"file-write-data", by_path, ctypes.c_char_p(os.fsencode(path.resolve())))

    return denied(writable) == 0 and denied(forbidden) == 1
