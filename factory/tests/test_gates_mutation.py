"""What the mutation gate may drop, what it has to report, and in which order it works.

The good and the weak scenarios are in factory/fixtures/calibration.yaml; the cut comparison and the self-check
are in test_gates.py.
"""
from __future__ import annotations

import os
import re
import subprocess
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from factory import env
from factory.gates import Context, common, mutation, sim
from factory.gates.common import GateError
from factory.result import Finding
from factory.tests.test_gates import QUIET_BIDIR, design, serial  # noqa: F401  (serial is a fixture)


class Mutants:
    """The mutants of a small design, and what the comparisons after reset say about them."""

    def __init__(self, tmp_path: Path, body: str) -> None:
        self.ctx = design(tmp_path, QUIET_BIDIR + body)
        self.design = common.load_design(self.ctx)
        self.work = common.workdir(self.ctx, "mutation")
        self.commands = mutation._prepare(self.ctx, self.design, self.work, 6000)
        cells = [line.rpartition("/dut.")[2] for line in (self.work / "unknown.sel").read_text().split()]
        found = re.findall(r"-cell (\S+) -port Q .* -wire (\S+)", "\n".join(self.commands))
        self.unknown = {wire for cell, wire in found if cell in cells}  # without the words of memories

    def find(self, pattern: str) -> str:
        return next(c for c in self.commands if re.search(pattern, c))

    def folder(self) -> Path:
        return self.work / f"t{len(list(self.work.iterdir()))}"

    def proven(self, command: str) -> bool:
        return mutation._proven_after_reset(self.ctx, self.design, self.folder(), command)

    def difference(self, command: str) -> str | None:
        folder = self.folder()
        folder.mkdir()
        return mutation._difference(self.ctx, self.design, folder, command)


def plan_for(loaded: common.Design, work: Path, mutants: list[str] | None = None) -> mutation.Plan:
    return mutation.Plan(loaded, work, mutants or [], 0, float("inf"), 0)


LOADER = """
  reg [15:0] mem [0:63]; reg [14:0] shift; reg [3:0] count; reg [5:0] addr; reg [7:0] q;
  always @(posedge clk) if (ui_in[1] && count == 4'd15) mem[addr] <= {shift, ui_in[0]};
  always @(posedge clk) begin
    if (!rst_n) begin shift <= 15'd0; count <= 4'd0; addr <= 6'd0; end
    else if (ui_in[1]) begin
      shift <= {shift[13:0], ui_in[0]};
      count <= count + 4'd1;
      if (count == 4'd15) addr <= addr + 6'd1;
    end else begin count <= 4'd0; addr <= ui_in[7:2]; end
    q <= !rst_n ? 8'd0 : mem[addr][15:8] ^ mem[addr][7:0];
  end
  assign uo_out = q;"""


def test_a_change_that_no_input_can_show_is_proven_equal(tmp_path: Path) -> None:
    """With another count sequence of 16 steps, a loader still stores every 16th bit.

    The search with the memory in it does not get far enough in time, so an honest package was blocked.
    """
    mutants = Mutants(tmp_path, LOADER)
    inverted = mutants.find(r"-mode inv .*:11\$add\S* -port Y -portbit 3 ")
    if_bit_2 = inverted.replace("-mode inv", "-mode cnot1").replace("-portbit 3", "-portbit 3 -ctrlbit 2")
    mutants.ctx.policy["mutation"]["equivalence_timeout_s"] = 5  # the search needs more than 60
    outcome = mutation._conclude(mutants.ctx, mutants.design, mutants.work / "m000", 0, if_bit_2, mutation.Seen())
    assert outcome.state == mutation.PROVEN
    for real in (inverted, mutants.find("-mode inv .* -port WR_DATA ")):
        assert not mutants.proven(real), real


