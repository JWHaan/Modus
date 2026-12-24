// Proofs about modus_pins alone, for any core that keeps to interface.sv. The tasks act_* and hold_* together check P1 and P2, in_* check P4. act_* and in_* are for one pin each, hold_* for four.
// ARCH is spec/architecture.md. P1, P2 and P4 here are the halves of ARCH 10.1 that lie in the pin layer: D' = ε + 2 + act_delay.
// The other halves, and P3, which is only about the core, are in core_pins.sv.
`default_nettype none
module pins_proof (
  input wire        clk, rst_n, host_miso,
  input wire [7:0]  ui_in, uio_in,
  input wire [3:0]  run,
  input wire        act_valid, snap_valid, cfg_valid,
  input wire [1:0]  act_delay, look_lane,
  input wire [3:0]  act_touch, act_level, act_drive, snap_age,
  input wire [2:0]  cfg_reg,
  input wire [4:0]  cfg_data
);
  wire [1:0]  x_thread;
  wire [3:0]  stop, snap;
  wire [7:0]  uo_out, uio_out, uio_oe;
  wire [12:0] look;
  wire [2:0]  host_pins;
  wire        cfg_refused;
  interface_rules rules (.clk(clk), .rst_n(rst_n), .run(run), .act_valid(act_valid), .snap_valid(snap_valid), .cfg_valid(cfg_valid),
    .snap_age(snap_age), .x_thread(x_thread), .stop(stop), .may());
  modus_pins dut (
    .clk(clk), .rst_n(rst_n), .ui_in(ui_in), .uio_in(uio_in), .uo_out(uo_out), .uio_out(uio_out), .uio_oe(uio_oe), .host_miso(host_miso),
    .x_thread(x_thread), .act_valid(act_valid), .act_delay(act_delay), .act_touch(act_touch), .act_level(act_level), .act_drive(act_drive),
    .snap_valid(snap_valid), .snap_age(snap_age), .snap(snap), .look_lane(look_lane), .look(look),
    .cfg_valid(cfg_valid), .cfg_reg(cfg_reg), .cfg_data(cfg_data), .cfg_refused(cfg_refused), .stop(stop), .host_pins(host_pins));
  reg known = 1'b0;              // at least one clock edge came with rst_n = 0
  always @(posedge clk) known <= 1'b1;
  reg in_reset;                  // the last edge did
  always @(posedge clk) in_reset <= !rst_n;
  // In the first cycle with rst_n = 0 the outputs depend on the kind of reset, which is free. From the next one on they do not.
  wire judged = known && (rst_n || in_reset);

`ifdef OUTPUTS
`ifdef PIN
  wire [3:0] pin = `PIN;
`elsif PINS
  (* anyconst *) wire [1:0] which;
  wire [3:0] pin = {2'd`PINS, which};
`else
  (* anyconst *) wire [3:0] pin;
`endif
  wire claims, refused, value, enable, acted, rested, owned, pending;
  wire [1:0] owner;
  pin_reference expected (.clk(clk), .rst_n(rst_n), .pin(pin), .x_thread(x_thread), .act_valid(act_valid), .act_delay(act_delay),
    .act_touch(act_touch), .act_level(act_level), .act_drive(act_drive), .cfg_valid(cfg_valid), .cfg_reg(cfg_reg), .cfg_data(cfg_data),
    .cfg_refused(cfg_refused), .stop(stop), .claims(claims), .refused(refused), .value(value), .enable(enable),
    .acted(acted), .rested(rested), .owned(owned), .owner(owner), .pending(pending));
  wire host = pin == 4'd5;       // uo[5] belongs to the host link for ever
  wire is     = pin[3] ? uio_out[pin[2:0]] : uo_out[pin[2:0]];
  wire is_on  = pin[3] && uio_oe[pin[2:0]];
  reg was, was_on, judged_before;
  always @(posedge clk) begin was <= is; was_on <= is_on; judged_before <= judged; end

  // Both proofs rest on the owner of the pin, so both check who gets it (ARCH 5.4). In a CFG that claims nothing it is 0.
  always @* if (rst_n && known && cfg_valid) begin
    if (claims) assert (cfg_refused == refused);
    if (cfg_reg[2] || !cfg_data[4]) assert (!cfg_refused);
  end
