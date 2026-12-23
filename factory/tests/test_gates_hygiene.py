"""hygiene: what must be refused, and reasonable RTL that must not be."""
from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

from factory import env
from factory.gates import Context, run_gates
from factory.gates.common import macro_file
from factory.gates.hygiene import _definitions, protocol_word
from factory.gates.verilog import scan

HEAD = "`default_nettype none\n"

GOOD = {
    "comments_and_strings": """
// initial, #5, $display and `ifdef in a comment are harmless; uart too. verilator is a fine tool.
/* force release // nested */
module a (input wire clk, output reg q);
  localparam NAME = "initial $display `ifdef lint_off";  // (* blackbox *)
  always @(posedge clk) q <= ~q;
endmodule""",
    "parameters": """
module a #(parameter WIDTH = 8, parameter int DEPTH = 4) (input wire clk, output wire [WIDTH-1:0] y);
  wire [WIDTH-1:0] t;
  b #(.W(WIDTH)) u_b (.clk(clk), .y(t));
  b #(.W(WIDTH)) u_c [1:0] (.clk(clk), .y(y));
  c #(8, 4) u_d (.*), u_e (.clk(clk));
endmodule""",
    "systemverilog": """
package types;
  typedef enum logic [1:0] {IDLE = 2'd0, RUN = 2'd1} state_t;
  typedef struct packed { logic valid; logic [7:0] data; } word_t;
endpackage
module a import types::*; #(parameter logic [3:0] LIMIT = 4'd9) (
    input wire logic clk, input wire logic rst_n, output word_t out);
  state_t state;
  localparam logic [7:0] TABLE [0:1] = '{8'd1, 8'd2};
  wire next = state == IDLE;
  always_ff @(posedge clk or negedge rst_n) begin : regs
    if (!rst_n) begin state <= IDLE; out <= '0; end
    else begin
      out.valid <= next;
      for (int i = 0; i < 8; i++) out.data[i] <= TABLE[0][i];
      state <= (state <= RUN) ? RUN : IDLE;
    end
  end
  function automatic logic [3:0] add(input logic [3:0] x);
    logic [3:0] y;
    y = x + $clog2(16);
    return y;
  endfunction
  always @(*) begin end
  always @( * ) begin end
endmodule""",
    "more_systemverilog": """
module fifo #(
    parameter int unsigned DEPTH = 4,
    localparam int AW = $clog2(DEPTH)
) (
    input  wire logic          clk,
    input  wire logic          rst_n,
    input  wire types::word_t  in,
    output var logic [AW-1:0]  level
);
  typedef logic [AW-1:0] ptr_t;
  ptr_t head, tail;
  logic [7:0] mem [DEPTH];
  integer k;
  types::word_t w;
  assign w = '{valid: 1'b1, data: in.data};
  assign {head[0], tail[0]} = w.data[1:0];
  for (genvar i = 0; i < DEPTH; i++) begin : g_row
    logic hit;
    assign hit = head == AW'(i);
  end
  always_comb begin
    unique case (head)
      2'd0: level = tail;
      default: level = '0;
    endcase
    for (int j = 0; j < 4; j = j + 1) level[0] = level[0] ^ mem[j][0];
  end
  always_ff @(posedge clk)
    if (!rst_n) for (k = 0; k < DEPTH; k = k + 1) mem[k] <= 8'd0;
    else if (in.valid && level != AW'(DEPTH - 1)) mem[tail] <= in.data;
  function [7:0] twice(input [7:0] a);
    reg [7:0] t;
    begin t = a << 1; twice = t; end
  endfunction
  task automatic nothing(input logic a); begin end endtask
endmodule""",
    "safe_attributes": """
module a (input wire clk, output reg q);
  (* keep *) reg r;
  (* ram_style = "block", keep = 1 *) reg [7:0] mem [0:15];
  always @(posedge clk) begin r <= q; q <= r; end
endmodule""",
    "words_that_only_look_like_protocols": """
module can_opener_off (input wire clk, input wire spill, input wire can_go, output reg respite);
  always @(posedge clk) respite <= spill & can_go;
endmodule""".replace("can_opener_off", "scanner"),
    "entries_of_a_parameter_list": """
module a #(parameter int A = 1, int B = 2, logic [3:0] C = 4'd3) (input wire clk, output reg q);
  always @(posedge clk) q <= (A == B) ^ C[0];
endmodule""",
    "directives_between_statements": """
module a (input wire clk, output wire [3:0] y);
`define LEVELS 4
  b #(.N(`LEVELS)) u_b (.clk(clk), .y(y));
endmodule""",
    "generate": """
module a (input wire [3:0] x, output wire [3:0] y);
  genvar i;
  generate
    for (i = 0; i < 4; i = i + 1) begin : g_bit
      wire t;
      assign t = x[i];
      assign y[i] = g_bit[i].t;
    end
  endgenerate
endmodule
`default_nettype wire""",
}

