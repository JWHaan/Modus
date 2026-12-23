// The chip with rst_n low in the first RESET cycles and high from then on. For the mutation gate only.
module after_reset (
    input [7:0] ui_in, uio_in, input ena, clk, output [7:0] uo_out, uio_out, uio_oe
);
  (* init = `RESET'd0 *) reg [`RESET-1:0] running;
  always @(posedge clk) running <= {running, 1'b1};
  `TOP dut (
    .ui_in(ui_in), .uio_in(uio_in), .ena(ena), .clk(clk), .rst_n(running[`RESET-1]),
    .uo_out(uo_out), .uio_out(uio_out), .uio_oe(uio_oe)
  );
endmodule
