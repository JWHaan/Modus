// Trusted test bench: one Tiny Tapeout top (macro TOP), the eight bidirectional pads and the dump.
`default_nettype none
`timescale 1ns / 1ps

module tb;
  reg        clk;
  reg        rst_n;
  reg        ena;
  reg  [7:0] ui_in;
  reg  [7:0] peer_oe;
  reg  [7:0] peer_out;
  wire [7:0] uo_out;
  wire [7:0] uio_in;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;
  wire [7:0] pad;
  wire [7:0] conflict;

  initial begin
    clk      = 1'b0;
    rst_n    = 1'b0;
    ena      = 1'b1;
    ui_in    = 8'h00;
    peer_oe  = 8'h00;
    peer_out = 8'hFF;
    $dumpfile("dump.vcd");
    $dumpvars(0, clk, rst_n, ena, ui_in, uo_out, uio_in, uio_out, uio_oe, pad, peer_oe, peer_out,
              conflict);
  end

  // The design wins, then the peer, then the pull-up. An unknown direction is an unknown pad.
  genvar i;
  generate
    for (i = 0; i < 8; i = i + 1) begin : g_pad
      assign pad[i] = (uio_oe[i] === 1'b1) ? uio_out[i]
                    : (uio_oe[i] !== 1'b0) ? 1'bx
                    : peer_oe[i]           ? peer_out[i]
                                           : 1'b1;
      assign conflict[i] = uio_oe[i] & peer_oe[i] & (uio_out[i] ^ peer_out[i]);
    end
  endgenerate

  assign uio_in = pad;

  `TOP dut (
      .ui_in  (ui_in),
      .uo_out (uo_out),
      .uio_in (uio_in),
      .uio_out(uio_out),
      .uio_oe (uio_oe),
      .ena    (ena),
      .clk    (clk),
      .rst_n  (rst_n)
  );
endmodule
`default_nettype wire
