"""The replay may leave out simulations. Here: that it never claims more than Icarus shows, and that a gap never passes.

`ops` and `test_no_claim_goes_beyond_icarus` compare every rule of the replay with Icarus, with unknown bits in the inputs.
"""
from __future__ import annotations

import dataclasses
import itertools
import json
import random
import re
import subprocess
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

from factory import cli, env
from factory.gates import Context, common, mutation, replay, run_gates, sim
from factory.gates.common import GateError, Report
from factory.gates.replay import DIFFERS, SAME, UNKNOWN, Answer
from factory.result import ERROR, FAIL, PASS, Finding
from factory.tests.test_gates import MACRO, design, serial  # noqa: F401  (serial is a fixture)

# Three results of 8 bits for each design, from the registers a and b.
OPS = {
    "logic": ("a & b", "a | ~b", "{a ^ b} ~^ {b[0], a[7:1]}"),
    "reduce": ("{&a, |a, a[4], ~&b, !a, a && b, a || b, 1'b0}", "a[0] ? b : a", "b[1] ? (a[0] ? 8'd7 : b) : 8'd9"),
    "sums": ("a + b", "a - b", "-a"),
    "products": ("a[3:0] * b[3:0]", "a[1:0] * 8'd67", "{a, b} + 16'd300 >> 8"),
    "compare": ("{a == b, a != b, a < b, a <= b, a > b, a >= b, a == 8'd3, b[1:0] == a[1:0]}",
                "{$signed(a) < $signed(b), $signed(a) <= $signed(b), $signed(a) > $signed(b), $signed(a) >= $signed(b), $signed(a) < 8'sd5, 3'd0}",
                "a[3:0] == 4'd2 ? b : a"),
    "shifts": ("a << b[2:0]", "a >> b[2:0]", "{b, a} >> a[3:0]"),
    "index": ("{7'd0, a[b[2:0]]}", "wide[b[2:0] +: 8]", "wide[{b[1:0], 1'b1} +: 8]"),
    "words": ("words[a[1:0]]", "words[b[3:2]] + a", "{4'd0, words[a[5:4]][3:0]}"),
}  # fmt: skip

def ops(name: str) -> str:
    one, two, three = OPS[name]
    return f"""
  reg [7:0] a, b, r1, r2, r3; reg [7:0] words [0:3]; reg [3:0] age; wire up = age[3]; /* after words is filled */ wire [15:0] wide = {{b, a}};
  wire _unused = &{{ena, 1'b0}};
  always @(posedge clk) begin a <= ui_in; b <= uio_in; if (ui_in[7]) words[ui_in[1:0]] <= uio_in; end
  always @(posedge clk or negedge rst_n) if (!rst_n) age <= 4'd0; else if (!up) age <= age + 4'd1;
  always @(posedge clk or negedge up) if (!up) begin r1 <= 8'd0; r2 <= 8'd5; r3 <= 8'd0; end
    else begin r1 <= {one}; r2 <= {two}; r3 <= {three}; end
  assign uo_out = r1; assign uio_out = r2; assign uio_oe = r3;"""


def bench(top: str, steps: list[str]) -> str:
    """A test bench without cocotb. Each step is the inputs {ui_in, uio_in}, set right after a clock edge, or Verilog."""
    body = "".join(f"    {bits}\n" if ";" in bits else f"    @(posedge clk); #0 {{ui_in, uio_in}} = 16'b{bits};\n" for bits in steps)
    return f"""`timescale 1ns / 1ps
module tb; reg clk, rst_n, ena; reg [7:0] ui_in, uio_in; wire [7:0] uo_out, uio_out, uio_oe;
  {top} dut (.clk(clk), .rst_n(rst_n), .ena(ena), .ui_in(ui_in), .uio_in(uio_in), .uo_out(uo_out), .uio_out(uio_out), .uio_oe(uio_oe));
  always #8.333 clk = ~clk;
  initial begin
    $dumpfile("dump.vcd"); $dumpvars(0, clk, rst_n, ena, ui_in, uio_in, uo_out, uio_out, uio_oe);
    clk = 0; rst_n = 0; ena = 1; {{ui_in, uio_in}} = 0;
    repeat (3) @(posedge clk); #1 rst_n = 1;
{body}    @(posedge clk); #1 $finish;
  end
endmodule
"""


class Replayed:
    """A small design with mutants, once in the replay and at will on Icarus."""

    def __init__(self, tmp_path: Path, body: str, mutants: int = 0, make: Callable[[str, dict], list[str]] | None = None) -> None:
        self.ctx, self.path = design(tmp_path, body), tmp_path
        self.design = common.load_design(self.ctx)
        self.work = common.workdir(self.ctx, "mutation")
        self.commands = mutation._prepare(self.ctx, self.design, self.work, 400)
        random.Random(1).shuffle(self.commands)
        self.commands = self.commands[:mutants]
        if make:
            _, top = mutation._with_probes(self.ctx, self.design, self.work, [])
            self.commands = make(self.design.top, top["cells"])
        self.probed, top = mutation._with_probes(self.ctx, self.design, self.work, self.commands)
        self.binary = replay.build(300, top, self.commands, self.work / "replay")

    def icarus(self, netlist: Path, steps: list[str], name: str) -> Path:
        folder = self.path / name
        folder.mkdir()
        (folder / "tb.v").write_text(bench(self.design.top, steps))
        macros = [common.macro_file("model", m) for m in self.design.macros]
        for command in (["iverilog", "-g2012", "-o", "sim", "tb.v", netlist, *macros], ["vvp", "sim"]):
            done = subprocess.run([env.tool(command[0]), *map(str, command[1:])], cwd=folder, capture_output=True, text=True)
            assert done.returncode == 0, done.stdout + done.stderr
        return folder

    def answers(self, run: Path) -> list[Answer]:
        """For the design and each mutant, also where the design cannot be followed."""
        done = subprocess.run([self.binary, "dump.vcd", replay.NOTES], cwd=run, capture_output=True, text=True)
        answers = replay.read_answers(done.stdout, len(self.commands))
        assert answers, done.stdout
        return answers

    def mutant(self, index: int) -> Path:
        path = self.work / f"mutant{index}.v"
        script = f"read_rtlil {self.work}/base.il\n{self.commands[index]}\nwrite_verilog -noattr {path}\n"
        common.yosys(self.ctx, self.work, script, 60, f"mutant{index}")
        return path


