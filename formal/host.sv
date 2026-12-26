// src/host.v against host_reference.sv, for all time. ARCH is spec/architecture.md: section 7 (serial port, registers, exact times), section 8
// (reset) and "Module interfaces". The checks, by the start of their names:
//   s_*   speak of ports and registers of the design only. They hold with and without the timing of a legal host.
//   c_*   what the core may assume of the link. Only c_plen (a program access takes at most 4 cycles) also holds without the timing;
//         the covers of cover_any show a host that breaks each of the others.
//   r_*   the design equals the reference. Only with the timing of a legal host.
//   i_*   helper invariants that carry the induction.
// Tasks: `prove` has all of them, for a legal host. `any` (ANY_TIMING) lets HSCK and HCS_N change in any cycle and has s_* and c_plen.
//   There "a written word" and "an unknown address" are what the design itself takes for one; no reference is compared.
// "From any state": the first cycle is either any garbage with rst_n = 0, or any state at all. After such a start the checks are assumed for the
//   first EARLY cycles and asserted from then on, so a bug shows within a few cycles, where a frame from reset takes hundreds. In a run
//   from reset nothing is assumed in this way, and the induction covers all of them. Covers start from reset only.
//   Because a start may be a state that no run reaches, the task `frames` looks for the same bugs from reset (SCRIPT and FREE_LEN: four frames of the
//   shortest legal timing, which the solver picks). It is not in the manifest: `sby -f -d run_frames formal/host.sby frames` with the bug in src/host.v takes minutes.
// ASSUMED: a reset at the first clock edge; later ones at any time.
//   `host_pins` is the pads behind two registers that reset to 1, as in src/pins.v (in_ui4, in_ui5 and in_ui6 prove the levels there).
//   A legal host, at the pads: HSCK is 0 while HCS_N is 1; HSCK is high and low for at least 8 cycles; HCS_N falls at least 8 cycles before
//   a rising edge, rises at least 8 cycles after a falling edge and stays high for at least 8. It may end a frame after any bit. HMOSI is free.
//   The core: pmem_done exactly in a fetch cycle of a stopped or halted thread; dmem_done only with dmem_req; `halted` is 0 from the second
//   cycle of a stop on and stays 1 while the thread runs; at most 4 words in TX. All words and the rest of `stat` are free in every cycle.
// The reference is stricter than ARCH in one place: HERR[1] to HERR[3] are set at the end of the cycle of their event (section 15, point 9 leaves it open).
// Not checked: HMISO in the words of a write frame (section 15, point 8). "If the chip sets it in the same cycle, it stays set" for HERR cannot
//   be seen in this design: s_no_meet proves that a write of HERR never meets a cause.
// Not here: core and link together, the core's side of the ports (that an empty RX gives 0 is in core.sv), the wiring in src/project.v and the
//   synchroniser itself.
// The names after `dut.` are registers of src/host.v and carry the induction; if one is renamed there, it must be renamed here.
`default_nettype none
module host_proof (
    input wire        clk, rst_n,
    input wire        pad_cs, pad_sck, pad_mosi,
    input wire        dmem_free,                   // no LD or ST executes in this cycle
    input wire [3:0]  halted,
    input wire [15:0] pmem_word, dmem_word, rxq_word,
    input wire [12:0] stat
);
  reg first = 1'b1; always @(posedge clk) first <= 1'b0;
`ifdef PROOF
  reg       began_any; reg [5:0] age_any;          // cycles since a start from any state, stays at 63
  wire      any = first ? rst_n : began_any;
  wire      early = any && (first || age_any < 6'd`EARLY);
  always @(posedge clk) begin began_any <= any; age_any <= first ? 6'd1 : age_any == 6'd63 ? 6'd63 : age_any + 6'd1; end
  `define HOLDS(NAME, WHAT) begin if (early) assume (WHAT ); else NAME: assert (WHAT ); end
`else
  always @* if (first) assume (!rst_n);
  `define HOLDS(NAME, WHAT) NAME: assert (WHAT );
`endif

  // the two synchroniser registers of modus_pins, reset to 1 (in_ui4 to in_ui6)
  reg [2:0] s1, hp;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin s1 <= 3'b111; hp <= 3'b111; end
    else        begin s1 <= {pad_mosi, pad_sck, pad_cs}; hp <= s1; end
  wire hcs_n = hp[0], sck = hp[1], mosi = hp[2];

  wire        host_miso, txq_push, rxq_pop, host_we, pmem_req, dmem_req, pmem_done, dmem_done;
  wire [3:0]  run;
  wire [31:0] entry;
  wire [1:0]  host_thread;
  wire [15:0] host_wdata;
  wire [4:0]  stat_clear;
  wire [7:0]  host_addr;

  modus_host dut (
      .clk(clk), .rst_n(rst_n), .host_pins(hp), .host_miso(host_miso), .run(run), .entry(entry), .host_thread(host_thread),
      .host_wdata(host_wdata), .txq_push(txq_push), .rxq_pop(rxq_pop), .rxq_word(rxq_word), .stat(stat), .stat_clear(stat_clear),
      .halted(halted), .host_addr(host_addr), .host_we(host_we), .pmem_req(pmem_req), .pmem_done(pmem_done),
      .pmem_word(pmem_word), .dmem_req(dmem_req), .dmem_done(dmem_done), .dmem_word(dmem_word));

  // --- the core's port contract --------------------------------------------------------------------------------------------
  reg [1:0] x_thread;                              // c mod 4
  always @(posedge clk or negedge rst_n) if (!rst_n) x_thread <= 2'd0; else x_thread <= x_thread + 2'd1;
  wire [1:0] f_thread = x_thread + 2'd1;           // (c + 3) mod 4 has its fetch cycle
  assign pmem_done = pmem_req && !(run[f_thread] && !halted[f_thread]);
  assign dmem_done = dmem_req && dmem_free;
  reg [3:0] run_before, halted_before;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin run_before <= 4'd0; halted_before <= 4'd0; end
    else        begin run_before <= run;  halted_before <= halted; end
  always @* begin
    assume ((halted & ~run_before) == 4'd0);                           // 0 from the second cycle of a stop on
    assume ((halted_before & run_before & ~halted) == 4'd0);           // stays 1 while the thread runs
    assume (stat[9:7] <= 3'd4);                                        // a FIFO holds at most 4 words (fifo.sby)
  end

  // --- the legal host, ARCH section 7 --------------------------------------------------------------------------------------
  reg       cs_old, sck_old;                       // pad levels of the cycle before
  reg [3:0] cs_len, sck_len;                       // for how many cycles up to the one before they held; 8 = "8 or more"
  always @(posedge clk) begin
    cs_old  <= pad_cs;  cs_len  <= pad_cs  != cs_old  ? 4'd1 : cs_len  >= 4'd8 ? 4'd8 : cs_len  + 4'd1;
    sck_old <= pad_sck; sck_len <= pad_sck != sck_old ? 4'd1 : sck_len >= 4'd8 ? 4'd8 : sck_len + 4'd1;
  end
`ifndef ANY_TIMING
  always @* begin
    assume (!(pad_cs && pad_sck));                                     // HSCK rests at 0
    if (!first) begin
      if (pad_sck != sck_old) assume (sck_len >= 4'd8);                // HSCK high and low at least 8 cycles
      if (pad_sck && !sck_old) assume (!cs_old && cs_len >= 4'd8);     // HCS_N falls at least 8 cycles before a rising edge
      if (pad_cs && !cs_old) assume (!sck_old && sck_len >= 4'd8);     // and rises at least 8 cycles after a falling edge
      if (!pad_cs && cs_old) assume (cs_len >= 4'd8);                  // and stays high at least 8 cycles
    end
  end
`endif

`ifdef SCRIPT
  // Frames of the shortest legal timing: HCS_N low, 8 cycles, EDGES clocks of 8 + 8, HCS_N high 8 cycles. MOSI and the core stay free.
  reg [11:0] t = 12'd0;                            // cycle in the frame
  reg [2:0]  frame = 3'd0;
  `ifdef FREE_LEN
  // bug hunting: the solver picks each frame: cut (12 clocks), one written word (24), one read word (32), two written words (40)
  (* anyconst *) wire [15:0] choice;
  wire [1:0]  pick = choice[{frame, 1'b0} +: 2];
  wire [11:0] edges = pick == 2'd0 ? 12'd12 : pick == 2'd1 ? 12'd24 : pick == 2'd2 ? 12'd32 : 12'd40;
`elsif READ_FIRST
  wire [11:0] edges = frame == 3'd0 ? 12'd32 : 12'd24;
`else
  wire [11:0] edges = 12'd24;
`endif
  wire [11:0] done_at = {edges[7:0], 4'd0} + 12'd8;
  always @(posedge clk) if (!first) begin
    if (t == done_at + 12'd7) begin t <= 12'd0; frame <= frame + 3'd1; end
    else t <= t + 12'd1;
  end
  always @* if (!first) begin
    assume (rst_n);
    assume (pad_cs == (frame >= 3'd4 || t >= done_at));
    assume (pad_sck == (frame < 3'd4 && t >= 12'd8 && t < done_at - 12'd8 && t[3]));
  end
`endif

`ifdef FAST
  // Covers of the task `any`: HSCK changes in every cycle, far faster than a legal host. HCS_N stays free.
  always @* if (!first) begin assume (rst_n); assume (pad_sck != sck_old); end
`endif

  // --- the reference -------------------------------------------------------------------------------------------------------
  wire        m_push, m_pop, m_p_on, m_d_on, m_miso_fixed, m_miso;
  wire [3:0]  m_run, m_herr;
  wire [31:0] m_entry;
  wire [7:0]  m_pptr, m_dptr;
  wire [4:0]  m_clear;
  wire [1:0]  m_thread;
  host_model model (
      .clk(clk), .rst_n(rst_n), .hcs_n(hcs_n), .sck(sck), .mosi(mosi), .halted(halted), .pmem_done(pmem_done),
      .dmem_done(dmem_done), .pmem_word(pmem_word), .dmem_word(dmem_word), .rxq_word(rxq_word), .stat(stat),
      .run(m_run), .entry(m_entry), .pptr(m_pptr), .dptr(m_dptr), .herr(m_herr), .push(m_push), .pop(m_pop), .clear(m_clear),
      .thread(m_thread), .p_on(m_p_on), .d_on(m_d_on), .miso_fixed(m_miso_fixed), .miso(m_miso));

  (* hierconn *) wire        \model.sck_old ;  (* hierconn *) wire [5:0]  \model.pos ;    (* hierconn *) wire [7:0]  \model.cmd ;
  (* hierconn *) wire [7:0]  \model.sel ;      (* hierconn *) wire [15:0] \model.din ;    (* hierconn *) wire [15:0] \model.wdata ;
  (* hierconn *) wire [15:0] \model.rdata ;    (* hierconn *) wire        \model.w1 ;     (* hierconn *) wire        \model.r1 ;
  (* hierconn *) wire        \model.r2 ;       (* hierconn *) wire        \model.fell ;   (* hierconn *) wire        \model.gone ;
  (* hierconn *) wire        \model.p_new ;    (* hierconn *) wire [4:0]  \model.d_age ;  (* hierconn *) wire        \model.got1 ;
  (* hierconn *) wire        \model.got2 ;     (* hierconn *) wire        \model.from_d1 ;(* hierconn *) wire        \model.from_d2 ;
  (* hierconn *) wire        \model.free_level ;

  (* hierconn *) wire        \dut.sck_before ; (* hierconn *) wire        \dut.fall ;     (* hierconn *) wire        \dut.idle ;
  (* hierconn *) wire        \dut.has_command ;(* hierconn *) wire [7:0]  \dut.command ;  (* hierconn *) wire [4:0]  \dut.count ;
  (* hierconn *) wire [14:0] \dut.shift ;      (* hierconn *) wire [15:0] \dut.word ;     (* hierconn *) wire        \dut.strobe ;
  (* hierconn *) wire        \dut.fetch ;      (* hierconn *) wire [1:0]  \dut.loading ;  (* hierconn *) wire [7:0]  \dut.pptr ;
  (* hierconn *) wire [7:0]  \dut.dptr ;       (* hierconn *) wire [3:0]  \dut.herr ;     (* hierconn *) wire [4:0]  \dut.waited ;

  // --- ghosts for the properties -------------------------------------------------------------------------------------------
  reg       live;                                  // the cycle before was not in reset
  reg [3:0] held [0:3];                            // for how many cycles before this one a RUN bit had its value; stays at 8
  integer t_i;
  reg [5:0] since;                                 // cycles since the reference took up a word (w1 or r1), stays at 63
  reg [3:0] edges_since;                           // rising edges of HSCK since then, stays at 15
  wire      acting = \model.w1 || \model.r1 ;
  wire      edge_now = sck && !\model.sck_old ;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      live <= 1'b0; since <= 6'd63; edges_since <= 4'd15;
      for (t_i = 0; t_i < 4; t_i = t_i + 1) held[t_i] <= 4'd8;
    end else begin
      live <= 1'b1;
      since <= acting ? 6'd1 : since == 6'd63 ? 6'd63 : since + 6'd1;
      edges_since <= acting ? {3'd0, edge_now} : (edge_now && edges_since != 4'd15) ? edges_since + 4'd1 : edges_since;
      for (t_i = 0; t_i < 4; t_i = t_i + 1)
        held[t_i] <= run[t_i] != run_before[t_i] ? 4'd1 : held[t_i] >= 4'd8 ? 4'd8 : held[t_i] + 4'd1;
    end
  end

  // ===== Direct properties: they speak of the ports and the design's registers only, not of the reference ==================
  // What happened in the cycle before.
  reg        p_write;                  // a completed word was written
  reg [6:0]  p_adr;
  reg [15:0] p_wdata;
  reg        p_pdone, p_ddone, p_push_full, p_pop_empty, p_prefused, p_drefused, p_unknown, p_cs, pp_cs;
  reg [3:0]  p_herr;
  reg [7:0]  p_pptr, p_dptr;
  reg [31:0] p_entry;
  wire [6:0] a = \dut.command [6:0];
  wire       is_read = \dut.command [7];
  wire       w_now = \dut.strobe && !is_read;
  wire       listed_now = a == 7'h01 || a == 7'h02 || (a >= 7'h04 && a <= 7'h07) || (a >= 7'h10 && a <= 7'h17) ||
                          (is_read ? a == 7'h00 || (a >= 7'h1c && a <= 7'h1f) : a >= 7'h18 && a <= 7'h1b);
  // the 32nd cycle of an access that is not done
  wire       d_refused_now = dmem_req && !dmem_done && \dut.waited == 5'd31;
  wire       p_refused_now = pmem_req && run == 4'hf && halted == 4'h0;
  always @(posedge clk) begin
    p_write <= w_now; p_adr <= a; p_wdata <= \dut.word ;
    p_pdone <= pmem_done; p_ddone <= dmem_done;
    p_push_full <= txq_push && stat[9:7] == 3'd4; p_pop_empty <= rxq_pop && stat[12:10] == 3'd0;
    p_prefused <= p_refused_now; p_drefused <= d_refused_now; p_unknown <= \dut.strobe && !listed_now;
    p_herr <= \dut.herr ; p_pptr <= \dut.pptr ; p_dptr <= \dut.dptr ; p_entry <= entry;
    p_cs <= hcs_n; pp_cs <= p_cs;
  end
  reg live2; always @(posedge clk or negedge rst_n) if (!rst_n) live2 <= 1'b0; else live2 <= live;
  wire [3:0] clr_bits = (p_write && p_adr == 7'h02) ? p_wdata[3:0] : 4'd0;
  wire [3:0] set_bits = {p_unknown, p_pop_empty, p_push_full, p_prefused || p_drefused};
  integer k;
  always @* if (live) begin
    // H5
    `HOLDS(s_run_write,   run == ((p_write && p_adr == 7'h01) ? p_wdata[3:0] : run_before))
    for (k = 0; k < 4; k = k + 1) begin
      `HOLDS(s_entry_write, entry[8*k +: 8] == ((p_write && p_adr == 7'h14 + k) ? p_wdata[7:0] : p_entry[8*k +: 8]))
    end
    `HOLDS(s_run_hold0, run[0] == run_before[0] || held[0] >= 4'd8)
    `HOLDS(s_run_hold1, run[1] == run_before[1] || held[1] >= 4'd8)
    `HOLDS(s_run_hold2, run[2] == run_before[2] || held[2] >= 4'd8)
    `HOLDS(s_run_hold3, run[3] == run_before[3] || held[3] >= 4'd8)
    // H4
    `HOLDS(s_pptr, \dut.pptr == ((p_write && p_adr == 7'h04) ? p_wdata[7:0] : p_pdone ? p_pptr + 8'd1 : p_pptr))
    `HOLDS(s_dptr, \dut.dptr == ((p_write && p_adr == 7'h06) ? p_wdata[7:0] : p_ddone ? p_dptr + 8'd1 : p_dptr))
    `HOLDS(s_herr, \dut.herr == ((p_herr & ~clr_bits) | set_bits))
  end
  // H4: a write of HERR never meets a cause in the same cycle, so "set wins" can never decide anything in this design
  always @* if (live && w_now && a == 7'h02)
    `HOLDS(s_no_meet, !(p_refused_now || d_refused_now || (txq_push && stat[9:7] == 3'd4) || (rxq_pop && stat[12:10] == 3'd0) ||
                         !listed_now))
  // H3: HMISO is 1 from two cycles after `host_pins` shows HCS_N high
  always @* if (live2 && pp_cs) `HOLDS(s_miso_idle, host_miso)
  // H1: an action is one cycle long, and never two kinds at once
  reg p_push, p_pop, p_clr;
  always @(posedge clk) begin p_push <= txq_push; p_pop <= rxq_pop; p_clr <= stat_clear != 5'd0; end
  always @* if (live) begin
    `HOLDS(s_pulse,   !(txq_push && p_push) && !(rxq_pop && p_pop) && !(stat_clear != 5'd0 && p_clr))
    `HOLDS(s_one_fifo, txq_push + rxq_pop + (stat_clear != 5'd0) <= 1)
  end
  // H6
  always @* if (!rst_n || !live) begin
    `HOLDS(s_reset, run == 4'd0 && entry == 32'd0 && host_miso && !txq_push && !rxq_pop && stat_clear == 5'd0 && !pmem_req &&
                     !dmem_req && \dut.pptr == 8'd0 && \dut.dptr == 8'd0 && \dut.herr == 4'd0)
  end

  // ===== What the core may assume (ARCH "What the core may assume"); needs the host's timing ===============================
  reg        p_preq, p_dreq, p_we;
  reg [7:0]  p_haddr;
  reg [15:0] p_hwdata;
  reg [5:0]  preq_len, dreq_len;
  always @(posedge clk) begin p_preq <= pmem_req && !pmem_done; p_dreq <= dmem_req && !dmem_done; p_haddr <= host_addr;
                              p_hwdata <= host_wdata; p_we <= host_we; end
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin preq_len <= 6'd0; dreq_len <= 6'd0; end
    else begin preq_len <= pmem_req ? preq_len + 6'd1 : 6'd0; dreq_len <= dmem_req ? dreq_len + 6'd1 : 6'd0; end
  wire held_req = pmem_req && p_preq || dmem_req && p_dreq;     // a request that was already there and was not done
  always @* if (live) begin
`ifdef C_ONE
    `HOLDS(c_one,      txq_push + rxq_pop + (stat_clear != 5'd0) + pmem_req + dmem_req <= 1)
`endif
`ifdef C_ADDR
    if (held_req) `HOLDS(c_addr, host_addr == p_haddr && host_we == p_we)
`endif
`ifdef C_WDATA
    if (held_req && host_we) `HOLDS(c_wdata, host_wdata == p_hwdata)
`endif
`ifdef C_PLEN
    `HOLDS(c_plen,     preq_len + pmem_req <= 6'd4)
`endif
`ifdef C_DLEN
    `HOLDS(c_dlen,     dreq_len + dmem_req <= 6'd32)
`endif
  end

`ifndef ANY_TIMING
  // ===== The design equals the reference (H1 to H5) =======================================================================
  always @* if (rst_n) begin
    `HOLDS(r_run,    run == m_run)
    `HOLDS(r_entry,  entry == m_entry)
    `HOLDS(r_ptr,    \dut.pptr == m_pptr && \dut.dptr == m_dptr)
    `HOLDS(r_herr,   \dut.herr == m_herr)
    `HOLDS(r_push,   txq_push == m_push)
    `HOLDS(r_pop,    rxq_pop == m_pop)
    `HOLDS(r_clear,  stat_clear == m_clear)
    `HOLDS(r_preq,   pmem_req == m_p_on)
    `HOLDS(r_dreq,   dmem_req == m_d_on)
    if (m_push || m_pop || m_clear != 5'd0 || (\model.r2 && \model.sel [6:2] == 5'b00100)) `HOLDS(r_thread, host_thread == m_thread)
    if (m_push || m_clear != 5'd0) `HOLDS(r_wdata, host_wdata == \model.wdata )
    if (m_p_on || m_d_on) begin
      `HOLDS(r_addr,   host_addr == (m_d_on ? m_dptr : m_pptr) && host_we == !\model.sel [7])
      if (host_we) `HOLDS(r_mdata, host_wdata == \model.wdata )
    end
    if (m_miso_fixed) `HOLDS(r_miso, host_miso == m_miso)
  end

  // ===== Helper invariants, proved with the rest. They link the reference to the design ====================================
  wire [5:0] pos = \model.pos ;
  wire       rd = \model.sel [7];
  integer i;
  always @* if (rst_n) begin
    `HOLDS(i_sck,    \dut.sck_before == \model.sck_old )
    `HOLDS(i_fall,   \dut.fall == \model.fell && \dut.idle == \model.gone )
    `HOLDS(i_pos,    pos <= (rd ? 6'd31 : 6'd23) || pos < 6'd8)
    `HOLDS(i_has,    \dut.has_command == (pos >= 6'd8))
    `HOLDS(i_count,  {1'b0, \dut.count } == (pos >= 6'd8 ? pos - 6'd8 : pos))
    `HOLDS(i_cmd,    \dut.command == \model.sel )
    `HOLDS(i_strobe, \dut.strobe == (\model.w1 || \model.r1 ) && !(\model.w1 && \model.r1 ) && \dut.fetch == \model.r2 )
    `HOLDS(i_kind,   (!\model.w1 || !rd) && (!(\model.r1 || \model.r2 ) || rd))
    `HOLDS(i_load,   \dut.loading == {\model.got2 , \model.got1 })
    `HOLDS(i_wait,   dmem_req ? \dut.waited == \model.d_age : \model.d_age == 5'd0)
    // the bits that are in
    for (i = 0; i < 8; i = i + 1)
      if (pos < 6'd8 && i < pos) `HOLDS(i_cbits, \model.cmd [7 - i] == \dut.shift [pos - 1 - i])
    for (i = 0; i < 15; i = i + 1)
      if (!rd && pos >= 6'd8 && i < pos - 6'd8) `HOLDS(i_dbits, \model.din [15 - i] == \dut.shift [pos - 6'd9 - i])
    // the word register
    if (\model.w1 ) `HOLDS(i_wword, \dut.word == \model.wdata )
    if (rd && !\model.r1 && !\model.r2 && pos >= 6'd9) `HOLDS(i_rword, \dut.word == \model.rdata )
    // HMISO may be free only in a write frame
    if (\model.free_level ) `HOLDS(i_free, (!rd && pos >= 6'd8) || \model.gone )
  end

`ifndef ANY_TIMING
  // Time and edges since the last word: no new word can come while the last one is still at work.
  reg       h_old;                       // HSCK on `host_pins` one cycle ago
  reg [3:0] h_len;
  always @(posedge clk) begin h_old <= sck; h_len <= sck != h_old ? 4'd1 : h_len >= 4'd8 ? 4'd8 : h_len + 4'd1; end
  wire [3:0] hlen = sck != h_old ? 4'd0 : h_len >= 4'd8 ? 4'd8 : h_len;   // cycles before this one with this level
  wire [9:0] age = {4'd0, since} + 10'd1;            // cycles since the rising edge that made the word
  wire [9:0] need = {2'd0, edges_since, 4'd0} + (sck ? 10'd0 : 10'd8) + {6'd0, hlen};
  always @* if (rst_n) begin
    if (since < 6'd48) begin
      if (edges_since != 4'd0) `HOLDS(i_rate, age >= need)
      else if (sck) `HOLDS(i_first, hlen == 4'd0 ? since >= 6'd15 : {6'd0, hlen} == (age > 10'd8 ? 10'd8 : age))
      else          `HOLDS(i_low,   age >= 10'd8 + {6'd0, hlen} || hlen == 4'd8)
      `HOLDS(i_few,   edges_since <= 4'd3)
      `HOLDS(i_where, pos == 6'd0 || (pos < 6'd8 && pos <= edges_since) ||
                       (!rd && pos == 6'd8 + edges_since) || (rd && pos == 6'd9 + edges_since) ||
                       (pos >= 6'd8 && pos - 6'd8 < edges_since))
    end
    if (m_p_on ) `HOLDS(i_pyoung, since >= 6'd1 && since <= 6'd4 && \model.p_new == (since == 6'd1))
    if (m_p_on && !\model.p_new ) `HOLDS(i_pfree, run != 4'hf || (halted_before & run_before) != 4'd0)
    if (m_p_on || m_d_on ) `HOLDS(i_one, !(m_p_on && m_d_on ))
    if (m_d_on ) `HOLDS(i_dyoung, {1'b0, \model.d_age } + 6'd1 == since)
    if (\model.got1 ) `HOLDS(i_g1, since >= 6'd2 && since <= 6'd33 && !m_p_on && !m_d_on )
    if (\model.got2 ) `HOLDS(i_g2, since >= 6'd3 && since <= 6'd34 && !m_p_on && !m_d_on )
  end
`endif
`endif
`ifdef COVER
  // What a host sees: HMISO at each rising edge at the pad.
  reg [15:0] host_in = 16'd0;
  always @(posedge clk) if (pad_sck && !sck_old) host_in <= {host_in[14:0], host_miso};
  reg dref = 1'b0, pref = 1'b0;                     // a data or program access was refused
  always @(posedge clk) begin
    if (dmem_req && !dmem_done && \dut.waited == 5'd31) dref <= 1'b1;
    if (pmem_req && run == 4'hf && halted == 4'h0) pref <= 1'b1;
  end
  always @* if (!first) begin
`ifdef FAST
    v_stop:  cover (run_before == 4'hf && run == 4'h0);                               // two words of one frame: RUN = 0xf, then 0
    v_wait:  cover (pmem_req && preq_len == 6'd3 && pmem_done);                       // a program access that is done in its 4th cycle
    // what needs the timing of a legal host: without it the core may see each of these
    v_two:   cover (txq_push + rxq_pop + (stat_clear != 5'd0) + pmem_req + dmem_req > 1);
    v_moves: cover (held_req && host_addr != p_haddr);
    v_word:  cover (held_req && p_we && host_we && host_wdata != p_hwdata);
    v_long:  cover (dmem_req && dreq_len >= 6'd32);
`elsif READ_FIRST
    v_read:    cover (frame == 3'd1 && host_in == 16'h4d01 && \model.sel == 8'h80);   // a read frame: the host got ID
    v_memread: cover (frame == 3'd1 && host_in == 16'ha55a && \model.sel == 8'h87);   // a data word read back
`else
    v_write:   cover (frame == 3'd1 && t == 12'd0 && run == 4'hf);                    // a whole write frame: RUN = 0xf
    v_prefuse: cover (pref && \dut.herr [0]);                                         // a refused program access
    v_drefuse: cover (dref && \dut.herr [0]);                                         // a refused data access
`endif
  end
`endif
endmodule
`default_nettype wire
