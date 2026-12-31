"""mutation: break the design on purpose and count how often the scenarios notice.

Yosys picks the mutants from the flattened RTL with a fixed seed. A mutant is killed when at least
one scenario is rejected on Icarus. A crash of a tool is an ERROR. A design that hangs is killed only because the
scenario ends at max_cycles and the oracle misses data.

A simulation that takes too long says nothing. The other scenarios still run, and if one of them rejects the mutant, it is
killed. If none does, the mutant survives, whatever a comparison might say. So neither the order of the scenarios nor
splitting them changes what a time-out means.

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

With the option `strict`, which `./modus mutate` sets for the finished chip, only a proof excuses a mutant. One for which
the search finds nothing survives unless that proof succeeds. A program takes thousands of cycles to load, so 40 cycles
say little there: of 16 mutants that scenarios had rejected, it found nothing for 15 (30 December 2026).

Most of the time would go into scenarios in which a mutant changes no pin: on 29 December, 1335 of 1365 runs. So a
replay (replay.py) finds those pairs first, and Icarus and the oracle judge the others, those that surely change a pin
first. A design that the replay cannot follow is judged as before, on every scenario that reaches the mutant.

A large chip can be judged in parts, on several computers. Each part has all mutants and some of the scenarios
(`run_part`), and the gate then gives its verdict from all parts. A part that is missing, cut short, or made from other
files or another seed is an ERROR, because its scenarios have not spoken.

`timeout_s` holds for a whole run, for each part, and for the verdict from parts. Nothing new starts after it, and what is
finished later, even with all answers, is an ERROR too.

Because of the exclusions, at least `min_mutants` must remain in the rate. The design itself goes
through the first two comparisons first. If it does not come out equal to itself, no verdict here means anything.
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from factory import env
from factory.gates import replay, sim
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
from factory.gates.replay import DIFFERS as CHANGES, SAME, Answer
from factory.gates.reset_state import after_reset
from factory.result import Finding

# Not worth a mutant: the structure gate checks the clocks, and SAT does not model them. A memory here is read
# without a clock, so its read enable and read resets do nothing, and Yosys fails if one of them is not constant.
_CLOCK_PORTS = re.compile(r" -port (CLK|RD_CLK|WR_CLK|RD_EN|RD_ARST|RD_SRST|\w*_CLK) ")
UNCHANGED = "mutate -mode none"
DIFFERS = "a search from reset finds inputs and start values that show it"
KILLED, PROVEN, EXCLUDED, SURVIVED = "killed", "proven_equal", "no_difference_within_depth", "survived"


@dataclass(frozen=True)
class Run:
    """A scenario that a mutant has to go through."""

    number: int  # of its run folder
    scenario: sim.Scenario
    seconds: float = 0.0  # that the design itself took
    answer: Answer | None = None  # of the replay, if there is one


@dataclass(frozen=True)
class Seen:
    """What the scenarios say about one mutant."""

    runs: int = 0  # simulations on Icarus
    reached: bool = False
    killed: str | None = None  # the scenario that rejects it
    changed: str | None = None  # a scenario that accepts it although its waveform is another one
    unjudged: str | None = None  # a simulation that took too long, so that its scenario has not spoken
    finished: int = 0  # simulations that did not take too long
    untested: str | None = None  # one that took too long, but was only a test of the answer `same`

    def missing(self) -> str | None:
        """The time-out that leaves this mutant without a verdict. One finished test of the replay is enough, in any part."""
        return self.unjudged or (None if self.finished else self.untested)

    @staticmethod
    def together(parts: Iterable[Seen]) -> Seen:
        """What several parts say about one mutant."""
        parts = list(parts)

        def first(name: str) -> str | None:
            return next((value for value in (getattr(p, name) for p in parts) if value), None)

        return Seen(sum(p.runs for p in parts), any(p.reached for p in parts), first("killed"), first("changed"),
                    first("unjudged"), sum(p.finished for p in parts), first("untested"))  # fmt: skip


@dataclass
class Plan:
    """What every part must agree on: the mutants, in this order."""

    design: Design
    work: Path
    mutants: list[str]
    proven_equal: int
    deadline: float
    limit: float
    judged: list[int] = field(default_factory=list)

    def in_time(self, done: str = "") -> None:
        if time.monotonic() > self.deadline:
            raise GateError("MUTATION_TIMEOUT", f"mutation testing took longer than {self.limit} s{done}")


@dataclass(frozen=True)
class Outcome:
    index: int
    command: str
    state: str
    reason: str

    def describe(self) -> dict:
        option = replay.options(self.command)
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


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    begun = time.monotonic()
    require_clean_rtl(ctx)
    scenarios = sim.load_scenarios(ctx, report)
    plan = _plan(ctx, begun)
    if folder := ctx.options.get("parts"):
        seen = _read_parts(ctx, plan, scenarios, Path(folder), report)
    else:
        seen = _observe(ctx, plan, list(enumerate(scenarios)), report)
    started = time.monotonic()

    def conclude(item: tuple[int, str]) -> Outcome:
        plan.in_time("; all scenarios have run, the comparisons with the design have not")
        return _conclude(ctx, plan.design, plan.work / f"m{item[0]:03d}", item[0], item[1], seen[item[0]])

    outcomes = parallel(conclude, enumerate(plan.mutants), _threads(ctx))
    report.metrics["comparisons_s"] = round(time.monotonic() - started, 1)
    findings = _verdict(ctx, plan, outcomes, seen, report)
    plan.in_time("; everything was judged, but too late")
    return findings


def run_part(ctx: Context, number: int, count: int) -> dict:
    """What one of `count` equal shares of the scenarios says about all mutants. It is not a verdict."""
    begun = time.monotonic()
    require_clean_rtl(ctx)
    report = Report()
    scenarios = sim.load_scenarios(ctx, report)
    plan = _plan(ctx, begun)
    seen = _observe(ctx, plan, _share(scenarios, number, count), report)
    part = {
        "part": number, "parts": count, "inputs": _inputs(ctx), "seed": _seed(ctx), "mutants": plan.mutants,
        "scenarios": [s.name for _, s in _share(scenarios, number, count)],
        "seen": [asdict(s) for s in seen], "metrics": report.metrics,
    }  # fmt: skip
    plan.in_time("; the part is complete, but too late")
    return part


def _share(scenarios: list[sim.Scenario], number: int, count: int) -> list[tuple[int, sim.Scenario]]:
    return list(enumerate(scenarios))[number - 1 :: count]


def _inputs(ctx: Context) -> str:
    """A name for the design, the tests and the gate itself, so that parts of different ones are never put together."""
    from factory.local_verify import digest, inputs

    return digest([inputs(ctx.root), inputs(env.REPO) if ctx.root != env.REPO else None])


def _read_parts(ctx: Context, plan: Plan, scenarios: list[sim.Scenario], folder: Path, report: Report) -> list[Seen]:
    """All parts together. Each must be there once, and complete, for exactly this design, seed and gate."""
    def wrong(message: str) -> GateError:
        return GateError("PARTS_INCOMPLETE", f"{message}; without every part there is no verdict")

    parts: dict[int, dict] = {}
    count = None
    inputs = _inputs(ctx)
    for path in sorted(folder.rglob("part-*.json")):
        try:
            part = json.loads(path.read_text())
            number, count = part["part"], count or part["parts"]
            seen = [Seen(**s) for s in part["seen"]]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise wrong(f"{path.name} cannot be read: {exc!r}") from exc
        if part["parts"] != count or type(number) is not int or not 1 <= number <= count or number in parts:
            raise wrong(f"{path.name} does not fit the others")
        if (part.get("inputs"), part.get("seed"), part.get("mutants")) != (inputs, _seed(ctx), plan.mutants):
            raise wrong(f"part {number} is about other files, another seed or other mutants")
        if part.get("scenarios") != [s.name for _, s in _share(scenarios, number, count)] or len(seen) != len(plan.mutants):
            raise wrong(f"part {number} has not judged what it had to")
        parts[number] = part | {"seen": seen}
    if missing := [n for n in range(1, (count or 1) + 1) if n not in parts]:
        raise wrong(f"no result of part {', '.join(map(str, missing))} of {count or 'an unknown number'}")
    report.metrics["parts"] = count
    report.metrics["runs"] = sum(s.runs for part in parts.values() for s in part["seen"])
    return [Seen.together(one) for one in zip(*(parts[n]["seen"] for n in sorted(parts)))]


def _seed(ctx: Context) -> int:
    return ctx.options.get("seed", sim.SEED)


def _threads(ctx: Context) -> int:
    return ctx.options.get("jobs") or workers()


def _plan(ctx: Context, begun: float | None = None) -> Plan:
    """Choose the mutants: the first `mutants` of Yosys' list that are not proven equal to the design. The time counts from `begun`."""
    rules = ctx.policy["mutation"]
    design = load_design(ctx)
    work = workdir(ctx, "mutation")
    plan = Plan(design, work, [], 0, (time.monotonic() if begun is None else begun) + rules["timeout_s"], rules["timeout_s"])
    count = ctx.options.get("mutants") or rules["mutants"]
    candidates = _prepare(ctx, design, work, 3 * count)
    _check_self(ctx, design, work)

    def equal(item: tuple[int, str]) -> bool:
        plan.in_time("; it was still choosing the mutants")
        cut = work / f"cut{item[0]:03d}"
        return _proven_equal(ctx, design, cut, item[1])

    while candidates and len(plan.mutants) < count:
        size = count - len(plan.mutants)
        batch, candidates = candidates[:size], candidates[size:]
        verdicts = parallel(equal, enumerate(batch, len(plan.mutants) + plan.proven_equal), _threads(ctx))
        plan.mutants += [command for command, same in zip(batch, verdicts) if not same]
        plan.proven_equal += sum(verdicts)
    return plan


