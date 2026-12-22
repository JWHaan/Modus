"""formal: run every proof in formal/manifest.yaml, and prove that each proof can fail.

    proofs:
      - id: counter_limit                # unique
        property: The counter never passes its limit.
        sby: counter.sby                 # file in formal/, run from the repository root
        task: prove                      # the proof
        cover_task: cover                # reaches the interesting states under the same assumptions
        claim: unbounded                 # needs `mode prove`; or: bounded
        depth: 15                        # only with claim bounded; must equal the depth in the .sby file
        bugs:                            # at least one; each must make `task` report FAIL
          - {id: late_wrap, file: src/counter.v, find: "count == LIMIT", replace: "count == 4'd12"}

A bug whose `find` is not exactly once in the design is a fault of the manifest, not of the design. If
nothing else is wrong, the gate ends with the error BUG_STALE.

File paths in a .sby file are relative to the repository root. The gate works on copies of src/ and
formal/. Verdicts come from SBY's own `status` file and from its per-property report, not from its
exit code or log. A proof passes only if it contains assertions and all of them hold.
"""
from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from factory import env
from factory.gates.common import (
    Context,
    GateError,
    Report,
    apply_patch,
    gate,
    parallel,
    workdir,
    workers,
)
from factory.gates.hygiene import require_clean_rtl
from factory.result import Finding

TIMEOUT_S = 1800
MANIFEST = "formal/manifest.yaml"
_FIELDS = {"id", "property", "sby", "task", "cover_task", "claim", "bugs"}
_BUG_FIELDS = {"id", "file", "find", "replace"}
BUG_STALE = "BUG_STALE"


@dataclass(frozen=True)
class Outcome:
    status: str  # PASS, FAIL, UNKNOWN, ERROR or TIMEOUT, as written by SBY
    held: dict[str, int]  # properties that were checked and passed, by kind
    open: list[str]  # properties that failed or were not reached
    log: str


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    require_clean_rtl(ctx)  # an `assume` in the design would weaken every proof
    entries = load_manifest(ctx.root)
    work = workdir(ctx, "formal")
    # Each entry starts its own SBY runs; one thread per entry keeps the machine usable.
    checked = parallel(lambda e: _check_entry(ctx, e, work / e["id"]), entries, workers())
    findings = [f for found in checked for f in found]
    report.metrics.update(
        proofs=len(entries),
        unbounded=[e["id"] for e in entries if e["claim"] == "unbounded"],
        bounded={e["id"]: e["depth"] for e in entries if e["claim"] == "bounded"},
        planted_bugs=sum(len(e["bugs"]) for e in entries),
    )
    if findings and all(f.code == BUG_STALE for f in findings):
        raise GateError(BUG_STALE, "; ".join(f.message for f in findings))
    return findings


def load_manifest(root: Path) -> list[dict]:
    """The manifest is trusted, but written by people: anything odd in it is an error."""
    try:
        entries = env.load_yaml(root / MANIFEST)["proofs"]
    except Exception as exc:
        raise GateError("BAD_MANIFEST", f"cannot read {MANIFEST}: {exc!r}")
    if not isinstance(entries, list) or not entries:
        raise GateError("BAD_MANIFEST", f"{MANIFEST} lists no proofs")
    for entry in entries:
        if not isinstance(entry, dict):
            raise GateError("BAD_MANIFEST", f"not a proof entry: {entry!r}")
        fields = _FIELDS | ({"depth"} if entry.get("claim") == "bounded" else set())
        name = str(entry.get("id"))
        if set(entry) != fields or entry["claim"] not in ("bounded", "unbounded") or not re.fullmatch(r"\w+", name):
            raise GateError("BAD_MANIFEST", f"proof {name} needs exactly these fields: {sorted(fields)}")
        if not (root / "formal" / entry["sby"]).is_file():
            raise GateError("BAD_MANIFEST", f"proof {name}: formal/{entry['sby']} does not exist")
        bugs = entry["bugs"]
        if not isinstance(bugs, list) or not bugs:
            raise GateError("BAD_MANIFEST", f"proof {name} has no planted bug, so nothing shows that it can fail")
        for bug in bugs:
            if not isinstance(bug, dict) or set(bug) != _BUG_FIELDS or not str(bug["file"]).startswith("src/"):
                raise GateError("BAD_MANIFEST", f"proof {name}: a bug needs {sorted(_BUG_FIELDS)}, with a file in src/")
    if len({e["id"] for e in entries}) != len(entries):
        raise GateError("BAD_MANIFEST", "two proofs have the same id")
    return entries


