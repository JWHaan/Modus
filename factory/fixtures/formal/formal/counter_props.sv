// The counter never passes its limit. VACUOUS adds an assumption under which it never moves.
`default_nettype none

module counter_props (
    input wire clk,
    input wire rst_n,
    input wire step
);
  wire [3:0] count;

  counter dut (
      .clk  (clk),
      .rst_n(rst_n),
      .step (step),
      .count(count)
  );

  reg started = 1'b0;
  always @(posedge clk) started <= 1'b1;

  always @* begin
    if (!started) assume (!rst_n);
`ifdef VACUOUS
    assume (!step);
`endif
    if (started) begin
      assert (count <= 4'd9);
      cover (count == 4'd9);
    end
  end
endmodule
