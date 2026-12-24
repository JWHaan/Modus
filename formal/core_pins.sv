// modus_core and modus_pins together, as the top connects them, with any program and any levels at the pads.
// P1 to P4 of ARCH 10.1 with σ, ε, D' and d of isa.md section 4, for one thread `me`, fixed by ME in each task, and one free output pin. Bounded, see core_pins.sby.
// The reference takes from the core only the trace ports (word, first and last slot, D, register writes) and, for data bits and toggles, act_level and act_drive.
// Assumed: `run` as in interface.sv; no host access to FIFOs and memories; the word of an instruction does not change while it waits
// (ARCH section 15, point 11, and "What the core may assume"). pmem_rdata and dmem_rdata are otherwise free in every cycle.
`default_nettype none
module core_pins_proof (
  input wire        clk, rst_n, host_miso,
  input wire [7:0]  ui_in, uio_in,
  input wire [3:0]  run,
  input wire [31:0] entry,
  input wire [15:0] pmem_rdata, dmem_rdata
);
  wire [1:0]  x_thread, act_delay, look_lane;
  wire        act_valid, snap_valid, cfg_valid, cfg_refused;
  wire [3:0]  act_touch, act_level, act_drive, snap_age, snap, stop;
  wire [12:0] look;
  wire [2:0]  cfg_reg, tr_rd;
  wire [4:0]  cfg_data, tr_faults;
  wire [7:0]  uo_out, uio_out, uio_oe;
  wire        tr_valid, tr_first, tr_last, tr_we, tr_ld_we;
  wire [15:0] tr_word, tr_d, tr_data, tr_ld_data;
  modus_core core (.clk(clk), .rst_n(rst_n), .pmem_rdata(pmem_rdata), .dmem_rdata(dmem_rdata), .run(run), .entry(entry),
    .host_thread(2'd0), .host_wdata(16'd0), .txq_push(1'b0), .rxq_pop(1'b0), .stat_clear(5'd0), .host_addr(8'd0), .host_we(1'b0), .pmem_req(1'b0), .dmem_req(1'b0),
    .x_thread(x_thread), .act_valid(act_valid), .act_delay(act_delay), .act_touch(act_touch), .act_level(act_level), .act_drive(act_drive),
    .snap_valid(snap_valid), .snap_age(snap_age), .snap(snap), .look_lane(look_lane), .look(look),
    .cfg_valid(cfg_valid), .cfg_reg(cfg_reg), .cfg_data(cfg_data), .cfg_refused(cfg_refused), .stop(stop),
    .tr_valid(tr_valid), .tr_first(tr_first), .tr_last(tr_last), .tr_word(tr_word), .tr_faults(tr_faults), .tr_d(tr_d),
    .tr_we(tr_we), .tr_rd(tr_rd), .tr_data(tr_data), .tr_ld_we(tr_ld_we), .tr_ld_data(tr_ld_data));
  modus_pins pins (.clk(clk), .rst_n(rst_n), .ui_in(ui_in), .uio_in(uio_in), .uo_out(uo_out), .uio_out(uio_out), .uio_oe(uio_oe), .host_miso(host_miso),
    .x_thread(x_thread), .act_valid(act_valid), .act_delay(act_delay), .act_touch(act_touch), .act_level(act_level), .act_drive(act_drive),
    .snap_valid(snap_valid), .snap_age(snap_age), .snap(snap), .look_lane(look_lane), .look(look),
    .cfg_valid(cfg_valid), .cfg_reg(cfg_reg), .cfg_data(cfg_data), .cfg_refused(cfg_refused), .stop(stop), .host_pins());

  // Reset in the first cycle only. The assumptions about `run` are those of interface.sv; what it says about the core is asserted here.
  reg known = 1'b0;
  always @(posedge clk) known <= 1'b1;
  always @* assume (rst_n == known);
  wire [1:0] thread_now;
  wire [3:0] stops, may;
  interface_rules rules (.clk(clk), .rst_n(rst_n), .run(run), .act_valid(1'b0), .snap_valid(1'b0), .cfg_valid(1'b0), .snap_age(4'd2), .x_thread(thread_now), .stop(stops), .may(may));
  reg [15:0] cyc;                                          // T
  always @(posedge clk) cyc <= rst_n ? cyc + 16'd1 : 16'd0;

`ifdef ME
  wire [1:0] me = `ME;
`else
  (* anyconst *) wire [1:0] me;
