// Plays a file of operations on one modus_fifo and writes its outputs before each clock edge. test_fifo.py judges them.
// Line: rst_n clear push pop wdata. Inputs change at 1, outputs are read at 8, the clock rises at 10.
`timescale 1ns/1ns
`default_nettype none
module fifo_bench;
  reg clk = 0, rst_n = 0, clear = 0, push = 0, pop = 0;
  reg [15:0] wdata = 0;
  wire [15:0] rdata;
  wire [2:0] count;
  modus_fifo dut (.clk(clk), .rst_n(rst_n), .clear(clear), .push(push), .wdata(wdata), .pop(pop), .rdata(rdata), .count(count));
  reg [8*512-1:0] name;
  integer ops, log, got;
  reg a, b, d, e;
  reg [15:0] w;
  initial begin
    if (!$value$plusargs("ops=%s", name)) $finish;
    ops = $fopen(name, "r");
    if (!$value$plusargs("log=%s", name)) $finish;
    log = $fopen(name, "w");
    got = $fscanf(ops, "%h %h %h %h %h\n", a, b, d, e, w);
    while (got == 5) begin
      #1 rst_n = a; clear = b; push = d; pop = e; wdata = w;
      #4 clk = 0;
      #3 $fwrite(log, "%h %h\n", count, rdata);
      #2 clk = 1;
      got = $fscanf(ops, "%h %h %h %h %h\n", a, b, d, e, w);
    end
    $fclose(log);
    $finish;
  end
endmodule
`default_nettype wire