def inputs(seed: int, count: int, unknown: bool) -> list[str]:
    draw = random.Random(seed)
    steps = [f"{draw.getrandbits(16):016b}" for _ in range(count)]
    # Fill the words first, so that the memory holds nothing unknown.
    steps = [f"1{'0' * 5}{i:02b}{draw.getrandbits(8):08b}" for i in range(4)] + steps
    if unknown:  # late, because the replay stops at the first pin that it cannot follow
        at, bit = draw.randrange(5, len(steps)), draw.randrange(16)
        steps[at] = steps[at][:bit] + "x" + steps[at][bit + 1 :]
    return steps


@pytest.mark.parametrize("name", OPS)
def test_no_claim_goes_beyond_icarus(tmp_path: Path, name: str) -> None:
    """With known inputs the replay follows the design to the end. With an unknown bit it may give up, but is never wrong."""
    small = Replayed(tmp_path, ops(name))
    for seed in range(14):
        run = small.icarus(small.probed, inputs(seed, 60, unknown=seed > 1), f"run{seed}")
        text = subprocess.run([small.binary, "dump.vcd", replay.NOTES], cwd=run, capture_output=True, text=True).stdout
        (answer,) = replay.read_answers(text, 0) or [None]
        assert answer and answer.state in ((SAME,) if seed < 2 else (SAME, UNKNOWN)), (seed, answer)


@pytest.mark.parametrize("name", ["logic", "sums", "index", "words"])
def test_the_replay_agrees_with_icarus_about_every_mutant(tmp_path: Path, name: str) -> None:
    """Both whether a pin changes, and when. Few steps, so that some mutants change nothing."""
    small = Replayed(tmp_path, ops(name), mutants=30)
    steps = inputs(3, 12, unknown=False)
    run = small.icarus(small.probed, steps, "design")
    itself, *answers = replay.replay(small.binary, 30, run, tmp_path / "answers", 60)
    assert itself.state == SAME
    before = mutation._waveform(run)
    for i, answer in enumerate(answers):
        after = mutation._waveform(small.icarus(small.mutant(i), steps, f"mutant{i}"))
        assert replay.check(answer, replay.first_difference(before, after)) is None, (small.commands[i], answer)
    states = {a.state for a in answers}
    assert DIFFERS in states and (SAME in states or name not in ("index", "words"))


# The macro with every port from a pin. The pins stay 0 until its words have been filled.
RAM = f"""
  reg [7:0] a, b, r1, r2; wire [15:0] d; reg [3:0] age; wire up = age[3];
  always @(posedge clk) begin a <= ui_in; b <= uio_in; end
  always @(posedge clk or negedge rst_n) if (!rst_n) age <= 4'd0; else if (!up) age <= age + 4'd1;
  always @(posedge clk or negedge up) if (!up) begin r1 <= 8'd0; r2 <= 8'd0; end else begin r1 <= d[7:0]; r2 <= d[15:8]; end
  {MACRO} ram (.A_CLK(clk), .A_MEN(a[7]), .A_WEN(a[6]), .A_REN(a[5]), .A_ADDR({{6'd0, a[1:0]}}), .A_DIN({{b, ~b}}),
    .A_DLY(1'b1), .A_DOUT(d), .A_BM({{4'hF, {{4{{a[4]}}}}, {{4{{a[3]}}}}, {{4{{a[2]}}}}}}), .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0),
    .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0), .A_BIST_ADDR(8'd0), .A_BIST_DIN(16'd0), .A_BIST_BM(16'd0));
  wire _unused = &{{ena, 1'b0}};
  assign uo_out = r1; assign uio_out = r2; assign uio_oe = 8'd0;"""
FILL = [f"111111{i:02b}{0x35 + 50 * i:08b}" for i in range(4)]  # enable, write, read, three bits of the mask, address; data
READ = [f"101000{i:02b}{0:08b}" for i in range(4)]
IDLE = ["0" * 16] * 4


@pytest.mark.parametrize("step, follows", [
    ("1101010111001010", True),  # a write through a part of the mask
    ("1110000111001010", True),  # the same, and the word is read at once
    ("0111110111001010", True),  # no enable, so neither a write nor a read
    ("1001110111001010", True),  # enabled, but neither
    ("110111x111001010", False),  # a write to an unknown address may be a write to each word
    ("1x01110111001010", False),  # perhaps a write
    ("x101110111001010", False),  # perhaps enabled
    ("x001110111001010", True),  # but not for a write
    ("11011x0111001010", False),  # perhaps masked
    ("110111011100101x", False),
    ("10100x0000000000", True),  # the mask is of no interest to a read
])  # fmt: skip
def test_the_rules_for_the_macro_agree_with_its_model(tmp_path: Path, step: str, follows: bool) -> None:
    """Afterwards all words are read. Where the model has lost a word, the replay must not know it, and otherwise it must."""
    small = Replayed(tmp_path, RAM)
    run = small.icarus(small.probed, [*FILL, *READ, *IDLE, step, *READ, *IDLE], "run")
    after = small.answers(run)[0]
    assert after.state == (SAME if follows else UNKNOWN), after