`endif
  (* anyconst *) wire [3:0] pin;
  wire mine = tr_valid && x_thread == me;
  // The words of waiting instructions stay the same: rdata in s - 2 is the word that executes in s.
  reg [15:0] rdata1, rdata2, held [0:3];
  always @(posedge clk) begin rdata1 <= pmem_rdata; rdata2 <= rdata1; if (tr_first) held[x_thread] <= rdata2; end
  always @* if (rst_n && tr_valid && !tr_first) assume (rdata2 == held[x_thread]);

  // Thread state, from the trace ports: D and the registers.
  reg [15:0] D, R [0:7];
  reg [2:0]  ld_rd;
  integer i;
  always @(posedge clk) begin
    if (mine && tr_last) begin D <= tr_d; ld_rd <= tr_word[10:8]; if (tr_we) R[tr_rd] <= tr_data; end
    if (tr_ld_we && x_thread == me + 2'd2) R[ld_rd] <= tr_ld_data;
    if (!rst_n || stops[me]) begin D <= 16'd0; for (i = 0; i < 8; i = i + 1) R[i] <= 16'd0; end
  end

  // isa.md 4.1 and 4.2
  wire [15:0] w = tr_word;
  wire is_set = w[15:12] == 4'd0, is_out = w[15:12] == 4'd1, is_wait = w[15:12] == 4'd2 && w[2:0] == 3'd0, is_cfg = w[15:12] == 4'd3 && !w[11];
  wire is_act = is_set || is_out;
  reg  [15:0] due;                                         // D' of the instruction that waits
  wire [15:0] dp = tr_first ? D + (w[9:8] == 2'd0 ? 16'd0 : R[{1'b1, w[9:8]}]) : due;
  always @(posedge clk) if (mine) due <= dp;
  wire signed [15:0] ahead = dp - cyc;                     // d(D', c)
  wire [15:0] over = ahead - 16'sd2;
  wire [1:0]  delta = ahead < 16'sd2 ? 2'd0 : over[1:0];
  reg [15:0] at_start;                                     // d(D', σ)
  wire signed [15:0] ahead_start = tr_first ? ahead : at_start;
  always @(posedge clk) if (mine) at_start <= ahead_start;

  // The levels at the pads: hist[k] is cycle c - k, 1 before cycle 0.
  reg [15:0] hist [1:15];
  always @(posedge clk) begin
    hist[1] <= rst_n ? {uio_in, ui_in} : 16'hffff;
    for (i = 2; i < 16; i = i + 1) hist[i] <= rst_n ? hist[i-1] : 16'hffff;
  end
  // Input lanes of `me`: CFG INn in x is in force from x + 4 on, its next slot.
  reg [3:0] map [0:3], new_map; reg [1:0] new_lane; reg map_waits;
  always @(posedge clk) begin
    if (x_thread + 2'd1 == me && map_waits) begin map[new_lane] <= new_map; map_waits <= 1'b0; end
    if (mine && is_cfg && w[10]) begin map_waits <= 1'b1; new_lane <= w[9:8]; new_map <= w[3:0]; end
    if (!rst_n || stops[me]) begin map_waits <= 1'b0; for (i = 0; i < 4; i = i + 1) map[i] <= 4'd0; end
  end

  // isa.md 4.5, one cycle after the other from the oldest: the first that counts and matches, or is at the limit.
  reg  [15:0] from; reg reached;
  wire        too_old = tr_first && ahead < -16'sd13;
  wire [15:0] start = tr_first ? (too_old ? cyc - 16'd13 : dp) : from;    // what takes the place of D'
  wire signed [15:0] start_ahead = start - cyc;            // d(start, c): up to 32,767, so c - k must not be compared with 16 bits
  wire        all_count = !tr_first && reached;
  always @(posedge clk) if (mine) begin from <= start; reached <= all_count || start_ahead <= -16'sd2; end
  wire [3:0]  lane_pin = map[w[7:6]];
  reg         found; reg [3:0] found_age; reg [15:0] gap; reg level, level_before;
  integer k;
  always @* begin
    found = 1'b0; found_age = 4'd2; gap = 16'd0; level = 1'b0; level_before = 1'b0;
    for (k = 13; k >= 2; k = k - 1) if (!found && (tr_first || k <= 5)) begin
      gap = cyc - k - start; level = hist[k][lane_pin]; level_before = hist[k+1][lane_pin];
      if (all_count || start_ahead + k <= 0)
        if ((level == w[10] && (!w[11] || level_before != w[10])) || (w[5:3] != 3'd0 && gap == R[w[5:3]])) begin found = 1'b1; found_age = k[3:0]; end
    end
  end
  wire ends = is_act ? ahead <= 16'sd5 : is_wait ? found : 1'b1;

  // Snapshots of all four lanes, chosen in ε + 7 from the levels of D' (isa.md 4.3)
  reg a_is, b_is, a_wait, b_wait; reg [1:0] a_delta, b_delta; reg [15:0] a_map, b_map; reg [3:0] a_s, b_s, S;
  integer n;
  always @(posedge clk) begin
    if (x_thread == me) begin
      b_is <= a_is; b_wait <= a_wait; b_delta <= a_delta; b_map <= a_map; b_s <= a_s;
      a_is <= mine && tr_last && (is_act || is_wait); a_wait <= is_wait; a_delta <= delta; a_map <= {map[3], map[2], map[1], map[0]};
      for (n = 0; n < 4; n = n + 1) a_s[n] <= hist[found_age][map[n]];
    end
    if (x_thread + 2'd1 == me && b_is) for (n = 0; n < 4; n = n + 1) S[n] <= b_wait ? b_s[n] : hist[3'd5 - b_delta][b_map[4*n +: 4]];
    if (!rst_n || stops[me]) begin a_is <= 1'b0; b_is <= 1'b0; S <= 4'd0; end
  end

  // The output pin, with the action and time of `me` from its words and those of the others from the ports.
  reg [3:0] touch, lvl, drv; reg [1:0] code; integer j;
  always @* begin
    j = 0;
    touch = act_touch; lvl = act_level; drv = act_drive; code = 2'd0;
    if (x_thread == me) for (j = 0; j < 4; j = j + 1) begin
      code = w[7 - 2*j -: 2]; touch[j] = code != 2'd0;
      if (code == 2'd1 && (is_set || j > 1)) begin drv[j] = 1'b1; lvl[j] = 1'b0; end
      if (code == 2'd2 && (is_set || j > 1)) begin drv[j] = 1'b1; lvl[j] = 1'b1; end
      if (code == 2'd3 && (is_set ? !w[11] : j > 1)) drv[j] = 1'b0;
    end
  end
  wire my_act = mine && is_act && ends;
  wire my_cfg = mine && is_cfg;
  wire value, enable, acted; wire [1:0] owner;
  pin_reference expected (.clk(clk), .rst_n(rst_n), .pin(pin), .x_thread(thread_now), .act_valid(x_thread == me ? my_act : act_valid), .act_delay(x_thread == me ? delta : act_delay),
    .act_touch(touch), .act_level(lvl), .act_drive(drv), .cfg_valid(x_thread == me ? my_cfg : cfg_valid), .cfg_reg(x_thread == me ? w[10:8] : cfg_reg),
    .cfg_data(x_thread == me ? w[4:0] : cfg_data), .cfg_refused(cfg_refused), .stop(stops), .claims(), .refused(), .value(value), .enable(enable),
    .acted(acted), .rested(), .owned(), .owner(owner), .pending());

`ifdef CHECK
  always @* if (rst_n) begin
