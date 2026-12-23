"""programs: every committed .hex and .cert.json is what our own assembler makes of the .asm beside it.

The assembler is built from the candidate root. It works on a copy of programs/ without the committed
results, with the same relative paths as `modus-asm build programs/x.asm -o programs/x.hex --cert
programs/x.cert.json` in the repository root, and the gate compares the bytes. A certificate that names
no thread certifies nothing, so a program with one is refused.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from factory import env, testing
from factory.gates.common import CandidateError, Context, GateError, Report, gate, rel, workdir
from factory.result import Finding

FOLDER = "programs"
RESULTS = {".hex": "PROGRAM_HEX_STALE", ".cert.json": "PROGRAM_CERT_STALE"}
TIMEOUT_S = 120


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    folder = ctx.root / FOLDER
    sources = [rel(ctx.root, p) for p in sorted(folder.rglob("*.asm"))]
    if not sources:
        raise CandidateError(Finding("NO_PROGRAMS", f"there is no .asm file in {FOLDER}/", FOLDER))
    work = workdir(ctx, "programs")
    assembler = testing.build_assembler(ctx.root, work / "build")
    copy = work / "copy"
    shutil.copytree(folder, copy / FOLDER, symlinks=True, ignore=shutil.ignore_patterns(*(f"*{s}" for s in RESULTS)))

    findings = [f for source in sources for f in _check(ctx, assembler, copy, source)]
    made = {source.removesuffix(".asm") + suffix for source in sources for suffix in RESULTS}
    findings += [
        Finding("PROGRAM_NO_SOURCE", f"{name} has no .asm file beside it, so nothing shows where it comes from", name)
        for suffix in RESULTS for name in sorted(rel(ctx.root, p) for p in folder.rglob(f"*{suffix}")) if name not in made
    ]  # fmt: skip
    report.metrics["programs"] = len(sources)
    return findings


def _check(ctx: Context, assembler: Path, copy: Path, source: str) -> list[Finding]:
    base = source.removesuffix(".asm")
    proc = env.run(
        [assembler, "build", source, "-o", f"{base}.hex", "--cert", f"{base}.cert.json"],
        cwd=copy, timeout=TIMEOUT_S, writable=[copy],
    )  # fmt: skip
    if proc.timed_out:
        raise GateError("ASSEMBLER_TIMEOUT", f"modus-asm did not finish {source} in {TIMEOUT_S} s")
    if proc.returncode != 0:
        error = re.search(r":(\d+): error: .*", proc.output)
        message = f"modus-asm exits with {proc.returncode}: {(error[0][1:] if error else proc.output.strip())[:300]}"
        return [Finding("PROGRAM_REJECTED", message, source, int(error[1]) if error else None)]
    findings = []
    for suffix, code in RESULTS.items():
        name = base + suffix
        built, committed = copy / name, ctx.root / name
        if built.is_symlink() or not built.is_file():
            findings.append(Finding("PROGRAM_NO_OUTPUT", f"modus-asm accepts {source} but writes no {name}", source))
        elif not committed.is_file():
            findings.append(Finding("PROGRAM_MISSING", f"{name} does not exist: run modus-asm build", name))
        elif built.read_bytes() != committed.read_bytes():
            findings.append(_difference(name, code, committed.read_bytes(), built.read_bytes()))
        elif suffix == ".cert.json" and not _certifies(built):
            message = f"{name} has no thread in `threads`, so no timing of {source} is certified"
            findings.append(Finding("PROGRAM_NOT_CERTIFIED", message, source))
    return findings


def _certifies(certificate: Path) -> bool:
    """Whether it names at least one thread whose timing the assembler has checked."""
    try:
        content = json.loads(certificate.read_bytes())
    except (ValueError, RecursionError):
        return False
    threads = content.get("threads") if isinstance(content, dict) else None
    return isinstance(threads, list) and bool(threads) and all(isinstance(t, dict) and t for t in threads)


def _difference(name: str, code: str, committed: bytes, built: bytes) -> Finding:
    old, new = (data.decode(errors="replace").split("\n") for data in (committed, built))
    longest = max(len(old), len(new))
    old, new = (lines + [""] * (longest - len(lines)) for lines in (old, new))
    line = next((i for i in range(longest) if old[i] != new[i]), 0)
    message = f"{name} is not what modus-asm makes of its source: run modus-asm build again"
    return Finding(code, message, name, line + 1, expected=new[line][:80], actual=old[line][:80])
