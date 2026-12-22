"""Helpers for trusted acceptance tests.

The `acceptance` gate runs the tests with the candidate root as working directory and in MODUS_ROOT.
Tests must never import candidate code: they call it with `run_tool`, or build the assembler with
`build_assembler` and start it with `run_program`, and judge what it prints.
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
from pathlib import Path

from factory import env
from factory.gates.common import CandidateError, GateError
from factory.gates.hygiene import require_clean_rust
from factory.result import Finding

CRATE = "tools/asm"
BUILD_TIMEOUT_S = 600


def candidate_root() -> Path:
    """The tree under test. A missing variable is an error, not a fall-back to the repository."""
    return Path(os.environ["MODUS_ROOT"])


def run_tool(
    root: Path, argv: list[str], *, stdin: str | None = None, timeout: float = 60
) -> subprocess.CompletedProcess[str]:
    """Run the candidate's Python tool `argv[0]` in its own process.

    `argv[0]` is a path below `root`: a script, or a directory with a __main__.py. Raises ToolError if
    it is missing or does not finish. Its exit code, stdout and stderr are for the test to judge.
    """
    script = (root / argv[0]).resolve()
    if not script.exists() or not script.is_relative_to(root.resolve()):
        raise env.ToolError(f"{argv[0]} is not in the candidate")
    return run_program(root, [env.PYTHON, script, *argv[1:]], stdin=stdin, timeout=timeout)


def run_program(
    cwd: Path, argv: list[str | Path], *, stdin: str | None = None, timeout: float = 60
) -> subprocess.CompletedProcess[str]:
    """Run a candidate program, such as the built assembler, in its own process, as `run_tool` does."""
    environment = env.clean_env()
    if "TMPDIR" in os.environ:
        environment["TMPDIR"] = os.environ["TMPDIR"]
    process = subprocess.Popen(
        argv,
        cwd=cwd, env=environment, text=True, errors="replace", start_new_session=True,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )  # fmt: skip
    try:
        out, err = process.communicate(stdin or "", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise env.ToolError(f"{argv[0]} did not finish in {timeout} s")
    finally:
        # Also ends anything the tool left running in the background.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):  # macOS says EPERM when only a zombie is left
            pass
        process.wait()
    return subprocess.CompletedProcess(process.args, process.returncode, out, err)


def build_assembler(root: Path, out: Path) -> Path:
    """Build tools/asm of the candidate below `out`, confined and without network. Returns modus-asm.

    Warnings are errors. Raises CandidateError if the crate does not build and ToolError if it cannot
    be tried. Cargo starts in `out`, so that no .cargo/config.toml of the candidate can apply.
    """
    crate = (root / CRATE).resolve()
    if not (crate / "Cargo.toml").is_file():
        raise CandidateError(Finding("ASM_MISSING", f"{CRATE}/Cargo.toml does not exist", f"{CRATE}/Cargo.toml"))
    require_clean_rust(root)
    out = out.resolve()
    target = out / "target"
    out.mkdir(parents=True, exist_ok=True)
    env.tool("rustc")
    proc = env.run(
        [env.tool("cargo"), "build", "--release", "--offline", "--locked", "--manifest-path", crate / "Cargo.toml"],
        cwd=out, timeout=BUILD_TIMEOUT_S, writable=[out], readable=[crate],
        env=env.clean_env(
            CARGO_HOME=str(out / "cargo-home"), CARGO_TARGET_DIR=str(target), CARGO_TERM_COLOR="never",
            RUSTFLAGS="-D warnings",
        ),
    )  # fmt: skip
    (out / "build.log").write_text(proc.output)
    if proc.timed_out:
        raise GateError("ASM_BUILD_TIMEOUT", f"cargo did not finish in {BUILD_TIMEOUT_S} s")
    if proc.returncode != 0:
        error = re.search(r"^error.*$", proc.output, re.M)
        if not error or "linking with" in error[0] or "linker" in error[0]:
            raise GateError("ASM_BUILD_CRASH", f"cargo exited with {proc.returncode}: {proc.output[-600:]}")
        place = re.search(r"-->\s+(\S+?):(\d+)", proc.output[error.start() :])
        file, line = (f"{CRATE}/{place[1]}", int(place[2])) if place else (None, None)  # relative to the crate
        message = f"{CRATE} does not build: {error[0]}"
        raise CandidateError(Finding("ASM_BUILD_FAILED", message, file, line, window=proc.output[-1500:]))
    program = target / "release" / "modus-asm"
    if not program.is_file():
        raise CandidateError(Finding("ASM_BUILD_FAILED", f"{CRATE} builds no binary called modus-asm", f"{CRATE}/Cargo.toml"))
    return program
