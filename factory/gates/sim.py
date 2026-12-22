"""sim: run every scenario on every simulator, then let the oracle judge the waveform.

Three separate steps, because candidate code runs in the first two: a confined build, a confined
simulation that only writes a dump, and `python -m oracle judge`, which reads the dump afterwards.
Each run starts in an empty directory, so an old dump or report can never be read as a new one.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from factory import env
from factory.gates.common import (
    CandidateError,
    Context,
    GateError,
    Report,
    gate,
    load_design,
    macro_file,
    parallel,
    read_junit,
    source_location,
    workdir,
    workers,
)
from factory.gates.hygiene import require_clean_rtl
from factory.result import Finding

TB = env.REPO / "factory" / "fixtures" / "tb" / "tb.v"
DRIVER = env.REPO / "factory" / "gates" / "cocotb_run.py"
SEED = 1


@dataclass(frozen=True)
class Scenario:
    path: Path
    name: str
    testbench: str
    plusargs: list[str]


@dataclass(frozen=True)
class Bench:
    """One compiled simulation."""

    simulator: str
    build_dir: Path


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    require_clean_rtl(ctx)
    scenarios = load_scenarios(ctx)
    design = load_design(ctx)
    models = [macro_file("model", m) for m in design.macros]
    sources = [*models, *(ctx.root / s for s in design.sources)]
    work = workdir(ctx, "sim")
    report.metrics.update(scenarios=[s.name for s in scenarios], simulators=[], runs=0)

    findings: list[Finding] = []
    for simulator in ctx.options.get("simulators") or ctx.policy["sim"]["simulators"]:
        bench = build(ctx, simulator, design.top, sources, work / simulator)

        def one(item: tuple[int, Scenario]) -> list[Finding]:
            return simulate_and_judge(ctx, bench, item[1], work / simulator / f"run{item[0]}")

        for finding in (f for found in parallel(one, enumerate(scenarios), workers()) for f in found):
            finding.message += f" [{simulator}]"
            findings.append(finding)
        report.metrics["simulators"].append(simulator)
        report.metrics["runs"] += len(scenarios)
        report.artifacts += [str(work / simulator / f"run{i}" / "dump.vcd") for i in range(len(scenarios))]
        if findings:
            break  # the second opinion is only needed to accept
    return findings


def load_scenarios(ctx: Context) -> list[Scenario]:
    """The scenarios to run. They are trusted files: guard keeps candidates out of test/."""
    given = ctx.options.get("scenarios")
    paths = [ctx.root / p for p in given] if given else sorted((ctx.root / "test" / "scenarios").glob("*.yaml"))
    if not paths:
        raise GateError("NO_SCENARIOS", "no scenario to run: test/scenarios/ has no .yaml file")
    scenarios = []
    for path in paths:
        try:
            data = env.load_yaml(path)
        except Exception as exc:
            raise GateError("BAD_SCENARIO", f"cannot read scenario {path}: {exc}")
        name, testbench, cycles = data.get("name"), data.get("testbench"), data.get("max_cycles")
        if not (isinstance(name, str) and isinstance(testbench, str) and type(cycles) is int and cycles > 0):
            raise GateError("BAD_SCENARIO", f"{path} needs name, testbench and a positive max_cycles")
        if not (env.REPO / (testbench.replace(".", "/") + ".py")).is_file():
            raise GateError("BAD_SCENARIO", f"{path}: testbench {testbench} is not in the trusted repository")
        program = data.get("program")
        if program is not None and not (ctx.root / program).is_file():
            message = f"scenario {name} needs the program {program}, which does not exist"
            raise CandidateError(Finding("PROGRAM_MISSING", message, program, scenario=name))
        plusargs = [f"+{key}={value}" for key, value in (data.get("plusargs") or {}).items()]
        scenarios.append(Scenario(path, name, testbench, plusargs))
    if len({s.name for s in scenarios}) != len(scenarios):
        raise GateError("BAD_SCENARIO", "two scenarios have the same name")
    return scenarios


def build(ctx: Context, simulator: str, top: str, sources: list[Path], work: Path) -> Bench:
    """Compile the trusted test bench around `top`."""
    work.mkdir(parents=True)
    bench = Bench(simulator, work / "build")
    proc = _drive(ctx, work, "build", {
        "simulator": simulator, "top": top, "build_dir": str(bench.build_dir),
        "sources": [str(TB), *map(str, sources)], "includes": [str(ctx.root / "src")],
    })  # fmt: skip
    if proc.timed_out:
        raise GateError("BUILD_TIMEOUT", f"{simulator} did not compile the design in time")
    if proc.returncode != 0:
        lines = [line for line in proc.output.splitlines() if re.search(r"error", line, re.I)]
        blame = next((line for line in lines if source_location(line)[0]), None)
        if blame:
            file, number = source_location(blame)
            raise CandidateError(Finding("BUILD_FAILED", f"{simulator}: {blame.strip()}", file, number))
        raise GateError("BUILD_CRASH", f"{simulator} build failed: {proc.output[-600:]}")
    return bench


def simulate_and_judge(ctx: Context, bench: Bench, scenario: Scenario, work: Path) -> list[Finding]:
    """Findings of one scenario; [] means the oracle accepted a complete, fresh waveform."""
    work.mkdir(parents=True)
    failed = simulate(ctx, bench, scenario, work)
    return failed or judge(ctx, scenario, work)


def simulate(ctx: Context, bench: Bench, scenario: Scenario, work: Path) -> list[Finding]:
    proc = _drive(ctx, work, "test", {
        "simulator": bench.simulator, "build_dir": str(bench.build_dir), "test_dir": str(work),
        "testbench": scenario.testbench, "plusargs": scenario.plusargs, "seed": ctx.options.get("seed", SEED),
        "env": {
            "MODUS_SCENARIO": str(scenario.path),
            "MODUS_ROOT": str(ctx.root),
            "MODUS_CLOCK_HZ": str(ctx.policy["chip"]["clock_hz"]),
        },
    }, scenario.path)  # fmt: skip
    label = f"{scenario.name} on {bench.simulator}"
    if proc.timed_out:
        raise GateError("SIM_TIMEOUT", f"{label} did not finish in time")
    results = read_junit(work / "results.xml")
    if results is None:
        raise GateError("SIM_CRASH", f"{label} left no test report: {proc.output[-600:]}")
    if results.failed:
        return [Finding("SIM_TEST_FAILED", text, scenario=scenario.name) for text in results.failed]
    if results.tests == 0 or results.skipped:
        raise GateError("SIM_NO_TEST", f"{label}: {results.tests} tests, {len(results.skipped)} skipped")
    if proc.returncode != 0:
        raise GateError("SIM_CRASH", f"{label} exited with {proc.returncode}: {proc.output[-600:]}")
    dump = work / "dump.vcd"
    if not dump.is_file() or dump.stat().st_size == 0:
        raise GateError("SIM_NO_DUMP", f"{label} wrote no waveform")
    return []


def judge(ctx: Context, scenario: Scenario, work: Path) -> list[Finding]:
    verdict = work / "oracle.json"
    proc = env.run(
        [env.PYTHON, "-P", env.LAUNCH, "oracle", "judge", scenario.path, work / "dump.vcd",
         "--json", verdict, "--junit", work / "oracle.xml"],
        cwd=work, timeout=ctx.policy["sim"]["timeout_s"], writable=[work],
    )  # fmt: skip
    try:
        findings = [Finding(**f) for f in json.loads(verdict.read_text())["findings"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise GateError("ORACLE_ERROR", f"no usable verdict on {scenario.name}: {exc!r}: {proc.output[-600:]}")
    if (proc.returncode, bool(findings)) not in ((0, False), (1, True)):
        raise GateError("ORACLE_ERROR", f"oracle could not judge {scenario.name}: {proc.output[-600:]}")
    return findings


def _drive(ctx: Context, work: Path, action: str, config: dict, *readable: Path) -> env.Proc:
    path = work / f"{action}.json"
    path.write_text(json.dumps(config, indent=2))
    # The build directory is shared by all runs of one simulator and is only written by the build.
    proc = env.run(
        [env.PYTHON, "-P", DRIVER, action, path],
        cwd=work, timeout=ctx.policy["sim"]["timeout_s"], writable=[work], readable=[ctx.root, work.parent, *readable],
    )  # fmt: skip
    (work / f"{action}.log").write_text(proc.output)
    return proc
