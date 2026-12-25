// The whole chip with programs in its program memory. There is no host link before W7, so `run` and `entry` of u_core are forced; all else is the
// chip's own: the core, the pin layer and the wires between them. ARCH fixes the names u_core and u_pmem. It judges nothing: w6_rtl.py does.
// Cycle 0 is the first one with rst_n = 1 at u_core. Inputs change at 1, everything is read at 8, the clock rises at 10.
`timescale 1ns/1ns
`default_nettype none
module chip_bench;
  reg clk = 0, rst_n = 0;
  reg [7:0] ui = 8'hff, uio = 8'hff;
  wire [7:0] uo_out, uio_out, uio_oe;
  wire [7:0] pads = (uio_out & uio_oe) | (uio & ~uio_oe);
  tt_um_jwhaan_modus dut (.ui_in(ui), .uo_out(uo_out), .uio_in(pads), .uio_out(uio_out), .uio_oe(uio_oe), .ena(1'b1), .clk(clk), .rst_n(rst_n));
  reg [8*512-1:0] name;
  integer pins, log, got, next, cycles, from, c, i;
  reg [7:0] next_ui, next_uio;
  reg [3:0] run_mask;
  initial begin
    if (!$value$plusargs("cycles=%d", cycles)) $finish;
    if (!$value$plusargs("from=%d", from)) $finish;   // the log begins in this cycle
    if (!$value$plusargs("mask=%h", run_mask)) $finish;
    if (!$value$plusargs("log=%s", name)) $finish;
    log = $fopen(name, "w");
    if (!$value$plusargs("pins=%s", name)) $finish;
    pins = $fopen(name, "r");
    if (!$value$plusargs("prog=%s", name)) $finish;
    got = $fscanf(pins, "%d %h %h\n", next, next_ui, next_uio);
    force dut.u_core.run = 4'd0;
    force dut.u_core.entry = 32'hc0804000;
    repeat (3) begin #5 clk = 0; #5 clk = 1; end
    $readmemh(name, dut.u_pmem.memory);  // in reset, after clock edges: before the first one the registers of a host link are unknown, and so is its write to the memory
    #1 rst_n = 1;
    #4 clk = 0; #5 clk = 1; #5 clk = 0; #5 clk = 1;
    for (c = 0; c < cycles; c = c + 1) begin
      #1 if (c == 1) force dut.u_core.run = run_mask;
      if (got == 3 && next == c) begin ui = next_ui; uio = next_uio; got = $fscanf(pins, "%d %h %h\n", next, next_ui, next_uio); end
      #4 clk = 0;
      #3 if (c >= from) $fwrite(log, "%0d %b %b %b %b %b %b %b %b %h %h %b %h\n", c, uo_out, uio_out, uio_oe, dut.u_core.rst_n, dut.u_core.tr_valid, dut.u_core.tr_first,
        dut.u_core.tr_last, dut.u_core.x_thread, dut.u_core.tr_pc, dut.u_core.tr_d, dut.u_core.tr_faults, dut.u_core.tr_data);
      #2 clk = 1;
    end
    $fclose(log);
    $finish;
  end
endmodule
`default_nettype wire
