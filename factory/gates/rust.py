"""What `hygiene` refuses in candidate Rust: anything that runs at build time, reaches outside the
crate, or silences the compiler.

The source rules work on tokens. A name such as `net` or `process` is refused wherever it stands, unless
it is harmless there: that also stops renaming imports and macros that are given the name.
"""
from __future__ import annotations

import re
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from factory.gates.common import CandidateError, read_text, rel
from factory.result import Finding

_PACKAGE_KEYS = {
    "name", "version", "edition", "rust-version", "description", "license", "authors", "publish", "readme",
    "repository", "keywords", "categories", "default-run",
}  # fmt: skip
_DEPENDENCIES = {"dependencies", "dev-dependencies", "build-dependencies"}
_TARGET_KEYS = {"name", "path"}
_BUILD_FILES = re.compile(r"build\.rs|rust-toolchain(\.toml)?|\.cargo", re.I)

_LEX = re.compile(
    r"""(?P<space>\s+)
      | (?P<comment>//[^\n]*)
      | (?P<string>(?:b|c)?r(?P<hashes>\#*)"(?:.*?)"(?P=hashes) | [bc]?"(?:\\.|[^"\\])*")
      | (?P<char>b?'(?:\\(?:u\{[^}']*\}|x[0-9a-fA-F]{2}|.)|[^\\'\n])')
      | (?P<lifetime>'[^\W\d]\w*)
      | (?P<ident>(?:r\#)?[^\W\d]\w*)
      | (?P<number>\d\w*)
      | (?P<op>::|.)""",
    re.X | re.S,
)
_BANNED = {
    "unsafe": "it can break every promise of the language",
    "extern": "it links code from outside the crate",
    "link_section": "it can run code before main",
    "no_mangle": "it can replace functions of the standard library",
    "export_name": "it can replace functions of the standard library",
    "global_asm": "it adds machine code",
    "option_env": "the result must not depend on the build environment",
    "proc_macro": "it runs code in the compiler",
    "net": "candidate code gets no network (rename it if it is something else)",
}
_PROCESS = {"exit", "abort", "id", "ExitCode", "Termination"}  # what is left of std::process
_INCLUDES = {"include", "include_str", "include_bytes"}


@dataclass(frozen=True)
class Token:
    kind: str  # ident, string, char, lifetime, number, op
    text: str
    line: int


def files(root: Path) -> list[Path]:
    """Every Rust source and manifest below tools/."""
    found = (p for p in sorted((root / "tools").rglob("*")) if p.is_file() and not p.is_symlink())
    return [p for p in found if p.suffix.lower() == ".rs" or p.name.lower() in ("cargo.toml", "cargo.lock")]


def check(root: Path) -> list[Finding]:
    findings = [
        Finding("HYG_CARGO", f"{path.name} changes how the crate is built", rel(root, path))
        for path in sorted((root / "tools").rglob("*"))
        if _BUILD_FILES.fullmatch(path.name)
    ]
    crates = {p.parent for p in files(root) if p.name == "Cargo.toml"}
    for crate in sorted(crates):
        findings += _check_manifest(root, crate) + _check_lock(root, crate)
    for path in files(root):
        if path.suffix.lower() != ".rs":
            continue
        crate = next((c for c in path.parents if c in crates), None)
        if crate is None:
            findings.append(Finding("HYG_CARGO", "no Cargo.toml above this file", rel(root, path)))
            continue
        try:
            tokens, problems = scan(read_text(root, path))
        except CandidateError as exc:
            findings += exc.findings
            continue
        found = sorted({*problems, *_check_tokens(tokens, path, crate)})
        findings += [Finding("HYG_RUST", message, rel(root, path), line) for line, message in found]
    return findings


# --- Cargo.toml and Cargo.lock --------------------------------------------------------------------


def _load(root: Path, path: Path) -> dict:
    try:
        return tomllib.loads(read_text(root, path))
    except tomllib.TOMLDecodeError as exc:
        raise CandidateError(Finding("HYG_CARGO", f"{path.name} is not valid TOML: {exc}", rel(root, path)))


def _check_manifest(root: Path, crate: Path) -> list[Finding]:
    path = crate / "Cargo.toml"
    try:
        manifest = _load(root, path)
    except CandidateError as exc:
        return exc.findings
    bad = []
    for key, value in manifest.items():
        if key == "package" and isinstance(value, dict):
            bad += [f"package.{k} is not allowed" for k in value if k not in _PACKAGE_KEYS]
        elif key in _DEPENDENCIES:
            bad += [f"{key} must be empty: only the standard library is allowed"] if value != {} else []
        elif key in ("bin", "lib"):
            for target in value if isinstance(value, list) else [value]:
                if not isinstance(target, dict) or not set(target) <= _TARGET_KEYS:
                    bad.append(f"[{key}] may only have {' and '.join(sorted(_TARGET_KEYS))}")
                elif "path" in target and not _inside(crate, crate / str(target["path"])):
                    bad.append(f"[{key}] path {target['path']} is outside the crate")
        else:
            bad.append(f"`{key}` is not allowed: the crate is built as cargo builds a plain one")
    if not isinstance(manifest.get("package"), dict):
        bad.append("there is no [package]")
    return [Finding("HYG_CARGO", message, rel(root, path)) for message in bad]


def _check_lock(root: Path, crate: Path) -> list[Finding]:
    path = crate / "Cargo.lock"
    if not path.is_file():
        return [Finding("HYG_CARGO", "Cargo.lock is missing; run `cargo generate-lockfile --offline`", rel(root, path))]
    try:
        packages = _load(root, path).get("package")
    except CandidateError as exc:
        return exc.findings
    if isinstance(packages, list) and len(packages) == 1 and set(packages[0]) == {"name", "version"}:
        return []
    return [Finding("HYG_CARGO", "Cargo.lock must hold this crate alone", rel(root, path))]


