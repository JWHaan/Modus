"""lint: any message from Verilator -Wall, Icarus -Wall or Yosys `check` blocks."""
from __future__ import annotations

import re

from factory import env
from factory.gates.common import (
    CandidateError,
    Context,
    Design,
    GateError,
    Report,
    gate,
    load_design,
    macro_file,
    read_design_script,
    source_location,
    workdir,
    yosys,
)
from factory.result import Finding

TIMEOUT_S = 300
# Off are a message about file names and those about a missing `timescale: it only scales delays, hygiene
# allows none, and the trusted declaration of a macro has none.
VERILATOR_ARGS = ["--lint-only", "-Wall", "-Wno-DECLFILENAME", "-Wno-TIMESCALEMOD", "--quiet"]
ICARUS_ARGS = ["-g2012", "-Wall", "-Wno-timescale", "-t", "null"]
_HINTS = {
    "SYNCASYNCNET": " (hint: an asynchronous reset must not be read as data or as a synchronous reset too. Write a synchroniser"
    " as two registers, `meta <= 1'b1; ready <= meta;`, and use only `ready` as the reset)",
}
_VERILATOR = re.compile(r"%(?:Warning|Error)(?:-(?P<rule>\w+))?: (?P<text>.*)")


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    design = load_design(ctx)
    findings = _verilator(ctx, design) + _icarus(ctx, design)
    try:
        findings += _yosys(ctx, design)
    except CandidateError as exc:  # keep what the other two said
        findings += exc.findings
    report.metrics["messages"] = len(findings)
    return findings


def _run(ctx: Context, name: str, args: list[str], design: Design) -> tuple[int, str]:
    work = workdir(ctx, f"lint-{name}")
    stubs = [str(macro_file("stub", m)) for m in design.macros]
    proc = env.run(
        [env.tool(name), *args, "-Isrc", *stubs, *design.sources], cwd=ctx.root, timeout=TIMEOUT_S, writable=[work]
    )
    if proc.timed_out:
        raise GateError("LINT_TIMEOUT", f"{name} did not finish in {TIMEOUT_S} s")
    return proc.returncode, proc.output.strip()


def _verilator(ctx: Context, design: Design) -> list[Finding]:
    code, output = _run(ctx, "verilator", [*VERILATOR_ARGS, "--top-module", design.top], design)
    findings: list[Finding] = []
    for line in output.splitlines():
        if match := _VERILATOR.match(line):
            file, number = source_location(line)
            message = match["text"] + _HINTS.get(match["rule"], "")
            findings.append(Finding(f"VERILATOR_{match['rule'] or 'ERROR'}", message, file, number, window=""))
        elif findings:
            findings[-1].window = f"{findings[-1].window}{line}\n"
    if not findings and (code != 0 or output):
        findings.append(Finding("VERILATOR_OUTPUT", f"Verilator exited with {code}: {output[-400:]}"))
    return findings


def _icarus(ctx: Context, design: Design) -> list[Finding]:
    code, output = _run(ctx, "iverilog", [*ICARUS_ARGS, "-s", design.top], design)
    findings = [Finding("ICARUS_MESSAGE", line, *source_location(line)) for line in output.splitlines()]
    if code != 0 and not findings:
        findings.append(Finding("ICARUS_MESSAGE", f"Icarus exited with {code} and no message"))
    return findings


def _yosys(ctx: Context, design: Design) -> list[Finding]:
    script = read_design_script(design) + "proc\ncheck -force-detailed-loop-check\n"
    return check_problems(yosys(ctx, workdir(ctx, "lint-yosys"), script, TIMEOUT_S))


def check_problems(log: str) -> list[Finding]:
    """What the last Yosys `check` in a log reported, which is what `check -assert` fails on."""
    _, started, tail = log.rpartition("Executing CHECK pass")
    total = re.search(r"Found and reported (\d+) problems", tail)
    if not started or not total:
        raise GateError("YOSYS_CHECK_UNREADABLE", "no summary from the Yosys check pass")
    findings = []
    for block in re.split(r"(?=^Warning: )", tail[: total.start()], flags=re.M)[1:]:
        text = " ".join(block.split())
        code = (
            "COMB_LOOP" if "loop" in text
            else "MULTIPLE_DRIVERS" if "onflicting" in text or "multiple" in text
            else "NO_DRIVER" if "no driver" in text
            else "YOSYS_CHECK"
        )  # fmt: skip
        findings.append(Finding(code, text[:400], *source_location(text)))
    if int(total[1]) and not findings:
        findings.append(Finding("YOSYS_CHECK", f"Yosys check reported {total[1]} problems"))
    return findings