# The register file is written with what `stamp` holds in the first cycle of reset, if `go` starts as 1.
GARBAGE = """
  reg go; reg [23:0] stamp; reg [7:0] kept, q; reg [3:0] straps;
  always @(posedge clk) begin
    if (go) kept <= stamp[23:16] ^ stamp[7:0];
    if (!rst_n) straps <= ui_in[7:4];
    if (!rst_n) begin go <= 1'b0; stamp <= 24'd0; q <= 8'd0; end
    else begin
      go <= ui_in[0]; stamp <= stamp + 24'd1;
      q <= ui_in[1] ? kept : {4'd0, straps};
    end
  end
  assign uo_out = q;"""
ASYNC = GARBAGE.replace("always @(posedge clk) begin", "always @(posedge clk) if (go) kept <= stamp[23:16] ^ stamp[7:0];\n"
                        "  always @(posedge clk) if (!rst_n) straps <= ui_in[7:4];\n"
                        "  always @(posedge clk or negedge rst_n) begin", 1)  # fmt: skip
ASYNC = ASYNC.replace("\n    if (go) kept <= stamp[23:16] ^ stamp[7:0];\n    if (!rst_n) straps <= ui_in[7:4];", "")


@pytest.mark.parametrize("body", [GARBAGE, ASYNC], ids=["synchronous", "asynchronous"])
def test_garbage_from_before_the_reset_shows_no_difference(tmp_path: Path, body: str) -> None:
    """stamp[20] is 1 for the first time after 2**20 cycles. Before that, only garbage can tell the two apart."""
    mutants = Mutants(tmp_path, body)
    assert mutants.unknown == {"kept"}  # not the straps: they hold what the pins had
    assert mutants.difference(mutants.find(r"-mode const0 .* -wire stamp -wirebit 20 ")) is None
    assert mutants.difference(mutants.find(r"-mode const0 .* -wire stamp -wirebit 3 ")) == mutation.DIFFERS
    assert mutants.difference(mutants.find(r"-mode inv .* -wire straps -wirebit 1 ")) == mutation.DIFFERS


def test_a_lost_reset_is_a_difference(tmp_path: Path) -> None:
    """Also for the straps, which only a reset writes."""
    mutants = Mutants(tmp_path, GARBAGE)
    resets = [c for c in mutants.commands if re.search(r"-mode const[01] .* -port S .*src/top.v:[89]\.5", c)]
    assert len(resets) == 8 and {mutants.difference(c) for c in resets} == {mutation.DIFFERS}


def test_reset_lasts_until_it_has_had_its_effect(tmp_path: Path) -> None:
    """`second` gets its value from `first`, so one cycle of reset would leave garbage in it, in both copies."""
    mutants = Mutants(tmp_path, """
  reg first, second; reg [7:0] q;
  always @(posedge clk) begin
    first <= rst_n ? ui_in[0] : 1'b1;
    second <= rst_n ? second : first;
    q <= rst_n && ui_in[1] ? {7'd0, second} : 8'd0;
  end
  assign uo_out = q;""")
    assert (mutants.work / "reset_cycles").read_text() == "2" and mutants.unknown == set()
    lost = mutants.find(r"-mode const0 .* -port A .*src/top.v:7\.")
    assert mutants.difference(lost) == mutation.DIFFERS
    (mutants.work / "reset_cycles").write_text("1")
    assert mutants.difference(lost) is None  # what one cycle would say


def test_a_strap_pin_is_followed_through_all_its_registers(tmp_path: Path) -> None:
    """Reset must last until the pin has arrived in `mode`. Else both copies start with the same garbage there."""
    mutants = Mutants(tmp_path, """
  reg meta, sync, mode; reg q;
  always @(posedge clk) begin
    meta <= ui_in[0]; sync <= meta;
    if (!rst_n) mode <= sync;
    q <= rst_n & mode;
  end
  assign uo_out = {7'd0, q};""")
    assert (mutants.work / "reset_cycles").read_text() == "3" and mutants.unknown == set()
    for dead in ("ui_in", "meta", "sync"):
        assert mutants.difference(mutants.find(f"-mode const0 .* -wire {dead} -wirebit 0 ")) == mutation.DIFFERS, dead


