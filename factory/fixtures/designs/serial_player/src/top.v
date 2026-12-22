// Known-good fixture: plays a serial line and a clocked serial frame. Never part of the chip.
`default_nettype none

module tt_um_serial_player (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
  wire tx, sck, mosi, cs;

  pin_player #(
      .WIDTH(4),
      .IDLE (4'b1001)
  ) player (
      .clk  (clk),
      .rst_n(rst_n),
      .pins ({tx, sck, mosi, cs})
  );

  assign uo_out  = {3'd0, tx, 4'd0};
  assign uio_out = {4'd0, sck, 1'b0, mosi, cs};
  assign uio_oe  = 8'b0000_1011;

  wire _unused = &{ena, ui_in, uio_in, 1'b0};
endmodule
