"""A local review checkpoint is reusable only with the same inputs and complete gate verdicts."""
from __future__ import annotations

import fcntl
import hashlib
import json
import platform
import re
import shutil
from contextlib import contextmanager
from importlib.metadata import distributions
from pathlib import Path

from factory import env


@contextmanager
def exclusive(directory: Path):
    with (directory / "owner.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise env.ToolError("another process owns this run") from None
        yield


def tools() -> str:
    digest = hashlib.sha256()
    versions = sorted((d.name or "", d.version or "") for d in distributions())
    digest.update(json.dumps([platform.platform(), platform.python_version(), versions, env.clean_env()["PATH"]]).encode())
    binaries = {env.PYTHON}
    for name in ("cargo", "rustc", "iverilog", "vvp", "verilator", "yosys", "sby", "z3", "yices-smt2", "bitwuzla"):
        path = shutil.which(name, path=env.clean_env()["PATH"])
        digest.update(str((name, path)).encode())
        if path:
            binaries.add(Path(path))
            if name in ("cargo", "rustc") and Path(path).parent == env.SHIMS:
                target = re.search(rb'exec "([^"]+)"', Path(path).read_bytes())
                if target:
                    binaries.add(Path(target.group(1).decode()))
        for folder in ("bin", "libexec"):
            binary = env.SUITE / folder / name
            if binary.is_file():
                binaries.add(binary)
    for binary in sorted(binaries):
        with binary.open("rb") as handle:
            digest.update(hashlib.file_digest(handle, "sha256").digest())
    return digest.hexdigest()


def fingerprint(record, tree: str, runner: str, reviewer: str, tool_id: str) -> str:
    fields = [record.run_id, record.package, record.role, record.base, record.attempts, record.budget_cap,
              record.gates, tree, runner, reviewer, tool_id]
    return hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()