def test_an_uncertain_write_to_a_memory_leaves_nothing_known(tmp_path: Path) -> None:
    """Icarus takes such a write for none at all. The replay claims less: neither the old word nor the new one."""
    small = Replayed(tmp_path, ops("words"))
    for i, (step, state) in enumerate({"1000000100000000": SAME, "x000000100000000": UNKNOWN, "1000000x00000000": UNKNOWN}.items()):
        steps = inputs(1, 0, unknown=False) + ["0" * 16] * 12 + [step] + [f"00{k:02b}00{k:02b}00000000" for k in range(4)] + ["0" * 16] * 4
        assert small.answers(small.icarus(small.probed, steps, f"run{i}"))[0].state == state, step


# --- pulses of no length ----------------------------------------------------------------------------

# `rn` stays 1, because `bad` is 0 or `en` is 1. In mutants, and in some orders of events, it is 0 for no time at all.
BY_LOGIC = """
  reg a, b, en; reg [3:0] age; wire up = age[3]; reg [7:0] q, p; wire _unused = &{ena, 1'b0};
  always @(posedge clk or negedge rst_n) if (!rst_n) age <= 0; else if (!up) age <= age + 4'd1;
  always @(posedge clk or negedge rst_n) if (!rst_n) begin a <= 0; b <= 0; en <= 1; end else begin a <= ui_in[0]; b <= ui_in[0]; en <= ~(&uio_in); end
  wire bad = (~(~(~a))) ^ b; wire rn = up & (en | bad);
  always @(posedge clk or negedge rn) if (!rn) q <= 8'd0; else q <= q + 8'd1;
  always @(posedge clk or negedge rst_n) if (!rst_n) p <= 0; else p <= q;
  assign uo_out = p; assign uio_out = 8'd0; assign uio_oe = 8'd0;"""
# Resets from two bits of one register, one for each level. The counters show later whether they were reset.
BY_REGISTER = """
  reg [1:0] r; reg [7:0] q, s, p, t; wire _unused = &{ena, 1'b0};
  always @(posedge clk or negedge rst_n) if (!rst_n) r <= 2'b01; else r <= {ui_in[0], ui_in[1]};
  // No sum at the edge at which the reset starts. A register that changes twice at one time is `unknown`.
  always @(posedge clk or negedge r[1]) if (!r[1]) q <= 8'd0; else if (ui_in[0]) q <= q + uio_in;
  always @(posedge clk or posedge r[0]) if (r[0]) s <= 8'd0; else if (!ui_in[1]) s <= s + uio_in;
  always @(posedge clk or negedge rst_n) if (!rst_n) begin p <= 8'd0; t <= 8'd0; end else begin p <= q; t <= s; end
  assign uo_out = p; assign uio_out = t; assign uio_oe = 8'd0;"""


@pytest.mark.parametrize("change", [
    ("", ""),
    ("wire rn = up & (en | bad);", "wire rn = ui_in[3];"),  # a pin of which nobody notes the pulses
    ("wire rn = up & (en | bad);", "wire [1:0] w; reg [1:0] m [0:3]; always @(posedge clk) m[ui_in[1:0]] <= {a, up}; assign w = m[ui_in[3:2]]; wire rn = w[0];"),
], ids=["logic", "pin", "memory"])  # fmt: skip
def test_a_reset_that_does_not_come_straight_from_a_register_is_refused(tmp_path: Path, change: tuple[str, str]) -> None:
    with pytest.raises(replay.Unsupported, match="reset without a clock"):
        Replayed(tmp_path, BY_LOGIC.replace(*change) if change[0] else BY_LOGIC)


def test_a_mutant_that_puts_logic_into_a_reset_is_left_to_icarus(tmp_path: Path) -> None:
    """Every kind of mutant at the resets and at the register they come from. No claim about any of them may be false."""
    def at_resets(top: str, cells: dict) -> list[str]:
        flops = {name: cell for name, cell in cells.items() if cell["type"] == "$adff"}
        resets = {cell["connections"]["ARST"][0] for cell in flops.values()}
        found = []
        for name, cell in flops.items():
            places = [("ARST", 0)] + [("Q", i) for i, bit in enumerate(cell["connections"]["Q"]) if bit in resets]
            for port, bit in places:
                modes = ["inv", "const0", "const1"] + ([f"cnot{v} -ctrlbit {1 - bit}" for v in "01"] if port == "Q" else [])
                found += [f"mutate -mode {mode} -module {top} -cell {name} -port {port} -portbit {bit}" for mode in modes]
        return found

    small = Replayed(tmp_path, BY_REGISTER, make=at_resets)
    options = [replay.options(c) for c in small.commands]
    assert Counter(o["port"] for o in options)["Q"] == 10
    steps = inputs(5, 40, unknown=False)
    # Both bits of r change at one time, again and again, and in both directions.
    steps = [bits[:6] + ("01" if i % 3 else "10") + bits[8:] for i, bits in enumerate(steps)]
    run = small.icarus(small.probed, steps, "design")
    itself, *answers = small.answers(run)
    assert itself.state == SAME
    before, followed = mutation._waveform(run), set()
    active = {name: int(cell["parameters"]["ARST_POLARITY"][-1]) for name, cell in _cells(small).items() if cell["type"] == "$adff"}
    for i, (answer, o) in enumerate(zip(answers, options)):
        after = mutation._waveform(small.icarus(small.mutant(i), steps, f"mutant{i}"))
        assert replay.check(answer, replay.first_difference(before, after)) is None, (small.commands[i], answer)
        if answer != Answer(UNKNOWN, 0, "mutant"):
            followed.add((o["port"], o["mode"]))
            if o["port"] == "ARST" and o["mode"] != "inv":  # a constant that resets does so only from the first clock edge on
                assert int(o["mode"][-1]) != active[o["cell"].removeprefix("\\")]
    assert {("ARST", "inv"), ("Q", "inv")} <= followed and not {("Q", "cnot0"), ("Q", "cnot1")} & followed


