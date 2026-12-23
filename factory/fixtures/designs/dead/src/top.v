// A chip on which nothing ever moves. The loop tries a verifier's test benches on it.
`default_nettype none

module tt_um_dead (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
  assign uo_out  = 8'd0;
  assign uio_out = 8'd0;
  assign uio_oe  = 8'd0;

  wire _unused = &{ui_in, uio_in, ena, clk, rst_n, 1'b0};
endmodule
