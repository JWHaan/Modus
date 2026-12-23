// The whole chip: its reset, its pins at rest, and the wires between the core and the two SRAM macros. test_top.py judges the output.
// The wires are tested by force: the ports of u_core get values, and the ports of the macros are read. ARCH fixes these instance names.
`timescale 1ns/1ns
`default_nettype none
module top_bench;
  reg clk = 0, rst_n = 0;
  reg [7:0] ui_in = 8'h1f, uio_in = 8'h00;  // ui[6:4] = 001: HCS_N high, HSCK low
  reg ena = 1;
  wire [7:0] uo_out, uio_out, uio_oe;
  tt_um_jwhaan_modus dut (.ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe), .ena(ena), .clk(clk), .rst_n(rst_n));

  reg [31:0] noise = 32'h1357_9bdf;
  task stir;
    begin noise = noise ^ (noise << 13); noise = noise ^ (noise >> 17); noise = noise ^ (noise << 5); end
  endtask
  task edges(input integer n); repeat (n) begin #4 clk = 0; #5 clk = 1; #1; end endtask  // ends 1 after a rising edge
  task show_reset(input integer number); $display("R %0d %b", number, dut.u_core.rst_n); endtask

  integer i;
  reg en, we;
  reg [7:0] addr;
  reg [15:0] data, back;
`define MACRO(LETTER, M) \
    begin \
      $display("%s %b %b %h %h %h | %b %b %b %h %h %h %b %b %b", LETTER, en, we, addr, data, back, \
        M.A_MEN, M.A_WEN, M.A_REN, M.A_ADDR, M.A_DIN, M.A_BM, M.A_DLY, M.A_CLK === clk, \
        {M.A_BIST_CLK, M.A_BIST_EN, M.A_BIST_MEN, M.A_BIST_WEN, M.A_BIST_REN, M.A_BIST_ADDR, M.A_BIST_DIN, M.A_BIST_BM} === 45'd0); \
    end
  initial begin
    // 1. The synchroniser: the pad rises between two edges. The next edge ends cycle m of ARCH section 3.
    edges(4);
    show_reset(0);
    rst_n = 1; #1 show_reset(1);
    #3 clk = 0; #5 clk = 1; #0 ; #1 show_reset(2);       // cycle m + 1
    edges(1); show_reset(3);                             // cycle m + 2 = cycle 0
    edges(3); show_reset(4);
    // 2. The pad falls between two edges: the reset comes at once, without a clock, also from a pulse that no edge sees.
    rst_n = 0; #1 show_reset(5); #1 rst_n = 1; #1 show_reset(6);
    #1 clk = 0; #5 clk = 1; #1 show_reset(7);
    edges(1); show_reset(8);
    // 3. Pins at rest, whatever comes in on the pins that are not the host link.
    for (i = 0; i < 300; i = i + 1) begin
      stir;
      ui_in = {noise[7], 3'b001, noise[3:0]}; uio_in = noise[15:8]; ena = noise[16];
      #1 $display("P %b %b %b", uo_out, uio_out, uio_oe);
      edges(1);
      $display("P %b %b %b", uo_out, uio_out, uio_oe);
    end
    // 4. The wires to the macros, with both levels of clk. Different values for the two memories.
    for (i = 0; i < 64; i = i + 1) begin
      #4 clk = i[2];
      stir; en = i[0]; we = i[1]; addr = noise[7:0]; data = noise[23:8]; back = noise[31:16];
      force dut.u_core.pmem_en = en; force dut.u_core.pmem_we = we; force dut.u_core.pmem_addr = addr; force dut.u_core.pmem_wdata = data;
      force dut.u_core.dmem_en = ~en; force dut.u_core.dmem_we = ~we; force dut.u_core.dmem_addr = ~addr; force dut.u_core.dmem_wdata = ~data;
      force dut.u_pmem.A_DOUT = back; force dut.u_dmem.A_DOUT = ~back;
      #1 `MACRO("M", dut.u_pmem)
      $display("B %h %h", back, dut.u_core.pmem_rdata);
      en = ~en; we = ~we; addr = ~addr; data = ~data; back = ~back;
      `MACRO("M", dut.u_dmem)
      $display("B %h %h", back, dut.u_core.dmem_rdata);
    end
    $display("END");
    $finish;
  end
endmodule
`default_nettype wire
