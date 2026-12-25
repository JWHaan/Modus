// The planted bugs of W6 in manifest.yaml: those whose text to replace is only the head of a module. src/pins.v did not exist when they were
// written, and the writer of those proofs could not see src/core.v, so they quote no other line. Such a bug renames the module of the design
// to ..._inner and defines PLANTED_PINS or PLANTED_CORE; then this file supplies a module with the old name, which contains the design
// and spoils signals on their way in or out. Without the macros this file is empty, and the design is judged as it is.
// Limit of these bugs: they change no line inside modus_core. 1 to 6 and 8 spoil its outputs. 7 and 9 spoil its inputs, so that its own WAIT
// and deadline logic goes on to a wrong ε, δ or t*.
// The planted bugs of W9 (below "W9" in manifest.yaml) do not use this file. They quote and change lines inside src/core.v, src/pins.v and
// src/fifo.v, so they also show that a fault inside that logic is found.
`default_nettype none
`ifdef PLANTED_PINS
module modus_pins (
  input wire clk, rst_n, host_miso, act_valid, snap_valid, cfg_valid,
  input wire [7:0] ui_in, uio_in,
  output wire [7:0] uo_out, uio_out, uio_oe,
  input wire [1:0] x_thread, act_delay, look_lane,
  input wire [3:0] act_touch, act_level, act_drive, snap_age, stop,
  output wire [3:0] snap,
  output wire [12:0] look,
  input wire [2:0] cfg_reg,
  input wire [4:0] cfg_data,
  output wire cfg_refused,
  output wire [2:0] host_pins
);
  localparam BUG = `PLANTED_PINS;
  reg [3:0] stop_late; reg [7:0] ui_late, uio_late; reg idle_act; reg [3:0] snap_old [0:3];
  always @(posedge clk) begin
    stop_late <= rst_n ? stop : 4'd0; ui_late <= rst_n ? ui_in : 8'hff; uio_late <= rst_n ? uio_in : 8'hff;
    idle_act <= rst_n && act_valid && act_touch == 4'd0;
    if (!rst_n) begin snap_old[0] <= 0; snap_old[1] <= 0; snap_old[2] <= 0; snap_old[3] <= 0; end else snap_old[x_thread] <= i_snap;
  end
  wire [7:0] i_uo, i_uio; wire [3:0] i_snap; wire [12:0] i_look; wire i_refused;
  wire [1:0] delay = BUG == 1 && act_delay == 2'd2 ? 2'd3 : BUG == 2 && act_delay == 2'd3 ? 2'd2 : act_delay;
  wire [3:0] touch = BUG == 3 && act_touch[3] ? act_touch & 4'b1110 : act_touch;            // the higher lane wins
  wire [3:0] level = BUG == 4 ? act_level | ~act_drive : act_level;
  wire [3:0] drive = BUG == 4 ? 4'b1111 : act_drive;                                        // a release drives 1
  wire [3:0] halt  = BUG == 6 ? stop & (~stop + 4'd1) : BUG == 7 ? stop_late : BUG == 12 ? 4'd0 : stop;
  wire [3:0] age   = BUG == 10 && snap_age == 4'd13 ? 4'd12 : snap_age;
  wire [7:0] ui    = BUG == 14 ? ui_late : ui_in;
  wire [7:0] uio   = BUG == 14 ? uio_late : uio_in;
  modus_pins_inner inner (.clk(clk), .rst_n(rst_n), .ui_in(ui), .uio_in(uio), .uo_out(i_uo), .uio_out(i_uio), .uio_oe(uio_oe), .host_miso(host_miso),
    .x_thread(x_thread), .act_valid(act_valid), .act_delay(delay), .act_touch(touch), .act_level(level), .act_drive(drive),
    .snap_valid(snap_valid), .snap_age(age), .snap(i_snap), .look_lane(look_lane), .look(i_look),
    .cfg_valid(cfg_valid), .cfg_reg(cfg_reg), .cfg_data(cfg_data), .cfg_refused(i_refused), .stop(halt), .host_pins(host_pins));
  assign uo_out  = BUG == 8 ? i_uo ^ {7'd0, idle_act} : i_uo;                               // an action without a lane moves uo[0]
  assign uio_out = BUG == 5 ? i_uio & uio_oe : i_uio;                                       // a release clears the value
  assign cfg_refused = BUG == 9 ? i_refused && cfg_data[3:0] != 4'd5 : i_refused;           // uo[5] can be claimed
  assign snap = BUG == 11 ? snap_old[x_thread] : i_snap;                                    // S is one slot late
  assign look = BUG == 13 ? {i_look[11], i_look[11:0]} : i_look;                            // the oldest cycle is missing
endmodule
`endif
`ifdef PLANTED_CORE
module modus_core (
  input wire clk, rst_n, host_we, txq_push, rxq_pop, pmem_req, dmem_req, cfg_refused,
  input wire [15:0] pmem_rdata, dmem_rdata, host_wdata,
  input wire [3:0] run, snap,
  input wire [31:0] entry,
  input wire [1:0] host_thread,
  input wire [4:0] stat_clear,
  input wire [7:0] host_addr,
  input wire [12:0] look,
  output wire pmem_en, pmem_we, dmem_en, dmem_we, pmem_done, dmem_done, act_valid, snap_valid, cfg_valid,
  output wire [7:0] pmem_addr, dmem_addr, tr_pc,
  output wire [15:0] pmem_wdata, dmem_wdata, rxq_word, pmem_word, dmem_word, tr_word, tr_d, tr_data, tr_ld_data,
  output wire [12:0] stat,
  output wire [3:0] halted, act_touch, act_level, act_drive, snap_age, stop,
  output wire [1:0] x_thread, act_delay, look_lane,
  output wire [2:0] cfg_reg, tr_rd,
  output wire [4:0] cfg_data, tr_faults,
  output wire tr_valid, tr_first, tr_last, tr_we, tr_ld_we
);
  localparam BUG = `PLANTED_CORE;
  wire [4:0] faults; wire [1:0] delay; wire [3:0] age; wire [15:0] d, word; wire last, act;
  wire [12:0] seen = BUG == 7 ? {1'b1, look[12:1]} : look;                                  // WAIT searches the levels of one cycle earlier
  // A timed instruction with the step +C computes D' with B. tr_word shows the true word: the one of s - 2.
  wire to_b = BUG == 9 && (pmem_rdata[15:13] == 3'b000 || pmem_rdata[15:12] == 4'b0010) && pmem_rdata[9:8] == 2'd3;
  wire [15:0] fetched = to_b ? pmem_rdata & 16'hfeff : pmem_rdata;
  reg [15:0] word1, word2; always @(posedge clk) begin word1 <= pmem_rdata; word2 <= word1; end
  modus_core_inner inner (.*, .look(seen), .pmem_rdata(fetched), .tr_word(word), .tr_last(last), .act_valid(act),
    .tr_faults(faults), .act_delay(delay), .snap_age(age), .tr_d(d));
  assign tr_word = BUG == 9 ? word2 : word;
  wire waits_on = BUG == 8 && act && delay == 2'd3;                                         // d(D', c) = 5 does not end a SET or OUT yet
  assign tr_last = last && !waits_on;
  assign act_valid = act && !waits_on;
  wire timed = tr_last && tr_word[15:13] == 3'b000;
  wire waits = tr_last && tr_word[15:12] == 4'b0010;
  assign tr_faults = BUG == 1 && timed ? faults & 5'b11110                                  // a late SET or OUT is silent
                   : BUG == 2 && tr_word[15:12] == 4'b0010 ? faults & 5'b11110              // a late WAIT is silent
                   : BUG == 3 && timed && delay == 2'd0 ? faults | 5'b00001 : faults;       // LATE one cycle too early
  assign act_delay = BUG == 4 && delay == 2'd3 ? 2'd2 : delay;                              // one cycle before D'
  assign snap_age  = BUG == 5 && snap_valid && age != 4'd13 ? age + 4'd1 : age;             // the snapshot of the cycle before t*
  assign tr_d      = BUG == 6 && waits ? d + 16'd1 : d;                                     // D is one cycle after the event
endmodule
`endif
`default_nettype wire