def _cells(small: Replayed) -> dict:
    return common.load_netlist(small.work / "probed.json", small.design.top)["cells"]


def test_nothing_is_said_about_a_mutant_without_a_rule(tmp_path: Path) -> None:
    """The gate makes no mutants at clocks. If one came through, `same` would be wrong, because the replay has one clock for all."""
    small = Replayed(tmp_path, ops("words"))
    for name, cell in _cells(small).items():
        for port in ("CLK", "WR_CLK", "RD_EN", "D"):
            if port in cell["connections"]:
                command = f"mutate -mode const0 -module {small.design.top} -cell {name} -port {port} -portbit 0"
                w = replay._Writer({"cells": _cells(small), "ports": {"clk": {"bits": [2]}}}, [command])
                assert w.unsure == (0 if port == "D" else 2), command


@pytest.mark.parametrize("step", [
    "@(posedge clk); #1 rst_n = 0; #0 rst_n = 1;",
    "@(negedge clk); #1 clk = 1; #0 clk = 0;",
    "@(posedge clk); #1 clk = 0; #0 clk = 1;",
])  # fmt: skip
def test_a_pulse_of_no_length_at_clock_or_reset_ends_all_claims(tmp_path: Path, step: str) -> None:
    """Nothing of it needs to be in the dump, but registers react to it."""
    small = Replayed(tmp_path, BY_REGISTER)
    quiet = inputs(5, 10, unknown=False)
    assert small.answers(small.icarus(small.probed, quiet + quiet, "quiet"))[0].state == SAME
    assert small.answers(small.icarus(small.probed, [*quiet, step, *quiet], "pulse"))[0].state == UNKNOWN


def test_a_reset_that_no_register_saw_is_not_taken_for_one(tmp_path: Path) -> None:
    """If rst_n is 0 from the very start, without a change, the registers wait for the clock, but the dump looks the same."""
    small = Replayed(tmp_path, BY_REGISTER)
    run = small.icarus(small.probed, inputs(5, 10, unknown=False), "run")
    notes = (run / replay.NOTES).read_text()
    assert notes.count("reset ") == 2 and "reset 0\n" in notes
    (run / replay.NOTES).write_text(notes.replace("reset 0\n", ""))
    assert small.answers(run)[0].state == UNKNOWN


def test_a_pin_value_that_a_register_did_not_see_is_not_guessed(tmp_path: Path) -> None:
    small = Replayed(tmp_path, ops("logic"))
    run = small.icarus(small.probed, inputs(1, 20, unknown=False), "run")
    log = (run / replay.NOTES).read_text().splitlines()
    log[6] = log[6][:-1] + str(1 - int(log[6][-1]))
    (run / replay.NOTES).write_text("\n".join(log) + "\n")
    done = subprocess.run([small.binary, "dump.vcd", replay.NOTES], cwd=run, capture_output=True, text=True).stdout
    assert replay.read_answers(done, 0)[0].state == UNKNOWN


def test_a_pin_that_only_the_replay_knows_is_a_contradiction(tmp_path: Path) -> None:
    """If Icarus has an unknown value there, a rule of the replay claims too much. It must not pass as `unknown`."""
    small = Replayed(tmp_path, ops("logic"))
    run = small.icarus(small.probed, inputs(1, 20, unknown=False), "run")
    dump = (run / "dump.vcd").read_text()
    code = re.search(r"\$var \S+ +8 (\S+) uo_out ", dump)[1]
    at = [m for m in re.finditer(rf"^b[01]+ {re.escape(code)}$", dump, re.M)][-1]
    (run / "dump.vcd").write_text(f"{dump[: at.start()]}bx {code}{dump[at.end() :]}")
    with pytest.raises(GateError) as caught:
        replay.replay(small.binary, 0, run, tmp_path / "answers", 60)
    assert caught.value.code == "REPLAY_WRONG"


@pytest.mark.parametrize("body, reason", [
    ("reg [7:0] q; always @(posedge clk) q <= ui_in; assign uo_out = q ^ uio_in; assign uio_out = 0; assign uio_oe = 0;", "straight from a register"),
    ("reg [7:0] q; always @(negedge clk) q <= ui_in; assign uo_out = q; assign uio_out = 0; assign uio_oe = 0;", "rising edge of clk"),
    ("reg [7:0] q; always @(posedge clk) q <= ui_in / uio_in; assign uo_out = q; assign uio_out = 0; assign uio_oe = 0;", "cell type"),
    ("reg [7:0] q = 8'd1; always @(posedge clk) q <= ui_in; assign uo_out = q; assign uio_out = 0; assign uio_oe = 0;", "start values"),
])  # fmt: skip
def test_a_design_without_a_clear_rule_is_refused(tmp_path: Path, body: str, reason: str) -> None:
    with pytest.raises(replay.Unsupported, match=reason):
        Replayed(tmp_path, body)


def test_a_missing_answer_is_no_answer() -> None:
    whole = "copy 0 same\ncopy 1 differs 120 uo_out[3]\ncopy 2 unknown 7 inputs\ncomplete 9 200\n"
    assert replay.read_answers(whole, 2) == [Answer(SAME), Answer(DIFFERS, 120, "uo_out[3]"), Answer(UNKNOWN, 7, "inputs")]
    lines = whole.splitlines()
    for i in range(4):
        assert replay.read_answers("\n".join(lines[:i] + lines[i + 1 :]), 2) is None
        assert replay.read_answers("\n".join(lines[:i]), 2) is None
    assert replay.read_answers(whole, 3) is None and replay.read_answers(whole.replace("copy 1", "copy 0"), 2) is None