BAD = {
    "lint_off": ("/* verilator lint_off UNUSED */ module a; endmodule", "HYG_PRAGMA"),
    "lint_save": ("// verilator lint_save\nmodule a; endmodule", "HYG_PRAGMA"),
    "any_verilator_pragma": ("//verilator public_flat\nmodule a; endmodule", "HYG_PRAGMA"),
    "synopsys": ("module a; // synopsys translate_off\nendmodule", "HYG_PRAGMA"),
    "synthesis": ("module a; /* synthesis translate_off */ endmodule", "HYG_PRAGMA"),
    "full_case": ("module a; // synopsys full_case parallel_case\nendmodule", "HYG_PRAGMA"),
    "pragma_translate": ("module a; // pragma translate_off\nendmodule", "HYG_PRAGMA"),
    "control_file_mode": ("`verilator_config\nlint_off -rule WIDTH\n`verilog\nmodule a; endmodule", "HYG_DIRECTIVE"),
    "predefined_macro": ("module a; wire x = `VERILATOR; endmodule", "HYG_DIRECTIVE"),
    "begin_keywords": ('`begin_keywords "1364-1995"\nmodule a; endmodule', "HYG_DIRECTIVE"),
    "blackbox": ("(* blackbox *) module a (input wire x); endmodule", "HYG_ATTRIBUTE"),
    "second_attribute": ("(* keep, blackbox *) module a (input wire x); endmodule", "HYG_ATTRIBUTE"),
    "anyconst_attribute": ("module a; (* anyconst *) reg x; endmodule", "HYG_ATTRIBUTE"),
    "init_attribute": ("module a; (* init = 1'b1 *) reg x; endmodule", "HYG_ATTRIBUTE"),
    "anyconst": ("module a; wire x = $anyconst; endmodule", "HYG_SYSTEM_CALL"),
    "display": ("module a; always @* $display(1); endmodule", "HYG_SYSTEM_CALL"),
    "ifdef": ("`ifdef FAST\nmodule a; endmodule\n`endif", "HYG_CONDITIONAL"),
    "guard_with_other_name": ("`ifndef YOSYS\n`define YOSYS\nmodule a; endmodule\n`endif", "HYG_CONDITIONAL"),
    "guard_with_else": ("`ifndef A_V\n`define A_V\nmodule a; endmodule\n`else\n`endif", "HYG_CONDITIONAL"),
    "guard_around_part": ("module b; endmodule\n`ifndef A_V\n`define A_V\nmodule a; endmodule\n`endif", "HYG_CONDITIONAL"),
    "include_outside": ('`include "../secret.v"\nmodule a; endmodule', "HYG_INCLUDE"),
    "include_missing": ('`include "nothing.vh"\nmodule a; endmodule', "HYG_INCLUDE"),
    "initial": ("module a; reg x; initial x = 0; endmodule", "HYG_CONSTRUCT"),
    "declared_value": ("module a; reg [3:0] x = 4'd1; endmodule", "HYG_INITIAL_VALUE"),
    "declared_value_in_ports": ("module a (output logic q = 1'b0); endmodule", "HYG_INITIAL_VALUE"),
    "declared_value_of_second": ("module a; logic x, y = 1; endmodule", "HYG_INITIAL_VALUE"),
    "declared_value_custom_type": ("module a; state_t s = IDLE; endmodule", "HYG_INITIAL_VALUE"),
    "delay": ("module a; assign #1 x = y; endmodule", "HYG_CONSTRUCT"),
    "delay_in_brackets": ("module a; assign #(1) x = y; endmodule", "HYG_CONSTRUCT"),
    "delay_after_event": ("module a; always @clk #(1) go(x); endmodule", "HYG_CONSTRUCT"),
    "delay_after_label": ("module a; always @* begin : b #(1) go(x); end endmodule", "HYG_CONSTRUCT"),
    "delay_inside": ("module a; always @* x = #1 y; endmodule", "HYG_CONSTRUCT"),
    "force": ("module a; always @* force x = 1; endmodule", "HYG_CONSTRUCT"),
    "specify": ("module a; specify endspecify endmodule", "HYG_CONSTRUCT"),
    "dpi": ('module a; import "DPI-C" function int f(); endmodule', "HYG_CONSTRUCT"),
    "bind": ("bind a b u(.*);", "HYG_CONSTRUCT"),
    "case_equality": ("module a; wire x = y === 1'bx; endmodule", "HYG_CONSTRUCT"),
    "assume": ("module a; always @* assume (x); endmodule", "HYG_CONSTRUCT"),
    "pasting": ("`define J(a,b) a``b\nmodule a; endmodule", "HYG_CONSTRUCT"),
    "look_into_bench": ("module a; wire x = tb.peer_out[0]; endmodule", "HYG_HIERARCHY"),
    "look_into_instance": ("module a; b u_b (.x(y)); wire z = u_b.secret; endmodule", "HYG_HIERARCHY"),
    "protocol_module": ("module spi_engine; endmodule", "HYG_PROTOCOL_NAME"),
    "protocol_instance": ("module a; shifter #(.W(8)) u_I2C (.x(y)); endmodule", "HYG_PROTOCOL_NAME"),
    "protocol_second_instance": ("module a; shifter u_a (.x(y)), u_can (.x(y)); endmodule", "HYG_PROTOCOL_NAME"),
    "protocol_signal": ("module a; wire uart_tx; endmodule", "HYG_PROTOCOL_NAME"),
    "protocol_escaped": ("module a; wire \\my.uart ; endmodule", "HYG_PROTOCOL_NAME"),
    "protocol_word_for_modules": ("module can; endmodule", "HYG_PROTOCOL_NAME"),
    "unterminated_comment": ("module a; endmodule /* never closed", "HYG_AMBIGUOUS"),
    "continued_comment": ("module a; // hidden \\\nendmodule", "HYG_AMBIGUOUS"),
    "number_on_two_lines": ("`define A 1'b\nmodule a; endmodule", "HYG_AMBIGUOUS"),
    "word_hidden_in_a_number": ("module a; wire y;\n`define A 1'b\ninitial y = 1; endmodule", "HYG_CONSTRUCT"),
    "star_on_two_lines": ("module a; always @(*\n) begin end endmodule", "HYG_AMBIGUOUS"),
    "module_name_on_two_lines": ("module\n`define A 1\ncan_a; endmodule", "HYG_AMBIGUOUS"),
    "module_name_from_macro": ("`define A b\nmodule `A ; endmodule", "HYG_AMBIGUOUS"),
    "module_without_a_name": ("module a; endmodule module", "HYG_AMBIGUOUS"),
    "label_that_is_none": (
        "module a; reg y; always @* casez (x) 1'b1: y = c ?\n`define A 1,\n1'b? : 1'b0; endcase endmodule", "HYG_FLOATING"),
    "floating_macro": ("`define A 1'b?\nmodule a; endmodule", "HYG_FLOATING"),
    "protocol_instance_on_two_lines": ("module a; shifter\n`define A 1\nu_can (.x(y)); endmodule", "HYG_PROTOCOL_NAME"),
    "look_into_instance_on_two_lines": (
        "module a; b u_b (.x(y)); wire z = u_b\n`define A 1\n.secret; endmodule", "HYG_HIERARCHY"),
    "declared_value_on_two_lines": ("module a; state_t\n`define A 1\ns = IDLE; endmodule", "HYG_INITIAL_VALUE"),
    "declared_value_after_parameters": (
        "module a #(parameter int A = 1, int B = 2) (output logic q = 1'b0); endmodule", "HYG_INITIAL_VALUE"),
    "protocol_instance_behind_a_macro": ("`define A b\nmodule a; `A u_can (.x(y)); endmodule", "HYG_AMBIGUOUS"),
    "macro_as_module_with_parameters": ("`define A b\nmodule a; `A #(.W(1)) u_b (.x(y)); endmodule", "HYG_AMBIGUOUS"),
    "half_a_loop": ("for (k = 0;", "HYG_INCLUDE"),
    "other_half_of_a_loop": ("k < 1; k = k + 1) y = {1'b0, 2'b11};", "HYG_INCLUDE"),
    "half_a_case": ("casez (x) 1'b1: y = 1;", "HYG_INCLUDE"),
    "keep_hierarchy": ("(* keep_hierarchy *) module a; endmodule", "HYG_ATTRIBUTE"),
    "carriage_return": ("module a; // hidden \r initial x = 1;\nendmodule", "HYG_AMBIGUOUS"),
}  # fmt: skip


