"""mutation: break the design on purpose and count how often the scenarios notice.

Yosys picks the mutants from the flattened RTL with a fixed seed. A mutant is killed when at least
one scenario is rejected on Icarus. A crash of a tool is an ERROR and a time-out a survivor, never a kill; a
design that hangs is killed only because the scenario ends at max_cycles and the oracle misses data.

A change that has no effect must not count, in either direction, so there are three comparisons:

* Before any simulation, one clock cycle with all state cut open: every register, memory and macro may
  hold any value, the same in both copies, and everything they receive next must agree. A mutant that
  passes is proven equal for all time and is replaced by the next one. A mutant that fails is only
  possibly different, because the chip may never reach the state that shows it.
* For a mutant that no scenario rejects and whose waveforms are all unchanged, a search from reset for
  `equivalence_depth` cycles, with the same unknown values in both copies and macros cut open.
  If it finds nothing, the mutant leaves the rate and is listed under `no_difference_within_depth`;
  beyond that depth nothing is claimed. If it finds a difference, the mutant survives.
* If that search is not finished in time, a proof for all time after a reset, with memories cut open too.
  If it succeeds, the mutant is proven equal and leaves the rate. If not, the mutant survives. That is strict
  but never wrong in the design's favour.

Because of the exclusions, at least `min_mutants` must remain in the rate. The design itself goes
through the first two comparisons first. If it does not come out equal to itself, no verdict here means anything.
"""
from __future__ import annotations

import re
import time
from collections import Counter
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
    load_netlist,
    macro_file,
    parallel,
    source_location,
    workdir,
    workers,
    yosys,
)
from factory.gates.hygiene import require_clean_rtl
from factory.gates.netlist import MAPS, OPT, YOSYS_TIMEOUT_S, netlist_script
from factory.gates.reset_state import after_reset
from factory.result import Finding

# Not worth a mutant: the structure gate checks the clocks, and SAT does not model them. A memory here is read
# without a clock, so its read enable and read resets do nothing, and Yosys fails if one of them is not constant.
_CLOCK_PORTS = re.compile(r" -port (CLK|RD_CLK|WR_CLK|RD_EN|RD_ARST|RD_SRST|\w*_CLK) ")
UNCHANGED = "mutate -mode none"
DIFFERS = "a search from reset finds inputs and start values that show it"
KILLED, PROVEN, EXCLUDED, SURVIVED = "killed", "proven_equal", "no_difference_within_depth", "survived"


Run = tuple[int, sim.Scenario]  # a scenario and the number of its run folder


@dataclass(frozen=True)
class Outcome:
    index: int
    command: str
    state: str
    reason: str

    def describe(self) -> dict:
        option = _options(self.command)
        where = option["port"] + (f"[{option['portbit']}]" if "portbit" in option else "")
        if "wire" in option:
            where += f" of {option['wire']}[{option['wirebit']}]"
        # The last source tag is that of the cell itself. A cell that our own map made has a tag of the factory there.
        tags = re.findall(r"-src (src/\S+)", self.command)
        file, line = source_location(tags[-1] if tags else "")
        return {
            "mutant": self.index, "change": f"{option['mode']} on {where}", "file": file, "line": line,
            "reason": self.reason,
        }  # fmt: skip


