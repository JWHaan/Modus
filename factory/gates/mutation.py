"""mutation: break the design on purpose and count how often the scenarios notice.

Yosys picks the mutants from the flattened RTL with a fixed seed. A mutant is killed when at least
one scenario is rejected on Icarus. A crash or a time-out of a tool is an ERROR, never a kill; a
design that hangs is killed only because the scenario ends at max_cycles and the oracle misses data.

A mutant that is not killed survives if it changed the waveform of a scenario, because then it is
certainly not equivalent and the oracle accepted it. Otherwise it is compared with the original by
SAT, from reset, for `equivalence_depth` cycles. If no difference exists within that depth either, it
leaves the rate and is listed under `no_difference_within_depth`; beyond that depth nothing is
claimed. Because of that exclusion, at least `min_mutants` must remain in the rate.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

from factory.gates import sim
from factory.gates.common import (
    Context,
    Design,
    GateError,
    Report,
    gate,
    load_design,
    macro_file,
    parallel,
    read_design_script,
    source_location,
    workdir,
    workers,
    yosys,
)
from factory.gates.hygiene import require_clean_rtl
from factory.result import Finding

YOSYS_TIMEOUT_S = 300
KILLED, EXCLUDED, SURVIVED = "killed", "no_difference_within_depth", "survived"


@dataclass(frozen=True)
class Outcome:
    index: int
    command: str
    state: str
    reason: str

    def describe(self) -> dict:
        option = dict(re.findall(r"-(mode|port|portbit|wire|wirebit) (\S+)", self.command))
        where = option["port"] + (f"[{option['portbit']}]" if "portbit" in option else "")
        if "wire" in option:
            where += f" of {option['wire']}[{option['wirebit']}]"
        # The last source tag is that of the cell itself.
        file, line = source_location(re.findall(r"-src (\S+)", self.command)[-1] if "-src " in self.command else "")
        return {
            "mutant": self.index, "change": f"{option['mode']} on {where}", "file": file, "line": line,
            "reason": self.reason,
        }  # fmt: skip


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    require_clean_rtl(ctx)
    rules = ctx.policy["mutation"]
    scenarios = sim.load_scenarios(ctx, report)
    design = load_design(ctx)
    work = workdir(ctx, "mutation")
    deadline = time.monotonic() + rules["timeout_s"]

    mutants = _prepare(ctx, design, work, ctx.options.get("mutants") or rules["mutants"])
    rejected = _rejected_by(ctx, design, scenarios, work / "base.v", work / "unmutated")
    if rejected:
        raise GateError("UNMUTATED_REJECTED", f"scenario {rejected} rejects the design before any mutation")

    def judge(item: tuple[int, str]) -> Outcome:
        if time.monotonic() > deadline:
            raise GateError("MUTATION_TIMEOUT", f"mutation testing took longer than {rules['timeout_s']} s")
        index, command = item
        return _judge_mutant(ctx, design, scenarios, work / f"m{index:03d}", index, command)

    outcomes = parallel(judge, enumerate(mutants), workers())

    groups = {state: [o for o in outcomes if o.state == state] for state in (KILLED, SURVIVED, EXCLUDED)}
    counted = len(groups[KILLED]) + len(groups[SURVIVED])
    rate = len(groups[KILLED]) / counted if counted else 0.0
    report.metrics.update(
        mutants=len(outcomes),
        killed=len(groups[KILLED]),
        survived=len(groups[SURVIVED]),
        kill_rate=round(rate, 4),
        equivalence_depth=rules["equivalence_depth"],
        survivors=[o.describe() for o in groups[SURVIVED]],
        no_difference_within_depth=[o.describe() for o in groups[EXCLUDED]],
    )
    findings = []
    if rate < rules["min_kill_rate"]:
        for outcome in groups[SURVIVED]:
            d = outcome.describe()
            message = f"no scenario notices this change: {d['change']} (mutant {d['mutant']}); {d['reason']}"
            findings.append(Finding("MUTANT_SURVIVED", message, d["file"], d["line"]))
    if counted < rules["min_mutants"]:
        message = (
            f"only {counted} mutants count, {rules['min_mutants']} are needed: {len(groups[EXCLUDED])} change no"
            f" waveform here and show no difference within {rules['equivalence_depth']} cycles either"
        )
        findings.append(Finding("TOO_FEW_MUTANTS", message, expected=rules["min_mutants"], actual=counted))
    return findings


def _prepare(ctx: Context, design: Design, work: Path, count: int) -> list[str]:
    """Write the flattened netlist, as RTLIL and Verilog, and return the mutation commands.

    Parallel muxes become plain ones first: a mutant can select two inputs at once, and then the
    simulator and the SAT model would each pick a different one.
    """
    listing = work / "mutants.txt"
    seed = ctx.options.get("seed", sim.SEED)
    script = read_design_script(design) + (
        f"proc -norom\nflatten\ntechmap -map +/pmux2mux.v\nopt\nwrite_rtlil {work}/base.il\nwrite_verilog -noattr {work}/base.v\n"
        f"mutate -list {count} -seed {seed} -o {listing}\n"
    )
    yosys(ctx, work, script, YOSYS_TIMEOUT_S, "prepare")
    commands = [line for line in listing.read_text().splitlines() if line.strip()]
    if not all(line.startswith("mutate -mode ") for line in commands):
        raise GateError("MUTANTS_UNREADABLE", f"unexpected line in {listing}")
    return commands


def _judge_mutant(
    ctx: Context, design: Design, scenarios: list[sim.Scenario], work: Path, index: int, command: str
) -> Outcome:
    work.mkdir()
    yosys(ctx, work, f"read_rtlil {work.parent}/base.il\n{command}\nwrite_verilog -noattr {work}/mutant.v\n",
          YOSYS_TIMEOUT_S, "mutate")  # fmt: skip
    killer = _rejected_by(ctx, design, scenarios, work / "mutant.v", work / "sim")
    if killer:
        return Outcome(index, command, KILLED, f"rejected by {killer}")
    for i, scenario in enumerate(scenarios):
        if _waveform(work / "sim" / f"run{i}") != _waveform(work.parent / "unmutated" / f"run{i}"):
            return Outcome(index, command, SURVIVED, f"the oracle accepted a changed waveform in {scenario.name}")
    if _no_difference(ctx, design, work, command):
        return Outcome(index, command, EXCLUDED, "same waveforms, and SAT finds no difference within the depth")
    return Outcome(index, command, SURVIVED, "SAT finds a difference, or could not rule one out")


def _waveform(run: Path) -> str:
    """The dump without its header, which holds the date."""
    return (run / "dump.vcd").read_text().partition("$enddefinitions")[2]


def _rejected_by(
    ctx: Context, design: Design, scenarios: list[sim.Scenario], netlist: Path, work: Path
) -> str | None:
    """Name of the first scenario that rejects the netlist."""
    models = [macro_file("model", m) for m in design.macros]
    bench = sim.build(ctx, "icarus", design.top, [*models, netlist], work)
    for i, scenario in enumerate(scenarios):
        if sim.simulate_and_judge(ctx, bench, scenario, work / f"run{i}"):
            return scenario.name
    return None


def _no_difference(ctx: Context, design: Design, work: Path, command: str) -> bool:
    """True if SAT finds no input that tells the mutant apart within the depth after a reset cycle.

    Registers without reset start at any value, separately in both copies, and macros are cut open,
    so that a difference may be reported where there is none. The reverse cannot happen.
    """
    depth = ctx.policy["mutation"]["equivalence_depth"]
    cut = "expose -evert gold gate\n" if design.macros else ""
    script = (
        f"read_rtlil {work.parent}/base.il\nrename {design.top} gold\n"
        f"read_rtlil {work.parent}/base.il\n{command}\nrename {design.top} gate\n{cut}"
        "miter -equiv -flatten -make_outputs gold gate miter\nhierarchy -top miter\n"
        "async2sync\nmemory -nomap\nmemory_map\nopt -full\n"
        f"sat -seq 1 -tempinduct-baseonly -maxsteps {depth} -timeout {YOSYS_TIMEOUT_S // 2}"
        " -set-at 1 in_rst_n 0 -set in_rst_n 1 -prove trigger 0 miter\n"
    )
    log = yosys(ctx, work, script, YOSYS_TIMEOUT_S, "equivalence")
    if f"proved base case for {depth} steps: SUCCESS!" in log:
        return True
    if "model found for base case: FAIL!" in log or "TIMEOUT!" in log:
        return False  # different, or not shown to be equal in time: the survivor counts
    raise GateError("EQUIVALENCE_UNKNOWN", f"no verdict on mutant {work.name}: {log[-400:]}")