def test_what_contradicts_an_answer() -> None:
    before = "\n#0\n0!\n1$\n#5\n1!\n#9\n0!\n"
    assert replay.first_difference(before, before.replace("0!\n1$", "1$\n0!")) is None  # only another order
    assert replay.first_difference(before, before.replace("#9", "#7")) == 7
    assert replay.first_difference(before, before.replace("\n#9\n0!", "")) == 9  # cut short
    assert replay.first_difference(before, before.replace("#5\n1!", "#5\n0!\n1!")) == 5  # a pulse of no length
    for answer, parted, fine in (
        (Answer(SAME), None, True), (Answer(SAME), 7, False), (Answer(DIFFERS, 7, "p"), 7, True),
        (Answer(DIFFERS, 9, "p"), 7, False), (Answer(DIFFERS, 7, "p"), None, False), (Answer(UNKNOWN), 7, True),
    ):  # fmt: skip
        assert (replay.check(answer, parted) is None) == fine


# --- the gate ---------------------------------------------------------------------------------------


def judged(ctx: Context) -> tuple[str, list[str], dict]:
    (result,) = run_gates(["mutation"], ctx)
    return result.status, sorted(f.code for f in result.findings), result.metrics


@pytest.fixture
def small(serial: Context) -> Context:  # noqa: F811
    serial.options.update(mutants=14, jobs=4, scenarios=["scenarios/half.yaml", "scenarios/full.yaml", "scenarios/weak.yaml"])
    # With a reset that needs no clock, no pin is ever unknown, and the replay can follow.
    common.apply_patch(serial.root, "src/pin_player.v", "always @(posedge clk)", "always @(posedge clk or negedge rst_n)")
    serial.policy = json.loads(json.dumps(serial.policy))
    serial.policy["mutation"]["min_mutants"] = 1
    return serial


