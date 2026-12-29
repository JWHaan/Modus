"""What the agent hears after a failed attempt, and what Han gets when the loop gives up."""
from __future__ import annotations

import hashlib
import json
import re

from factory.result import Finding, GateResult

MAX_FINDINGS = 5
MAX_REVIEW_FINDINGS = 20  # the reviewer finds more problems at once, and each one left out costs a round
MAX_REVIEW_CHARS = 30_000
_MAX_MESSAGE = 1_800  # a finding of the reviewer often ends with its failing case
_MAX_WINDOW = 2_000


def failing(results: list[GateResult]) -> list[GateResult]:
    return [r for r in results if not r.ok]


def signature(results: list[GateResult]) -> str:
    """The identity of a failure. Line and cycle numbers are left out, so a moved bug is the same bug."""
    keys = set()
    for r in failing(results):
        keys.update((r.gate, f.code, f.file or "", f.scenario or "") for f in r.findings)
        if not r.findings:
            keys.add((r.gate, r.status, "", ""))
    return hashlib.sha256(json.dumps(sorted(keys)).encode()).hexdigest()[:16]


def build(package: str, attempt: int, attempts_left: int, results: list[GateResult], history: list[str]) -> dict:
    bad = failing(results)
    findings, left_out = _select(bad)
    return {
        "package": package,
        "attempt": attempt,
        "attempts_left": attempts_left,
        "gate": bad[0].gate,
        "status": bad[0].status,
        "findings": findings,
        "left_out": left_out,
        "signature": signature(results),
        "artifacts": [a for r in bad for a in r.artifacts][:10],
        "history": list(history),
    }


def history_line(packet: dict) -> str:
    first = packet["findings"][0] if packet["findings"] else {"code": "NO_FINDING", "message": "no detail"}
    return f"attempt {packet['attempt']}: {packet['gate']} {packet['status']}, {first['code']}: {_cut(first['message'], 160)}"


def log_line(packet: dict) -> str:
    """For the log that is committed: gate and codes only, because a message may hold what the candidate printed."""
    codes = dict.fromkeys(c for c in (f["code"] for f in packet["findings"]) if re.fullmatch(r"[A-Z0-9_]+", c))
    return f"attempt {packet['attempt']}: {packet['gate']} {packet['status']}, {', '.join(codes) or 'no code'}"


def next_prompt(task: str, packet: dict) -> str:
    """The original task again, because each attempt is a new session, followed by the feedback."""
    lines = [
        task,
        "",
        f"# Attempt {packet['attempt']} was rejected by the `{packet['gate']}` check",
        "",
        "Your earlier edits are still in the workspace. Fix the cause of these findings, not the message.",
    ]
    if packet["status"] == "error":
        lines.append("The check could not finish. That blocks like a failure; a crash or a hang in your files is a likely cause.")
    for number, finding in enumerate(packet["findings"], 1):
        lines += ["", f"{number}. {_describe(finding)}"]
    if not packet["findings"]:
        lines += ["", "The check recorded no detail."]
    if packet["left_out"]:
        lines += ["", f"{packet['left_out']} more findings were left out of this list. The next attempt may show them."]
    if packet["history"]:
        lines += ["", "Earlier attempts:", *(f"- {line}" for line in packet["history"])]
    lines += ["", f"Attempts left: {packet['attempts_left']}. Repeating the same failure stops the run early."]
    return "\n".join(lines) + "\n"


def escalation(package: str, run_id: str, reason: str, packet: dict | None, history: list[str]) -> str:
    """ESCALATION.md: enough for a person to act without reading logs."""
    lines = [f"# {package} needs a decision", "", f"Run `{run_id}` stopped: {reason}.", ""]
    if packet and packet["findings"]:
        smallest = min(packet["findings"], key=_size)
        lines += ["## Smallest failing example", "", _describe(smallest), ""]
    lines += ["## Attempts", "", *(f"- {line}" for line in history or ["none finished"]), ""]
    if packet and packet["artifacts"]:
        lines += ["## Artifacts", "", *(f"- `{a}`" for a in packet["artifacts"]), ""]
    lines += ["## Next step", "", "Decide whether the design, the spec or the check is wrong. Do not weaken a check to continue.", ""]
    return "\n".join(lines)


def _size(finding: dict) -> tuple:
    """Earliest cycle first, then the shortest evidence."""
    cycle = finding["cycle"]
    return (cycle is None, cycle or 0, len(finding["window"] or finding["message"]))


def _select(bad: list[GateResult]) -> tuple[list[dict], int]:
    """The findings the agent gets, worst first, and how many were left out.

    The reviewer gets up to MAX_REVIEW_FINDINGS, and at most MAX_REVIEW_CHARS of them in all; every other gate gets MAX_FINDINGS.
    """
    everything = [f for r in bad for f in r.findings]
    if bad[0].gate != "review":
        shown = [_bounded(f) for f in everything[:MAX_FINDINGS]]
        return shown, len(everything) - len(shown)
    shown, size = [], 0
    for finding in everything[:MAX_REVIEW_FINDINGS]:
        item = _bounded(finding)
        size += len(_describe(item))
        if size > MAX_REVIEW_CHARS:
            break
        shown.append(item)
    return shown, len(everything) - len(shown)


def _bounded(f: Finding) -> dict:
    return {
        "code": _cut(f.code, 80),
        "message": _cut(f.message, _MAX_MESSAGE),
        "file": f.file and _cut(f.file, 200),
        "line": f.line,
        "cycle": f.cycle,
        "signal": f.signal and _cut(f.signal, 200),
        "expected": None if f.expected is None else _cut(str(f.expected), 200),
        "actual": None if f.actual is None else _cut(str(f.actual), 200),
        "scenario": f.scenario and _cut(f.scenario, 200),
        "window": f.window and _cut(f.window, _MAX_WINDOW),
    }


def _describe(finding: dict) -> str:
    where = finding["file"] or ""
    if where and finding["line"]:
        where += f":{finding['line']}"
    facts = [f"{k} {finding[k]}" for k in ("scenario", "signal", "cycle", "expected", "actual") if finding[k] is not None]
    text = f"**{finding['code']}** {where}\n   {finding['message']}".replace("**  ", "** ")
    if facts:
        text += "\n   " + ", ".join(facts)
    if finding["window"]:
        text += "\n\n```text\n" + finding["window"].replace("```", "'''") + "\n```"
    return text


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 15] + "... (shortened)"