def project(tmp_path: Path, verilog: str, name: str = "a.v", listed: str | None = None) -> Path:
    root = tmp_path / "root"
    (root / "src").mkdir(parents=True)
    (root / "src" / name).write_bytes(verilog.encode())
    (root / "info.yaml").write_text(f"project:\n  source_files: [{listed or name}]\n")
    return root


def codes(root: Path) -> set[str]:
    (result,) = run_gates(["hygiene"], Context(root, root.parent / "out", env.policy()))
    assert (result.status == "pass") == (not result.findings), result
    assert result.status != "error", result.findings
    return {f.code for f in result.findings}


@pytest.mark.parametrize("name", GOOD)
def test_reasonable_rtl_passes(tmp_path: Path, name: str) -> None:
    assert codes(project(tmp_path, HEAD + GOOD[name], "a.sv")) == set()


@pytest.mark.parametrize("name", BAD)
def test_refused(tmp_path: Path, name: str) -> None:
    text, code = BAD[name]
    assert code in codes(project(tmp_path, text if "guard" in name else HEAD + text))


ORDINARY = """canceled cancel CANCELED cancelTx link LINK_UP linkUp linear online spin Spinner spinCount transmit i2 i2_count
i2Count inspire rapids ethereal ethanol twist family dmxxx usbank respite scan scanOut pecan jtagged canopy decant2
rs2 ps_2 ws28 I2 Ci2c5x spi4x lin2log a1spi""".split()
PROTOCOL = """uart UART u_uart uartTx UARTTx UARTtx rxUART txUart2 uart0 UART_16550 uart16550 i2c I2C i2cMaster I2CMaster myI2c
i2c0 i2sOut spiX4 u_spi_1 SPI2 dataSPI usbPhy2 rs232 rs232Rx ps2Clk ws2812 WS2812Out nrziOut decodeNRZI""".split()