`ifdef CHECK_TIME
    // What interface.sv assumes about the core
    assert (x_thread == thread_now && stop == stops);
    assert (act_valid + snap_valid + cfg_valid <= 2'd1);
    if (!tr_valid) assert (!act_valid && !snap_valid && !cfg_valid);
    if (tr_valid) assert (may[x_thread]);
    if (snap_valid) assert (snap_age >= 4'd2 && snap_age <= 4'd13);
    if (mine) begin
      assert (tr_last == ends);                            // ε, also of a WAIT
      assert (act_valid == my_act && cfg_valid == my_cfg && snap_valid == (is_wait && ends));
      if (my_act) begin                                    // P1
        assert (tr_d == dp && act_delay == delta && act_touch == touch);
        if (ahead_start >= 16'sd2) assert (ahead >= 16'sd2 && ahead <= 16'sd5);
      end
      assert (tr_faults[0] == ((is_act && ends && ahead < 16'sd2) || (is_wait && too_old)));   // P3; nothing else sets LATE
      if (is_wait && ends) assert (tr_d == cyc - found_age && snap_age == found_age);          // P4: D is t*
    end
`endif
`ifdef CHECK_SNAPSHOT
    if (x_thread == me) assert (snap == S);                // P4: the snapshot, from ε + 8 on
`endif
`ifdef CHECK_PINS
    if (pin != 4'd5) begin                                 // P1 and P2 at the pin registers
      assert ((pin[3] ? uio_out[pin[2:0]] : uo_out[pin[2:0]]) == value);
      if (pin[3]) assert (uio_oe[pin[2:0]] == enable);
    end
`endif
  end
`endif
`ifdef COVER
  reg was; always @(posedge clk) was <= value;
  // Cycles since the last SET or OUT of `me`. Its slots are 4 cycles apart, so a pin that acts in ε + 5 acts for the one in ε, with δ = 3.
  reg [2:0] since; always @(posedge clk) since <= !rst_n ? 3'd7 : my_act ? 3'd1 : since == 3'd7 ? since : since + 3'd1;
  always @* if (rst_n) begin
    cover (since == 3'd5 && acted && owner == me && value != was && !pin[3]);  // a SET or OUT with δ = 3 moves a uo pin
    cover (my_act && !tr_first);                                              // one that waited for a later slot
    cover (mine && is_act && tr_faults[0] && touch != 4'd0);                  // a late SET or OUT
    cover (mine && is_wait && too_old && ends);                               // a late WAIT
    cover (mine && is_wait && ends && !tr_first && w[11] && w[5:3] == 3'd0 && lane_pin == 4'd9);  // a WAIT for an edge, later than its first slot
    cover (mine && is_wait && ends && w[5:3] != 3'd0 && R[w[5:3]] == 16'd6 && cyc - found_age - start == 16'd6 && level != w[10]);  // ended by its limit
    cover (x_thread == me && S == 4'b1000 && !b_wait);                        // a snapshot of a SET or OUT, with a mapped lane
  end
`endif
endmodule
`default_nettype wire
