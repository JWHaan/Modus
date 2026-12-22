// Throwaway bench: the test drives the design's side of the pads, the peers drive theirs.
`timescale 1ns / 1ps
module tb;
  reg clk = 0, rst_n = 0;
  reg [7:0] ui_in, uo_out = 0, uio_out = 0, uio_oe = 0, peer_oe = 0, peer_out = 0;
  wire [7:0] pad, conflict;
  // What a chip would register on the clock edge.
  reg [7:0] seen_ui = 0;
  always @(posedge clk) seen_ui <= ui_in;

  genvar i;
  generate
    for (i = 0; i < 8; i = i + 1) begin : g_pad
      assign pad[i] = uio_oe[i] ? uio_out[i] : peer_oe[i] ? peer_out[i] : 1'b1;
      assign conflict[i] = uio_oe[i] & peer_oe[i] & (uio_out[i] ^ peer_out[i]);
    end
  endgenerate

  // Like factory/fixtures/tb/tb.v: undefined at the moment when cocotb starts.
  initial begin
    ui_in = 0;
    $dumpfile("dump.vcd");
    $dumpvars(0, tb);
  end
endmodule