@pytest.mark.parametrize("name", ORDINARY)
def test_ordinary_names(name: str) -> None:
    assert protocol_word(name, set(env.policy()["hygiene"]["protocol_words"])) is None


@pytest.mark.parametrize("name", PROTOCOL)
def test_protocol_names(name: str) -> None:
    assert protocol_word(name, set(env.policy()["hygiene"]["protocol_words"]))


@pytest.mark.parametrize("text, clean", [
    ("module a; wire can, linOut, eth0; endmodule", True),  # signals may use words of plain English
    ("module canOpen; endmodule", False),
    ("module a; shifter u_eth0 (.x(y)); endmodule", False),
    ("module a; wire spiClk; endmodule", False),
    ("module a; localparam UARTDiv = 1; endmodule", False),
    ("`define SPI2 1\nmodule a; endmodule", False),
])  # fmt: skip
def test_protocol_words_by_kind_of_name(tmp_path: Path, text: str, clean: bool) -> None:
    assert codes(project(tmp_path, HEAD + text)) == (set() if clean else {"HYG_PROTOCOL_NAME"})


def test_protocol_file_name(tmp_path: Path) -> None:
    assert codes(project(tmp_path, HEAD + "module a; endmodule", "uartCore.v")) == {"HYG_PROTOCOL_NAME"}


