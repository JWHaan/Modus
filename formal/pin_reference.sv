// What ONE pin must do, written from ARCH sections 5.2, 5.4 and "`modus_core` and `modus_pins`", and from isa.md section 5.4.
// `pin` is 0 to 7 for uo[0..7] and 8 to 15 for uio[0..7]. A proof covers the pins that `pin` can be:
// in pins.sby one per task (hold_*: four), so the tasks of all pins are needed; in the bounded tasks of core_pins.sby it is a free constant, so each covers every pin.
`default_nettype none
module pin_reference (
  input wire       clk, rst_n,
  input wire [3:0] pin,
  input wire [1:0] x_thread,
  input wire       act_valid,
  input wire [1:0] act_delay,
  input wire [3:0] act_touch, act_level, act_drive,
  input wire       cfg_valid,
  input wire [2:0] cfg_reg,
  input wire [4:0] cfg_data,
  input wire       cfg_refused,  // of the design. The tasks act_* and hold_* assert it for a claim of their pins, so all hold_* together for every claim
  input wire [3:0] stop,
  output wire      claims,       // this cycle claims `pin`
  output wire      refused,      // and must be refused
  output reg       value, enable,
  output reg       acted,        // an action reached the pin at the edge that began this cycle: this is cycle D'
  output reg       rested,       // a stop of its owner, or reset, did
  output reg       owned,
  output reg [1:0] owner,
  output reg       pending
);
  wire is_uo = !pin[3];
  reg  [3:0] lanes;              // lanes of the owner that are mapped to the pin
  reg  [1:0] left;               // cycles until the one at whose end the pending action leaves
  reg        level, drive;

  wire claim = cfg_valid && !cfg_reg[2] && cfg_data[4];
  assign claims  = claim && cfg_data[3:0] == pin;
  assign refused = pin == 4'd5 || (owned && owner != x_thread);  // as at the beginning of the cycle, also if the owner stops now
  wire mine = owned && owner == x_thread;
  wire [3:0] hit = act_touch & lanes;
  wire [1:0] lane = hit[0] ? 2'd0 : hit[1] ? 2'd1 : hit[2] ? 2'd2 : 2'd3;  // the lower lane wins

  always @(posedge clk) begin
    acted <= 1'b0; rested <= 1'b0;
    if (pending) begin
      left <= left - 2'd1;
      if (left == 2'd0) begin    // the end of cycle ε + 1 + δ
        pending <= 1'b0; acted <= 1'b1;
        if (is_uo) value <= drive ? level : 1'b1;                  // a release drives 1
        else begin enable <= drive; if (drive) value <= level; end  // a release keeps the value
      end
    end
    if (act_valid && mine && hit != 4'd0) begin
      pending <= 1'b1; left <= act_delay; level <= act_level[lane]; drive <= act_drive[lane];
    end
    if (claims && !refused) begin
      owned <= 1'b1; owner <= x_thread; lanes[cfg_reg[1:0]] <= 1'b1;
    end else if (cfg_valid && !cfg_reg[2] && !claims && !cfg_refused && mine)
      lanes[cfg_reg[1:0]] <= 1'b0;                                 // unmapped or moved to another pin; the claim stays
    if (!rst_n || (owned && stop[owner])) begin
      owned <= 1'b0; owner <= 2'd0; lanes <= 4'd0; pending <= 1'b0; acted <= 1'b0; rested <= 1'b1;
      value <= is_uo; enable <= 1'b0;                              // at rest
    end
  end
endmodule
`default_nettype wire