def _observe(ctx: Context, plan: Plan, scenarios: list[tuple[int, sim.Scenario]], report: Report) -> list[Seen]:
    """Run the design itself on the scenarios, and then the mutants on those that may notice them."""
    started = time.monotonic()
    waiting, reached = _run_unmutated(ctx, plan, scenarios, report)
    report.metrics["unmutated_s"] = round(time.monotonic() - started, 1)
    started = time.monotonic()
    kills: Counter[int] = Counter()

    def look(item: tuple[int, str]) -> Seen:
        index, command = item
        seen = _look(ctx, plan, waiting[index], plan.work / f"m{index:03d}", index, command, kills, index in reached)
        plan.judged.append(index)
        return seen

    seen = parallel(look, enumerate(plan.mutants), _threads(ctx))
    report.metrics["mutants_s"] = round(time.monotonic() - started, 1)
    report.metrics["runs"] = sum(s.runs for s in seen)
    return seen


def _verdict(ctx: Context, plan: Plan, outcomes: list[Outcome], seen: list[Seen], report: Report) -> list[Finding]:
    rules = ctx.policy["mutation"]
    groups = {state: [o for o in outcomes if o.state == state] for state in (KILLED, SURVIVED, PROVEN, EXCLUDED)}
    counted = len(groups[KILLED]) + len(groups[SURVIVED])
    rate = len(groups[KILLED]) / counted if counted else 0.0
    survivors = [o.describe() | {"reached": seen[o.index].reached} for o in groups[SURVIVED]]
    report.metrics.update(
        mutants=len(outcomes),
        proven_equal=plan.proven_equal + len(groups[PROVEN]),
        killed=len(groups[KILLED]),
        survived=len(groups[SURVIVED]),
        kill_rate=round(rate, 4),
        equivalence_depth=rules["equivalence_depth"],
        survivors=survivors,
        timed_out=sum(bool(s.unjudged or s.untested) for s in seen),  # mutants with a simulation that took too long
        excluded_unproven=len(groups[EXCLUDED]),  # a number, so that the command prints it: nobody noticed these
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
    script = netlist_script(design) + (
        f"memory_collect\nsetundef -zero\n{OPT}delete t:$scopeinfo\n"
        "rename -enumerate -pattern state_% t:$dff t:$adff t:$mem*\n"
        f"write_rtlil {work}/base.il\nwrite_verilog -noattr {work}/base.v\n"
        f"mutate -list {count} -seed {_seed(ctx)} -o {listing}\n"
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
    ctx: Context, plan: Plan, scenarios: list[tuple[int, sim.Scenario]], report: Report
) -> tuple[list[list[Run]], set[int]]:
    """These scenarios on the design itself, which each must accept.

    Returns for each mutant the scenarios that may notice it, and which mutants are reached: at some clock edge, the
    bit has a value that the mutant changes. A scenario that does not reach a mutant cannot notice it. The replay
    knows more: a scenario cannot notice a mutant if no pin changes. If one were missing here by mistake, the
    mutant could only survive, not die. So nothing is left out without an answer of the replay for just this pair.
    """
    work = plan.work / "unmutated"
    probed, top = _with_probes(ctx, plan.design, plan.work, plan.mutants)
    bench = _build(ctx, plan.design, probed, work)
    limit = ctx.policy["sim"]["timeout_s"]
    programs: list[Path] = []
    try:
        for start in range(0, len(plan.mutants), replay.COPIES):
            replay.usable(plan.design)
            programs.append(replay.build(limit, top, plan.mutants[start : start + replay.COPIES], plan.work / f"replay{start}"))
        report.metrics["replay"] = "used"
    except replay.Unsupported as exc:
        programs = []
        report.metrics["replay"] = f"not used: {exc}"

    lost: dict[str, str] = {}  # scenarios in which the replay cannot follow the design itself, and why

    def one(item: tuple[int, sim.Scenario]) -> tuple[list[Finding], float, list[Answer] | None]:
        plan.in_time("; it was still running the design itself")
        folder, started = work / f"run{item[0]}", time.monotonic()
        found, seconds = sim.simulate_and_judge(ctx, bench, item[1], folder), time.monotonic() - started
        if found or not programs:
            return found, seconds, None
        answers = []
        for number, binary in enumerate(programs):
            here = plan.mutants[number * replay.COPIES : (number + 1) * replay.COPIES]
            itself, *others = replay.replay(binary, len(here), folder, folder / f"replay{number}", limit)
            if itself.state != SAME:
                lost[item[1].name] = f"{itself.pin} at {itself.time}"
                return found, seconds, None
            answers += others
        return found, seconds, answers

    results = parallel(one, scenarios, _threads(ctx))
    if lost:  # then every mutant that a scenario reaches runs on Icarus there: slow, but nothing is left out
        report.metrics["replay"] += f", but it cannot follow the design in {len(lost)} scenarios: {lost}"
    waiting: list[list[Run]] = [[] for _ in plan.mutants]
    reached: set[int] = set()
    for (number, scenario), (found, seconds, answers) in zip(scenarios, results):
        if found:
            raise GateError("UNMUTATED_REJECTED", f"scenario {scenario.name} rejects the design before any mutation")
        here = set(map(int, re.findall(r"^mutant (\d+) reached$", (work / f"run{number}" / replay.NOTES).read_text(), re.M)))
        reached |= here
        if answers is not None and len(answers) != len(plan.mutants):
            raise GateError("REPLAY_ERROR", f"{len(answers)} answers for {len(plan.mutants)} mutants in {scenario.name}")
        for index, runs in enumerate(waiting):
            if index in here or answers and answers[index].state != SAME:
                runs.append(Run(number, scenario, seconds, answers[index] if answers else None))
    return waiting, reached


def _with_probes(ctx: Context, design: Design, work: Path, mutants: list[str]) -> tuple[Path, dict]:
    """The design as Verilog, with lines that report when a mutant is reached, and the same netlist as data."""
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
        option = replay.options(command)
        bits = top["cells"][option["cell"].removeprefix("\\")]["connections"][option["port"]]
        mode = option["mode"]
        bit = names[bits[int(option["ctrlbit" if mode.startswith("cnot") else "portbit"])]]
        return {"inv": f"{bit} !== 1'bx", "const0": bit, "const1": f"~{bit}", "cnot0": f"~{bit}", "cnot1": bit}[mode]

    probes = [
        f"  reg \\reached.{i} = 0;\n"
        f"  always @(posedge clk) if (!\\reached.{i} && ({changed(command)}) === 1'b1) begin\n"
        f"    \\reached.{i} = 1; $fdisplay(\\notes.file , \"mutant {i} reached\");\n  end\n"
        for i, command in enumerate(mutants)
    ]
    body, _, _ = path.read_text().rpartition("endmodule")
    path.write_text(body + replay.SAMPLER + "".join(probes) + "endmodule\n")
    return path, top


def _look(
    ctx: Context, plan: Plan, runs: list[Run], work: Path, index: int, command: str,
    kills: Counter[int], reached: bool,
) -> Seen:  # fmt: skip
    """Run one mutant until a scenario rejects it. Those with the answer `same` are not run, except one, as a test of the replay.

    If that one takes too long, the next one is the test. If all do, nothing has tested the replay, and that counts as
    a time-out like any other.
    """
    work.mkdir()
    script = f"read_rtlil {work.parent}/base.il\n{command}\nwrite_verilog -noattr {work}/mutant.v\n"
    try:
        yosys(ctx, work, script, YOSYS_TIMEOUT_S, "mutate")
    except CandidateError as exc:  # the design itself could be read, so neither it nor its tests are at fault
        raise GateError("MUTANT_UNREADABLE", f"Yosys cannot make mutant {index} ({command}): {exc}") from exc
    unmoved = [run for run in runs if run.answer and run.answer.state == SAME]
    left = [run for run in runs if run not in unmoved]
    testing = not left
    left = left or unmoved
    if not left:
        return Seen(reached=reached)
    bench = _build(ctx, plan.design, work / "mutant.v", work / "sim")
    changed, late, count, finished = None, None, 0, 0

    def seen(killed: str | None = None) -> Seen:
        return Seen(count, reached, killed, changed, None if testing else late, finished, late if testing else None)

    def cost(run: Run) -> tuple[bool, float]:
        """First those that surely change a pin, then those that are quick and have rejected many mutants. For a test, the quickest."""
        if testing:
            return False, run.seconds
        return bool(run.answer) and run.answer.state != CHANGES, (run.seconds + 1) / (1 + kills[run.number])

    while left and not (testing and finished):
        plan.in_time(f"; {len(plan.judged)} of {len(plan.mutants)} mutants were judged")
        run = min(left, key=cost)
        left.remove(run)
        count += 1
        folder = work / "sim" / f"run{run.number}"
        try:
            found = sim.simulate_and_judge(ctx, bench, run.scenario, folder)
        except GateError as exc:
            if exc.code != "SIM_TIMEOUT":
                raise
            late = late or str(exc)
            continue
        finished += 1
        same = _compare(run, index, folder, work.parent / "unmutated" / f"run{run.number}", rejected=bool(found))
        if found:
            kills[run.number] += 1
            return seen(run.scenario.name)
        if not same:
            changed = changed or run.scenario.name
    return seen()


def _compare(run: Run, index: int, mutant: Path, design: Path, rejected: bool) -> bool:
    """Whether the waveforms are the same. What the replay said about this pair must have come true."""
    if rejected and run.answer and run.answer.state == SAME:  # it saw the same pins as the design, which it accepts
        raise GateError("REPLAY_WRONG", f"{run.scenario.name} rejects mutant {index}, of which the replay says that no pin changes")
    if rejected and not (mutant / "dump.vcd").is_file():  # the test itself has failed, before there was anything to compare
        return False
    parted = replay.first_difference(_waveform(design), _waveform(mutant))
    if run.answer and (problem := replay.check(run.answer, parted)):
        raise GateError("REPLAY_WRONG", f"mutant {index} in {run.scenario.name} on Icarus contradicts the replay: {problem}")
    return parted is None


def _conclude(ctx: Context, design: Design, work: Path, index: int, command: str, seen: Seen) -> Outcome:
    """The verdict on one mutant, from what all scenarios say. Only one that nobody noticed is compared with the design."""
    if seen.killed:
        return Outcome(index, command, KILLED, f"rejected by {seen.killed}")
    if missing := seen.missing():
        return Outcome(index, command, SURVIVED, f"not judged: {missing}")
    if seen.changed:
        return Outcome(index, command, SURVIVED, f"the oracle accepted a changed waveform in {seen.changed}")
    work.mkdir(exist_ok=True)
    problem = _difference(ctx, design, work, command)
    if problem is None and not ctx.options.get("strict"):
        return Outcome(index, command, EXCLUDED, "same waveforms, and no difference exists within the depth")
    if problem != DIFFERS and _proven_after_reset(ctx, design, work.parent / f"proof{index:03d}", command):
        return Outcome(index, command, PROVEN, "same waveforms, and proven equal for all time after a reset")
    depth = ctx.policy["mutation"]["equivalence_depth"]
    nothing = f"no waveform changes; it is not proven equal, although a search of {depth} cycles after reset finds no difference"
    return Outcome(index, command, SURVIVED, problem or nothing)


def _waveform(run: Path) -> str:
    """The dump without its header, which holds the date."""
    return (run / "dump.vcd").read_text().partition("$enddefinitions")[2]


def _build(ctx: Context, design: Design, netlist: Path, work: Path) -> sim.Bench:
    return sim.build(ctx, "icarus", design.top, [*(macro_file("model", m) for m in design.macros), netlist], work)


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