def _check_entry(ctx: Context, entry: dict, work: Path) -> list[Finding]:
    name, where = entry["id"], f"formal/{entry['sby']}"

    def finding(code: str, message: str, log: str | None = None) -> Finding:
        return Finding(code, f"{name}: {message}", where, window=log[-1500:] if log else None)

    clean = _copy(ctx.root, work / "clean")
    findings = _check_claim(clean, entry, finding)

    proof = _sby(clean, entry, entry["task"])
    if proof.status != "PASS":
        findings.append(finding("PROOF_FAILED", f"task {entry['task']} ended with {proof.status}", proof.log))
    elif proof.open or not proof.held.get("ASSERT"):
        findings.append(finding("PROOF_EMPTY", f"not every assertion was checked: {proof.open or 'there is none'}"))

    cover = _sby(clean, entry, entry["cover_task"])
    if cover.status != "PASS" or cover.open or not cover.held.get("COVER"):
        what = ", ".join(cover.open) or "no cover statement"
        findings.append(finding("COVER_NOT_REACHED", f"the proof may hold only because nothing happens: {what}", cover.log))

    if findings:
        return findings  # a proof that does not stand tells nothing about bugs
    for bug in entry["bugs"]:
        broken = _copy(ctx.root, work / f"bug_{bug['id']}")
        try:
            apply_patch(broken, bug["file"], bug["find"], bug["replace"])
        except GateError as exc:
            message = f"planted bug {bug['id']} does not apply, which is a fault of {MANIFEST} and not of the design: {exc}"
            findings.append(finding(BUG_STALE, message))
            continue
        outcome = _sby(broken, entry, entry["task"])
        if outcome.status != "FAIL":
            message = f"planted bug {bug['id']} is not caught: the proof ends with {outcome.status}, not FAIL"
            if outcome.status == "UNKNOWN":
                message += "; only a counterexample from reset counts, so the depth may be too small"
            findings.append(finding("BUG_NOT_CAUGHT", message, outcome.log))
    return findings


def check_plan(root: Path, work: Path) -> list[Finding]:
    """What can be said about the proofs while the design does not exist: the manifest, tasks and claims."""
    entries = load_manifest(root)
    shutil.copytree(root / "formal", work / "formal")
    findings = []
    for entry in entries:
        _settings(work, entry, entry["cover_task"])
        findings += _check_claim(work, entry, lambda code, text: Finding(code, f"{entry['id']}: {text}", MANIFEST))
    return findings


def _settings(root: Path, entry: dict, task: str) -> dict[str, str]:
    """The options that SBY will really use for this task."""
    proc = env.run(
        [env.tool("sby"), "--dumpcfg", f"formal/{entry['sby']}", task],
        cwd=root, timeout=60, writable=[root],
    )  # fmt: skip
    options = re.search(r"^\[options\]\n(.*?)(?=^\[|\Z)", proc.output, re.M | re.S)
    if proc.returncode != 0 or not options:
        raise GateError("BAD_SBY_FILE", f"{entry['id']}: cannot read the options of {task}: {proc.output[-300:]}")
    return dict(line.split(None, 1) for line in options[1].splitlines() if len(line.split(None, 1)) == 2)


def _check_claim(root: Path, entry: dict, finding: Callable[..., Finding]) -> list[Finding]:
    """Compare the claim with what SBY will really do for this task."""
    settings = _settings(root, entry, entry["task"])
    mode, depth = settings.get("mode"), settings.get("depth", "20").strip()
    if entry["claim"] == "unbounded" and mode != "prove":
        return [finding("CLAIM_TOO_STRONG", f"claims to hold for all time, but the task uses mode {mode}")]
    if entry["claim"] == "bounded" and str(entry["depth"]) != depth:
        return [finding("CLAIM_WRONG_DEPTH", f"claims depth {entry['depth']}, but the task uses depth {depth}")]
    return []


def _copy(root: Path, target: Path) -> Path:
    for part in ("src", "formal"):
        shutil.copytree(root / part, target / part)
    return target


def _sby(root: Path, entry: dict, task: str) -> Outcome:
    out = root / f"run_{task}"
    proc = env.run(
        [env.tool("sby"), "-f", "-d", out, f"formal/{entry['sby']}", task],
        cwd=root, timeout=TIMEOUT_S, writable=[root],
    )  # fmt: skip
    if proc.timed_out:
        return Outcome("TIMEOUT", {}, [], proc.output)
    try:
        status = (out / "status").read_text().split()[0]
        (report,) = out.glob("*.xml")
        cases = [c for c in ET.parse(report).iter("testcase") if c.get("type")]
    except (OSError, ValueError, IndexError, ET.ParseError) as exc:
        raise GateError("SBY_UNREADABLE", f"{entry['id']}: no result from SBY for {task}: {exc!r}: {proc.output[-400:]}")
    # An assertion task skips the cover statements and the other way round.
    kind = "COVER" if task == entry["cover_task"] else "ASSERT"
    held: dict[str, int] = {}
    open_ = []
    for case in cases:
        if len(case) == 0:
            held[case.get("type", "")] = held.get(case.get("type", ""), 0) + 1
        elif case.get("type") == kind:
            open_.append(case.get("location") or case.get("name", ""))
    return Outcome(status, held, open_, proc.output)
