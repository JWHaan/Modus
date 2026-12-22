// Known-good fixture: plays a two-wire open-drain bus write. Never part of the chip.
`default_nettype none

module tt_um_two_wire_player (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
  wire data_low, clock_low;

  pin_player #(
      .WIDTH(2),
      .IDLE (2'b00)
  ) player (
      .clk  (clk),
      .rst_n(rst_n),
      .pins ({data_low, clock_low})
  );

  // Open drain: the value is always 0, only the direction changes.
  assign uo_out  = 8'd0;
  assign uio_out = 8'd0;
  assign uio_oe  = {4'd0, data_low, clock_low, 2'd0};

  wire _unused = &{ena, ui_in, uio_in, 1'b0};
endmodule
