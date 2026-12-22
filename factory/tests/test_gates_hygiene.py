"""hygiene: what must be refused, and reasonable RTL that must not be."""
from __future__ import annotations

from pathlib import Path

import pytest

from factory import env
from factory.gates import Context, run_gates
from factory.gates.hygiene import protocol_word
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


def test_policy_macro_stub(tmp_path: Path) -> None:
    macro = "RM_IHPSG13_1P_256x16_c2_bm_bist"
    stub = f"(* blackbox *)\nmodule {macro} (input wire A_CLK); endmodule\n"
    assert codes(project(tmp_path / "1", HEAD + stub)) == set()
    assert codes(project(tmp_path / "2", HEAD + stub.replace("(* blackbox *)", ""))) == {"HYG_MACRO_FILE"}
    assert codes(project(tmp_path / "3", HEAD + stub + "module a; endmodule")) == {"HYG_MACRO_FILE"}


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
