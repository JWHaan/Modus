"""What every gate shares: the context, error types, design loading and Yosys calls."""
from __future__ import annotations

import functools
import json
import os
import re
import shutil
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar
from xml.etree import ElementTree as ET

import yaml

from factory import env
from factory.result import FAIL, PASS, Finding, GateResult

T, R = TypeVar("T"), TypeVar("R")

MACRO_LIB = env.REPO / "factory" / "fixtures" / "macros"
VERILOG_SUFFIXES = (".v", ".sv")
HEADER_SUFFIXES = (".vh", ".svh")


@dataclass
class Context:
    root: Path  # clean export of main plus the candidate overlay
    out: Path  # scratch and artifacts for this evaluation
    policy: dict
    package: dict | None = None  # entry from packages.yaml, with "id" added
    options: dict = field(default_factory=dict)  # seed, mutants, simulators, scenarios ...

    def __post_init__(self) -> None:
        self.root, self.out = self.root.resolve(), self.out.resolve()


@dataclass
class Report:
    """What a gate adds to its result besides findings."""

    metrics: dict = field(default_factory=dict)
    artifacts: list[str] = field(default_factory=list)


class CandidateError(Exception):
    """The candidate is wrong in a way that stops the gate early. Becomes FAIL."""

    def __init__(self, *findings: Finding) -> None:
        super().__init__(findings[0].message)
        self.findings = list(findings)