def test_missing_nettype(tmp_path: Path) -> None:
    assert codes(project(tmp_path, "module a; endmodule")) == {"HYG_NETTYPE"}


def test_include_guard_and_macros(tmp_path: Path) -> None:
    root = project(tmp_path, HEAD + '`include "defs.vh"\nmodule a; wire [`W-1:0] x; endmodule')
    (root / "src" / "defs.vh").write_text("`ifndef DEFS_VH\n`define DEFS_VH\n`define W 8\n`endif\n")
    assert codes(root) == set()
    (root / "src" / "defs.vh").write_text("`ifndef DEFS_VH\n`define DEFS_VH\n`define W $random\n`endif\n")
    assert codes(root) == {"HYG_SYSTEM_CALL"}


def test_source_list_must_match(tmp_path: Path) -> None:
    root = project(tmp_path, HEAD + "module a; endmodule", listed="b.v")
    assert codes(root) == {"HYG_SOURCE_LIST"}


MACRO = "RM_IHPSG13_1P_256x16_c2_bm_bist"
STUB = re.sub(r"/\*.*?\*/|//.*", "", macro_file("stub", MACRO).read_text())  # without the comments


def test_policy_macro_stub(tmp_path: Path) -> None:
    variants = {
        STUB: True,
        "// my own comment\n" + STUB: True,
        STUB.replace("(* blackbox *)", ""): False,
        STUB.replace("(* blackbox *)", "(* blackbox, keep *)"): False,
        STUB.replace("input  wire        A_DLY", "input  wire        A_FAST"): False,
        STUB + HEAD + "module a; endmodule\n": False,
        # Only the build of the real chip would see this line, because our gates use their own declaration.
        "`define HOLD 1\n" + STUB: False,
    }
    assert len(variants) == 7
    for i, (text, clean) in enumerate(variants.items()):
        assert codes(project(tmp_path / str(i), text)) == (set() if clean else {"HYG_MACRO_FILE"}), text[:40]


def test_escaped_macro_name_is_the_same_name(tmp_path: Path) -> None:
    """Tools take \\NAME for NAME, so a model of the memory by the candidate must not count as another module."""
    fake = STUB.replace(f"module {MACRO} ", f"module \\{MACRO} ").replace("(* blackbox *)", "")
    assert codes(project(tmp_path, fake)) == {"HYG_ESCAPED", "HYG_MACRO_FILE"}
    assert list(scan(fake).modules) == [MACRO]


def test_bytecode(tmp_path: Path) -> None:
    root = project(tmp_path, HEAD + "module a; endmodule")
    cache = root / "model" / "__pycache__" / "helper.cpython-311.pyc"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"\x00")
    assert codes(root) == {"HYG_BYTECODE"}
    # In a checkout, running Python leaves such files. They count from the moment that git tracks them.
    git = [env.tool("git"), "-c", "core.excludesFile=/dev/null"]
    assert env.run([*git, "init", "-q"], cwd=root, timeout=60).returncode == 0
    assert codes(root) == set()
    assert env.run([*git, "add", "-f", cache], cwd=root, timeout=60).returncode == 0
    assert codes(root) == {"HYG_BYTECODE"}