def test_a_change_that_merging_alone_explains_is_proven_equal(tmp_path: Path) -> None:
    """Then nothing is left for the proof engine, and it says `UNDECIDED`."""
    mutants = Mutants(tmp_path, """
  reg never; reg [7:0] q;
  always @(posedge clk) begin never <= rst_n & never; q <= rst_n ? ui_in ^ {8{never}} : 8'd0; end
  assign uo_out = q;""")
    assert mutants.proven(mutants.find("-mode const0 .* -wire never -wirebit 0 "))
    assert not mutants.proven(mutants.find("-mode const1 .* -wire never -wirebit 0 "))


PAST_THE_END = """
  reg [5:0] past;
  always @(posedge clk) if (!rst_n) past <= 6'd0; else past <= {past[4:0], ui_in[0]};
  assign uo_out = {7'd0, past[ui_in[3:1]]};"""


def test_an_index_past_the_end_can_be_compared(tmp_path: Path) -> None:
    """The first chip with a host link reads its history this way. The gate then failed on every such design."""
    mutants = Mutants(tmp_path, PAST_THE_END)
    assert mutants.difference(mutation.UNCHANGED) is None
    assert mutants.proven(mutation.UNCHANGED)
    for number in range(6):
        change = mutants.find(rf"-mode inv .* -port Q -portbit {number} -wire past ")
        assert mutants.difference(change) == mutation.DIFFERS, change
        assert not mutants.proven(change), change


def test_no_mutant_asks_yosys_for_a_memory_that_it_cannot_write(tmp_path: Path) -> None:
    """A memory that is read without a clock has reset pins for its output, which must stay constant."""
    mutants = Mutants(tmp_path, LOADER)
    ports = {re.search(r"-port (\S+)", c)[1] for c in mutants.commands}
    assert "RD_ADDR" in ports and not ports & {"RD_ARST", "RD_SRST", "RD_EN"}
    address = mutants.find("-mode const1 .* -port RD_ADDR ")
    for broken in (address.replace("RD_ADDR", "RD_ARST"), address.replace("-cell ", "-cell no_")):
        with pytest.raises(GateError, match="cannot make mutant 7") as caught:
            mutation._look(mutants.ctx, plan_for(mutants.design, mutants.work), [], mutants.folder(), 7, broken, Counter(), False)
        assert caught.value.code == "MUTANT_UNREADABLE"  # an error of the gate: no test and no design can cure it


def test_a_long_reset_leaves_the_search_its_depth(tmp_path: Path) -> None:
    """The reset value of `first` needs 50 cycles to the end of the line. The search has to look beyond them."""
    mutants = Mutants(tmp_path, """
  reg first; reg [48:0] line; reg q;
  always @(posedge clk) begin first <= rst_n & ui_in[0]; line <= {line[47:0], first}; q <= rst_n & ui_in[1] & ui_in[2]; end
  assign uo_out = {6'd0, line[48], q};""")
    assert (mutants.work / "reset_cycles").read_text() == "50"
    assert mutants.difference(mutants.find("-mode inv .* -wire ui_in -wirebit 2 ")) == mutation.DIFFERS


@pytest.mark.parametrize("text, unknown", [
    ("r <= ui_in[0];", False),
    ("if (ui_in[0]) r <= 1'b1;", False),  # known, if the pin is 1 during reset
    ("if (go) r <= ui_in[0];", True),
    ("if (ui_in[0] && go) r <= ui_in[1];", True),
    ("r <= rst_n ? ui_in[0] : r;", True),
    ("r <= rst_n & r;", False),
    ("r <= go ? 1'b0 : 1'b0;", False),
])  # fmt: skip
def test_only_what_must_be_garbage_counts_as_unknown(tmp_path: Path, text: str, unknown: bool) -> None:
    body = f"reg r, go, q; always @(posedge clk) begin go <= go ^ ui_in[7]; {text} q <= rst_n & r; end assign uo_out = {{7'd0, q}};"
    assert ("r" in Mutants(tmp_path, body).unknown) == unknown


