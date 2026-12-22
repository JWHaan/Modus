// Known-good fixture: decodes one instruction with the generated definitions. Never part of the chip.
`default_nettype none
`include "isa_defs.vh"

module tt_um_decoder (
    input  wire [7:0] ui_in,
    output reg  [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
  wire [15:0] word = {ui_in, uio_in};
  wire        jump = (word & ISA_MASK_DJNZ) == ISA_VALUE_DJNZ;

  // The counter register of a DJNZ, or 0.
  always @(posedge clk) begin
    if (!rst_n) uo_out <= 8'd0;
    else uo_out <= {4'd0, jump, jump ? word[ISA_FIELD_LSB_r_DJNZ +: ISA_FIELD_BITS_r_DJNZ] : 3'd0};
  end

  assign uio_out = 8'd0;
  assign uio_oe  = 8'd0;

  wire _unused = &{ena, 1'b0};
endmodule
