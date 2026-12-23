"""sim: run every scenario on every simulator, then let the oracle judge the waveform.

`icarus` and `verilator` run the source. `netlist` runs what Yosys makes of it, on Icarus, because the
chip is made from that. Verilator knows no unknown value, so it runs with all registers starting at 0,
at 1, and at random values. The random seeds are drawn here, after the candidate is finished, and
stand in the finding; `./modus gate sim --seed N` repeats a run.

Three separate steps, because candidate code runs in the first two: a confined build, a confined
simulation that only writes a dump, and `python -m oracle judge`, which reads the dump afterwards.
Each run starts in an empty directory, so an old dump or report can never be read as a new one.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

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
    parallel,
    read_junit,
    source_location,
    workdir,
    workers,
    yosys,
)
from factory.gates.hygiene import require_clean_rtl
from factory.gates.netlist import YOSYS_TIMEOUT_S, simulated_script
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
class Start:
    """What registers without reset hold when a run begins."""

    name: str
    fill: int = 2  # as in +verilator+rand+reset: 0 all zeros, 1 all ones, 2 random. Icarus starts at x.
    seed: int = SEED


UNKNOWN = Start("unknown")


@dataclass(frozen=True)
class Bench:
    """One compiled simulation."""

    simulator: str
    build_dir: Path


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    require_clean_rtl(ctx)
    scenarios = load_scenarios(ctx, report)
    design = load_design(ctx)
    models = [macro_file("model", m) for m in design.macros]
    sources = [ctx.root / s for s in design.sources]
    work = workdir(ctx, "sim")
    report.metrics.update(scenarios=[s.name for s in scenarios], simulators=[], runs=0, seeds=[])

    findings: list[Finding] = []
    for simulator in ctx.options.get("simulators") or ctx.policy["sim"]["simulators"]:
        started = time.monotonic()
        files = [_netlist(ctx, design, work)] if simulator == "netlist" else sources
        bench = build(ctx, simulator, design.top, [*models, *files], work / simulator)
        starts = _starts(ctx) if simulator == "verilator" else [UNKNOWN]
        jobs = [
            (scenario, work / simulator / (f"run{i}" if start is UNKNOWN else f"run{i}-{start.name}"), start)
            for i, scenario in enumerate(scenarios)
            for start in starts
        ]

        def one(job: tuple[Scenario, Path, Start]) -> list[Finding]:
            return simulate_and_judge(ctx, bench, *job)

        for (_, _, start), found in zip(jobs, parallel(one, jobs, workers())):
            for finding in found:
                finding.message += f" [{simulator}]" if start is UNKNOWN else f" [{simulator}, start {start.name}]"
                findings.append(finding)
        report.metrics["simulators"].append(simulator)
        report.metrics["runs"] += len(jobs)
        report.metrics["seeds"] += [start.seed for start in starts if start.name.startswith("seed")]
        report.metrics[f"{simulator}_s"] = round(time.monotonic() - started, 1)
        report.artifacts += [str(run_dir / "dump.vcd") for _, run_dir, _ in jobs]
        if findings:
            break  # the other opinions are only needed to accept
    return findings


def load_scenarios(ctx: Context, report: Report) -> list[Scenario]:
    """The scenarios to run. They are trusted files: guard keeps candidates out of test/.

    Each belongs to a package. With `package["landed"]`, only those of landed packages and of the one
    being judged run: the others need a design or a program that does not exist yet.
    """
    given = ctx.options.get("scenarios")
    package = ctx.package or {}
    judged = None if given or package.get("landed") is None else {package["id"], *package["landed"]}
    known = env.load_yaml(env.REPO / "factory" / "packages.yaml")["packages"]
    paths = [ctx.root / p for p in given] if given else sorted((ctx.root / "test" / "scenarios").glob("*.yaml"))
    if not paths:
        raise GateError("NO_SCENARIOS", "no scenario to run: test/scenarios/ has no .yaml file")
    scenarios, names, left_out = [], [], []
    for path in paths:
        data = read_scenario(path)
        name, testbench, owner = data["name"], data["testbench"], data.get("package")
        names.append(name)
        if not given and not (isinstance(owner, str) and owner in known):
            raise GateError("BAD_SCENARIO", f"{path}: `package` must name the package it belongs to, not {owner!r}")
        if not any((folder / (testbench.replace(".", "/") + ".py")).is_file() for folder in _bench_folders(ctx)):
            raise GateError("BAD_SCENARIO", f"{path}: testbench {testbench} is not in the trusted repository")
        if judged is not None and owner not in judged:
            left_out.append(f"{name} ({owner})")
            continue
        program = data.get("program")
        if program is not None and not (ctx.root / program).is_file():
            message = f"scenario {name} needs the program {program}, which does not exist"
            raise CandidateError(Finding("PROGRAM_MISSING", message, program, scenario=name))
        plusargs = [f"+{key}={value}" for key, value in (data.get("plusargs") or {}).items()]
        scenarios.append(Scenario(path, name, testbench, plusargs))
    if len(set(names)) != len(names):
        raise GateError("BAD_SCENARIO", "two scenarios have the same name")
    if left_out:
        report.metrics["left_out"] = "; ".join(left_out)
    if not scenarios:
        raise GateError("NO_SCENARIOS", f"no scenario belongs to {', '.join(sorted(judged or []))}")
    return scenarios


def read_scenario(path: Path) -> dict:
    try:
        data = env.load_yaml(path)
    except Exception as exc:
        raise GateError("BAD_SCENARIO", f"cannot read scenario {path}: {exc}")
    cycles = data.get("max_cycles")
    if not (isinstance(data.get("name"), str) and isinstance(data.get("testbench"), str) and type(cycles) is int and cycles > 0):
        raise GateError("BAD_SCENARIO", f"{path} needs name, testbench and a positive max_cycles")
    return data


def _bench_folders(ctx: Context) -> list[Path]:
    """Where test benches come from. As in the acceptance gate, a verifier is judged by its own."""
    return [ctx.root, env.REPO] if (ctx.package or {}).get("role") == "verifier" else [env.REPO]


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


def _starts(ctx: Context) -> list[Start]:
    given = ctx.options.get("seed")
    seeds = [given] if given else [secrets.randbelow(2**31 - 1) + 1 for _ in range(ctx.policy["sim"]["random_starts"])]
    return [Start("zeros", 0), Start("ones", 1), *(Start(f"seed-{seed}", 2, seed) for seed in seeds)]


def _netlist(ctx: Context, design: Design, work: Path) -> Path:
    path = work / "netlist.v"
    yosys(ctx, work, simulated_script(design) + f"write_verilog -noattr {path}\n", YOSYS_TIMEOUT_S, "netlist")
    return path


def simulate_and_judge(
    ctx: Context, bench: Bench, scenario: Scenario, work: Path, start: Start = UNKNOWN
) -> list[Finding]:
    """Findings of one scenario; [] means the oracle accepted a complete, fresh waveform."""
    work.mkdir(parents=True)
    failed = simulate(ctx, bench, scenario, work, start)
    return failed or judge(ctx, scenario, work)


def simulate(ctx: Context, bench: Bench, scenario: Scenario, work: Path, start: Start = UNKNOWN) -> list[Finding]:
    proc = _drive(ctx, work, "test", {
        "simulator": bench.simulator, "build_dir": str(bench.build_dir), "test_dir": str(work),
        "testbench": scenario.testbench, "plusargs": scenario.plusargs, "seed": start.seed, "fill": start.fill,
        "env": {
            "MODUS_SCENARIO": str(scenario.path),
            "MODUS_ROOT": str(ctx.root),
            "MODUS_CLOCK_HZ": str(ctx.policy["chip"]["clock_hz"]),
        },
    }, scenario.path)  # fmt: skip
    label = f"{scenario.name} on {bench.simulator}, start {start.name}"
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
    tests = next((folder / "test" for folder in _bench_folders(ctx) if (folder / "test").is_dir()), None)
    path.write_text(json.dumps({**config, "tests": str(tests or "")}, indent=2))
    # The build directory is shared by all runs of one simulator and is only written by the build.
    proc = env.run(
        [env.PYTHON, "-P", DRIVER, action, path],
        cwd=work, timeout=ctx.policy["sim"]["timeout_s"], writable=[work],
        readable=[ctx.root, work.parent, *readable, *(folder / "test" for folder in _bench_folders(ctx))],
    )  # fmt: skip
    (work / f"{action}.log").write_text(proc.output)
    return proc
