// Counts to a limit, then starts again. Fixture for the formal gate, never part of the chip.
`default_nettype none

module counter #(
    parameter [3:0] LIMIT = 4'd9
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       step,
    output reg  [3:0] count
);
  always @(posedge clk) begin
    if (!rst_n) count <= 4'd0;
    else if (step) count <= (count == LIMIT) ? 4'd0 : count + 4'd1;
  end
endmodule
