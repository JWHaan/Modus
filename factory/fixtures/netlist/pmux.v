// A parallel multiplexer as gates, so that an unknown or double selection stays visible: with two
// select bits high, both inputs are ORed, as in the cells. A simulator would pick the first one.
// Map for Yosys techmap.
module \$pmux (A, B, S, Y);
  parameter WIDTH = 1;
  parameter S_WIDTH = 1;
  input [WIDTH-1:0] A;
  input [WIDTH*S_WIDTH-1:0] B;
  input [S_WIDTH-1:0] S;
  output [WIDTH-1:0] Y;
  genvar i;
  wire [WIDTH*(S_WIDTH+1)-1:0] sum;
  assign sum[WIDTH-1:0] = {WIDTH{1'b0}};
  generate
    for (i = 0; i < S_WIDTH; i = i + 1) begin : g
      assign sum[WIDTH*(i+1) +: WIDTH] = sum[WIDTH*i +: WIDTH] | (B[WIDTH*i +: WIDTH] & {WIDTH{S[i]}});
    end
  endgenerate
  assign Y = |S ? sum[WIDTH*S_WIDTH +: WIDTH] : A;
endmodule
