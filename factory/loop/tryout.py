"""The check for a verifier's scenarios, test benches and proof manifest: the gates must be able to use them.

They are written before the design. A fault in them would first show in the builder's run, where nobody
may repair it. So the gates' own loaders read them now, and every scenario of the package runs on a chip
on which nothing ever moves. A test bench only drives pins: it must come to its end there without a
complaint, and the oracle must reject what it recorded.
"""
from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

from factory import env
from factory.gates import formal, sim
from factory.gates.common import CandidateError, Context, GateError, Report, gate, parallel, workdir, workers
from factory.loop.project import ANY_SCENARIO
from factory.loop.workspace import covers
from factory.result import Finding

DEAD_TOP, DEAD_CHIP = "tt_um_dead", env.REPO / "factory" / "fixtures" / "designs" / "dead" / "src" / "top.v"


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    """`ctx.root` is main plus the new tests. A fault that a gate would call an error is the verifier's here."""
    work = workdir(ctx, "tryout")
    writes = [*ctx.package["tests"], *ctx.package.get("verifier_writes", [])]
    findings: list[Finding] = []
    if covers(writes, formal.MANIFEST):
        findings += _blame(lambda: formal.check_plan(ctx.root, work / "proofs"))
    if covers(writes, ANY_SCENARIO):
        findings += _try_scenarios(ctx, report, work)
    return findings


def _blame(step) -> list[Finding]:
    try:
        return step()
    except GateError as exc:
        return [Finding(exc.code, str(exc))]


def _try_scenarios(ctx: Context, report: Report, work: Path) -> list[Finding]:
    root = work / "root"
    for part in ("test", "programs"):
        if (ctx.root / part).is_dir():
            shutil.copytree(ctx.root / part, root / part)
    mine = replace(ctx, root=root, package={**ctx.package, "role": "verifier", "landed": []})
    try:
        for path in sorted((root / "test" / "scenarios").glob("*.yaml")):
            _stand_in(root, sim.read_scenario(path).get("program"), ctx.package["writes"])
        scenarios = sim.load_scenarios(mine, Report())
    except GateError as exc:
        raise CandidateError(Finding(exc.code, str(exc)))

    findings: list[Finding] = []
    accepted: set[str] = set()
    for simulator in ctx.policy["sim"]["simulators"]:
        bench = sim.build(mine, simulator, DEAD_TOP, [DEAD_CHIP], work / simulator)

        def one(item: tuple[int, sim.Scenario]) -> list[Finding]:
            number, scenario = item
            return _blame(lambda: _try_one(mine, bench, scenario, work / simulator / f"run{number}", accepted))

        for finding in (f for found in parallel(one, enumerate(scenarios), workers()) for f in found):
            finding.message += f" [{simulator}]"
            findings.append(finding)
        if findings:
            return findings
    report.metrics.update(scenarios=len(scenarios), passing_on_a_dead_chip=sorted(accepted))
    for testbench in sorted({s.testbench for s in scenarios}):
        if all(s.name in accepted for s in scenarios if s.testbench == testbench):
            message = f"the oracle accepts a chip on which nothing ever moves, in every scenario with {testbench}"
            findings.append(Finding("SCENARIOS_VACUOUS", message))
    return findings


def _stand_in(root: Path, program: object, writes: list[str]) -> None:
    """One empty word for a program that the builder still has to write. Any other must exist."""
    if isinstance(program, str) and covers(writes, program) and ".." not in Path(program).parts:
        path = root / program
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("0000\n")


def _try_one(ctx: Context, bench: sim.Bench, scenario: sim.Scenario, work: Path, accepted: set[str]) -> list[Finding]:
    work.mkdir(parents=True)
    failed = sim.simulate(ctx, bench, scenario, work)
    for finding in failed:
        finding.code = "BENCH_FAILED"
        finding.message = f"on a chip whose outputs never move, the test bench must drive the pins and end; the oracle judges. {finding.message}"
    if not failed and not sim.judge(ctx, scenario, work):
        accepted.add(scenario.name)
    return failed