def _options(command: str) -> dict[str, str]:
    return dict(re.findall(r"-(mode|cell|port|portbit|ctrlbit|wire|wirebit) (\S+)", command))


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

    def equal(item: tuple[int, str]) -> bool:
        cut = work / f"cut{item[0]:03d}"
        return _proven_equal(ctx, design, cut, item[1])

    mutants, proven_equal = [], 0
    while candidates and len(mutants) < count:
        batch, candidates = candidates[: count - len(mutants)], candidates[count - len(mutants) :]
        verdicts = parallel(equal, enumerate(batch, len(mutants) + proven_equal), workers())
        mutants += [command for command, same in zip(batch, verdicts) if not same]
        proven_equal += sum(verdicts)

    reached = _run_unmutated(ctx, design, scenarios, work / "unmutated", mutants)
    kills: Counter[int] = Counter()

    def judge(item: tuple[int, str]) -> Outcome:
        if time.monotonic() > deadline:
            raise GateError("MUTATION_TIMEOUT", f"mutation testing took longer than {rules['timeout_s']} s")
        index, command = item
        return _judge_mutant(ctx, design, reached.get(index, []), work / f"m{index:03d}", index, command, kills)

    outcomes = parallel(judge, enumerate(mutants), workers())

    groups = {state: [o for o in outcomes if o.state == state] for state in (KILLED, SURVIVED, PROVEN, EXCLUDED)}
    counted = len(groups[KILLED]) + len(groups[SURVIVED])
    rate = len(groups[KILLED]) / counted if counted else 0.0
    survivors = [o.describe() | {"reached": o.index in reached} for o in groups[SURVIVED]]
    report.metrics.update(
        mutants=len(outcomes),
        proven_equal=proven_equal + len(groups[PROVEN]),
        killed=len(groups[KILLED]),
        survived=len(groups[SURVIVED]),
        kill_rate=round(rate, 4),
        equivalence_depth=rules["equivalence_depth"],
        survivors=survivors,
        no_difference_within_depth=[o.describe() for o in groups[EXCLUDED]],
    )
    findings = []
    if rate < rules["min_kill_rate"]:
        for d in survivors:
            message = f"no scenario notices this change: {d['change']} (mutant {d['mutant']}); {d['reason']}"
            if not d["reached"]:
                message += "; in no scenario does the bit have the value that would make a difference"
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
    _study_reset(ctx, design, work)
    commands = [line for line in listing.read_text().splitlines() if line.strip()]
    if not all(line.startswith("mutate -mode ") for line in commands):
        raise GateError("MUTANTS_UNREADABLE", f"unexpected line in {listing}")
    return [command for command in dict.fromkeys(commands) if not _CLOCK_PORTS.search(command)]


def _study_reset(ctx: Context, design: Design, work: Path) -> None:
    """Write down which registers reset leaves unknown, and how long the search has to hold reset."""
    script = f"read_rtlil {work}/base.il\n{_reset(design, 1)}memory_map\nrename -wire t:$dff\n"
    yosys(ctx, work, script + f"techmap t:$dff %n\nwrite_json {work}/gates.json\n", YOSYS_TIMEOUT_S, "reset")
    unknown, cycles = after_reset(load_netlist(work / "gates.json", "after_reset"), "running$dff")
    (work / "unknown.sel").write_text("".join(f"after_reset/{name}\n" for name in unknown))
    (work / "reset_cycles").write_text(str(cycles))


def _reset_cycles(work: Path) -> int:
    return int((work / "reset_cycles").read_text())


def _check_self(ctx: Context, design: Design, work: Path) -> None:
    if not _proven_equal(ctx, design, work / "self_cut", UNCHANGED):
        raise GateError("SELF_CHECK", "cannot prove the unmutated design equal to itself; see self_cut/")
    (work / "self").mkdir()
    if problem := _difference(ctx, design, work / "self", UNCHANGED):
        raise GateError("SELF_CHECK", f"the unmutated design seems to differ from itself: {problem}; see self/")


def _run_unmutated(
    ctx: Context, design: Design, scenarios: list[sim.Scenario], work: Path, mutants: list[str]
) -> dict[int, list[Run]]:
    """All scenarios on the design itself, which each must accept.

    Returns for each mutant the scenarios that reach it: at some clock edge, the bit has a value that the mutant
    changes. The others cannot notice the mutant, so nobody has to run them on it. If one were missing here by
    mistake, the mutant could only survive, not die.
    """
    bench = _build(ctx, design, _with_probes(ctx, design, work.parent, mutants), work)

    def one(run: Run) -> list[Finding]:
        return sim.simulate_and_judge(ctx, bench, run[1], work / f"run{run[0]}")

    for scenario, found in zip(scenarios, parallel(one, enumerate(scenarios), workers())):
        if found:
            raise GateError("UNMUTATED_REJECTED", f"scenario {scenario.name} rejects the design before any mutation")
    reached: dict[int, list[Run]] = {}
    for i, scenario in enumerate(scenarios):
        for index in re.findall(r"^mutant (\d+) reached$", (work / f"run{i}" / "test.log").read_text(), re.M):
            reached.setdefault(int(index), []).append((i, scenario))
    return reached


