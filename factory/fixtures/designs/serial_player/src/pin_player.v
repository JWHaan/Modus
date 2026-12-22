// Steps through pin_table and holds every output in a register.
`default_nettype none

module pin_player #(
    parameter WIDTH = 1,
    parameter [WIDTH-1:0] IDLE = {WIDTH{1'b0}}  // pins during reset
) (
    input  wire             clk,
    input  wire             rst_n,
    output reg  [WIDTH-1:0] pins
);
  reg  [6:0]       step;
  reg  [9:0]       left;  // clocks until the next row
  wire [WIDTH+9:0] row;

  pin_table table_i (
      .step(step),
      .row (row)
  );

  always @(posedge clk) begin
    if (!rst_n) begin
      step <= 7'd0;
      left <= 10'd0;
      pins <= IDLE;
    end else if (left != 10'd0) begin
      left <= left - 10'd1;
    end else if (row[WIDTH+9:WIDTH] != 10'd0) begin
      left <= row[WIDTH+9:WIDTH] - 10'd1;
      pins <= row[WIDTH-1:0];
      step <= step + 7'd1;
    end
  end
endmodule