`endif
  // P1 and P2 say together: in every judged cycle the pin has the value and enable of the reference. As one assertion this is out of
  // reach for the prover if the design keeps the actions by thread. So it is split by what happens to the pin at the edge before the cycle:
  // an action of its owner (acted: one task for each thread that can be the owner), a stop of its owner or reset (rested), or nothing.
  // No case is left out, and the reference changes in the first two only. So all tasks act_* and hold_* are needed, and enough.
`ifdef ACT
  // P1: an action in ε shows in cycle ε + 2 + act_delay = D' and has the value of its lane. (That nothing shows before D' is in HOLD.)
  always @* if (judged && acted && owner == 2'd`ACT && !host) assert (is == value && is_on == enable);
`endif
`ifdef HOLD
  // P2: apart from cycle D' of its owner's action, and the cycle after a stop of its owner or reset, a pin has the level of the cycle before.
  always @* if (judged && !acted && !rested && !host) assert (judged_before && is == was && is_on == was_on);
  always @* if (judged && rested && !host) assert (!acted && is == !pin[3] && !is_on);  // at rest: uo 1, uio released with value 0
  always @* if (known) assert (uo_out[5] == host_miso);
`endif
`ifdef COVER_OUTPUTS
  reg [1:0] first_owner; reg gone;    // the pin had an owner that was stopped
  always @(posedge clk) if (!rst_n) gone <= 1'b0; else if (owned && stop[owner]) begin gone <= 1'b1; first_owner <= owner; end
  reg [4:0] since;                    // cycles since the last action was given
  always @(posedge clk) since <= !rst_n ? 5'd31 : act_valid ? 5'd1 : since == 5'd31 ? since : since + 5'd1;
  always @* if (rst_n && known) begin
    cover (acted && !pin[3] && was && !is);                          // a uo pin falls
    cover (acted && pin[3] && is_on && is && !was_on);               // a uio pin is driven to 1
    cover (acted && pin[3] && was_on && !is_on && is);               // and released, its value kept
    cover (acted && since == 5'd5 && was != is);                     // an action with the longest delay, 3
    cover (act_valid && x_thread == owner && pending);               // two actions of one thread, one right after the other
    cover (pending && stop[owner]);                                  // a stop drops an action
    cover (rested && !in_reset && was != is);                        // a stop moves a pin
    cover (owned && gone && owner != first_owner);                   // another thread gets the pin
    cover (claims && refused && stop[owner] && !host);               // a claim in the cycle of the stop
    cover (host && claims);
  end
`endif

`ifdef P4
  // One level of one pin is watched: the one of cycle m. Cycle, thread and lane are free, so a proof holds for all of them.
  // The pin is fixed by PIN in each proof: only the 16 tasks in_* together cover every pin. It is free in cover_in alone, which proves nothing.
  // `look`, `snap` and `host_pins` must show this level wherever ARCH says that they show pin `pin` in cycle m.
`ifdef PIN
  wire [3:0] pin = `PIN;
`else
  (* anyconst *) wire [3:0] pin;
`endif
`ifdef ME
  wire [1:0] me = `ME;
`else
  (* anyconst *) wire [1:0] me;
`endif
  (* anyconst *) wire [1:0] lane;
  (* anyconst *) wire       old;      // m lies before cycle 0, where every level counts as 1 (ARCH section 8 and "Trace")
  (* anyconst *) wire [3:0] old_age;  // 0 - m
  (* anyseq *)   wire       choose;   // this cycle is m
  always @* if (old) assume (old_age >= 4'd1 && old_age <= 4'd14);
  wire level_now = pin[3] ? uio_in[pin[2:0]] : ui_in[pin[2:0]];
  reg        seen, seen_level;        // m is over
  reg  [3:0] age;                     // c - m; stays at 15
  always @(posedge clk)
    if (!rst_n) begin seen <= old; seen_level <= 1'b1; age <= old_age; end
    else if (seen) age <= age == 4'd15 ? age : age + 4'd1;
    else if (choose) begin seen <= 1'b1; seen_level <= level_now; age <= 4'd1; end
  wire now = rst_n && !seen && choose;

  // The lane in the mapping: CFG INn in x is in force from x + 4 on.
  reg  [3:0] map, map_next; reg map_waits; reg [1:0] map_left;
  always @(posedge clk) begin
    map_left <= map_left - 2'd1;
    if (map_waits && map_left == 2'd0) begin map <= map_next; map_waits <= 1'b0; end                     // the end of x + 3
    if (cfg_valid && cfg_reg == {1'b1, lane} && x_thread == me) begin map_waits <= 1'b1; map_next <= cfg_data[3:0]; map_left <= 2'd2; end
    if (!rst_n || stop[me]) begin map <= 4'd0; map_waits <= 1'b0; end
  end

  // Snapshots under way: `a` from the last slot of the thread, `b` from the one before. The level of the lane in cycle D' is known
  // here only if D' is m and the lane is on `pin`; then S must have it from ε + 8 on, until the next snapshot is visible.
  reg a_is, a_waits, a_known, a_level, b_is, b_waits, b_known, b_level;
  reg [2:0] a_left, b_left;           // cycles until D'
  reg s_known, s_level;
  wire slot   = x_thread == me;
  wire before = x_thread + 2'd1 == me;
  wire a_gets = a_waits && a_left == 3'd0 && now;
  wire b_gets = b_waits && b_left == 3'd0 && now;
  always @(posedge clk) begin
    a_left <= a_left - 3'd1; b_left <= b_left - 3'd1;
    if (a_left == 3'd0) a_waits <= 1'b0;
    if (b_left == 3'd0) b_waits <= 1'b0;
    if (a_gets) begin a_known <= 1'b1; a_level <= level_now; end
    if (b_gets) begin b_known <= 1'b1; b_level <= level_now; end
    if (slot) begin
      b_is <= a_is; b_waits <= a_waits && a_left != 3'd0; b_left <= a_left - 3'd1;
      b_known <= a_known || a_gets; b_level <= a_gets ? level_now : a_level;
      a_is <= act_valid || snap_valid;
      a_waits <= act_valid && map == pin; a_left <= {1'b0, act_delay} + 3'd1;         // D' = ε + 2 + δ
      a_known <= snap_valid && map == pin && seen && age == snap_age; a_level <= seen_level;  // the cycle ε - snap_age
    end
    if (before && b_is) begin s_known <= b_known; s_level <= b_level; end             // the end of ε + 7
    if (!rst_n || stop[me]) begin a_is <= 1'b0; a_waits <= 1'b0; a_known <= 1'b0; b_is <= 1'b0; b_waits <= 1'b0; b_known <= 1'b0; s_known <= 1'b1; s_level <= 1'b0; end
  end

  wire [15:0] levels = {3'b111, look};
  wire [3:0] host_levels = {1'b1, host_pins};
  always @* if (rst_n && known) begin
    if (slot && s_known) assert (snap[lane] == s_level);
    // look[k] is the level of cycle c - 2 - k
    if (slot && look_lane == lane && map == pin && seen && age >= 4'd2 && age <= 4'd14) assert (levels[age - 4'd2] == seen_level);
    if (seen && age == 4'd2 && pin >= 4'd4 && pin <= 4'd6) assert (host_levels[pin[1:0]] == seen_level);  // ui_in[6:4]
  end
`ifdef COVER_P4
  reg by_wait, longest, moved;        // how the watched level came into S
  reg a_wait, b_wait, a_far, b_far, a_moved, b_moved;
  always @(posedge clk) begin
    if (slot) begin a_wait <= snap_valid && snap_age == 4'd13; a_far <= act_valid && act_delay == 2'd3; b_wait <= a_wait; b_far <= a_far;
                    a_moved <= 1'b0; b_moved <= cfg_valid && cfg_reg == {1'b1, lane} && cfg_data[3:0] != map; end
    if (before && b_is) begin by_wait <= b_wait; longest <= b_far; moved <= b_moved; end
  end
  always @* if (rst_n && known) begin
    cover (slot && s_known && s_level && by_wait && pin[3] && !old);       // S from the oldest cycle that a WAIT can name
    cover (slot && s_known && s_level && longest && moved);           // S from ε + 5, with a CFG INn of the lane right after ε
    cover (slot && a_is && b_is && b_known && a_waits);               // two snapshots under way
    cover (b_is && b_known && stop[me]);                              // a stop drops one
    cover (map_waits && stop[me]);
    cover (slot && look_lane == lane && map == pin && seen && !old && age == 4'd14 && !seen_level && pin == 4'd15);
  end
`endif
`endif
endmodule
`default_nettype wire
