// Two copies of modus_core and modus_pins, connected as in the top, for all time: P5 and P7 of ARCH 10.1. ARCH is spec/architecture.md.
// TASK_P5: copy a and copy b get the same pads, programs and host actions for thread `ME` and different ones for everything else. Then the
//   pins of ME, its ε, D, faults, words, results and all its state are the same in both. Induction starts from reset, or from any state in
//   which the two copies agree about ME and the execute stage is empty.
//   The conditions of P5 are assumed nowhere else than where ME does the thing: it executes an LD; it reads a level that came from a pin that
//   differs; somebody claims a pin of another. "Reads" is taken from isa.md: a WAIT looks at its lane (4.5); IN, the `in` flag, GET rd, S and
//   JMP P0 to P3 use a bit of S (4.3). To map a lane to a pin that differs, or to take a snapshot of it, is not yet to read it: then the two
//   copies may have different bits in S, but only in the lanes that `s_bad` below names. Any input pin may differ, ui[0] and the host pins too.
//   Equal program means equal words in the fetches of ME, and only there: while ME is stopped or halted, its fetch cycle belongs to the host
//   (ARCH `pmem_done`), and the word that the host reads then may differ. The host may load different programs for the others at any time.
// TASK_P7: both copies start with any garbage, each with its own, and get one clock edge with rst_n = 0. From then on they get the same
//   inputs. All control state and all outputs that have a meaning are the same for ever, so nothing depends on the state before. A later reset is covered too.
//   When an output has a meaning is taken from the port tables of ARCH: pmem_word and dmem_word 2 cycles after a read with pmem_done or dmem_done,
//   look_lane and look in a slot of a WAIT, the others as TASK_P7 says beside each. In any other cycle an output may differ, and that is not claimed.
// The FIFOs are fifo_reference.sv, whose first word is garbage of its own in each copy while it is empty; fifo.sby proves that src/fifo.v is one.
// ASSUMED, as ARCH "What the core may assume" demands of every proof that leaves pmem_rdata free: the word of an instruction does not change while
//   it waits. If it also executes in a later slot s, pmem_rdata in s - 2 is the word of the slot before. TASK_P7 assumes it for all four threads,
//   TASK_P5 for ME only. A thread that breaks it is undefined from that slot on (section 15, point 11), and nothing is claimed about it here:
//   TASK_P7 says nothing at all about a run from the slot on in which any thread breaks it, TASK_P5 nothing if ME does. The words of the OTHER
//   threads are free in TASK_P5, because point 11 says that the other threads keep their guarantee: ME is one of those others then.
//   Nothing is asserted there about these threads but that they do not disturb ME, own none of its pins, and that pins without an owner are at rest.
// The other rules of that section (`run` keeps a value for 8 cycles, one host request at a time) are not needed and not assumed. The claims are
//   meant for hosts that keep to them. The cover tasks keep to all the rules, for all threads, so that what they show is a legal run.
// That the core asks the pin layer only for ages 2 to 13 is not assumed but proved here, as `ages`: in TASK_P7 for all four threads, in TASK_P5
//   for ME; `s_fits` in module chip carries that induction. (p4_time in core.sv has the exact age.)
//   `promise` in TASK_P7 does the same for the other rules of interface.sv. So the proofs of the pin layer alone, which assume these rules,
//   speak about the chip only while no thread breaks the rule about words.
// Not here: the host link (src/host.v, W7), the reset synchroniser and the contents of the two memories, which ARCH section 8 does not clear.
// The names after `core.` are registers of src/core.v; they carry the induction.
`default_nettype none
module chip (
  input wire clk, rst_n, host_miso, txq_push, rxq_pop, host_we, pmem_req, dmem_req,
  input wire [15:0] pmem_rdata, dmem_rdata, host_wdata, input wire [3:0] run, input wire [31:0] entry, input wire [1:0] host_thread,
  input wire [4:0] stat_clear, input wire [7:0] host_addr, ui_in, uio_in,
  output wire [7:0] uo_out, uio_out, uio_oe, output wire [2:0] host_pins,
  output wire pmem_en, pmem_we, dmem_en, dmem_we, pmem_done, dmem_done, act_valid, snap_valid, cfg_valid, cfg_refused,
  output wire [7:0] pmem_addr, dmem_addr, tr_pc, output wire [15:0] pmem_wdata, dmem_wdata, rxq_word, pmem_word, dmem_word, tr_word, tr_d, tr_data, tr_ld_data,
  output wire [12:0] stat, look, output wire [3:0] halted, act_touch, act_level, act_drive, snap_age, stop, snap, output wire [1:0] x_thread, act_delay, look_lane,
  output wire [2:0] cfg_reg, tr_rd, output wire [4:0] cfg_data, tr_faults, output wire tr_valid, tr_first, tr_last, tr_we, tr_ld_we,
  output wire [15:0] owned, pending, level, drive, output wire [31:0] owner, output wire [63:0] lanes, map, output wire [7:0] left,
  output wire [15:0] shot, output wire [223:0] seen, output wire [20:0] ins, output wire [6:0] line_valid, line_wait, output wire [27:0] line,
  output wire [15:0] s_now,
  output wire [3:0] s_run_before,
  output wire [31:0] s_pc,
  output wire [511:0] s_regs,
  output wire [63:0] s_deadline,
  output wire [3:0] s_again,
  output wire [19:0] s_faults,
  output wire [267:0] s_state,
  output wire s_m_valid,
  output wire s_d_valid,
  output wire s_x_valid,
  output wire s_l1_valid,
  output wire s_l2_valid,
  output wire [11:0] s_tx_count,
  output wire [11:0] s_rx_count,
  output wire [255:0] s_tx, s_rx,
  output reg [3:0] s_fits
);
  modus_core core (.*);
  pins_peek pins (.*);
  (* hierconn *) wire [15:0] \core.now ; assign s_now = \core.now ;
  (* hierconn *) wire [3:0] \core.run_before ; assign s_run_before = \core.run_before ;
  (* hierconn *) wire [31:0] \core.pc ; assign s_pc = \core.pc ;
  (* hierconn *) wire [511:0] \core.regs ; assign s_regs = \core.regs ;
  (* hierconn *) wire [63:0] \core.deadline ; assign s_deadline = \core.deadline ;
  (* hierconn *) wire [3:0] \core.again ; assign s_again = \core.again ;
  (* hierconn *) wire [19:0] \core.faults ; assign s_faults = \core.faults ;
  (* hierconn *) wire [267:0] \core.state ; assign s_state = \core.state ;
  (* hierconn *) wire \core.m_valid ; assign s_m_valid = \core.m_valid ;
  (* hierconn *) wire \core.d_valid ; assign s_d_valid = \core.d_valid ;
  (* hierconn *) wire \core.x_valid ; assign s_x_valid = \core.x_valid ;
  (* hierconn *) wire \core.l1_valid ; assign s_l1_valid = \core.l1_valid ;
  (* hierconn *) wire \core.l2_valid ; assign s_l2_valid = \core.l2_valid ;
  (* hierconn *) wire [11:0] \core.tx_count ; assign s_tx_count = \core.tx_count ;
  (* hierconn *) wire [11:0] \core.rx_count ; assign s_rx_count = \core.rx_count ;
  (* hierconn *) wire [63:0] \core.g_thread[0].u_tx.q ; (* hierconn *) wire [63:0] \core.g_thread[1].u_tx.q ; (* hierconn *) wire [63:0] \core.g_thread[2].u_tx.q ; (* hierconn *) wire [63:0] \core.g_thread[3].u_tx.q ;
  assign s_tx = {\core.g_thread[3].u_tx.q , \core.g_thread[2].u_tx.q , \core.g_thread[1].u_tx.q , \core.g_thread[0].u_tx.q };
  (* hierconn *) wire [63:0] \core.g_thread[0].u_rx.q ; (* hierconn *) wire [63:0] \core.g_thread[1].u_rx.q ; (* hierconn *) wire [63:0] \core.g_thread[2].u_rx.q ; (* hierconn *) wire [63:0] \core.g_thread[3].u_rx.q ;
  assign s_rx = {\core.g_thread[3].u_rx.q , \core.g_thread[2].u_rx.q , \core.g_thread[1].u_rx.q , \core.g_thread[0].u_rx.q };
  // An instruction that waits has a slot in every round. Unless it is a WAIT whose D' <= c - 2 was true (`passed`, bit 22 of the state of a
  // thread), D' was at least c - 1 in its last slot c. So a WAIT never looks back beyond age 13.
  // s_fits[t] says this of thread t.
  (* hierconn *) wire [15:0] \core.x_due ; (* hierconn *) wire \core.x_wait ;
  // The registers that hold the low bits of T, each with its own offset, always agree with it.
  (* hierconn *) wire [1:0] \core.x_state ;  (* hierconn *) wire [1:0] \core.x_core ;  (* hierconn *) wire [1:0] \core.x_port ;
  (* hierconn *) wire [1:0] \core.d_thread ;  (* hierconn *) wire [1:0] \core.a_high ;  (* hierconn *) wire [1:0] \core.a_low ;
  (* hierconn *) wire [1:0] \core.b_high ;  (* hierconn *) wire [1:0] \core.b_low ;  (* hierconn *) wire [1:0] \core.l_thread ;
  (* hierconn *) wire [1:0] \core.f_thread ;
  wire copies = \core.x_state == s_now[1:0] + 2'd0 && \core.x_core == s_now[1:0] + 2'd0 && \core.x_port == s_now[1:0] + 2'd0 && \core.d_thread == s_now[1:0] + 2'd1 &&
    \core.a_high == s_now[1:0] + 2'd1 && \core.a_low == s_now[1:0] + 2'd1 && \core.b_high == s_now[1:0] + 2'd1 && \core.b_low == s_now[1:0] + 2'd1 &&
    \core.l_thread == s_now[1:0] + 2'd2 && \core.f_thread == s_now[1:0] + 2'd3;
  reg [1:0] since; reg [15:0] ahead; integer t;
  always @* begin
    s_fits = {4{copies}};
    for (t = 0; t < 4; t = t + 1) begin
      since = s_now[1:0] - t[1:0];                             // cycles since the last slot of thread t; 0 stands for 4: it has a slot now
      ahead = s_deadline[16*t +: 16] - s_now;
      if (s_again[t]) begin
        if (!s_run_before[t] || halted[t]) s_fits[t] = 1'b0;
        if ((since == 2'd2 && !s_m_valid) || (since == 2'd3 && !s_d_valid) || (since == 2'd0 && !s_x_valid)) s_fits[t] = 1'b0;
        if (!s_state[67*t + 22] && $signed(ahead) < -16'sd1 - $signed({13'd0, since == 2'd0, since})) s_fits[t] = 1'b0;
        if (since == 2'd0 && \core.x_wait && \core.x_due != s_deadline[16*t +: 16]) s_fits[t] = 1'b0;
      end
    end
  end
`ifdef COVER
  // All rules of ARCH "What the core may assume", for all threads of both copies, for the cover tasks only.
  reg begun = 1'b0, zero; reg [3:0] before; reg [15:0] held; reg [63:0] words; integer h;
  always @(posedge clk) begin
    begun <= 1'b1; zero <= !rst_n; before <= rst_n ? run : 4'd0; words <= {words[47:0], pmem_rdata};
    for (h = 0; h < 4; h = h + 1) held[4*h +: 4] <= !rst_n ? 4'd8 : run[h] != before[h] ? 4'd1 : held[4*h +: 4] == 4'd8 ? 4'd8 : held[4*h +: 4] + 4'd1;
  end
  always @* if (begun) begin
    if (!rst_n || zero) assume (run == 4'd0);
    for (h = 0; h < 4; h = h + 1) if (rst_n && run[h] != before[h]) assume (held[4*h +: 4] == 4'd8);
    assume ({2'd0, txq_push} + rxq_pop + (stat_clear != 5'd0) + pmem_req + dmem_req <= 3'd1);
    if (rst_n && s_again[s_now[1:0] ^ 2'd2] && run[s_now[1:0] ^ 2'd2]) assume (pmem_rdata == words[63:48]);
  end
`endif
endmodule

module twins_proof (input wire clk, rst_n,
  input wire a_host_miso, b_host_miso,
  input wire a_txq_push, b_txq_push,
  input wire a_rxq_pop, b_rxq_pop,
  input wire a_host_we, b_host_we,
  input wire a_pmem_req, b_pmem_req,
  input wire a_dmem_req, b_dmem_req,
  input wire [15:0] a_pmem_rdata, b_pmem_rdata,
  input wire [15:0] a_dmem_rdata, b_dmem_rdata,
  input wire [15:0] a_host_wdata, b_host_wdata,
  input wire [3:0] a_run, b_run,
  input wire [31:0] a_entry, b_entry,
  input wire [1:0] a_host_thread, b_host_thread,
  input wire [4:0] a_stat_clear, b_stat_clear,
  input wire [7:0] a_host_addr, b_host_addr,
  input wire [7:0] a_ui_in, b_ui_in,
  input wire [7:0] a_uio_in, b_uio_in
);
  wire [7:0] a_uo_out, b_uo_out;
  wire [7:0] a_uio_out, b_uio_out;
  wire [7:0] a_uio_oe, b_uio_oe;
  wire [7:0] a_pmem_addr, b_pmem_addr;
  wire [7:0] a_dmem_addr, b_dmem_addr;
  wire [7:0] a_tr_pc, b_tr_pc;
  wire a_pmem_en, b_pmem_en;
  wire a_pmem_we, b_pmem_we;
  wire a_dmem_en, b_dmem_en;
  wire a_dmem_we, b_dmem_we;
  wire a_pmem_done, b_pmem_done;
  wire a_dmem_done, b_dmem_done;
  wire a_act_valid, b_act_valid;
  wire a_snap_valid, b_snap_valid;
  wire a_cfg_valid, b_cfg_valid;
  wire a_cfg_refused, b_cfg_refused;
  wire a_tr_valid, b_tr_valid;
  wire a_tr_first, b_tr_first;
  wire a_tr_last, b_tr_last;
  wire a_tr_we, b_tr_we;
  wire a_tr_ld_we, b_tr_ld_we;
  wire [15:0] a_pmem_wdata, b_pmem_wdata;
  wire [15:0] a_dmem_wdata, b_dmem_wdata;
  wire [15:0] a_rxq_word, b_rxq_word;
  wire [15:0] a_pmem_word, b_pmem_word;
  wire [15:0] a_dmem_word, b_dmem_word;
  wire [15:0] a_tr_word, b_tr_word;
  wire [15:0] a_tr_d, b_tr_d;
  wire [15:0] a_tr_data, b_tr_data;
  wire [15:0] a_tr_ld_data, b_tr_ld_data;
  wire [15:0] a_owned, b_owned;
  wire [15:0] a_pending, b_pending;
  wire [15:0] a_level, b_level;
  wire [15:0] a_drive, b_drive;
  wire [15:0] a_shot, b_shot;
  wire [3:0] a_halted, b_halted;
  wire [3:0] a_act_touch, b_act_touch;
  wire [3:0] a_act_level, b_act_level;
  wire [3:0] a_act_drive, b_act_drive;
  wire [3:0] a_snap_age, b_snap_age;
  wire [3:0] a_stop, b_stop;
  wire [3:0] a_snap, b_snap;
  wire [12:0] a_stat, b_stat;
  wire [12:0] a_look, b_look;
  wire [1:0] a_x_thread, b_x_thread;
  wire [1:0] a_act_delay, b_act_delay;
  wire [1:0] a_look_lane, b_look_lane;
  wire [2:0] a_host_pins, b_host_pins;
  wire [2:0] a_cfg_reg, b_cfg_reg;
  wire [2:0] a_tr_rd, b_tr_rd;
  wire [4:0] a_cfg_data, b_cfg_data;
  wire [4:0] a_tr_faults, b_tr_faults;
  wire [31:0] a_owner, b_owner;
  wire [63:0] a_lanes, b_lanes;
  wire [63:0] a_map, b_map;
  wire [7:0] a_left, b_left;
  wire [223:0] a_seen, b_seen;
  wire [20:0] a_ins, b_ins;
  wire [6:0] a_line_valid, b_line_valid;
  wire [6:0] a_line_wait, b_line_wait;
  wire [27:0] a_line, b_line;
  wire [15:0] a_s_now, b_s_now;
  wire [3:0] a_s_run_before, b_s_run_before;
  wire [31:0] a_s_pc, b_s_pc;
  wire [511:0] a_s_regs, b_s_regs;
  wire [63:0] a_s_deadline, b_s_deadline;
  wire [3:0] a_s_again, b_s_again;
  wire [19:0] a_s_faults, b_s_faults;
  wire [267:0] a_s_state, b_s_state;
  wire a_s_m_valid, b_s_m_valid;
  wire a_s_d_valid, b_s_d_valid;
  wire a_s_x_valid, b_s_x_valid;
  wire a_s_l1_valid, b_s_l1_valid;
  wire a_s_l2_valid, b_s_l2_valid;
  wire [11:0] a_s_tx_count, b_s_tx_count;
  wire [11:0] a_s_rx_count, b_s_rx_count;
  wire [255:0] a_s_tx, b_s_tx;
  wire [255:0] a_s_rx, b_s_rx;
  wire [3:0] a_s_fits, b_s_fits;
  chip a (.clk(clk), .rst_n(rst_n), .host_miso(a_host_miso), .txq_push(a_txq_push), .rxq_pop(a_rxq_pop), .host_we(a_host_we), .pmem_req(a_pmem_req), .dmem_req(a_dmem_req), .pmem_rdata(a_pmem_rdata), .dmem_rdata(a_dmem_rdata), .host_wdata(a_host_wdata), .run(a_run), .entry(a_entry), .host_thread(a_host_thread), .stat_clear(a_stat_clear), .host_addr(a_host_addr), .ui_in(a_ui_in), .uio_in(a_uio_in), .uo_out(a_uo_out), .uio_out(a_uio_out), .uio_oe(a_uio_oe), .pmem_addr(a_pmem_addr), .dmem_addr(a_dmem_addr), .tr_pc(a_tr_pc), .pmem_en(a_pmem_en), .pmem_we(a_pmem_we), .dmem_en(a_dmem_en), .dmem_we(a_dmem_we), .pmem_done(a_pmem_done), .dmem_done(a_dmem_done), .act_valid(a_act_valid), .snap_valid(a_snap_valid), .cfg_valid(a_cfg_valid), .cfg_refused(a_cfg_refused), .tr_valid(a_tr_valid), .tr_first(a_tr_first), .tr_last(a_tr_last), .tr_we(a_tr_we), .tr_ld_we(a_tr_ld_we), .pmem_wdata(a_pmem_wdata), .dmem_wdata(a_dmem_wdata), .rxq_word(a_rxq_word), .pmem_word(a_pmem_word), .dmem_word(a_dmem_word), .tr_word(a_tr_word), .tr_d(a_tr_d), .tr_data(a_tr_data), .tr_ld_data(a_tr_ld_data), .owned(a_owned), .pending(a_pending), .level(a_level), .drive(a_drive), .shot(a_shot), .halted(a_halted), .act_touch(a_act_touch), .act_level(a_act_level), .act_drive(a_act_drive), .snap_age(a_snap_age), .stop(a_stop), .snap(a_snap), .stat(a_stat), .x_thread(a_x_thread), .act_delay(a_act_delay), .look_lane(a_look_lane), .look(a_look), .host_pins(a_host_pins), .cfg_reg(a_cfg_reg), .tr_rd(a_tr_rd), .cfg_data(a_cfg_data), .tr_faults(a_tr_faults), .owner(a_owner), .lanes(a_lanes), .map(a_map), .left(a_left), .seen(a_seen), .ins(a_ins), .line_valid(a_line_valid), .line_wait(a_line_wait), .line(a_line), .s_now(a_s_now), .s_run_before(a_s_run_before), .s_pc(a_s_pc), .s_regs(a_s_regs), .s_deadline(a_s_deadline), .s_again(a_s_again), .s_faults(a_s_faults), .s_state(a_s_state), .s_m_valid(a_s_m_valid), .s_d_valid(a_s_d_valid), .s_x_valid(a_s_x_valid), .s_l1_valid(a_s_l1_valid), .s_l2_valid(a_s_l2_valid), .s_tx_count(a_s_tx_count), .s_rx_count(a_s_rx_count), .s_tx(a_s_tx), .s_rx(a_s_rx), .s_fits(a_s_fits));
  chip b (.clk(clk), .rst_n(rst_n), .host_miso(b_host_miso), .txq_push(b_txq_push), .rxq_pop(b_rxq_pop), .host_we(b_host_we), .pmem_req(b_pmem_req), .dmem_req(b_dmem_req), .pmem_rdata(b_pmem_rdata), .dmem_rdata(b_dmem_rdata), .host_wdata(b_host_wdata), .run(b_run), .entry(b_entry), .host_thread(b_host_thread), .stat_clear(b_stat_clear), .host_addr(b_host_addr), .ui_in(b_ui_in), .uio_in(b_uio_in), .uo_out(b_uo_out), .uio_out(b_uio_out), .uio_oe(b_uio_oe), .pmem_addr(b_pmem_addr), .dmem_addr(b_dmem_addr), .tr_pc(b_tr_pc), .pmem_en(b_pmem_en), .pmem_we(b_pmem_we), .dmem_en(b_dmem_en), .dmem_we(b_dmem_we), .pmem_done(b_pmem_done), .dmem_done(b_dmem_done), .act_valid(b_act_valid), .snap_valid(b_snap_valid), .cfg_valid(b_cfg_valid), .cfg_refused(b_cfg_refused), .tr_valid(b_tr_valid), .tr_first(b_tr_first), .tr_last(b_tr_last), .tr_we(b_tr_we), .tr_ld_we(b_tr_ld_we), .pmem_wdata(b_pmem_wdata), .dmem_wdata(b_dmem_wdata), .rxq_word(b_rxq_word), .pmem_word(b_pmem_word), .dmem_word(b_dmem_word), .tr_word(b_tr_word), .tr_d(b_tr_d), .tr_data(b_tr_data), .tr_ld_data(b_tr_ld_data), .owned(b_owned), .pending(b_pending), .level(b_level), .drive(b_drive), .shot(b_shot), .halted(b_halted), .act_touch(b_act_touch), .act_level(b_act_level), .act_drive(b_act_drive), .snap_age(b_snap_age), .stop(b_stop), .snap(b_snap), .stat(b_stat), .x_thread(b_x_thread), .act_delay(b_act_delay), .look_lane(b_look_lane), .look(b_look), .host_pins(b_host_pins), .cfg_reg(b_cfg_reg), .tr_rd(b_tr_rd), .cfg_data(b_cfg_data), .tr_faults(b_tr_faults), .owner(b_owner), .lanes(b_lanes), .map(b_map), .left(b_left), .seen(b_seen), .ins(b_ins), .line_valid(b_line_valid), .line_wait(b_line_wait), .line(b_line), .s_now(b_s_now), .s_run_before(b_s_run_before), .s_pc(b_s_pc), .s_regs(b_s_regs), .s_deadline(b_s_deadline), .s_again(b_s_again), .s_faults(b_s_faults), .s_state(b_s_state), .s_m_valid(b_s_m_valid), .s_d_valid(b_s_d_valid), .s_x_valid(b_s_x_valid), .s_l1_valid(b_s_l1_valid), .s_l2_valid(b_s_l2_valid), .s_tx_count(b_s_tx_count), .s_rx_count(b_s_rx_count), .s_tx(b_s_tx), .s_rx(b_s_rx), .s_fits(b_s_fits));
  reg first = 1'b1; always @(posedge clk) first <= 1'b0;
  integer p, k;
  function waits (input [15:0] w); waits = (w & 16'hf007) == 16'h2000; endfunction          // isa.md 4.5, encoding of spec/isa.yaml
  function age_ok (input [3:0] age); age_ok = age >= 4'd2 && age <= 4'd13; endfunction
  // The rule about words, from the ports alone. word2 is pmem_rdata two cycles ago, the word that executes now; last_word is that of the last slot
  // of each thread. Copy a is enough: the words of copy b are the same, in TASK_P7 all of them, in TASK_P5 those of ME.
  reg [15:0] word1, word2; reg [63:0] last_word;
  always @(posedge clk) begin word1 <= a_pmem_rdata; word2 <= word1; if (a_tr_valid) last_word[16*a_x_thread +: 16] <= word2; end
  wire later_slot = rst_n && a_tr_valid && !a_tr_first;
  wire word_kept = !later_slot || word2 == last_word[16*a_x_thread +: 16];

`ifdef TASK_P7
  // What interface.sv takes for granted: one instruction in a cycle, and only of a thread that runs now and ran 3 cycles ago.
  // As `run` keeps a value for 8 cycles, such a thread has run since x - 3 at least.
  reg [3:0] ran1, ran2, ran3; always @(posedge clk) {ran3, ran2, ran1} <= rst_n ? {ran2, ran1, a_run} : 12'd0;
  wire one_event = {1'b0, a_act_valid} + a_snap_valid + a_cfg_valid <= 2'd1;
  wire in_its_slot = !(a_act_valid || a_snap_valid || a_cfg_valid) || (a_run[a_s_now[1:0]] && ran3[a_s_now[1:0]]);
  // The host has its word 2 cycles after a read with pmem_done or dmem_done (ARCH `pmem_word`, `dmem_word`). A reset in between ends the access.
  reg p_read1, p_read2, d_read1, d_read2;
  always @(posedge clk) begin
    p_read1 <= rst_n && a_pmem_done && !a_pmem_we; p_read2 <= rst_n && p_read1; d_read1 <= rst_n && a_dmem_done && !a_dmem_we; d_read2 <= rst_n && d_read1;
  end
  always @* begin
    assume (word_kept);                                                              // for every thread
    if (first) assume (!rst_n);
    else assume ({a_host_miso, a_txq_push, a_rxq_pop, a_host_we, a_pmem_req, a_dmem_req, a_pmem_rdata, a_dmem_rdata, a_host_wdata, a_run, a_entry, a_host_thread, a_stat_clear, a_host_addr, a_ui_in, a_uio_in} ==
                 {b_host_miso, b_txq_push, b_rxq_pop, b_host_we, b_pmem_req, b_dmem_req, b_pmem_rdata, b_dmem_rdata, b_host_wdata, b_run, b_entry, b_host_thread, b_stat_clear, b_host_addr, b_ui_in, b_uio_in});
  end
  always @* if (rst_n && !first) begin
    fits: assert (&a_s_fits && &b_s_fits);
    ages: assert ((!a_snap_valid || age_ok(a_snap_age)) && (!b_snap_valid || age_ok(b_snap_age)));   // the promise of ARCH `snap_age`
    promise: assert (one_event && in_its_slot && a_x_thread == a_s_now[1:0] && a_stop == (ran1 & ~a_run));
    // control state: every register of ARCH section 8 and isa.md section 2
    s_now: assert (a_s_now == b_s_now);
    s_run_before: assert (a_s_run_before == b_s_run_before);
    s_pc: assert (a_s_pc == b_s_pc);
    s_regs: assert (a_s_regs == b_s_regs);
    s_deadline: assert (a_s_deadline == b_s_deadline);
    s_again: assert (a_s_again == b_s_again);
    s_faults: assert (a_s_faults == b_s_faults);
    s_state: assert (a_s_state == b_s_state);
    s_m_valid: assert (a_s_m_valid == b_s_m_valid);
    s_d_valid: assert (a_s_d_valid == b_s_d_valid);
    s_x_valid: assert (a_s_x_valid == b_s_x_valid);
    s_l1_valid: assert (a_s_l1_valid == b_s_l1_valid);
    s_l2_valid: assert (a_s_l2_valid == b_s_l2_valid);
    s_tx_count: assert (a_s_tx_count == b_s_tx_count);
    s_rx_count: assert (a_s_rx_count == b_s_rx_count);
    s_tx: assert (a_s_tx == b_s_tx);
    s_rx: assert (a_s_rx == b_s_rx);
    s_halted: assert (a_halted == b_halted);
    s_owned: assert (a_owned == b_owned);
    s_pending: assert (a_pending == b_pending);
    s_owner: assert (a_owner == b_owner);
    s_lanes: assert (a_lanes == b_lanes);
    s_level: assert (a_level == b_level);
    s_drive: assert (a_drive == b_drive);
    s_map: assert (a_map == b_map);
    s_left: assert (a_left == b_left);
    s_shot: assert (a_shot == b_shot);
    s_seen: assert (a_seen == b_seen);
    s_line_valid: assert (a_line_valid == b_line_valid);
    s_line_wait: assert (a_line_wait == b_line_wait);
    for (k = 0; k < 3; k = k + 1) if (a_ins[7*k + 6] || b_ins[7*k + 6]) s_ins: assert (a_ins[7*k +: 7] == b_ins[7*k +: 7]);   // a CFG INn under way
    for (k = 0; k < 3; k = k + 1) assert (a_ins[7*k + 6] == b_ins[7*k + 6]);
    for (k = 0; k < 7; k = k + 1) if (a_line_valid[k]) s_line: assert (a_line[4*k +: 4] == b_line[4*k +: 4]);                 // a snapshot under way
    // outputs, each while it has a meaning (ARCH "Module interfaces")
    assert ({a_uo_out, a_uio_out, a_uio_oe, a_host_pins} == {b_uo_out, b_uio_out, b_uio_oe, b_host_pins});
    assert ({a_x_thread, a_stop, a_halted, a_stat, a_rxq_word, a_snap} == {b_x_thread, b_stop, b_halted, b_stat, b_rxq_word, b_snap});
    assert ({a_pmem_en, a_pmem_done, a_dmem_en, a_dmem_done} == {b_pmem_en, b_pmem_done, b_dmem_en, b_dmem_done});
    if (a_pmem_en) assert (a_pmem_we == b_pmem_we && a_pmem_addr == b_pmem_addr && (!a_pmem_we || a_pmem_wdata == b_pmem_wdata));
    if (a_dmem_en) assert (a_dmem_we == b_dmem_we && a_dmem_addr == b_dmem_addr && (!a_dmem_we || a_dmem_wdata == b_dmem_wdata));
    assert ({a_act_valid, a_snap_valid, a_cfg_valid, a_tr_valid, a_tr_first, a_tr_last, a_tr_faults, a_tr_ld_we} == {b_act_valid, b_snap_valid, b_cfg_valid, b_tr_valid, b_tr_first, b_tr_last, b_tr_faults, b_tr_ld_we});
    if (a_act_valid) assert ({a_act_delay, a_act_touch, a_act_drive, a_act_level & a_act_drive} == {b_act_delay, b_act_touch, b_act_drive, b_act_level & b_act_drive});
    if (a_snap_valid) assert (a_snap_age == b_snap_age);
    if (a_line_valid[0] && a_line_wait[0]) assert (a_line[3:0] >= 4'd2 && a_line[3:0] <= 4'd13);
    if (a_cfg_valid) assert ({a_cfg_reg, a_cfg_data, a_cfg_refused} == {b_cfg_reg, b_cfg_data, b_cfg_refused});
    if (p_read2) host_pmem: assert (a_pmem_word == b_pmem_word);
    if (d_read2) host_dmem: assert (a_dmem_word == b_dmem_word);
    if (a_tr_valid && waits(a_tr_word)) the_lane: assert (a_look_lane == b_look_lane && a_look == b_look);                  // only a WAIT examines a lane
    if (a_tr_valid) assert ({a_tr_pc, a_tr_word} == {b_tr_pc, b_tr_word});
    if (a_tr_last) assert (a_tr_d == b_tr_d && a_tr_we == b_tr_we && (!a_tr_we || (a_tr_rd == b_tr_rd && a_tr_data == b_tr_data)));
    if (a_tr_ld_we) assert (a_tr_ld_data == b_tr_ld_data);
  end
`ifdef COVER
  reg differed, d1;
  always @(posedge clk) begin
    if (first) differed <= a_pmem_word != b_pmem_word && a_tr_word != b_tr_word;   // registers with a reset show it at once
    d1 <= !first && !rst_n; end
  always @* if (rst_n && !first && differed) begin
    cover (a_uio_oe != 8'd0);                                  // a program drives a pin, after two different beginnings
    cover (d1 && a_x_thread == 2'd0);                          // a second reset
    cover (a_tr_ld_we);
    cover (p_read2 && a_run == 4'd0); cover (d_read2 && a_run == 4'd0);   // the host reads a memory before any thread runs
    cover (later_slot && a_tr_last && a_snap_valid);           // a WAIT that waited: the assumption about words leaves it possible
  end
`endif
`endif

`ifdef TASK_P5
  localparam [1:0] ME = `ME;
  (* anyconst *) wire [15:0] differs;                          // input pins that may differ: ui[0..7], then uio[0..7]
  (* anyconst *) wire [15:0] mine;                             // output pins that only ME may claim; the other threads may claim only the rest
  wire [15:0] a_in = {a_uio_in, a_ui_in}, b_in = {b_uio_in, b_ui_in};
  wire [1:0] phase = a_s_now[1:0] - ME;                        // 0 execute, 1 the next fetch, 2 memory, 3 decode
  // ME had its fetch cycle and used it: it ran and was not halted. Otherwise the word that comes now is one of the host, and may differ.
  reg fetched; always @(posedge clk) fetched <= rst_n && phase == 2'd1 && a_run[ME] && !a_halted[ME];
  wire a_me = a_tr_valid && a_x_thread == ME, b_me = b_tr_valid && b_x_thread == ME;
  // The lanes of S that a word reads in this slot (isa.md 4.3), with the encodings of spec/isa.yaml. INLANE is the last field of the state.
  function [3:0] reads (input [15:0] w, input starts, input [1:0] inlane);
    reads = 4'd0;
    if (w[15:13] == 3'b000 && w[10] && starts) reads = 4'd1 << inlane;          // SET or OUT with the `in` flag, in σ
    if ((w & 16'hff3f) == 16'h7b00) reads = 4'd1 << w[7:6];                     // IN lane
    if ((w & 16'hfc7f) == 16'h7003) reads = 4'hf;                               // GET rd, S
    if (w[15:12] == 4'h8 && w[11:8] >= 4'd10 && w[11:8] <= 4'd13) reads = 4'd1 << (w[11:8] - 4'd10);   // JMP P0 to P3
  endfunction
  // Which bits of S come from a pin that differs, followed from the ports of the core only. pin_of: the pin of each input lane, as the next
  // slot of ME uses it (a CFG INn in x counts from x + 4 on); after a stop or reset ui[0]. A timed instruction that ends in ε samples the pins
  // of slot ε; S has them from ε + 8 on. shot1 is the event of the last slot, shot2 that of the slot before it. S = 0 after a stop or reset.
  reg [15:0] pin_of; reg moves; reg [1:0] moved_lane; reg [3:0] moved_pin;
  reg shot1, shot2; reg [3:0] bad1, bad2, s_bad;
  wire [3:0] bad_now = {differs[pin_of[15:12]], differs[pin_of[11:8]], differs[pin_of[7:4]], differs[pin_of[3:0]]};
  always @(posedge clk)
    if (!rst_n || a_stop[ME]) begin
      pin_of <= 16'd0; moves <= 1'b0; shot1 <= 1'b0; shot2 <= 1'b0; s_bad <= 4'd0;
    end else begin
      if (phase == 2'd0) begin
        moves <= a_me && a_cfg_valid && a_cfg_reg[2]; moved_lane <= a_cfg_reg[1:0]; moved_pin <= a_cfg_data[3:0];
        shot1 <= a_me && (a_act_valid || a_snap_valid); bad1 <= bad_now; shot2 <= shot1; bad2 <= bad1;
      end
      if (phase == 2'd3 && moves) pin_of[4*moved_lane +: 4] <= moved_pin;
      if (phase == 2'd3 && shot2) s_bad <= bad2;
    end
  wire a_claims = a_cfg_valid && !a_cfg_reg[2] && a_cfg_data[4] && a_cfg_data[3:0] != 4'd5;
  wire b_claims = b_cfg_valid && !b_cfg_reg[2] && b_cfg_data[4] && b_cfg_data[3:0] != 4'd5;
  always @* begin
    assume (((a_in ^ b_in) & ~differs) == 16'd0);
    assume (a_run[ME] == b_run[ME] && a_entry[8*ME +: 8] == b_entry[8*ME +: 8]);
    if (a_x_thread == ME) assume (word_kept);                                        // ME only; the words of the others may change at any time
    // host actions for ME
    assume ((a_txq_push && a_host_thread == ME) == (b_txq_push && b_host_thread == ME) && (a_rxq_pop && a_host_thread == ME) == (b_rxq_pop && b_host_thread == ME));
    assume ((a_host_thread == ME ? a_stat_clear : 5'd0) == (b_host_thread == ME ? b_stat_clear : 5'd0));
    if (a_txq_push && a_host_thread == ME) assume (a_host_wdata == b_host_wdata);
    if (phase == 2'd2 && fetched) assume (a_pmem_rdata == b_pmem_rdata);   // the program of ME; its addresses are the same, as asserted
    // ME does not load, does not read a pin that differs, and shares no pin
    if (a_me) assume (a_tr_word[15:11] != 5'b10100);
    if (b_me) assume (b_tr_word[15:11] != 5'b10100);
    if (a_me) assume ((reads(a_tr_word, a_tr_first, a_s_state[67*ME +: 2]) & s_bad) == 4'd0 && !(waits(a_tr_word) && differs[pin_of[4*a_tr_word[7:6] +: 4]]));
    if (b_me) assume ((reads(b_tr_word, b_tr_first, b_s_state[67*ME +: 2]) & s_bad) == 4'd0 && !(waits(b_tr_word) && differs[pin_of[4*b_tr_word[7:6] +: 4]]));
    if (a_claims) assume (mine[a_cfg_data[3:0]] == (a_x_thread == ME));
    if (b_claims) assume (mine[b_cfg_data[3:0]] == (b_x_thread == ME));
  end

  reg same_pins, same_line; reg a_own, b_own, its_shot; reg [3:0] its_bad;
  wire [15:0] a_pin = {a_uio_out, a_uo_out}, b_pin = {b_uio_out, b_uo_out}, a_on = {a_uio_oe, 8'd0}, b_on = {b_uio_oe, 8'd0};
  always @* begin
    same_pins = a_left[2*ME +: 2] == b_left[2*ME +: 2]; a_own = 1'b0; b_own = 1'b0;
    for (p = 0; p < 16; p = p + 1) if (p != 5) begin
      a_own = a_owned[p] && a_owner[2*p +: 2] == ME; b_own = b_owned[p] && b_owner[2*p +: 2] == ME;
      if (a_own != b_own || (a_owned[p] && a_own != mine[p]) || (b_owned[p] && b_own != mine[p])) same_pins = 1'b0;
      if (a_own && (a_pin[p] != b_pin[p] || a_on[p] != b_on[p] || a_lanes[4*p +: 4] != b_lanes[4*p +: 4] || a_pending[p] != b_pending[p])) same_pins = 1'b0;
      if (a_own && a_pending[p] && (a_level[p] != b_level[p] || a_drive[p] != b_drive[p])) same_pins = 1'b0;
      if (!a_owned[p] && (a_pin[p] != (p < 8) || a_on[p] || a_pending[p] || a_lanes[4*p +: 4] != 4'd0)) same_pins = 1'b0;    // at rest
      if (!b_owned[p] && (b_pin[p] != (p < 8) || b_on[p] || b_pending[p] || b_lanes[4*p +: 4] != 4'd0)) same_pins = 1'b0;
    end
    // the input side: S and the levels under way may differ in the lanes that come from a pin that differs, and nowhere else
    same_line = ((a_shot[4*ME +: 4] ^ b_shot[4*ME +: 4]) & ~s_bad) == 4'd0 && a_map[16*ME +: 16] == pin_of && b_map[16*ME +: 16] == pin_of;
    for (k = 0; k < 14; k = k + 1) if (((a_seen[16*k +: 16] ^ b_seen[16*k +: 16]) & ~differs) != 16'd0) same_line = 1'b0;
    if (phase == 2'd1 && a_line_valid[0] && a_line_wait[0] && (a_line[3:0] < 4'd2 || a_line[3:0] > 4'd13)) same_line = 1'b0;
    for (k = 1; k <= 3; k = k + 1) if (phase == k[1:0])
      if (a_ins[7*k - 1] != moves || b_ins[7*k - 1] != moves || (moves && (a_ins[7*k - 7 +: 6] != {moved_lane, moved_pin} || b_ins[7*k - 7 +: 6] != {moved_lane, moved_pin}))) same_line = 1'b0;
    if (phase != 2'd0 && shot1 && moves) same_line = 1'b0;                           // one word is not both a timed instruction and a CFG
    for (k = 1; k <= 7; k = k + 1) if (phase == k[1:0]) begin
      its_shot = k <= 4 ? shot1 : shot2;
      its_bad = !a_line_wait[k-1] || k == 1 ? 4'd0 : k <= 4 ? bad1 : bad2;          // δ and the age are the same; the levels of a WAIT travel from stage 2 on
      if (a_line_valid[k-1] != its_shot || b_line_valid[k-1] != its_shot
          || (its_shot && (a_line_wait[k-1] != b_line_wait[k-1] || ((a_line[4*k-4 +: 4] ^ b_line[4*k-4 +: 4]) & ~its_bad) != 4'd0))) same_line = 1'b0;
      // ME has not changed its lanes since ε, while the pin layer still needs them: a WAIT chooses its levels in ε + 1, SET and OUT in ε + 7
      if (its_shot && (k == 1 || !a_line_wait[k-1]) && (k <= 4 ? bad1 : bad2) != bad_now) same_line = 1'b0;
    end
  end
  wire same_time = a_s_now == b_s_now && a_s_run_before[ME] == b_s_run_before[ME] && a_halted[ME] == b_halted[ME];
  wire same_thread = a_s_pc[8*ME +: 8] == b_s_pc[8*ME +: 8] && a_s_regs[128*ME +: 128] == b_s_regs[128*ME +: 128] && a_s_deadline[16*ME +: 16] == b_s_deadline[16*ME +: 16]
    && a_s_again[ME] == b_s_again[ME] && a_s_faults[5*ME +: 5] == b_s_faults[5*ME +: 5] && a_s_state[67*ME +: 67] == b_s_state[67*ME +: 67];
  wire same_fifos = a_s_tx_count[3*ME +: 3] == b_s_tx_count[3*ME +: 3] && a_s_rx_count[3*ME +: 3] == b_s_rx_count[3*ME +: 3]
    && a_s_tx[64*ME +: 64] == b_s_tx[64*ME +: 64] && a_s_rx[64*ME +: 64] == b_s_rx[64*ME +: 64];
  wire same_pipe = (phase != 2'd2 || (a_s_m_valid == fetched && b_s_m_valid == fetched))
    && (phase != 2'd3 || (a_s_d_valid == b_s_d_valid && (!a_s_d_valid || a_pmem_word == b_pmem_word))) && (phase != 2'd0 || a_s_x_valid == b_s_x_valid)
    && (phase != 2'd1 || (!a_s_l1_valid && !b_s_l1_valid)) && (phase != 2'd2 || (!a_s_l2_valid && !b_s_l2_valid));
`ifdef COVER
  always @* if (first) assume (!rst_n);
`else
  // Beside reset, a start in which the two copies agree about ME: a bug shows sooner. No other thread executes in that one cycle, since free
  // registers of the execute stage could hold two instructions at once. Runs from reset are not limited by this.
  always @* if (first) assume (!rst_n || (phase == 2'd2 && same_time && same_thread && same_fifos && same_pipe && same_pins && same_line && a_s_fits[ME] && b_s_fits[ME] && !a_s_x_valid && !b_s_x_valid));
`endif
  always @* if (rst_n && !(first && phase != 2'd2)) begin
    assert (same_time); assert (same_thread); assert (same_fifos); assert (same_pipe);
    fits: assert (a_s_fits[ME] && b_s_fits[ME]);
    ages: assert ((!(a_me && a_snap_valid) || age_ok(a_snap_age)) && (!(b_me && b_snap_valid) || age_ok(b_snap_age)));
    the_pins: assert (same_pins); assert (same_line);
    // what ME shows: ε, D, results, and its next fetch
    assert (a_me == b_me && a_stop[ME] == b_stop[ME]);
    if (a_me) begin
      assert ({a_tr_first, a_tr_last, a_tr_faults, a_tr_pc, a_tr_word} == {b_tr_first, b_tr_last, b_tr_faults, b_tr_pc, b_tr_word});
      if (a_tr_last) the_deadline: assert (a_tr_d == b_tr_d && a_tr_we == b_tr_we && (!a_tr_we || (a_tr_rd == b_tr_rd && a_tr_data == b_tr_data)));
    end
    if (phase == 2'd1 && a_run[ME] && !a_halted[ME]) assert (a_pmem_en && b_pmem_en && !a_pmem_we && !b_pmem_we && a_pmem_addr == b_pmem_addr);
    if (a_host_thread == ME && b_host_thread == ME) assert (a_stat == b_stat && a_rxq_word == b_rxq_word);
  end
`ifdef COVER
  reg moved; always @(posedge clk) begin moved <= rst_n && (moved || (a_owned[8] && a_owner[17:16] == ME && a_on[8])); end
  // The host reads different words in a fetch cycle that ME does not use: before ME starts, and after ME has halted.
  reg host_reads, idle_read, halt_read;
  wire other_words = phase == 2'd2 && host_reads && a_pmem_rdata != b_pmem_rdata;
  always @(posedge clk) begin
    host_reads <= rst_n && a_pmem_done && b_pmem_done && !a_pmem_we && !b_pmem_we;
    idle_read <= rst_n && (idle_read || (other_words && !a_run[ME])); halt_read <= rst_n && (halt_read || (other_words && a_run[ME] && a_halted[ME]));
  end
  always @* if (rst_n && !first) begin
    cover (idle_read && a_me && a_tr_last);
    cover (a_me && later_slot && a_tr_last && a_s_regs != b_s_regs);                       // ME waited, beside threads that do other things
    cover (halt_read && a_me && a_tr_last);                                         // halted, stopped, started again
    cover (moved && a_uo_out != b_uo_out && a_s_regs != b_s_regs);                  // ME drives uio[0], and other pins differ
    cover (moved && a_run != b_run && a_seen[15:0] != b_seen[15:0]);
    cover (a_me && a_tr_faults[0] && a_tr_last && a_dmem_done != b_dmem_done);
    // ui[0] differs; ME has it in S and reads another lane of the same snapshot, or has no lane there and waits for another pin
    cover (differs[0] && s_bad == 4'b1101 && a_shot[4*ME +: 4] != b_shot[4*ME +: 4] && a_shot[4*ME + 1] && a_me && reads(a_tr_word, a_tr_first, a_s_state[67*ME +: 2]) == 4'b0010);
    cover (differs[0] && a_seen[16] != b_seen[16] && a_snap_valid && a_me && a_tr_word[7:6] == 2'd1);
  end
`endif
`endif
endmodule
`default_nettype wire
