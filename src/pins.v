/*
 * Copyright (c) 2026 Han (JWHaan)
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

// Everything between the threads and the pads, spec/architecture.md section 5. Pins are numbered as in `CFG`: 0 to 7 is uo_out for an
// output and ui_in for an input, 8 to 15 is uio. In cycle c the thread `x_thread` is c mod 4, so an event that comes k cycles after
// a slot belongs to the thread `x_thread` - k.
module modus_pins (
    input  wire        clk,
    input  wire        rst_n,
    // pads
    input  wire [7:0]  ui_in,
    input  wire [7:0]  uio_in,
    output wire [7:0]  uo_out,
    output wire [7:0]  uio_out,
    output wire [7:0]  uio_oe,
    // host link
    input  wire        host_miso,
    output wire [2:0]  host_pins,
    // core
    input  wire [1:0]  x_thread,
    input  wire        act_valid,
    input  wire [1:0]  act_delay,
    input  wire [3:0]  act_touch,
    input  wire [3:0]  act_level,
    input  wire [3:0]  act_drive,
    input  wire        snap_valid,
    input  wire [3:0]  snap_age,
    output wire [3:0]  snap,
    input  wire [1:0]  look_lane,
    output wire [12:0] look,
    input  wire        cfg_valid,
    input  wire [2:0]  cfg_reg,
    input  wire [4:0]  cfg_data,
    output wire        cfg_refused,
    input  wire [3:0]  stop
);

  genvar p, t, n, k;

  // ---- Outputs ----

  // Cycles until the action of each thread leaves. The next action arrives at the earliest on the edge on which the last one leaves.
  reg  [1:0] left [0:3];
  wire [3:0] leaves;
  generate
    for (t = 0; t < 4; t = t + 1) begin : g_left
      assign leaves[t] = left[t] == 2'd0;
      always @(posedge clk or negedge rst_n) begin
        if (!rst_n) left[t] <= 2'd0;
        else if (act_valid && x_thread == t) left[t] <= act_delay;
        else left[t] <= left[t] - 2'd1;
      end
    end
  endgenerate

  // A claim sees the owners as they are at the beginning of the cycle.
  wire        cfg_out = cfg_valid && !cfg_reg[2];
  wire        claim = cfg_out && cfg_data[4];
  wire [15:0] foreign;  // the pin belongs to another thread, or to the host link
  assign cfg_refused = claim && foreign[cfg_data[3:0]];

  wire [15:0] value;
  assign uo_out  = value[7:0];
  assign uio_out = value[15:8];

  generate
    for (p = 0; p < 16; p = p + 1) begin : g_pin
      if (p == 5) begin : g_host
        assign foreign[p] = 1'b1;
        assign value[p] = host_miso;
      end else begin : g_free
        reg        owned;
        reg  [1:0] owner;
        reg  [3:0] lanes;    // the output lanes of the owner that are mapped to this pin
        reg        pending;  // an action for this pin is on its way
        reg        level;

        wire       mine = owned && owner == x_thread;
        wire       claimed = claim && cfg_data[3:0] == p && !foreign[p];
        wire       rest = owned && stop[owner];
        wire       now = pending && leaves[owner];
        // The lower lane wins.
        wire [3:0] hit = act_touch & lanes;
        wire       accept = act_valid && mine && hit != 4'd0;
        wire [1:0] lane = hit[0] ? 2'd0 : hit[1] ? 2'd1 : hit[2] ? 2'd2 : 2'd3;

        assign foreign[p] = owned && owner != x_thread;

        always @(posedge clk or negedge rst_n) begin
          if (!rst_n) begin
            owned   <= 1'b0;
            owner   <= 2'd0;
            lanes   <= 4'd0;
            pending <= 1'b0;
          end else if (rest) begin
            owned   <= 1'b0;
            owner   <= 2'd0;
            lanes   <= 4'd0;
            pending <= 1'b0;
          end else begin
            if (claimed) begin
              owned <= 1'b1;
              owner <= x_thread;
            end
            // A lane has one pin: it leaves this one when it goes to another or to none. The owner stays.
            if (claimed || (cfg_out && mine && !cfg_refused)) lanes[cfg_reg[1:0]] <= claimed;
            if (accept) pending <= 1'b1;
            else if (now) pending <= 1'b0;
          end
        end

        if (p < 8) begin : g_uo
          // A release drives 1, which is also the level at rest.
          reg pin;
          assign value[p] = pin;
          always @(posedge clk or negedge rst_n) begin
            if (!rst_n) begin
              level <= 1'b0;
              pin   <= 1'b1;
            end else begin
              if (accept) level <= act_level[lane] || !act_drive[lane];
              if (rest) pin <= 1'b1;
              else if (now) pin <= level;
            end
          end
        end else begin : g_uio
          // A release turns only the enable off.
          reg drive, pin, enable;
          assign value[p] = pin;
          assign uio_oe[p-8] = enable;
          always @(posedge clk or negedge rst_n) begin
            if (!rst_n) begin
              level  <= 1'b0;
              drive  <= 1'b0;
              pin    <= 1'b0;
              enable <= 1'b0;
            end else begin
              if (accept) begin
                level <= act_level[lane];
                drive <= act_drive[lane];
              end
              if (rest) begin
                pin    <= 1'b0;
                enable <= 1'b0;
              end else if (now) begin
                enable <= drive;
                if (drive) pin <= level;
              end
            end
          end
        end
      end
    end
  endgenerate

  // ---- Inputs ----

  // Two synchroniser registers, `meta` and past[0], and the history: past[k] has the levels of cycle c - 2 - k.
  reg [15:0] meta;
  reg [15:0] past [0:12];
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      meta    <= 16'hffff;
      past[0] <= 16'hffff;
    end else begin
      meta    <= {uio_in, ui_in};
      past[0] <= meta;
    end
  end
  generate
    for (k = 1; k < 13; k = k + 1) begin : g_past
      always @(posedge clk or negedge rst_n) begin
        if (!rst_n) past[k] <= 16'hffff;
        else past[k] <= past[k-1];
      end
    end
  endgenerate
  assign host_pins = past[0][6:4];

  // The pin of each input lane, lane 0 lowest. A `CFG INn` in x is written at the end of x + 3. A snapshot of a `SET` or `OUT` in ε is
  // chosen in ε + 7, so it still sees the mapping of slot ε, whatever the next instruction does.
  wire [1:0] back1 = x_thread - 2'd1;
  wire [1:0] back2 = x_thread - 2'd2;
  wire [1:0] back3 = x_thread - 2'd3;
  reg        in1_valid, in2_valid, in3_valid;
  reg  [5:0] in1, in2, in3;  // lane and pin
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      in1_valid <= 1'b0;
      in2_valid <= 1'b0;
      in3_valid <= 1'b0;
      in1 <= 6'd0;
      in2 <= 6'd0;
      in3 <= 6'd0;
    end else begin
      in1_valid <= cfg_valid && cfg_reg[2] && !stop[x_thread];
      in2_valid <= in1_valid && !stop[back1];
      in3_valid <= in2_valid && !stop[back2];
      in1 <= {cfg_reg[1:0], cfg_data[3:0]};
      in2 <= in1;
      in3 <= in2;
    end
  end

  reg [15:0] map [0:3];
  generate
    for (t = 0; t < 4; t = t + 1) begin : g_map
      for (n = 0; n < 4; n = n + 1) begin : g_lane
        always @(posedge clk or negedge rst_n) begin
          if (!rst_n) map[t][4*n+:4] <= 4'd0;
          else if (stop[t]) map[t][4*n+:4] <= 4'd0;
          else if (in3_valid && back3 == t && in3[5:4] == n) map[t][4*n+:4] <= in3[3:0];
        end
      end
    end
  endgenerate

  wire [15:0] map_x = map[x_thread];
  wire [3:0]  look_pin = map_x[{look_lane, 2'b00}+:4];
  generate
    for (k = 0; k < 13; k = k + 1) begin : g_look
      assign look[k] = past[k][look_pin];
    end
  endgenerate

  // Snapshots under way, one stage for each cycle from ε + 1 to ε + 7. `line_wait` tells a `WAIT` from a `SET` or `OUT`. `line` is δ for the
  // latter in all stages. For a `WAIT` it is the age in ε + 1, where the levels are chosen, and the levels from ε + 2 on.
  reg  [7:1]  line_valid, line_wait;
  reg  [3:0]  line [1:7];
  wire [15:0] map_wait = map[back1];
  wire [15:0] map_act = map[back3];                      // ε + 7: the thread `x_thread` - 7
  wire [15:0] then_wait = past[line[1] - 4'd1];          // cycle ε - age is c - 2 - (age - 1)
  wire [15:0] then_act = past[{2'b00, ~line[7][1:0]}];   // cycle ε + 2 + δ is c - 2 - (3 - δ)
  wire [3:0]  levels_wait, levels_act;
  generate
    for (n = 0; n < 4; n = n + 1) begin : g_choose
      assign levels_wait[n] = then_wait[map_wait[4*n+:4]];
      assign levels_act[n] = then_act[map_act[4*n+:4]];
    end

    for (k = 1; k < 8; k = k + 1) begin : g_line
      wire [1:0] thread = x_thread - k[1:0] + 2'd1;      // of the instruction that enters this stage
      always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
          line_valid[k] <= 1'b0;
          line_wait[k]  <= 1'b0;
          line[k]       <= 4'd0;
        end else if (k == 1) begin
          line_valid[k] <= (act_valid || snap_valid) && !stop[thread];
          line_wait[k]  <= snap_valid;
          line[k]       <= snap_valid ? snap_age : {2'b00, act_delay};
        end else begin
          line_valid[k] <= line_valid[k-1] && !stop[thread];
          line_wait[k]  <= line_wait[k-1];
          line[k]       <= k == 2 && line_wait[1] ? levels_wait : line[k-1];
        end
      end
    end
  endgenerate

  // `S` of each thread, visible from ε + 8 on.
  reg [3:0] shot [0:3];
  generate
    for (t = 0; t < 4; t = t + 1) begin : g_shot
      always @(posedge clk or negedge rst_n) begin
        if (!rst_n) shot[t] <= 4'd0;
        else if (stop[t]) shot[t] <= 4'd0;
        else if (line_valid[7] && back3 == t) shot[t] <= line_wait[7] ? line[7] : levels_act;
      end
    end
  endgenerate
  assign snap = shot[x_thread];

endmodule

`default_nettype wire