class GateError(env.ToolError):
    """The check could not run. `run_gates` turns it into ERROR with this code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def gate(fn: Callable[[Context, Report], list[Finding]]) -> Callable[[Context], GateResult]:
    """Turn a function that returns findings into a gate. No findings means PASS."""
    name = fn.__module__.rsplit(".", 1)[-1]

    @functools.wraps(fn)
    def wrapped(ctx: Context) -> GateResult:
        report = Report()
        try:
            findings = fn(ctx, report)
        except CandidateError as exc:
            findings = exc.findings
        return GateResult(name, FAIL if findings else PASS, findings, report.metrics, report.artifacts)

    return wrapped


def workdir(ctx: Context, name: str) -> Path:
    """An empty directory for one gate, so nothing stale can be read back."""
    path = ctx.out / name
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


def rel(root: Path, path: Path) -> str:
    return str(path.relative_to(root))


def read_text(root: Path, path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")  # keeps carriage returns, which read_text would hide
    except FileNotFoundError:
        raise CandidateError(Finding("FILE_MISSING", f"{rel(root, path)} does not exist", rel(root, path)))
    except UnicodeDecodeError:
        raise CandidateError(Finding("HYG_NOT_UTF8", f"{rel(root, path)} is not UTF-8 text", rel(root, path)))


class _PlainLoader(yaml.SafeLoader):
    """YAML without aliases: a few lines of nested ones stand for gigabytes once somebody prints them."""

    def compose_node(self, parent: yaml.Node | None, index: object) -> yaml.Node | None:
        if self.check_event(yaml.AliasEvent):
            raise yaml.MarkedYAMLError(problem="aliases (*name) are not allowed", problem_mark=self.peek_event().start_mark)
        return super().compose_node(parent, index)


def read_yaml(root: Path, path: Path) -> dict:
    """Load a YAML mapping written by the candidate."""
    text = read_text(root, path)
    try:
        data = yaml.load(text, _PlainLoader)
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        mark = getattr(exc, "problem_mark", None)
        line = mark.line + 1 if mark else None
        raise CandidateError(Finding("YAML_INVALID", f"{rel(root, path)}: {exc}", rel(root, path), line))
    if not isinstance(data, dict):
        raise CandidateError(Finding("YAML_INVALID", f"{rel(root, path)} is not a mapping", rel(root, path)))
    return data


@dataclass(frozen=True)
class Design:
    top: str
    sources: list[str]  # relative to root, without files that only declare a policy macro
    macros: list[str]  # policy macros used, supplied from the trusted library
    project: dict  # the `project` section of info.yaml


def load_design(ctx: Context) -> Design:
    """Read info.yaml and choose the files that every RTL gate compiles."""
    from factory.gates import verilog

    info = "info.yaml"
    project = read_yaml(ctx.root, ctx.root / info).get("project")
    if not isinstance(project, dict):
        raise CandidateError(Finding("INFO_INVALID", "info.yaml has no `project` section", info))
    top, listed = project.get("top_module"), project.get("source_files")
    prefix = ctx.policy["chip"]["top_prefix"]
    if not isinstance(top, str) or not re.fullmatch(re.escape(prefix) + r"\w+", top):
        raise CandidateError(Finding("INFO_TOP", f"top_module must be a name that starts with {prefix}", info))
    if not isinstance(listed, list) or not listed or not all(isinstance(s, str) for s in listed):
        raise CandidateError(Finding("INFO_SOURCES", "source_files must be a non-empty list of names", info))

    src = (ctx.root / "src").resolve()
    known = ctx.policy["chip"]["macros"]
    sources, used = [], set()
    for name in listed:
        path = ctx.root / "src" / name
        if ".." in Path(name).parts or not path.resolve().is_relative_to(src):
            raise CandidateError(Finding("INFO_SOURCES", f"{name} is outside src/", info))
        if path.suffix not in VERILOG_SUFFIXES or not re.fullmatch(r"[\w./-]+", name):
            raise CandidateError(Finding("INFO_SOURCES", f"{name} is not a plain .v or .sv file name", info))
        scan = verilog.scan(read_text(ctx.root, path))
        used |= {t.text for t in scan.tokens if t.text in known}
        if not set(scan.modules) or set(scan.modules) - set(known):
            sources.append(f"src/{name}")
    if not sources:
        raise CandidateError(Finding("INFO_SOURCES", "info.yaml lists no design file", info))
    return Design(top, sources, sorted(used), project)


def macro_file(kind: str, name: str) -> Path:
    """Trusted view of a hard macro: `stub` has ports only, `model` behaves."""
    path = MACRO_LIB / kind / f"{name}.v"
    if not path.is_file():
        raise GateError("MACRO_NO_VIEW", f"no trusted {kind} for macro {name} in {MACRO_LIB}")
    return path


def yosys(ctx: Context, work: Path, script: str, timeout: float, name: str = "yosys") -> str:
    """Run a Yosys script confined to `work`, from the candidate root. Returns the log."""
    (work / f"{name}.ys").write_text(script)
    proc = env.run(
        [env.tool("yosys"), "-Q", "-T", "-s", work / f"{name}.ys"],
        cwd=ctx.root, timeout=timeout, writable=[work], readable=[ctx.out],
    )
    (work / f"{name}.log").write_text(proc.output)
    if proc.timed_out:
        raise GateError("YOSYS_TIMEOUT", f"Yosys did not finish in {timeout} s")
    if proc.returncode != 0:
        errors = [line for line in proc.output.splitlines() if "ERROR:" in line]
        if proc.returncode != 1 or not errors:
            raise GateError("YOSYS_CRASH", f"Yosys exited with {proc.returncode}: {proc.output[-400:]}")
        file, line = source_location(errors[0])
        code = "UNKNOWN_MODULE" if "is not part of the design" in errors[0] else "YOSYS_ERROR"
        raise CandidateError(Finding(code, errors[0].strip(), file, line, window=proc.output[-800:]))
    return proc.output


def read_sources_script(design: Design) -> str:
    """Yosys commands that read every source file, with hard macros as black boxes."""
    lines = [f"read_verilog -lib {macro_file('stub', m)}" for m in design.macros]
    lines += [f"read_verilog -sv -I src {s}" for s in design.sources]
    return "\n".join(lines) + "\n"


def read_design_script(design: Design) -> str:
    """Yosys commands that load the design. Modules that the top does not use are dropped here."""
    return read_sources_script(design) + f"hierarchy -check -top {design.top}\n"


def load_netlist(path: Path, top: str) -> dict:
    """The top module of a Yosys JSON netlist."""
    try:
        return json.loads(path.read_text())["modules"][top]
    except (OSError, ValueError, KeyError) as exc:
        raise GateError("NETLIST_UNREADABLE", f"cannot read netlist {path}: {exc!r}")


def blocks(path: Path, top: str) -> dict[str, list[dict]]:
    """The modules with contents that the top instantiates itself, each with the connections of its instances."""
    modules, found = json.loads(path.read_text())["modules"], {}
    for cell in load_netlist(path, top)["cells"].values():
        module = modules.get(cell["type"])
        if module and not int(module["attributes"].get("blackbox", "0"), 2):
            found.setdefault(cell["type"], []).append(cell["connections"])
    return dict(sorted(found.items()))


def source_location(text: str) -> tuple[str | None, int | None]:
    """First src/<file>:<line> in a tool message or `src` attribute."""
    found = re.search(r"\b(src/[\w./-]+?\.s?vh?):(\d+)", text)
    return (found[1], int(found[2])) if found else (None, None)


@dataclass(frozen=True)
class JUnit:
    tests: int
    failed: list[str]  # "name: message" of every failure or error
    skipped: list[str]


def read_junit(path: Path) -> JUnit | None:
    """Parse a JUnit report from its test cases, not from its own totals. None if unreadable."""
    try:
        cases = list(ET.parse(path).iter("testcase"))
    except (OSError, ET.ParseError):
        return None
    failed, skipped = [], []
    for case in cases:
        name = f"{case.get('classname')}.{case.get('name')}"
        for child in case:
            text = f"{name}: {child.get('message') or (child.text or '').strip()[:300]}"
            if child.tag in ("failure", "error"):
                failed.append(text)
            elif child.tag == "skipped":
                skipped.append(text)
    return JUnit(len(cases), failed, skipped)


def workers() -> int:
    """Two processors stay free for the person at the computer. A small CI machine has nobody to wait for."""
    count = os.cpu_count() or 4
    return count - 2 if count > 4 else count


def parallel(work: Callable[[T], R], items: Iterable[T], threads: int) -> list[R]:
    """Results in the order of `items`. The first exception cancels what has not started yet.

    Ctrl-C reaches only the main thread, so it also ends the commands of the other threads.
    """
    pool = ThreadPoolExecutor(threads)
    try:
        return list(pool.map(work, items))
    except KeyboardInterrupt:
        env.interrupt()
        raise
    finally:
        pool.shutdown(cancel_futures=True)


def apply_patch(root: Path, file: str, find: str, replace: str) -> None:
    """Replace text that must occur exactly once, so a patch cannot silently do nothing."""
    path = root / file
    if not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
        raise GateError("PATCH_STALE", f"cannot patch {file}: no such file")
    text = path.read_text()
    if not find or text.count(find) != 1 or find == replace:
        raise GateError("PATCH_STALE", f"patch of {file} must match exactly once: {find!r} occurs {text.count(find)} times")
    path.write_text(text.replace(find, replace))