def _with_probes(ctx: Context, design: Design, work: Path, mutants: list[str]) -> Path:
    """The design as Verilog, with lines that report when a mutant is reached."""
    path = work / "probed.v"
    script = f"read_rtlil {work}/base.il\nwrite_json {work}/probed.json\nwrite_verilog -noattr -norename {path}\n"
    yosys(ctx, work, script, YOSYS_TIMEOUT_S, "probes")
    top = load_netlist(work / "probed.json", design.top)
    names = {value: f"1'b{value}" for value in "01xz"}
    for name, net in top["netnames"].items():
        numbers = range(net.get("offset", 0), net.get("offset", 0) + len(net["bits"]))
        for number, bit in zip(reversed(numbers) if net.get("upto") else numbers, net["bits"]):
            names.setdefault(bit, f"\\{name} " + (f"[{number}]" if len(numbers) > 1 else ""))

    def changed(command: str) -> str:
        """Verilog that is 1 when the mutant gives the bit another value."""
        option = _options(command)
        bits = top["cells"][option["cell"].removeprefix("\\")]["connections"][option["port"]]
        mode = option["mode"]
        bit = names[bits[int(option["ctrlbit" if mode.startswith("cnot") else "portbit"])]]
        return {"inv": f"{bit} !== 1'bx", "const0": bit, "const1": f"~{bit}", "cnot0": f"~{bit}", "cnot1": bit}[mode]

    probes = [
        f"  reg \\reached.{i} = 0;\n"
        f"  always @(posedge clk) if (!\\reached.{i} && ({changed(command)}) === 1'b1) begin\n"
        f"    \\reached.{i} = 1; $display(\"mutant {i} reached\");\n  end\n"
        for i, command in enumerate(mutants)
    ]
    body, _, _ = path.read_text().rpartition("endmodule")
    path.write_text(body + "".join(probes) + "endmodule\n")
    return path


def _judge_mutant(
    ctx: Context, design: Design, runs: list[Run], work: Path, index: int, command: str, kills: Counter[int]
) -> Outcome:
    work.mkdir()
    script = f"read_rtlil {work.parent}/base.il\n{command}\nwrite_verilog -noattr {work}/mutant.v\n"
    try:
        yosys(ctx, work, script, YOSYS_TIMEOUT_S, "mutate")
    except CandidateError as exc:  # the design itself could be read, so neither it nor its tests are at fault
        raise GateError("MUTANT_UNREADABLE", f"Yosys cannot make mutant {index} ({command}): {exc}") from exc
    try:
        killer = _rejected_by(ctx, design, runs, work / "mutant.v", work / "sim", kills)
    except GateError as exc:
        if exc.code != "SIM_TIMEOUT":
            raise
        return Outcome(index, command, SURVIVED, f"not judged: {exc}")
    if killer:
        return Outcome(index, command, KILLED, f"rejected by {killer}")
    for i, scenario in runs:
        if _waveform(work / "sim" / f"run{i}") != _waveform(work.parent / "unmutated" / f"run{i}"):
            return Outcome(index, command, SURVIVED, f"the oracle accepted a changed waveform in {scenario.name}")
    problem = _difference(ctx, design, work, command)
    if problem is None:
        return Outcome(index, command, EXCLUDED, "same waveforms, and no difference exists within the depth")
    if problem != DIFFERS and _proven_after_reset(ctx, design, work.parent / f"proof{index:03d}", command):
        return Outcome(index, command, PROVEN, "same waveforms, and proven equal for all time after a reset")
    return Outcome(index, command, SURVIVED, problem)


def _waveform(run: Path) -> str:
    """The dump without its header, which holds the date."""
    return (run / "dump.vcd").read_text().partition("$enddefinitions")[2]


def _build(ctx: Context, design: Design, netlist: Path, work: Path) -> sim.Bench:
    return sim.build(ctx, "icarus", design.top, [*(macro_file("model", m) for m in design.macros), netlist], work)


def _rejected_by(
    ctx: Context, design: Design, runs: list[Run], netlist: Path, work: Path, kills: Counter[int]
) -> str | None:
    """Name of a scenario that rejects the netlist. Those that rejected most mutants so far go first, to save time."""
    if not runs:
        return None
    bench = _build(ctx, design, netlist, work)
    for i, scenario in sorted(runs, key=lambda run: -kills[run[0]]):
        if sim.simulate_and_judge(ctx, bench, scenario, work / f"run{i}"):
            kills[i] += 1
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


def _proven_after_reset(ctx: Context, design: Design, work: Path, command: str) -> bool:
    """True if the mutant behaves the same for all time after a reset. False proves nothing.

    Memories are cut open, as macros are: what they return may be anything, the same in both copies, and
    what they receive must agree. Without their contents the proof is small enough to have a chance.
    """
    work.mkdir()
    limit = ctx.policy["mutation"]["equivalence_timeout_s"]
    try:
        _miter(ctx, design, work, command, "expose -evert t:$mem*")
    except (CandidateError, GateError):
        return False
    # scorr may already merge everything. Then pdr has nothing to prove and does not say so, but iprove does.
    proof = _abc(work, "prove", f"read_aiger miter.aig; scorr; pdr -T {limit}; iprove", limit)
    return "Property proved" in proof or "UNSATISFIABLE" in proof


