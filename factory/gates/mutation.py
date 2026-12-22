"""mutation: break the design on purpose and count how often the scenarios notice.

Yosys picks the mutants from the flattened RTL with a fixed seed. A mutant is killed when at least
one scenario is rejected on Icarus. A crash of a tool is an ERROR and a time-out a survivor, never a kill; a
design that hangs is killed only because the scenario ends at max_cycles and the oracle misses data.

A change that has no effect must not count, in either direction, so there are two comparisons:

* Before any simulation, one clock cycle with all state cut open: every register, memory and macro may
  hold any value, the same in both copies, and everything they receive next must agree. A mutant that
  passes is proven equal for all time and is replaced by the next one. A mutant that fails is only
  possibly different, because the chip may never reach the state that shows it.
* For a mutant that no scenario rejects and whose waveforms are all unchanged, a search from reset for
  `equivalence_depth` cycles, with the same unknown start values in both copies and macros cut open.
  If it finds nothing, the mutant leaves the rate and is listed under `no_difference_within_depth`;
  beyond that depth nothing is claimed. If it finds a difference, or is not finished in time, the mutant
  survives. That is strict but never wrong in the design's favour.

Because of the exclusions, at least `min_mutants` must remain in the rate. The design itself goes
through both comparisons first. If it does not come out equal to itself, no verdict here means anything.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

from factory import env
from factory.gates import sim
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
    source_location,
    workdir,
    workers,
    yosys,
)
from factory.gates.hygiene import require_clean_rtl
from factory.gates.netlist import MAPS, OPT, YOSYS_TIMEOUT_S, netlist_script
from factory.result import Finding

# Not worth a mutant: the structure gate checks the clocks, and SAT does not model them.
_CLOCK_PORTS = re.compile(r" -port (CLK|RD_CLK|WR_CLK|RD_EN|\w*_CLK) ")
UNCHANGED = "mutate -mode none"
DIFFERS = "a search from reset finds inputs and start values that show it"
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

    count = ctx.options.get("mutants") or rules["mutants"]
    candidates = _prepare(ctx, design, work, 3 * count)
    _check_self(ctx, design, work)
    rejected = _rejected_by(ctx, design, scenarios, work / "base.v", work / "unmutated")
    if rejected:
        raise GateError("UNMUTATED_REJECTED", f"scenario {rejected} rejects the design before any mutation")

    def equal(item: tuple[int, str]) -> bool:
        cut = work / f"cut{item[0]:03d}"
        return _proven_equal(ctx, design, cut, item[1])

    mutants, proven_equal = [], 0
    while candidates and len(mutants) < count:
        batch, candidates = candidates[: count - len(mutants)], candidates[count - len(mutants) :]
        verdicts = parallel(equal, enumerate(batch, len(mutants) + proven_equal), workers())
        mutants += [command for command, same in zip(batch, verdicts) if not same]
        proven_equal += sum(verdicts)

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
        proven_equal=proven_equal,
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

    Constants that the source left open become 0, so that the simulator and SAT see the same design.
    Everything with a state gets a public name, because `expose` passes over the others.
    """
    listing = work / "mutants.txt"
    seed = ctx.options.get("seed", sim.SEED)
    script = netlist_script(design) + (
        f"memory_collect\nsetundef -zero\n{OPT}delete t:$scopeinfo\n"
        "rename -enumerate -pattern state_% t:$dff t:$adff t:$mem*\n"
        f"write_rtlil {work}/base.il\nwrite_verilog -noattr {work}/base.v\n"
        f"mutate -list {count} -seed {seed} -o {listing}\n"
    )
    yosys(ctx, work, script, YOSYS_TIMEOUT_S, "prepare")
    commands = [line for line in listing.read_text().splitlines() if line.strip()]
    if not all(line.startswith("mutate -mode ") for line in commands):
        raise GateError("MUTANTS_UNREADABLE", f"unexpected line in {listing}")
    return [command for command in dict.fromkeys(commands) if not _CLOCK_PORTS.search(command)]


def _check_self(ctx: Context, design: Design, work: Path) -> None:
    if not _proven_equal(ctx, design, work / "self_cut", UNCHANGED):
        raise GateError("SELF_CHECK", "cannot prove the unmutated design equal to itself; see self_cut/")
    (work / "self").mkdir()
    if problem := _difference(ctx, design, work / "self", UNCHANGED):
        raise GateError("SELF_CHECK", f"the unmutated design seems to differ from itself: {problem}; see self/")


