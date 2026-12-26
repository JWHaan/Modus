// What modus_core and modus_host promise to modus_pins: the assumptions of every proof about modus_pins alone.
// Source: spec/architecture.md ("ARCH"), "`modus_core` and `modus_pins`" and "What the core may assume".
// Nothing else is assumed. In particular the outputs of the core have any value while they have no meaning,
// and rst_n may go low again at any time.
`default_nettype none
module interface_rules (
  input wire       clk, rst_n,
  input wire [3:0] run,         // free; `stop` follows from it
  input wire       act_valid, snap_valid, cfg_valid,
  input wire [3:0] snap_age,
  output reg [1:0] x_thread,    // c mod 4 in cycle c
  output wire [3:0] stop,
  output wire [3:0] may         // the thread may execute in this cycle
);
  reg first = 1'b1;             // the first clock edge comes with rst_n = 0; every register of the design may hold anything before it
  always @(posedge clk) first <= 1'b0;
  always @* if (first) assume (!rst_n);

  always @(posedge clk) x_thread <= rst_n ? x_thread + 2'd1 : 2'd0;

  // `run` is 0 in reset and in cycle 0, and each bit keeps a value for at least 8 cycles.
  // For src/host.v, which drives `run`, both are proved in host_any (host.sv, s_reset and s_run_hold0 to 3), whatever the host does with its pins.
  reg       zero;               // this is cycle 0
  reg [3:0] before;             // `run` in the cycle before
  always @(posedge clk) begin zero <= !rst_n; before <= rst_n ? run : 4'd0; end
  always @* if (!rst_n || zero) assume (run == 4'd0);
  genvar t;
  generate for (t = 0; t < 4; t = t + 1) begin : thread
    reg  [3:0] held;            // for how many cycles before this one `run` had its value; stays at 8
    wire       turns = run[t] != before[t];
    wire [3:0] since = turns ? 4'd0 : held;    // cycles since the first one with this value
    always @(posedge clk) held <= !rst_n ? 4'd8 : since == 4'd8 ? 4'd8 : since + 4'd1;
    always @* if (rst_n && turns) assume (held == 4'd8);
    assign may[t] = run[t] && since >= 4'd3;   // the first slot is the first one in or after r + 3
  end endgenerate
  assign stop = rst_n ? before & ~run : 4'd0;  // 1 in exactly one cycle, the first one with run = 0

  // One instruction executes in a cycle, and only while its thread runs.
  always @* begin
    assume (act_valid + snap_valid + cfg_valid <= 2'd1);
    if (!rst_n || !may[x_thread]) assume (!act_valid && !snap_valid && !cfg_valid);
    if (snap_valid) assume (snap_age >= 4'd2 && snap_age <= 4'd13);
  end
endmodule
`default_nettype wire