def _difference(ctx: Context, design: Design, work: Path, command: str) -> str | None:
    """Why the mutant may differ from the design after a reset; None if it does not, within the depth."""
    rules = ctx.policy["mutation"]
    limit = rules["equivalence_timeout_s"]
    frames = rules["equivalence_depth"] + _reset_cycles(work.parent) - 1  # longer if reset takes more than one cycle
    try:
        _miter(ctx, design, work, command, "memory_map")
    except (CandidateError, GateError) as exc:
        return f"it could not be compared with the design ({exc})"
    # First merge what is provably the same in both copies. If no register is left, iprove decides alone.
    merged = _abc(work, "merge", "read_aiger miter.aig; scorr; write_aiger merged.aig; iprove", limit)
    if "UNSATISFIABLE" in merged:
        return None
    if "SATISFIABLE" in merged:
        return DIFFERS
    smaller = "merged" if (work / "merged.aig").is_file() else "miter"  # merging can take longer than the search
    found = _abc(work, "search", f"read_aiger {smaller}.aig; bmc2 -F {frames} -T {limit}", limit)
    if "was asserted in frame" in found:
        return DIFFERS
    if f"Reached limit on the number of timeframes ({frames})" in found:
        return None
    return f"it was not shown to be equal in {limit} s"


def _miter(ctx: Context, design: Design, work: Path, command: str, memories: str) -> None:
    """Write miter.aig: the design and the mutant after the same reset, and one output that is 1 when they differ.

    An index past the end of a register reads an undefined bit, which AIGER does not have. It is 0 in both copies,
    like the constants that the source left open.

    A register starts with an arbitrary value, the same in both copies. One that reset leaves unknown gets such a
    value in the first cycle after reset too. Otherwise garbage from before the reset would pass through the
    change into that register, and be a difference that no scenario can show.
    """
    macros = " ".join(f"t:{name}" for name in design.macros)
    cycles = _reset_cycles(work.parent)
    copies = "".join(
        f"read_rtlil {work.parent}/base.il\n{change}\n{_reset(design, cycles)}{memories}\n"
        # Name the registers, those of memories too, after the value they hold: the same in both copies.
        "rename -wire t:$dff\nselect -assert-none t:$dff c:$* %i\n"
        f"select -read {work.parent}/unknown.sel\nselect -set unknown %\nselect -clear\n"
        "select -set known t:$dff c:dut.* %i @unknown %d\n"
        f"techmap -max_iter 1 -D FREE=1 -map {MAPS}/unknown_start.v @known\n"
        f"techmap -max_iter 1 -D FREE={cycles + 1} -map {MAPS}/unknown_start.v @unknown\n"
        f"expose -evert t:$anyseq {macros}\nrename after_reset {name}\ndesign -stash {name}\n"
        for name, change in (("gold", UNCHANGED), ("gate", command))
    )
    script = copies + (
        "design -copy-from gold gold\ndesign -copy-from gate gate\n"
        "miter -equiv -flatten gold gate miter\nhierarchy -top miter\nopt -full\n"
        f"techmap\nsetundef -zero\nopt -fast\ndffunmap\nsimplemap\naigmap\nwrite_aiger -zinit {work}/miter.aig\n"
    )
    yosys(ctx, work, script, YOSYS_TIMEOUT_S, "miter")


def _reset(design: Design, cycles: int) -> str:
    """Yosys commands that put the design below `after_reset`, as `dut`."""
    return (
        f"read_verilog -D TOP={design.top} -D RESET={cycles} {MAPS}/after_reset.v\n"
        "hierarchy -top after_reset\nproc\nflatten\nasync2sync\n"
    )


def _abc(work: Path, name: str, commands: str, limit: float) -> str:
    """Output of ABC; one that is stopped, or crashes, leaves no verdict in it."""
    proc = env.run([env.tool("yosys-abc"), "-c", commands], cwd=work, timeout=limit + 10, writable=[work])
    (work / f"{name}.log").write_text(proc.output)
    return proc.output if proc.returncode == 0 else ""
