// Gives a register an arbitrary value in each of the first FREE cycles. The values come from a public
// cell called NAME.start, so the mutation gate can give both copies of the design the same ones.
// Map for Yosys techmap.
module \$dff (CLK, D, Q);
  parameter WIDTH = 1;
  parameter CLK_POLARITY = 1;
  input CLK;
  input [WIDTH-1:0] D;
  output [WIDTH-1:0] Q;
  wire [WIDTH-1:0] stored, start;
  (* init = `FREE'd0 *) wire [`FREE-1:0] running;
  wire [`FREE:0] next = {running, 1'b1};
  \$dff #(.WIDTH(`FREE), .CLK_POLARITY(1)) first (.CLK(CLK), .D(next[`FREE-1:0]), .Q(running));
  \$dff #(.WIDTH(WIDTH), .CLK_POLARITY(CLK_POLARITY)) _TECHMAP_REPLACE_ (.CLK(CLK), .D(D), .Q(stored));
  \$anyseq #(.WIDTH(WIDTH)) _TECHMAP_REPLACE_.start (.Y(start));
  assign Q = running[`FREE-1] ? stored : start;
endmodule
