"""claims: every strong word in docs/writeup/ must lead to evidence in this repository."""
from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from factory import env
from factory.gates.common import Context, GateError, Report, gate, read_text, rel
from factory.gates.formal import MANIFEST
from factory.result import Finding

_STRONG = re.compile(r"\b(proved|proves|proven|verified|guaranteed|guarantees|tested)\b", re.I)
_PROOF = re.compile(r"\b(proved|proves|proven)\b", re.I)
# Saying plainly that something was not checked is honest and needs no evidence.
_NEGATED = re.compile(
    r"(?:\b(?:not|never)|n't)\s+(?:(?:yet|been|be|fully|formally|separately)\s+)*(?:proved|proven|verified|guaranteed|tested)\b",
    re.I,
)
_LINK = re.compile(r"\[[^\]]*\]\(\s*<?([^)\s>]+)>?[^)]*\)")
_BLOCK_START = re.compile(r"\s*(?:[-*+]|\d+[.)]|#{1,6}|\||>)\s*")


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    pages = sorted((ctx.root / "docs" / "writeup").rglob("*.md"))
    if not pages:
        raise GateError("NO_WRITEUP", "docs/writeup/ has no .md file")
    strength = _formal_claims(ctx.root)
    findings = []
    claims = 0
    for page in pages:
        for line, sentence in sentences(read_text(ctx.root, page)):
            text = _LINK.sub(lambda m: m[0][: m[0].index("](")], sentence)  # judge words, not link targets
            text = _NEGATED.sub("", text)
            if _STRONG.search(text):
                claims += 1
                problem = _check(ctx.root, page, sentence, bool(_PROOF.search(text)), strength)
                if problem:
                    findings.append(Finding(problem[0], problem[1], rel(ctx.root, page), line, window=sentence))
    report.metrics.update(pages=len(pages), claims=claims)
    return findings


def _check(root: Path, page: Path, sentence: str, proof: bool, strength: dict[str, set[str]]) -> tuple[str, str] | None:
    """Why the evidence of one claim does not carry it, or None."""
    evidence = []
    for target in _LINK.findall(sentence):
        if re.match(r"[a-z]+:|#", target, re.I):
            continue  # an outside page or an anchor is not evidence in this repository
        path = target.partition("#")[0]
        file = (root / path[1:] if path.startswith("/") else page.parent / path).resolve()
        if not file.is_relative_to(root) or not file.is_file() or file.stat().st_size == 0:
            return "CLAIM_DEAD_LINK", f"the claim links to {target}, which is not a file in the repository"
        if file != page and file.is_relative_to(root / "docs" / "writeup"):
            continue  # one page of the write-up cannot vouch for another
        evidence.append(rel(root, file))
    if not evidence:
        return "CLAIM_NO_EVIDENCE", "the claim needs a link to the test or proof that supports it"
    if proof:
        kinds = set().union(*(strength.get(e, set()) for e in evidence))
        if not kinds:
            return "CLAIM_NOT_A_PROOF", f"`proved` must link to a .sby file listed in {MANIFEST}"
        if kinds != {"unbounded"}:
            return "CLAIM_TOO_STRONG", "`proved` is used for a bounded result; say up to which depth it was checked"
    return None


def _formal_claims(root: Path) -> dict[str, set[str]]:
    """Strength of the claims behind each .sby file."""
    if not (root / MANIFEST).is_file():
        return {}
    strength: dict[str, set[str]] = {}
    try:
        for entry in env.load_yaml(root / MANIFEST)["proofs"]:
            strength.setdefault(f"formal/{entry['sby']}", set()).add(entry["claim"])
    except Exception as exc:
        raise GateError("BAD_MANIFEST", f"cannot read {MANIFEST}: {exc!r}")
    return strength


def sentences(markdown: str) -> Iterator[tuple[int, str]]:
    """(line, sentence) pairs. Code blocks are skipped; list items and table rows stand alone."""
    blocks: list[list[tuple[int, str]]] = [[]]
    fence = None
    for number, line in enumerate(markdown.splitlines(), 1):
        mark = re.match(r"\s*(```|~~~)", line)
        if mark and fence in (None, mark[1]):
            fence = None if fence else mark[1]
            blocks.append([])
        elif fence is None:
            if not line.strip() or _BLOCK_START.match(line):
                blocks.append([])
            if line.strip():
                blocks[-1].append((number, line.strip()))
    for block in blocks:
        start, text = None, ""
        for number, line in block:
            for part in re.split(r"(?<=[.!?])\s+", line):
                start = start or number
                text = f"{text} {part}".strip()
                if re.search(r"[.!?]$", part):
                    yield start, text
                    start, text = None, ""
        if text:
            yield start or 0, text
