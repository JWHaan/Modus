// Gives a register an arbitrary value in the first cycle. The value comes from a public cell called
// NAME.start, so the mutation gate can give both copies of the design the same one.
// Map for Yosys techmap.
module \$dff (CLK, D, Q);
  parameter WIDTH = 1;
  parameter CLK_POLARITY = 1;
  input CLK;
  input [WIDTH-1:0] D;
  output [WIDTH-1:0] Q;
  wire [WIDTH-1:0] stored, start;
  (* init = 1'b0 *) wire running;
  \$dff #(.WIDTH(1), .CLK_POLARITY(1)) first (.CLK(CLK), .D(1'b1), .Q(running));
  \$dff #(.WIDTH(WIDTH), .CLK_POLARITY(CLK_POLARITY)) _TECHMAP_REPLACE_ (.CLK(CLK), .D(D), .Q(stored));
  \$anyseq #(.WIDTH(WIDTH)) _TECHMAP_REPLACE_.start (.Y(start));
  assign Q = running ? stored : start;
endmodule
