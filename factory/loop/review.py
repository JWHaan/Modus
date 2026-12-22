"""A second, independent session reads the change. It can reject a candidate but never rescue one."""
from __future__ import annotations

import json
import secrets
import zlib
from dataclasses import dataclass
from pathlib import Path
from string import Template
from typing import Protocol

from factory.loop.runner import GeneratorResult, Limits, call_claude, common_args
from factory.result import ERROR, FAIL, PASS, Finding, GateResult

MAX_DIFF_CHARS = 300_000

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["approve", "problems"],
    "properties": {
        "approve": {"type": "boolean"},
        "problems": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["file", "problem"],
                "properties": {"file": {"type": "string"}, "problem": {"type": "string"}},
            },
        },
    },
}


@dataclass
class Review:
    """`verdict` is whatever the session returned, unchecked; `judge` decides what it means."""

    verdict: object
    session: GeneratorResult


class Reviewer(Protocol):
    name: str

    def review(self, prompt: str, root: Path, limits: Limits) -> Review: ...


class ClaudeReviewer:
    """The claude CLI with file reading only, started in the candidate's tree."""

    name = "claude"

    def __init__(self, model: str | None = None) -> None:
        self._model = model

    def review(self, prompt: str, root: Path, limits: Limits) -> Review:
        args = [
            *common_args(self._model),
            *("--tools", "Read,Glob,Grep"),
            *("--allowedTools", f"Read(/{root}/**),Glob,Grep"),
            *("--settings", json.dumps({"disableAllHooks": True})),
            *("--json-schema", json.dumps(SCHEMA)),
        ]
        session, raw = call_claude(args, prompt, root, root.parent / "tmp", limits)
        return Review(raw.get("structured_output"), session)


def build_prompt(template: str, package: dict, role: str, diff: str, results: list[GateResult]) -> str:
    """The diff sits between markers that its author could not have guessed.

    Only numbers are taken from the metrics: names in them may come from the candidate.
    """
    summary = [
        {"gate": r.gate, "status": r.status, **{k: v for k, v in r.metrics.items() if isinstance(v, (int, float))}} for r in results
    ]
    return Template(template).substitute(
        package=package["id"],
        title=package["title"],
        role=role,
        done_when=package["done_when"],
        gates="\n".join(json.dumps(s) for s in summary),
        marker=f"UNTRUSTED-DIFF-{secrets.token_hex(8)}",
        diff=diff,
    )


def is_picture(data: bytes) -> bool:
    """A PNG file that is sound from its first to its last byte, so that the reviewer can open it.

    Anything else is shown as text, because something may be hidden behind the first bytes of a picture.
    """
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    kinds, pixels, at = [], zlib.decompressobj(), 8
    while at < len(data):
        size, kind = int.from_bytes(data[at:at + 4]), data[at + 4:at + 8]
        body, end = data[at + 8:at + 8 + size], at + 12 + size
        if end > len(data) or int.from_bytes(data[end - 4:end]) != zlib.crc32(kind + body):
            return False
        kinds.append(kind)
        try:
            for i in range(0, size if kind == b"IDAT" else 0, 4096):  # in small pieces: it may unpack to gigabytes
                pixels.decompress(body[i:i + 4096])
        except zlib.error:
            return False
        at = end
    return kinds[:1] == [b"IHDR"] and kinds[-1] == b"IEND" and pixels.eof and not pixels.unused_data


def judge(review: Review) -> GateResult:
    """Approval needs a finished session, a well-formed verdict and no open problem."""
    verdict = review.verdict
    if not review.session.ok:
        message = f"the review session ended early ({review.session.status}): {review.session.summary[:300]}"
        return GateResult("review", ERROR, [Finding("REVIEW_MISSING", message)])
    if not _well_formed(verdict):
        return GateResult("review", ERROR, [Finding("REVIEW_MALFORMED", "the reviewer returned no usable verdict")])
    findings = [Finding("REVIEW_PROBLEM", p["problem"], file=p["file"] or None) for p in verdict["problems"]]
    if verdict["approve"] and not findings:
        return GateResult("review", PASS)
    return GateResult("review", FAIL, findings or [Finding("REVIEW_REJECTED", "the reviewer rejected the change without a reason")])


def _well_formed(verdict: object) -> bool:
    return (
        isinstance(verdict, dict)
        and set(verdict) == {"approve", "problems"}
        and isinstance(verdict["approve"], bool)
        and isinstance(verdict["problems"], list)
        and all(
            isinstance(p, dict) and set(p) == {"file", "problem"} and all(isinstance(v, str) for v in p.values())
            for p in verdict["problems"]
        )
    )