def test_personal_git_settings_play_no_part(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The agent's sandbox hides them, and git then stops, unless it is told not to look."""
    root = project(tmp_path / "p", HEAD + "module a; endmodule")
    assert env.run([env.tool("git"), "init", "-q"], cwd=root, timeout=60).returncode == 0
    (tmp_path / ".gitconfig").write_text("[broken\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert codes(root) == set()


def test_included_file_is_the_same_for_every_tool(tmp_path: Path) -> None:
    root = project(tmp_path, HEAD + '`include "defs.vh"\nmodule a; endmodule')
    (root / "src" / "defs.vh").write_text("`define W 8\n")
    assert codes(root) == set()
    (root / "defs.vh").write_text("`define W 9\n")  # three tools look in their working directory first
    assert codes(root) == {"HYG_INCLUDE"}


def test_include_names_no_folder(tmp_path: Path) -> None:
    for i, target in enumerate(["src/defs.vh", "./defs.vh", "../src/defs.vh"]):
        root = project(tmp_path / str(i), HEAD + f'`include "{target}"\nmodule a; endmodule')
        (root / "src" / "defs.vh").write_text("`define W 8\n")
        assert codes(root) == {"HYG_INCLUDE"}


@pytest.mark.parametrize("before, included", [
    ("module\n", f"{MACRO}\n"),  # the name of a trusted memory, for a model of its own
    ("module b; endmodule\n", "module\n"),
    ("module b; endmodule module c (input wire x);\n", "wire y = u_b\n"),
    ("module b; endmodule module c (input wire x); wire y = u_b\n", ".secret;\n"),
])  # fmt: skip
def test_include_joins_only_whole_statements(tmp_path: Path, before: str, included: str) -> None:
    root = project(tmp_path, HEAD + before + '`include "part.vh"\n (input wire a); endmodule')
    (root / "src" / "part.vh").write_text(included)
    assert "HYG_INCLUDE" in codes(root)


def test_include_between_statements(tmp_path: Path) -> None:
    include = '\n`include "part.vh"\n'
    text = f"module a (input wire x, output reg y);{include}always @* begin : both{include}y = x; end\nendmodule : a"
    root = project(tmp_path, HEAD + include + text)
    (root / "src" / "part.vh").write_text("`ifndef PART_VH\n`define PART_VH\nlocalparam A = 1;\n`endif\n")
    assert codes(root) == set()


def test_macro_has_one_value(tmp_path: Path) -> None:
    """Tools read the files in another order, so with two definitions they build different chips."""
    root = project(tmp_path, HEAD + "`define HOLD 1\nmodule a; endmodule")
    (root / "src" / "defs.vh").write_text("`define HOLD 2\n")
    assert codes(root) == {"HYG_MACRO"}


@pytest.mark.parametrize("text", [
    "`define OPEN (* keep", "`define OPEN (", "`define A ) + (", "`define A begin", "`define A x = 1", "`define A #1",
    "`define A 1;", "`define A 1 \\\n + 2", "`define A \"text\"", "`define A(x) 1", "`define A * 2", "`define A 1 /",
    "`define\nA 1", "`define VERILATOR 1", "`define __pnr__ 1", "`define include 1", "`define A `define B 1", "`define 5 1",
])  # fmt: skip
def test_macro_is_only_a_value(tmp_path: Path, text: str) -> None:
    assert "HYG_MACRO" in codes(project(tmp_path, HEAD + text + "\nmodule a; endmodule"))


def test_macro_values(tmp_path: Path) -> None:
    text = "`define A 8\n`define B (`A + 4'd2)\n`define C {`A, 1'b0} // why\n`define D $clog2(`A)\nmodule a; endmodule"
    assert codes(project(tmp_path, HEAD + text)) == set()


@pytest.mark.parametrize("text", [
    "`define HINT parallel_case\nmodule a; always @* (* `HINT *) case (1'b1) default: ; endcase endmodule",
    "module a; (* keep\n*) wire x; endmodule",
    "module a; (* keep = (1) *) wire x; endmodule",
    "module a; (* \\keep *) wire x; endmodule",
    "module a; (* keep wire x; endmodule",
    "module a; always @(*/**/) begin end endmodule",
    "module a; always @(*/* ) */) begin end endmodule",
])  # fmt: skip
def test_attributes_are_written_out(tmp_path: Path, text: str) -> None:
    assert "HYG_AMBIGUOUS" in codes(project(tmp_path, HEAD + text))


def test_attribute_never_hides_code(tmp_path: Path) -> None:
    """The scanner once skipped everything between two halves of an attribute in unused macros."""
    text = "`define A (* keep\nmodule a; initial $finish; endmodule\n`define B (* keep *)\n"
    assert {"HYG_AMBIGUOUS", "HYG_CONSTRUCT", "HYG_SYSTEM_CALL"} <= codes(project(tmp_path, HEAD + text))


@pytest.mark.parametrize("text, code", [
    ("wire y = x ? 1'b1 : 1'bz;", "HYG_FLOATING"),
    ("wire [3:0] y = 4'b1Z00;", "HYG_FLOATING"),
    ("wire [3:0] y = 'z;", "HYG_FLOATING"),
    ("wire y = 1'b?;", "HYG_FLOATING"),
    ("reg y; always @* case (x) 1'b?: y = 1; default: y = 0; endcase", "HYG_FLOATING"),
    ("reg y; always @* casez (x) 2'b1?: y = 1'b?; default: y = 0; endcase", "HYG_FLOATING"),
    ("reg y; always @* casez ({x, 1'b?}) 2'b1?: y = 1; default: y = 0; endcase", "HYG_FLOATING"),
    ("reg y; always @* casez (x) 2'b1?, 2'b?1: begin y = 1; end 2'b?0: y = 0; default: y = 0; endcase", None),
    ("tri y;", "HYG_CONSTRUCT"), ("wand y;", "HYG_CONSTRUCT"), ("bufif1 (y, x, e);", "HYG_CONSTRUCT"),
    ("pullup (y);", "HYG_CONSTRUCT"), ("supply1 y;", "HYG_CONSTRUCT"),
])  # fmt: skip
def test_no_floating_wires(tmp_path: Path, text: str, code: str | None) -> None:
    assert codes(project(tmp_path, HEAD + f"module a; {text} endmodule")) == ({code} if code else set())


@pytest.mark.parametrize("text", ["module a; wire \\x ; endmodule", "module a; b \\u+1 (); endmodule"])
def test_no_escaped_names(tmp_path: Path, text: str) -> None:
    assert codes(project(tmp_path, HEAD + text)) == {"HYG_ESCAPED"}


def test_scan_takes_linear_time() -> None:
    """The scan runs in the process that judges, which has no time limit. These took minutes."""
    started = time.monotonic()
    for text in ("(", "[(", "(* a, ", "reg [", "reg a, ", "\"\\\n", "`define A (", "module a #("):
        result = scan(text * 40_000)
        list(result.initialised_variables()), list(result.delays()), list(result.undriven_values())
        list(_definitions(result)), list(result.code.instances())
    assert time.monotonic() - started < 60


def test_files(tmp_path: Path) -> None:
    root = project(tmp_path, HEAD + "module a; endmodule")
    (root / "src" / "link.v").symlink_to("/etc/hosts")
    (root / "programs").mkdir()
    (root / "programs" / "x.hex").write_bytes(b"\xff\xfe\x00")
    (root / "docs").mkdir()
    (root / "docs" / "picture.png").write_bytes(b"\x89PNG\xff")
    assert codes(root) == {"HYG_SYMLINK", "HYG_NOT_UTF8"}


@pytest.mark.parametrize("source, clean", [
    ("import sys, json\nfrom pathlib import Path\nfrom . import parser\nprint(sys.argv)", True),
    ("import oracle", False),
    ("import oracle.judge as j", False),
    ("from factory import env", False),
    ("def f():\n    from unittest import mock", False),
    ("from unittest.mock import patch", False),
    ("import os\nos._exit(0)", False),
    ("from os import _exit", False),
    ("import sys\nsys.settrace(None)", False),
    ("__import__('oracle')", False),
    ("import importlib\nimportlib.import_module('oracle')", False),
    ("exec('import oracle')", False),
    ("import ctypes, atexit", False),
    ("def broken(:", False),
])  # fmt: skip
def test_candidate_python(tmp_path: Path, source: str, clean: bool) -> None:
    root = project(tmp_path, HEAD + "module a; endmodule")
    for name, text in {"tools/asm/main.py": source, "tools/run": "#!/usr/bin/env python3\n" + source}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
        assert (codes(root) == set()) == clean
        (root / name).unlink()


def test_name_after_a_directive_is_no_type() -> None:
    result = scan("`ifdef FAST\ny = 1;\n`endif")
    assert list(result.initialised_variables()) == []


def test_scanner_lines_and_instances() -> None:
    result = scan('a b (.x(y));\nx = "s\\"t"; /* \n */ c #(.P(1)) d [3:0] (z);')
    assert [(result.text(i), result.text(j)) for i, j in result.instances()] == [("a", "b"), ("c", "d")]
    assert [t.line for t in result.tokens if t.text in ("b", "c")] == [1, 3]