def test_a_wrong_replay_is_found_out(small: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    """If it says of every mutant that nothing changes, one simulation of each is enough to see that this is false."""
    real = replay.replay
    monkeypatch.setattr(replay, "replay", lambda *a: [Answer(SAME) for _ in real(*a)])
    assert judged(small)[:2] == (ERROR, ["REPLAY_WRONG"])


@pytest.mark.parametrize("broken, code", [("time", "REPLAY_TIMEOUT"), ("crash", "REPLAY_ERROR"), ("short", "REPLAY_ERROR")])
def test_a_replay_that_breaks_off_is_an_error(small: Context, monkeypatch: pytest.MonkeyPatch, broken: str, code: str) -> None:
    real = env.run

    def run(cmd: list, **k: object) -> env.Proc:
        proc = real(cmd, **k)
        if Path(str(cmd[0])).name != "replay":
            return proc
        return {"time": env.Proc(-9, proc.output, True), "crash": env.Proc(-11, proc.output),
                "short": env.Proc(0, proc.output.replace("copy 3 ", "copy 4 "))}[broken]  # fmt: skip

    monkeypatch.setattr(env, "run", run)
    assert judged(small)[:2] == (ERROR, [code])


def test_too_little_time_is_an_error(small: Context) -> None:
    small.policy["mutation"]["timeout_s"] = 0
    assert judged(small)[:2] == (ERROR, ["MUTATION_TIMEOUT"])


@pytest.mark.parametrize("states, expected", [
    ([SAME, UNKNOWN, DIFFERS], [2, 1]),  # a scenario that surely changes a pin goes first, one that is not clear still runs
    ([SAME, SAME, SAME], [1]),  # the quickest, as a test of the replay
    ([None, None, None], [1, 0, 2]),  # no replay: all of them
    ([SAME, None, UNKNOWN], [1, 2]),
])  # fmt: skip
def test_only_a_clear_answer_saves_a_simulation(small: Context, monkeypatch: pytest.MonkeyPatch, states: list, expected: list[int]) -> None:
    ran: list[str] = []
    monkeypatch.setattr(sim, "simulate_and_judge", lambda ctx, bench, scenario, work: ran.append(scenario.name) or [])
    monkeypatch.setattr(mutation, "_build", lambda *a: None)
    monkeypatch.setattr(mutation, "yosys", lambda *a: "")
    monkeypatch.setattr(mutation, "_compare", lambda *a, **k: True)
    seconds = [2.0, 1.0, 3.0]
    runs = [mutation.Run(i, sim.Scenario(Path(), str(i), "", []), seconds[i], state and Answer(state)) for i, state in enumerate(states)]
    plan = mutation.Plan(None, small.root, [""], 0, float("inf"), 0)
    seen = mutation._look(small, plan, runs, small.root / "m0", 0, "", Counter(), True)
    assert ran == [str(i) for i in expected] and seen == mutation.Seen(len(ran), True, finished=len(ran))


def test_every_pair_without_the_answer_same_waits_for_icarus(small: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    """Also where the probes say that the scenario does not reach the mutant."""
    small.options["mutants"] = 4
    scenarios = list(enumerate(sim.load_scenarios(small, Report())))
    real = replay.replay
    for state, probed in ((UNKNOWN, False), (DIFFERS, False), (SAME, False), (SAME, True)):
        with monkeypatch.context() as patch:
            patch.setattr(replay, "replay", lambda *a: [Answer(SAME)] + [Answer(state)] * (len(real(*a)) - 1))
            if not probed:
                patch.setattr(mutation, "_with_probes", _without_probes(mutation._with_probes))
            plan = mutation._plan(small)
            waiting, reached = mutation._run_unmutated(small, plan, scenarios, Report())
        numbers = [[run.number for run in runs] for runs in waiting]
        if probed:
            assert reached and all(bool(runs) == (i in reached) for i, runs in enumerate(numbers))
        else:
            assert not reached and numbers == [[] if state == SAME else [0, 1, 2]] * 4, state


def _without_probes(real: Callable) -> Callable:
    def with_probes(*args: object) -> tuple[Path, dict]:
        path, top = real(*args)
        path.write_text(path.read_text().replace(' reached");', ' passed");'))
        return path, top

    return with_probes


class Stubs:
    """`_look` and `_conclude` without tools: what each scenario does is given."""

    LATE, REJECTS, CHANGED, EQUAL = "late", "rejects", "accepts another waveform", "accepts the same waveform"

    def __init__(self, ctx: Context, monkeypatch: pytest.MonkeyPatch, dump: bool = True) -> None:
        self.ctx, self.count, self.does, self.ran = ctx, 0, [], []
        self.before = "$enddefinitions\n#0\n0!\n#5\n1!\n"
        self.dump = dump

        def simulate(ctx: Context, bench: object, scenario: sim.Scenario, work: Path) -> list[Finding]:
            what = self.does[int(scenario.name)]
            self.ran.append(int(scenario.name))
            if what == self.LATE:
                raise GateError("SIM_TIMEOUT", f"{scenario.name} did not finish in time")
            work.mkdir(parents=True)
            if self.dump:
                (work / "dump.vcd").write_text(self.before.replace("1!", "0!") if what in (self.REJECTS, self.CHANGED) else self.before)
            return [Finding("X", "no")] if what == self.REJECTS else []

        monkeypatch.setattr(sim, "simulate_and_judge", simulate)
        monkeypatch.setattr(mutation, "_build", lambda *a: None)
        monkeypatch.setattr(mutation, "yosys", lambda *a: "")

    def look(self, pairs: list[tuple[str | None, str]], numbers: list[int], deadline: float = float("inf")) -> mutation.Seen:
        """`pairs`: the answer of the replay and what Icarus does, for each scenario; `numbers`: those of this part."""
        self.count += 1
        self.does = [what for _, what in pairs]
        work = self.ctx.root / f"stub{self.count}"
        runs = []
        for n in numbers:
            (work / "unmutated" / f"run{n}").mkdir(parents=True)
            (work / "unmutated" / f"run{n}" / "dump.vcd").write_text(self.before)
            state = pairs[n][0]
            runs.append(mutation.Run(n, sim.Scenario(Path(), str(n), "", []), n, state and Answer(state, 5, "uo_out[0]")))
        plan = mutation.Plan(None, work, [""], 0, deadline, 0)
        return mutation._look(self.ctx, plan, runs, work / "m0", 0, "", Counter(), True)


@pytest.mark.parametrize("strict", [True, False])
def test_neither_order_nor_parts_change_the_verdict(small: Context, monkeypatch: pytest.MonkeyPatch, strict: bool) -> None:
    """All that three scenarios can do, in each order and in one, two and three parts. A rejection always counts, and a
    scenario that has not spoken is never taken for one that has noticed nothing."""
    stubs = Stubs(small, monkeypatch)
    small.options["strict"] = strict
    monkeypatch.setattr(mutation, "_difference", lambda *a: None)
    monkeypatch.setattr(mutation, "_proven_after_reset", lambda *a: True)
    quiet = mutation.PROVEN if strict else mutation.EXCLUDED
    kinds = [(UNKNOWN, Stubs.LATE), (DIFFERS, Stubs.LATE), (UNKNOWN, Stubs.REJECTS), (DIFFERS, Stubs.REJECTS),
             (UNKNOWN, Stubs.CHANGED), (UNKNOWN, Stubs.EQUAL), (SAME, Stubs.EQUAL), (SAME, Stubs.LATE)]  # fmt: skip
    for pairs in itertools.product(kinds, repeat=3):
        does = [what for _, what in pairs]
        if Stubs.REJECTS in does:
            expected = mutation.KILLED
        elif any(what == Stubs.CHANGED or what == Stubs.LATE and state != SAME for state, what in pairs) or set(does) == {Stubs.LATE}:
            expected = mutation.SURVIVED
        else:
            expected = quiet
        for parts in ([[0, 1, 2]], [[0, 2], [1]], [[0], [1], [2]]):
            seen = mutation.Seen.together(stubs.look(list(pairs), part) for part in parts)
            outcome = mutation._conclude(small, None, small.root / "conclude", 0, "", seen)
            assert outcome.state == expected, (pairs, parts, outcome)


def test_a_time_out_does_not_end_the_search_for_a_rejection(small: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    stubs = Stubs(small, monkeypatch)
    seen = stubs.look([(DIFFERS, Stubs.LATE), (UNKNOWN, Stubs.EQUAL), (UNKNOWN, Stubs.REJECTS)], [0, 1, 2])
    assert stubs.ran == [0, 1, 2] and (seen.killed, seen.finished, seen.runs) == ("2", 2, 3) and "0 did not finish" in seen.unjudged


@pytest.mark.parametrize("state", [DIFFERS, SAME])
def test_a_crash_is_an_error_and_not_a_time_out(small: Context, monkeypatch: pytest.MonkeyPatch, state: str) -> None:
    stubs = Stubs(small, monkeypatch)

    def crash(*_: object) -> list[Finding]:
        raise GateError("SIM_CRASH", "the simulator stopped")

    monkeypatch.setattr(sim, "simulate_and_judge", crash)
    with pytest.raises(GateError) as caught:
        stubs.look([(state, Stubs.EQUAL)], [0])
    assert caught.value.code == "SIM_CRASH"


@pytest.mark.parametrize("answer, does, dump, right", [
    (DIFFERS, Stubs.REJECTS, True, True),
    (UNKNOWN, Stubs.REJECTS, True, True),
    (DIFFERS, Stubs.REJECTS, False, True),  # the test failed before it left a waveform
    (SAME, Stubs.REJECTS, False, False),  # but not if no pin has changed: the design has passed this test
    (SAME, Stubs.REJECTS, True, False),
    (SAME, Stubs.CHANGED, True, False),
    (DIFFERS, Stubs.EQUAL, True, False),
])  # fmt: skip
def test_a_rejected_mutant_is_compared_with_the_replay_too(
    small: Context, monkeypatch: pytest.MonkeyPatch, answer: str, does: str, dump: bool, right: bool
) -> None:
    stubs = Stubs(small, monkeypatch, dump)
    if right:
        assert stubs.look([(answer, does)], [0]).killed == "0"
        if dump and answer == DIFFERS:  # rejected as said, but the waveforms part at another time than the replay says
            stubs.before = stubs.before.replace("#5", "#4")
            with pytest.raises(GateError, match="contradicts the replay"):
                stubs.look([(answer, does)], [0])
    else:
        with pytest.raises(GateError) as caught:
            stubs.look([(answer, does)], [0])
        assert caught.value.code == "REPLAY_WRONG"


class Judged:
    """`run` and `run_part` with everything below them replaced, and a clock that only the test moves."""

    def __init__(self, ctx: Context, monkeypatch: pytest.MonkeyPatch, seen: mutation.Seen) -> None:
        self.ctx, self.now, self.log = ctx, 1000.0, []
        self.slow: dict[str, float] = {}  # how long each step takes
        ctx.policy["mutation"].update(timeout_s=100, mutants=2, min_mutants=1)
        self.names = [s.name for s in sim.load_scenarios(ctx, Report())]

        def step(name: str, result: object) -> Callable:
            def work(*args: object, **k: object) -> object:
                self.log.append(name)
                self.now += self.slow.get(name, 0)
                return result(*args) if callable(result) else result

            return work

        def observe(ctx: Context, plan: mutation.Plan, scenarios: list, report: Report) -> list[mutation.Seen]:
            self.scenarios = [s.name for _, s in scenarios]
            return [seen] * len(plan.mutants)

        monkeypatch.setattr(mutation.time, "monotonic", lambda: self.now)
        for name, result in {
            "require_clean_rtl": None, "load_design": None, "_prepare": ["a", "b"], "_check_self": None, "_proven_equal": False,
            "_observe": observe, "_inputs": "0", "_conclude": lambda *a: mutation.Outcome(a[3], a[4], mutation.KILLED, ""),
        }.items():  # fmt: skip
            monkeypatch.setattr(mutation, name, step(name, result))
        ctx.options["jobs"] = 1


def test_a_whole_run_uses_every_scenario(small: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Judged(small, monkeypatch, mutation.Seen(1, True, "x", finished=1))
    assert judged(small)[0] == PASS
    assert fake.scenarios == fake.names and len(fake.names) == 3


@pytest.mark.parametrize("slow, never", [
    ("require_clean_rtl", "_proven_equal"), ("_proven_equal", None), ("_observe", "_conclude"), ("_conclude", None),
])  # fmt: skip
def test_what_is_finished_after_the_limit_is_an_error(small: Context, monkeypatch: pytest.MonkeyPatch, slow: str, never: str | None) -> None:
    """Even if every answer is there. And after the limit no comparison starts."""
    fake = Judged(small, monkeypatch, mutation.Seen(1, True, "x", finished=1))
    assert judged(small)[0] == PASS
    calls = fake.log.count(slow)
    fake.slow, fake.log[:] = {slow: 99.0 / calls}, []
    assert judged(small)[0] == PASS  # just in time
    fake.slow, fake.log[:] = {slow: 101.0 / calls}, []
    assert judged(small)[:2] == (ERROR, ["MUTATION_TIMEOUT"]) and never not in fake.log


@pytest.mark.parametrize("slow", ["require_clean_rtl", "_proven_equal", "_observe", "_inputs"])
def test_a_part_that_is_finished_after_the_limit_is_an_error(small: Context, monkeypatch: pytest.MonkeyPatch, slow: str) -> None:
    fake = Judged(small, monkeypatch, mutation.Seen())
    assert mutation.run_part(small, 1, 3)["scenarios"] == fake.scenarios == fake.names[:1]
    fake.slow = {slow: 101.0}
    with pytest.raises(GateError) as caught:
        mutation.run_part(small, 1, 3)
    assert caught.value.code == "MUTATION_TIMEOUT"


def test_no_simulation_starts_after_the_limit(small: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    stubs = Stubs(small, monkeypatch)
    with pytest.raises(GateError) as caught:
        stubs.look([(UNKNOWN, Stubs.EQUAL)], [0], deadline=0.0)
    assert caught.value.code == "MUTATION_TIMEOUT" and stubs.ran == []


def test_joining_parts_loses_nothing(small: Context, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Each field, from each part, through the files."""
    monkeypatch.setattr(mutation, "_inputs", lambda ctx: "0")
    scenarios = sim.load_scenarios(small, Report())
    full = {"runs": 3, "reached": True, "killed": "k", "changed": "c", "unjudged": "u", "finished": 2, "untested": "t"}
    assert set(full) == {f.name for f in dataclasses.fields(mutation.Seen)}
    plan = mutation.Plan(None, small.root, ["a", "b"], 0, float("inf"), 0)
    for name, value in full.items():
        for where in (1, 2, 3):
            for number in (1, 2, 3):
                seen = [{}, {name: value} if number == where else {}]
                (tmp_path / f"part-{number}.json").write_text(json.dumps({
                    "part": number, "parts": 3, "inputs": "0", "seed": mutation._seed(small), "mutants": plan.mutants,
                    "scenarios": [s.name for _, s in mutation._share(scenarios, number, 3)], "seen": seen,
                }))  # fmt: skip
            joined = mutation._read_parts(small, plan, scenarios, tmp_path, Report())
            assert joined == [mutation.Seen(), mutation.Seen(**{name: value})], (name, where)


def test_all_parts_give_the_verdict_of_the_whole_and_a_gap_gives_none(small: Context, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    whole = judged(small)
    assert whole[0] in (PASS, FAIL) and whole[2]["killed"] + whole[2]["survived"] + whole[2]["excluded_unproven"] == 14
    # Without the replay, every scenario that reaches a mutant runs on Icarus. The verdict must be the same.
    with monkeypatch.context() as patch:
        def refuse(*a: object) -> None:
            raise replay.Unsupported("switched off")

        patch.setattr(replay, "usable", refuse)
        plain = judged(small)
    same = ("killed", "survived", "excluded_unproven", "proven_equal")
    assert plain[:2] == whole[:2] and [plain[2][k] for k in same] == [whole[2][k] for k in same]
    assert plain[2]["replay"] == "not used: switched off" and whole[2]["replay"] == "used"

    folder = tmp_path / "parts"
    folder.mkdir()
    files = [folder / f"part-{n}.json" for n in (1, 2)]
    for n, file in enumerate(files, 1):
        file.write_text(json.dumps(mutation.run_part(small, n, 2)))
    small.options["parts"] = str(folder)
    combined = judged(small)
    assert combined[:2] == whole[:2] and [combined[2][k] for k in same] == [whole[2][k] for k in same] and combined[2]["parts"] == 2

    good = files[1].read_text()
    part = json.loads(good)
    broken = {
        "gone": None,
        "cut short": good[: len(good) // 2],
        "a mutant is missing": json.dumps(part | {"seen": part["seen"][:-1]}),
        "a scenario is missing": json.dumps(part | {"scenarios": []}),
        "another seed": json.dumps(part | {"seed": 2}),
        "another gate or design": json.dumps(part | {"inputs": "0"}),
        "other mutants": json.dumps(part | {"mutants": part["mutants"][::-1]}),
        "the same part twice": files[0].read_text(),
        "a part of three": json.dumps(part | {"parts": 3}),
    }
    plan = mutation._plan(small)
    scenarios = sim.load_scenarios(small, Report())
    for what, text in broken.items():
        files[1].unlink(missing_ok=True) if text is None else files[1].write_text(text)
        with pytest.raises(GateError) as caught:
            mutation._read_parts(small, plan, scenarios, folder, Report())
        assert caught.value.code == "PARTS_INCOMPLETE", what
    files[1].unlink()
    assert judged(small)[:2] == (ERROR, ["PARTS_INCOMPLETE"])


def test_parts_together_are_all_scenarios() -> None:
    names = [sim.Scenario(Path(str(i)), str(i), "", []) for i in range(11)]
    for count in (1, 2, 3, 11, 12):
        shares = [mutation._share(names, n, count) for n in range(1, count + 1)]
        assert sorted((i for share in shares for i, _ in share)) == list(range(11))


@pytest.mark.parametrize("strict, state", [(True, mutation.SURVIVED), (False, mutation.EXCLUDED)])
def test_on_the_finished_chip_only_a_proof_excuses_a_mutant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, strict: bool, state: str) -> None:
    ctx = Context(tmp_path, tmp_path / "out", env.policy(), None, {"strict": strict})
    monkeypatch.setattr(mutation, "_difference", lambda *a: None)
    monkeypatch.setattr(mutation, "_proven_after_reset", lambda *a: False)
    seen = mutation.Seen(reached=True)
    assert mutation._conclude(ctx, None, tmp_path / "m", 0, "", seen).state == state
    monkeypatch.setattr(mutation, "_proven_after_reset", lambda *a: True)
    assert mutation._conclude(ctx, None, tmp_path / "m", 0, "", seen).state == (mutation.PROVEN if strict else state)
    # What a scenario said goes first, and a simulation that took too long is never a kill.
    assert mutation._conclude(ctx, None, tmp_path / "m", 0, "", mutation.Seen(changed="s")).state == mutation.SURVIVED
    assert mutation._conclude(ctx, None, tmp_path / "m", 0, "", mutation.Seen(unjudged="late")).state == mutation.SURVIVED


def test_the_command_takes_parts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    given: list = []
    monkeypatch.setattr(env, "STATE", tmp_path)
    monkeypatch.setattr(cli, "_judge", lambda names, root, out, package, options: given.append(options) or 0)

    def part(ctx: Context, number: int, count: int) -> dict:
        given.append((number, count, ctx.options))
        if number == 2:
            raise GateError("MUTATION_TIMEOUT", "too long")
        return {"scenarios": [], "mutants": [], "metrics": {}}

    monkeypatch.setattr(mutation, "run_part", part)
    assert cli.main(["mutate", "--design", "--seed", "7", "--jobs", "2"]) == 0
    assert given.pop() == {"seed": 7, "strict": True, "jobs": 2}
    assert cli.main(["mutate", "--design", "--part", "1/3"]) == 0 and "No verdict yet" in capsys.readouterr().out
    assert given.pop()[:2] == (1, 3) and (tmp_path / "mutate/part-1.json").is_file()
    (tmp_path / "mutate/part-2.json").write_text("an old one")
    assert cli.main(["mutate", "--design", "--part", "2/3"]) == 2 and not (tmp_path / "mutate/part-2.json").exists()
    assert cli.main(["mutate", "--design", "--parts", str(tmp_path / "nowhere")]) == 2
    for wrong in ("0/3", "4/3", "3", "a/b"):
        with pytest.raises(SystemExit):
            cli.main(["mutate", "--part", wrong])