def _judge_mutant(
    ctx: Context, design: Design, scenarios: list[sim.Scenario], work: Path, index: int, command: str
) -> Outcome:
    work.mkdir()
    yosys(ctx, work, f"read_rtlil {work.parent}/base.il\n{command}\nwrite_verilog -noattr {work}/mutant.v\n",
          YOSYS_TIMEOUT_S, "mutate")  # fmt: skip
    try:
        killer = _rejected_by(ctx, design, scenarios, work / "mutant.v", work / "sim")
    except GateError as exc:
        if exc.code != "SIM_TIMEOUT":
            raise
        return Outcome(index, command, SURVIVED, f"not judged: {exc}")
    if killer:
        return Outcome(index, command, KILLED, f"rejected by {killer}")
    for i, scenario in enumerate(scenarios):
        if _waveform(work / "sim" / f"run{i}") != _waveform(work.parent / "unmutated" / f"run{i}"):
            return Outcome(index, command, SURVIVED, f"the oracle accepted a changed waveform in {scenario.name}")
    if problem := _difference(ctx, design, work, command):
        return Outcome(index, command, SURVIVED, problem)
    return Outcome(index, command, EXCLUDED, "same waveforms, and no difference exists within the depth")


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


def _proven_equal(ctx: Context, design: Design, work: Path, command: str) -> bool:
    """True if the mutant behaves the same from any state, for all time. False proves nothing."""
    work.mkdir()
    script = (
        f"read_rtlil {work.parent}/base.il\nrename {design.top} gold\n"
        f"read_rtlil {work.parent}/base.il\n{command}\nrename {design.top} gate\n"
        "expose -evert gold/c:* gate/c:*\n"  # c:* because without it, macros would be exposed twice
        "miter -equiv -flatten -make_outputs gold gate miter\nhierarchy -top miter\nopt -full\n"
        f"sat -timeout {ctx.policy['mutation']['equivalence_timeout_s']} -prove trigger 0\n"
    )
    try:
        return "no model found: SUCCESS!" in yosys(ctx, work, script, YOSYS_TIMEOUT_S, "cut")
    except (CandidateError, GateError):  # the simulation decides about this mutant; its log is in cut.log
        return False


def _difference(ctx: Context, design: Design, work: Path, command: str) -> str | None:
    """Why the mutant may differ from the design after a reset; None if it does not, within the depth."""
    rules = ctx.policy["mutation"]
    depth, limit = rules["equivalence_depth"], rules["equivalence_timeout_s"]
    macros = " ".join(f"t:{name}" for name in design.macros)
    copies = "".join(
        f"read_rtlil {work.parent}/base.il\n{change}\n"
        f"read_verilog -D TOP={design.top} {MAPS}/after_reset.v\nhierarchy -top after_reset\nproc\nflatten\n"
        "async2sync\nmemory_map\n"
        # Name the registers, those of memories too, after the value they hold: the same in both copies.
        "rename -wire t:$dff\nselect -assert-none t:$dff c:$* %i\n"
        f"techmap -max_iter 1 -map {MAPS}/unknown_start.v t:$dff c:dut.* %i\n"
        f"expose -evert t:$anyseq {macros}\nrename after_reset {name}\ndesign -stash {name}\n"
        for name, change in (("gold", UNCHANGED), ("gate", command))
    )
    script = copies + (
        "design -copy-from gold gold\ndesign -copy-from gate gate\n"
        "miter -equiv -flatten gold gate miter\nhierarchy -top miter\nopt -full\n"
        f"techmap\nopt -fast\ndffunmap\nsimplemap\naigmap\nwrite_aiger -zinit {work}/miter.aig\n"
    )
    try:
        yosys(ctx, work, script, YOSYS_TIMEOUT_S, "miter")
    except (CandidateError, GateError) as exc:
        return f"it could not be compared with the design ({exc})"
    # First merge what is provably the same in both copies. If no register is left, iprove decides alone.
    merged = _abc(work, "merge", "read_aiger miter.aig; scorr; write_aiger merged.aig; iprove", limit)
    if "UNSATISFIABLE" in merged:
        return None
    if "SATISFIABLE" in merged:
        return DIFFERS
    found = _abc(work, "search", f"read_aiger merged.aig; bmc2 -F {depth} -T {limit}", limit)
    if "was asserted in frame" in found:
        return DIFFERS
    if f"Reached limit on the number of timeframes ({depth})" in found:
        return None
    return f"it was not shown to be equal in {limit} s"


def _abc(work: Path, name: str, commands: str, limit: float) -> str:
    """Output of ABC; one that is stopped, or crashes, leaves no verdict in it."""
    proc = env.run([env.tool("yosys-abc"), "-c", commands], cwd=work, timeout=limit + 10, writable=[work])
    (work / f"{name}.log").write_text(proc.output)
    return proc.output if proc.returncode == 0 else ""