def _inside(crate: Path, target: Path) -> bool:
    return target.resolve().is_relative_to(crate.resolve())


# --- source ---------------------------------------------------------------------------------------


def scan(text: str) -> tuple[list[Token], list[tuple[int, str]]]:
    """Tokens without comments, and what could not be read."""
    tokens: list[Token] = []
    problems: list[tuple[int, str]] = []
    pos, line = 0, 1
    while pos < len(text):
        if text.startswith("/*", pos):
            end = _comment_end(text, pos)
            if end is None:
                problems.append((line, "a comment never ends"))
                break
            line += text.count("\n", pos, end)
            pos = end
            continue
        match = _LEX.match(text, pos)
        assert match is not None  # the last alternative matches any character
        kind, body = next(k for k in _LEX.groupindex if k != "hashes" and match[k] is not None), match[0]
        if body in ('"', "'"):
            problems.append((line, "a quote never ends"))
        if kind not in ("space", "comment"):
            tokens.append(Token(kind, body.removeprefix("r#") if kind == "ident" else body, line))
        line += body.count("\n")
        pos = match.end()
    return tokens, problems


def _comment_end(text: str, pos: int) -> int | None:
    """Rust block comments nest."""
    depth = 0
    for mark in re.compile(r"/\*|\*/").finditer(text, pos):
        depth += 1 if mark[0] == "/*" else -1
        if depth == 0:
            return mark.end()
    return None


def _check_tokens(tokens: list[Token], path: Path, crate: Path) -> Iterator[tuple[int, str]]:
    def text(i: int) -> str:
        return tokens[i].text if 0 <= i < len(tokens) else ""

    for i, token in enumerate(tokens):
        word = token.text
        if token.text == "#" and text(i + (2 if text(i + 1) == "!" else 1)) == "[":
            yield from _check_attribute(tokens, i, path, crate)
        if token.kind != "ident":
            continue
        if word in _BANNED:
            yield token.line, f"`{word}` is not allowed: {_BANNED[word]}"
        elif word == "process" and text(i + 1) != "(" and not _harmless_process(tokens, i):
            yield token.line, f"of `process` only {', '.join(sorted(_PROCESS))} are allowed: no other programs"
        elif word in ("std", "core") and (text(i + 1) == "as" or "$" in (text(i + 2), text(i + 3))):
            yield token.line, f"write out what comes after `{word}`: no other name and no macro argument"
        elif word == "env" and text(i + 1) not in ("::", ";", ",", "}"):
            yield token.line, "`env!` is not allowed: the result must not depend on the build environment"
        elif word in _INCLUDES:
            if text(i + 1) == "as" or (text(i + 1) == "!" and not _include_ok(tokens, i, path, crate)):
                yield token.line, f"`{word}!` must name an existing file inside the crate, as plain text"
        elif text(i - 1) == "$" and text(i + 1) == "!":
            yield token.line, f"`${word}!` hides which macro is called"


def _harmless_process(tokens: list[Token], i: int) -> bool:
    """The bare import, `process::exit` or `process::{exit, ExitCode}`: no other name gets into the file."""
    after = [t.text for t in tokens[i + 1 : i + 20]]
    if after[:1] and after[0] in ";,}":
        return True
    if after[:1] != ["::"]:
        return False
    if after[1:2] != ["{"]:
        return bool(after[1:]) and after[1] in _PROCESS
    names = after[2 : after.index("}")] if "}" in after else [""]
    return all(n in _PROCESS or n == "," for n in names)


def _literal(text: str) -> str | None:
    """The value of a plain string literal without escapes."""
    match = re.fullmatch(r'r?(#*)"([^"\\]*)"\1', text)
    return match[2] if match else None


def _include_ok(tokens: list[Token], i: int, path: Path, crate: Path) -> bool:
    inner, close = tokens[i + 3 : i + 4], tokens[i + 4 : i + 5]
    name = _literal(inner[0].text) if inner and inner[0].kind == "string" else None
    target = path.parent / (name or "")
    return bool(name) and bool(close) and close[0].text in ")]}" and target.is_file() and _inside(crate, target)


def _check_attribute(tokens: list[Token], i: int, path: Path, crate: Path) -> Iterator[tuple[int, str]]:
    depth = 0
    for j in range(i + 1, len(tokens)):
        word, line = tokens[j].text, tokens[j].line
        depth += (word == "[") - (word == "]")
        if word == "]" and depth == 0:
            return
        following = [t.text for t in tokens[j + 1 : j + 3]]
        if word in ("allow", "expect") and following[:1] == ["("]:
            for lint in _arguments(tokens, j + 1):
                if lint != "dead_code" and not lint.startswith("clippy::"):
                    yield line, f"`{word}({lint})` silences the compiler; only dead_code may be allowed"
        elif word == "path" and following[:1] == ["="]:
            name = _literal(following[1]) if len(following) > 1 else None
            if name is None or not _inside(crate, path.parent / name):
                yield line, "#[path] must stay inside the crate"


def _arguments(tokens: list[Token], i: int) -> list[str]:
    """The comma-separated items in the bracket that opens at `i`."""
    end = next((j for j in range(i, len(tokens)) if tokens[j].text == ")"), len(tokens))
    return [a for a in "".join(t.text for t in tokens[i + 1 : end]).split(",") if a]