def test_the_search_runs_even_if_merging_takes_too_long(serial: Context, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    loaded = common.load_design(serial)
    work = common.workdir(serial, "mutation")
    command = next(c for c in mutation._prepare(serial, loaded, work, 300) if "-mode inv" in c and "-wire uo_out" in c)
    real = env.run
    monkeypatch.setattr(env, "run", lambda cmd, **k: env.Proc(-9, "", True) if "scorr" in str(cmd[-1]) else real(cmd, **k))
    (work / "m").mkdir()
    assert mutation._difference(serial, loaded, work / "m", command) == mutation.DIFFERS


def test_a_survivor_names_a_line_of_the_design() -> None:
    """A cell from our own map carries the map as its last tag, wherever the repository is."""
    command = ("mutate -mode const0 -module t -cell c -port Y -portbit 2 -src src/lane.v:90.3-91.4"
               " -src /home/a/src/Modus/factory/fixtures/netlist/pmux.v:19.3-19.9")  # fmt: skip
    told = mutation.Outcome(0, command, mutation.SURVIVED, "").describe()
    assert (told["file"], told["line"], told["change"]) == ("src/lane.v", 90, "const0 on Y[2]")


def test_a_survivor_says_whether_a_scenario_reaches_it(serial: Context) -> None:  # noqa: F811
    """In 2,000 cycles the player takes only a few steps, so the upper bits of the step stay 0."""
    weak = serial.root / "scenarios" / "weak.yaml"
    weak.write_text(weak.read_text().replace("max_cycles: 30000", "max_cycles: 2000"))
    serial.options["scenarios"] = ["scenarios/weak.yaml"]
    loaded = common.load_design(serial)
    work = common.workdir(serial, "mutation")
    commands = mutation._prepare(serial, loaded, work, 6000)
    step = next(c for c in commands if "-mode inv " in c and " -port Q " in c and ".step -wirebit 6 " in c)
    modes = {"inv": True, "const0": False, "const1": True, "cnot0 -ctrlbit 5": True, "cnot1 -ctrlbit 5": False}
    mutants = [step.replace("-mode inv", f"-mode {mode}") for mode in modes]
    scenarios = sim.load_scenarios(serial, common.Report())
    plan = plan_for(loaded, work, mutants)
    waiting, reached = mutation._run_unmutated(serial, plan, list(enumerate(scenarios)), common.Report())
    assert reached == {i for i, expected in enumerate(modes.values()) if expected}
    assert all(len(runs) == (i in reached) for i, runs in enumerate(waiting))


def test_the_scenarios_that_kill_most_go_first(serial: Context, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """The verdict is the same in any order, but each scenario that notices nothing costs a whole simulation."""
    runs = [mutation.Run(i, sim.Scenario(serial.root / f"{name}.yaml", name, "", [])) for i, name in enumerate("abc")]
    ran: list[str] = []

    def simulate(ctx: Context, bench: object, scenario: sim.Scenario, work: Path) -> list[Finding]:
        ran.append(scenario.name)
        return [Finding("X", "no")] if scenario.name == "c" else []

    monkeypatch.setattr(sim, "simulate_and_judge", simulate)
    monkeypatch.setattr(mutation, "_build", lambda *a: None)
    monkeypatch.setattr(mutation, "yosys", lambda *a: "")
    monkeypatch.setattr(mutation, "_compare", lambda *a, **k: True)
    kills: Counter[int] = Counter()
    for i in range(2):
        assert mutation._look(serial, plan_for(None, serial.root), runs, serial.root / f"m{i}", i, "", kills, True).killed == "c"
    assert ran == ["a", "b", "c", "c"] and kills == {2: 2}


def test_the_weekly_run_has_ci_jobs_for_itself() -> None:
    """With the calibration and all tests in the same 60 minutes, it might not fit. The verdict needs all parts, whatever happened to them."""
    jobs = yaml.safe_load((env.REPO / ".github/workflows/gates.yaml").read_text())["jobs"]
    job = jobs["gates"]
    for command, part in {"calibrate": "factory", "pytest": "factory", "gate --design --without formal": "gates", "gate --design --only formal": "proofs"}.items():
        (step,) = [s for s in job["steps"] if command in s.get("run", "")]
        assert step["if"].split(" && ")[0] == f"matrix.part == '{part}'"
    proofs, others = map(int, re.fullmatch(r"\$\{\{ matrix\.part == 'proofs' && (\d+) \|\| (\d+) \}\}", job["timeout-minutes"]).groups())
    limit = env.policy()["mutation"]["timeout_s"]
    assert proofs > others and others * 60 >= 1.5 * limit
    pushed, weekly = (yaml.safe_load(text) for text in re.findall(r"'(\[.*?\])'", job["strategy"]["matrix"]["part"]))
    assert pushed == ["factory", "gates", "proofs"] and job["strategy"]["fail-fast"] is False

    parts = [p for p in weekly if p not in pushed]
    assert parts == [f"mutation-{n + 1}" for n in range(len(parts))] and len(parts) > 1
    (step,) = [s for s in job["steps"] if "mutate" in s.get("run", "")]
    assert step["if"] == "startsWith(matrix.part, 'mutation-')" and f'--part "${{PART#mutation-}}/{len(parts)}"' in step["run"]
    (upload,) = [s for s in job["steps"] if s.get("name") == "Hand over the part"]
    assert upload["if"] == step["if"] and upload["with"]["if-no-files-found"] == "error"

    verdict = jobs["mutation"]
    assert verdict["needs"] == "gates" and verdict["if"].startswith("always() && ") and verdict["timeout-minutes"] * 60 >= 1.5 * limit
    (judge,) = [s for s in verdict["steps"] if "mutate" in s.get("run", "")]
    assert "if" not in judge and "continue-on-error" not in judge and "--parts .factory/parts" in judge["run"]
    assert re.search(r"--seed \S+ \S+ \S+", step["run"])[0] == re.search(r"--seed \S+ \S+ \S+", judge["run"])[0]
    setup = job["steps"][: next(i for i, s in enumerate(job["steps"]) if "doctor" in s.get("run", "")) + 1]
    assert verdict["steps"][: len(setup)] == setup


def test_ci_leaves_out_the_proofs_only_for_a_chip_that_passed_them(tmp_path: Path) -> None:
    steps = yaml.safe_load((env.REPO / ".github/workflows/gates.yaml").read_text())["jobs"]["gates"]["steps"]
    by_id = {s["id"]: s for s in steps if "id" in s}
    (save,) = [s for s in steps if s.get("name") == "Mark them as passed"]
    assert "cache-hit != 'true' ||" in by_id["proofs"]["if"] and "steps.proofs.outputs.ran == 'yes'" in save["if"] and "always()" not in save["if"]
    assert save["with"] == {k: v for k, v in by_id["proved"]["with"].items() if k != "lookup-only"} and "restore-keys" not in save["with"]
    assert {"src", "formal", "factory", "scripts", "modus", ".github"} <= set(by_id["chip"]["run"].split())
    for result, code, ran in ((True, 0, True), (False, 0, False), (True, 1, False)):  # passed; nothing to prove yet; failed
        here = tmp_path / f"{result}{code}"
        (here / ".factory/gate").mkdir(parents=True)
        (here / "modus").write_text(f"#!/bin/sh\n{'touch .factory/gate/results.json' if result else ':'}\nexit {code}\n")
        (here / "modus").chmod(0o755)
        done = subprocess.run(["bash", "-e", "-c", by_id["proofs"]["run"]], cwd=here, env={**os.environ, "GITHUB_OUTPUT": str(here / "output")})
        assert done.returncode == code and (here / ".factory/proved").exists() == (here / "output").exists() == ran
