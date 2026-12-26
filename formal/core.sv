// modus_core against the instruction set, for all time, for one thread `ME` in each task. ISA is spec/isa.md, ARCH is spec/architecture.md.
// The reference below holds the state of ISA section 2 and executes the words that the core gets from the program memory. In every cycle all
// ports that mean something for the thread, and all its state, must be those of the reference. That is P8, and the halves of P1, P3 and P4
// that lie in the core: ε, δ, LATE, D' and t*. pins.sv has the halves behind the ports, fifo.sv the contract of modus_fifo.
//
// "From any state": the first cycle is either any garbage with rst_n = 0, or any state of the thread at all that agrees with the reference
// (in the cycle in which its word is on pmem_rdata). So a wrong instruction shows within a few cycles, whatever it needs in the registers.
// The proof by induction then covers every run from reset. Cover tasks start from reset only.
// Free: snap, look, cfg_refused, dmem_rdata, all words, all host actions, everything about the other three threads.
// Assumed, all from ARCH "What the core may assume": run is 0 in reset and in cycle 0 and keeps a value for 8 cycles; at most one of txq_push,
// rxq_pop, stat_clear, pmem_req, dmem_req at a time; the word of an instruction does not change while it waits (ARCH section 15, point 11): if it
// executes in a later slot s, pmem_rdata in s - 2 was its word. Without such a slot nothing is assumed: if the thread is stopped in s - 1 or s, the
// word in s - 2 may be any, and this run and what follows it are covered.
// Not checked, because the specification leaves it open: LSn of a lane that was never mapped or set (ARCH section 15, point 10); PC after a halt.
// The names after `core.` are registers of src/core.v. They carry the induction; if one is renamed there, it must be renamed here.
`default_nettype none
module core_proof (
  input wire        clk, rst_n,
  input wire [15:0] pmem_rdata, dmem_rdata, host_wdata,
  input wire [3:0]  run, snap,
  input wire [31:0] entry,
  input wire [1:0]  host_thread,
  input wire        txq_push, rxq_pop, host_we, pmem_req, dmem_req, cfg_refused,
  input wire [4:0]  stat_clear,
  input wire [7:0]  host_addr,
  input wire [12:0] look
);
  localparam [1:0] ME = `ME;
  wire        pmem_en, pmem_we, dmem_en, dmem_we, pmem_done, dmem_done, act_valid, snap_valid, cfg_valid;
  wire [7:0]  pmem_addr, dmem_addr, tr_pc;
  wire [15:0] pmem_wdata, dmem_wdata, rxq_word, pmem_word, dmem_word, tr_word, tr_d, tr_data, tr_ld_data;
  wire [12:0] stat;
  wire [3:0]  halted, act_touch, act_level, act_drive, snap_age, stop;
  wire [1:0]  x_thread, act_delay, look_lane;
  wire [2:0]  cfg_reg, tr_rd;
  wire [4:0]  cfg_data, tr_faults;
  wire        tr_valid, tr_first, tr_last, tr_we, tr_ld_we;
  modus_core core (.*);

  (* hierconn *) wire [15:0]  \core.now ;
  (* hierconn *) wire [3:0]   \core.run_before ;
  (* hierconn *) wire [31:0]  \core.pc ;
  (* hierconn *) wire [511:0] \core.regs ;
  (* hierconn *) wire [63:0]  \core.deadline ;
  (* hierconn *) wire [3:0]   \core.again ;
  (* hierconn *) wire [19:0]  \core.faults ;
  (* hierconn *) wire [267:0] \core.state ;
  (* hierconn *) wire         \core.m_valid ;
  (* hierconn *) wire         \core.d_valid ;
  (* hierconn *) wire         \core.x_valid ;
  (* hierconn *) wire         \core.l1_valid ;
  (* hierconn *) wire         \core.l2_valid ;
  (* hierconn *) wire [2:0]   \core.l1_dest ;
  (* hierconn *) wire [2:0]   \core.l2_dest ;
  (* hierconn *) wire [63:0]  \core.tx_word ;
  (* hierconn *) wire [63:0]  \core.rx_word ;
  (* hierconn *) wire [11:0]  \core.tx_count ;
  (* hierconn *) wire [11:0]  \core.rx_count ;
  // The input ports of the two FIFOs of the thread
  wire tx_push, tx_pop, tx_clear, rx_push, rx_pop, rx_clear; wire [15:0] tx_wdata, rx_wdata;
`ifdef ME0
  (* hierconn *) wire \core.g_thread[0].u_tx.push ; (* hierconn *) wire \core.g_thread[0].u_tx.pop ; (* hierconn *) wire \core.g_thread[0].u_tx.clear ; (* hierconn *) wire [15:0] \core.g_thread[0].u_tx.wdata ;
  assign {tx_push, tx_pop, tx_clear, tx_wdata} = {\core.g_thread[0].u_tx.push , \core.g_thread[0].u_tx.pop , \core.g_thread[0].u_tx.clear , \core.g_thread[0].u_tx.wdata };
  (* hierconn *) wire \core.g_thread[0].u_rx.push ; (* hierconn *) wire \core.g_thread[0].u_rx.pop ; (* hierconn *) wire \core.g_thread[0].u_rx.clear ; (* hierconn *) wire [15:0] \core.g_thread[0].u_rx.wdata ;
  assign {rx_push, rx_pop, rx_clear, rx_wdata} = {\core.g_thread[0].u_rx.push , \core.g_thread[0].u_rx.pop , \core.g_thread[0].u_rx.clear , \core.g_thread[0].u_rx.wdata };
`elsif ME1
  (* hierconn *) wire \core.g_thread[1].u_tx.push ; (* hierconn *) wire \core.g_thread[1].u_tx.pop ; (* hierconn *) wire \core.g_thread[1].u_tx.clear ; (* hierconn *) wire [15:0] \core.g_thread[1].u_tx.wdata ;
  assign {tx_push, tx_pop, tx_clear, tx_wdata} = {\core.g_thread[1].u_tx.push , \core.g_thread[1].u_tx.pop , \core.g_thread[1].u_tx.clear , \core.g_thread[1].u_tx.wdata };
  (* hierconn *) wire \core.g_thread[1].u_rx.push ; (* hierconn *) wire \core.g_thread[1].u_rx.pop ; (* hierconn *) wire \core.g_thread[1].u_rx.clear ; (* hierconn *) wire [15:0] \core.g_thread[1].u_rx.wdata ;
  assign {rx_push, rx_pop, rx_clear, rx_wdata} = {\core.g_thread[1].u_rx.push , \core.g_thread[1].u_rx.pop , \core.g_thread[1].u_rx.clear , \core.g_thread[1].u_rx.wdata };
`elsif ME2
  (* hierconn *) wire \core.g_thread[2].u_tx.push ; (* hierconn *) wire \core.g_thread[2].u_tx.pop ; (* hierconn *) wire \core.g_thread[2].u_tx.clear ; (* hierconn *) wire [15:0] \core.g_thread[2].u_tx.wdata ;
  assign {tx_push, tx_pop, tx_clear, tx_wdata} = {\core.g_thread[2].u_tx.push , \core.g_thread[2].u_tx.pop , \core.g_thread[2].u_tx.clear , \core.g_thread[2].u_tx.wdata };
  (* hierconn *) wire \core.g_thread[2].u_rx.push ; (* hierconn *) wire \core.g_thread[2].u_rx.pop ; (* hierconn *) wire \core.g_thread[2].u_rx.clear ; (* hierconn *) wire [15:0] \core.g_thread[2].u_rx.wdata ;
  assign {rx_push, rx_pop, rx_clear, rx_wdata} = {\core.g_thread[2].u_rx.push , \core.g_thread[2].u_rx.pop , \core.g_thread[2].u_rx.clear , \core.g_thread[2].u_rx.wdata };
`elsif ME3
  (* hierconn *) wire \core.g_thread[3].u_tx.push ; (* hierconn *) wire \core.g_thread[3].u_tx.pop ; (* hierconn *) wire \core.g_thread[3].u_tx.clear ; (* hierconn *) wire [15:0] \core.g_thread[3].u_tx.wdata ;
  assign {tx_push, tx_pop, tx_clear, tx_wdata} = {\core.g_thread[3].u_tx.push , \core.g_thread[3].u_tx.pop , \core.g_thread[3].u_tx.clear , \core.g_thread[3].u_tx.wdata };
  (* hierconn *) wire \core.g_thread[3].u_rx.push ; (* hierconn *) wire \core.g_thread[3].u_rx.pop ; (* hierconn *) wire \core.g_thread[3].u_rx.clear ; (* hierconn *) wire [15:0] \core.g_thread[3].u_rx.wdata ;
  assign {rx_push, rx_pop, rx_clear, rx_wdata} = {\core.g_thread[3].u_rx.push , \core.g_thread[3].u_rx.pop , \core.g_thread[3].u_rx.clear , \core.g_thread[3].u_rx.wdata };
`endif
  wire [15:0] tx_head = \core.tx_word [16*ME +: 16], rx_head = \core.rx_word [16*ME +: 16];
  wire [2:0]  tx_n = \core.tx_count [3*ME +: 3], rx_n = \core.rx_count [3*ME +: 3];
  wire        tx_empty = tx_n == 3'd0, rx_full = rx_n == 3'd4;

  // ---- time and the host ----
  reg first = 1'b1;
  always @(posedge clk) first <= 1'b0;
  reg [15:0] cyc;                             // T
  reg        zero, before;                    // this is cycle 0; run[ME] in the cycle before
  reg [3:0]  held;                            // for how many cycles before this one run[ME] had the value `before`; stays at 8
  wire       on = run[ME];
  wire       turns = on != before;
  always @(posedge clk) begin
    cyc <= rst_n ? cyc + 16'd1 : 16'd0; zero <= !rst_n; before <= rst_n && on;
    held <= !rst_n ? 4'd8 : turns ? 4'd1 : held == 4'd8 ? 4'd8 : held + 4'd1;
  end
  always @* begin
    if (!rst_n || zero) assume (run == 4'd0);
    if (rst_n && turns) assume (held == 4'd8);
    assume (txq_push + rxq_pop + (stat_clear != 5'd0) + pmem_req + dmem_req <= 3'd1);
  end
  wire       stops = rst_n && before && !on;
  wire [1:0] phase = cyc[1:0] - ME;           // 0 execute, 1 the next fetch, 2 memory, 3 decode
  wire       host_me = host_thread == ME;

  // ---- state of the thread, ISA section 2 ----
  reg [7:0]   PC;
  reg [127:0] R;
  reg [15:0]  D, OSR, ISR;
  reg [4:0]   ocnt, icnt, othr, ithr;         // thresholds 1 to 16
  reg         omsb, oauto, imsb, iauto, LB, Z, TO, is_halted;
  reg [1:0]   INLANE;
  reg [3:0]   ls_known, ls_z, ls_one;
  reg [4:0]   F;
  reg         waiting, reached;               // the instruction has had a slot; WAIT: D' <= c - 2 was true
  reg [15:0]  start;                          // of a waiting instruction: D', or what takes its place in a late WAIT
  reg [15:0]  word;                           // its word, taken from pmem_rdata in σ - 2
  reg [15:0]  newest;                         // pmem_rdata in the last s - 2 of any slot, also of a later one
  reg         fetched;                        // the last fetch cycle was used
  reg         ld1, ld2; reg [2:0] ld_rd; reg [15:0] ld_word;   // an LD 1 or 2 cycles ago
  wire exec = rst_n && on && !turns && held >= 4'd3 && !is_halted && phase == 2'd0;
  always @* if (exec && waiting) assume (newest == word);                      // only in a later slot that really executes

  // ---- decode, table of ISA section 3 ----
  wire [15:0] w = word;
  wire i_set = w[15:12] == 4'h0, i_out = w[15:12] == 4'h1, i_wait = w[15:12] == 4'h2 && w[2:0] == 3'd0;
  wire i_cfg = w[15:12] == 4'h3 && w[11:8] <= 4'd10;
  wire i_ldi = w[15:12] == 4'h4 && !w[8], i_ldih = w[15:12] == 4'h4 && w[8], i_addi = w[15:12] == 4'h5 && !w[8], i_cmpi = w[15:12] == 4'h5 && w[8];
  wire i_pair = w[15:12] == 4'h6 && w[11:8] <= 4'd11 && w[1:0] == 2'd0;
  wire i_get = w[15:10] == 6'b011100 && w[6:3] == 4'd0 && w[2:0] <= 3'd4, i_put = w[15:10] == 6'b011101 && w[6:3] == 4'd0 && w[2:0] <= 3'd1;
  wire i_pull = w == 16'h7800, i_push = w == 16'h7900, i_bit = w == 16'h7a00, i_in = w[15:8] == 8'h7b && w[5:0] == 6'd0;
  wire i_jr = w[15:8] == 8'h7c && w[4:0] == 5'd0, i_halt = w == 16'h7d00;
  wire i_jmp = w[15:12] == 4'h8, i_djnz = w[15:11] == 5'b10010, i_jal = w[15:11] == 5'b10011, i_ld = w[15:11] == 5'b10100, i_st = w[15:11] == 5'b10101;
  wire i_now = w[15:12] == 4'hb, i_adv = w[15:12] == 4'hc, i_andi = w[15:12] == 4'hd && !w[8], i_tsti = w[15:12] == 4'hd && w[8];
  wire legal = i_set | i_out | i_wait | i_cfg | i_ldi | i_ldih | i_addi | i_cmpi | i_pair | i_get | i_put | i_pull | i_push | i_bit | i_in | i_jr | i_halt
             | i_jmp | i_djnz | i_jal | i_ld | i_st | i_now | i_adv | i_andi | i_tsti;
  wire i_act = i_set | i_out;
  wire [15:0] imm = {8'd0, w[7:0]}, simm = {{8{w[7]}}, w[7:0]};

  // ---- timed instructions, ISA 4 ----
  wire [15:0] step = w[9:8] == 2'd0 ? 16'd0 : R[16 * (4 + w[9:8]) +: 16];
  wire [15:0] dp = waiting ? start : D + step;                                 // D'
  wire signed [15:0] d16 = dp - cyc;
  wire signed [17:0] d = d16;                                                  // d(D', c), without overflow below
  wire        late_act = d < 2;
  wire [1:0]  delta = late_act ? 2'd0 : d - 2;
  wire        too_old = !waiting && d < -13;
  wire [15:0] from = too_old ? cyc - 16'd13 : dp;                              // the first cycle that counts
  wire signed [17:0] dfrom = too_old ? -18'sd13 : d;
  wire        all_count = waiting && reached;
  reg         found, by_limit; reg [3:0] found_age; integer k;
  always @* begin                                                              // from the oldest cycle c - 13 (later slots: c - 5) to c - 2
    found = 1'b0; by_limit = 1'b0; found_age = 4'd0;
    for (k = 13; k >= 2; k = k - 1)
      if (!found && (!waiting || k <= 5) && (all_count || dfrom + k <= 0)) begin
        if (w[5:3] != 3'd0 && cyc - k[15:0] - from == R[16 * w[5:3] +: 16]) begin found = 1'b1; by_limit = 1'b1; found_age = k[3:0]; end
        else if (look[k-2] == w[10] && (!w[11] || look[k-1] != w[10])) begin found = 1'b1; found_age = k[3:0]; end
      end
  end
  wire ends = i_act ? d <= 5 : i_wait ? found : 1'b1;                          // this slot is ε

  // ---- the effect of one slot ----
  reg [7:0]   nPC; reg [127:0] nR; reg [15:0] nD, nOSR, nISR, res, push_word; reg [4:0] nocnt, nicnt, nothr, nithr, set;
  reg         nomsb, noauto, nimsb, niauto, nLB, nZ, nTO, writes, pops, pushes, b, holds, taking, shifting;
  reg [1:0]   nINLANE; reg [3:0] nls_known, nls_z, nls_one, touch, drv_known, drv, lvl; reg [2:0] rd; reg [1:0] code;
  reg [15:0]  a, y; integer n;
  always @* begin
    nPC = PC + 8'd1; nD = D; nOSR = OSR; nISR = ISR; nocnt = ocnt; nicnt = icnt; nothr = othr; nithr = ithr; set = 5'd0;
    nomsb = omsb; noauto = oauto; nimsb = imsb; niauto = iauto; nLB = LB; nZ = Z; nTO = TO; writes = 1'b0; pops = 1'b0; pushes = 1'b0; push_word = 16'd0;
    nINLANE = INLANE; nls_known = ls_known; nls_z = ls_z; nls_one = ls_one; touch = 4'd0; drv_known = 4'hf; drv = 4'd0; lvl = 4'd0; res = 16'd0; holds = 1'b0; code = 2'd0; b = 1'b0;
    rd = w[11:9];
    if (i_pair) rd = w[7:5];
    if (i_get) rd = w[9:7];
    if (i_djnz | i_jal | i_ld | i_st) rd = w[10:8];
    a = R[16 * rd +: 16]; y = R[16 * w[4:2] +: 16];
    // ISA 4.4: shift a bit in, in slot σ. It comes before the bit that OUT takes.
    shifting = i_in | (i_act & w[10] & !waiting);
    if (shifting) begin
      b = snap[i_in ? w[7:6] : INLANE];
      if (icnt == 5'd0) nISR = 16'd0;
      if (imsb) nISR = {nISR[14:0], b}; else nISR[icnt[3:0]] = b;
      nicnt = icnt + 5'd1; nLB = b;
      if (nicnt == ithr) begin nicnt = 5'd0; if (iauto) begin pushes = 1'b1; push_word = nISR; end end
    end
    if (i_push) begin pushes = 1'b1; push_word = ISR; nicnt = 5'd0; end
    if (pushes && rx_full) set[3] = 1'b1;                                      // OVER
    // take a bit, in slot ε
    taking = i_bit | (i_out & ends);
    if (taking) begin
      if (ocnt == othr && oauto && !tx_empty) begin nOSR = tx_head; nocnt = 5'd0; pops = 1'b1; end
      if (nocnt == othr) begin b = 1'b1; set[2] = 1'b1; end                    // UNDER
      else begin b = omsb ? nOSR[othr - 5'd1 - nocnt] : nOSR[nocnt]; if (i_bit || w[11]) nocnt = nocnt + 5'd1; end
      nLB = b;
    end
    if (i_pull) if (tx_empty) begin nocnt = othr; set[2] = 1'b1; end else begin nOSR = tx_head; nocnt = 5'd0; pops = 1'b1; end
    // ISA 4.2: the lanes
    if (i_act && ends) for (n = 0; n < 4; n = n + 1) begin
      code = w[7 - 2*n -: 2]; touch[n] = code != 2'd0;
      if (i_out && n < 2) begin
        drv[n] = !(code == 2'd3 && b); lvl[n] = code == 2'd2 ? !b : b;
      end else if (code == 2'd3 && i_set && w[11]) begin                       // toggle; a released lane stays released
        drv_known[n] = ls_known[n]; drv[n] = !ls_z[n]; lvl[n] = !ls_one[n];
      end else begin drv[n] = code != 2'd3; lvl[n] = code == 2'd2; end
      if (touch[n]) begin nls_known[n] = drv_known[n]; nls_z[n] = !drv[n]; nls_one[n] = lvl[n]; end
    end
    if (i_act && ends) begin nD = dp; set[0] = late_act; end
    if (i_wait) begin set[0] = too_old; if (ends) begin nD = cyc - {12'd0, found_age}; nTO = by_limit; end end
    // ISA 5.1 to 5.4
    if (i_now) nD = cyc + {4'd0, w[11:0]};
    if (i_adv) nD = D + {4'd0, w[11:0]};
    if (i_ldi)  begin writes = 1'b1; res = imm; end
    if (i_ldih) begin writes = 1'b1; res = {w[7:0], a[7:0]}; end
    if (i_addi) begin writes = 1'b1; res = a + simm; nZ = res == 16'd0; end
    if (i_andi) begin writes = 1'b1; res = a & imm; nZ = res == 16'd0; end
    if (i_cmpi) nZ = a == imm;
    if (i_tsti) nZ = (a & imm) == 16'd0;
    if (i_pair) begin
      writes = w[11:8] < 4'd10;
      case (w[11:8])
        4'd0: res = y;            4'd1: res = a + y;                4'd2: res = a - y;             4'd3: res = a & y;
        4'd4: res = a | y;        4'd5: res = a ^ y;                4'd6: res = y << 1;            4'd7: res = y >> 1;
        4'd8: res = (a >> 1) ^ (a[0] != LB ? y : 16'd0);            4'd9: res = {y[7:0], y[15:8]}; default: res = 16'd0;
      endcase
      if (w[11:8] >= 4'd1 && w[11:8] <= 4'd7) nZ = res == 16'd0;
      if (w[11:8] == 4'd10) nZ = a == y;
      if (w[11:8] == 4'd11) nZ = a < y;
    end
    if (i_get) begin writes = 1'b1; case (w[2:0]) 3'd0: res = D; 3'd1: res = OSR; 3'd2: res = ISR; 3'd3: res = {12'd0, snap}; default: res = {14'd0, ME}; endcase end
    if (i_put) if (w[0]) begin nOSR = R[16 * w[9:7] +: 16]; nocnt = 5'd0; end else nD = R[16 * w[9:7] +: 16];
    case (w[11:8])
      4'd0: holds = 1'b1;     4'd1: holds = Z;        4'd2: holds = !Z;       4'd3: holds = TO;
      4'd4: holds = !TO;      4'd5: holds = LB;       4'd6: holds = !LB;      4'd7: holds = tx_empty;
      4'd8: holds = rx_full;  4'd9: holds = ocnt < othr; 4'd10, 4'd11, 4'd12, 4'd13: holds = snap[w[11:8] - 4'd10];
      4'd14: holds = !tx_empty; default: holds = ocnt < othr || !tx_empty;
    endcase
    if (i_jmp && holds) nPC = w[7:0];
    if (i_djnz) begin writes = 1'b1; res = a - 16'd1; if (res != 16'd0) nPC = w[7:0]; end
    if (i_jal) begin writes = 1'b1; res = {8'd0, PC + 8'd1}; nPC = w[7:0]; end
    if (i_jr) nPC = R[16 * w[7:5] +: 8];
    if (i_cfg) case (w[11:8])
      4'd0, 4'd1, 4'd2, 4'd3: if (w[4]) begin
        if (cfg_refused) set[4] = 1'b1;                                        // PIN
        else begin nls_known[w[9:8]] = 1'b1; nls_z[w[9:8]] = w[3]; nls_one[w[9:8]] = 1'b1; end
      end
      4'd8: begin nothr = {1'b0, w[3:0]} + 5'd1; nomsb = w[4]; noauto = w[5]; nocnt = nothr; end
      4'd9: begin nithr = {1'b0, w[3:0]} + 5'd1; nimsb = w[4]; niauto = w[5]; nicnt = 5'd0; end
      4'd10: nINLANE = w[1:0];
      default: ;
    endcase
    if (!legal) set[1] = 1'b1;                                                 // ILL
    nR = R; if (writes) nR[16 * rd +: 16] = res;
  end
  wire [15:0] address = R[16 * w[7:5] +: 16] + {11'd0, w[4:0]};

  always @(posedge clk) begin
    if (phase == 2'd1) fetched <= on && !is_halted;
    if (phase == 2'd2) begin newest <= pmem_rdata; if (!waiting || stops) word <= pmem_rdata; end
    ld1 <= exec && i_ld; ld2 <= ld1; ld_word <= dmem_rdata;
    F <= (F & ~(host_me ? stat_clear : 5'd0)) | (exec ? set : 5'd0);
    if (ld2 && on) R[16 * ld_rd +: 16] <= ld_word;
    if (!on) PC <= entry[8*ME +: 8];
    if (exec) begin
      waiting <= !ends; start <= from; reached <= all_count || dfrom <= -2;
      if (i_ld) ld_rd <= rd;
      is_halted <= i_halt || !legal;
      if (ends) PC <= nPC;
      R <= nR; D <= nD; OSR <= nOSR; ISR <= nISR; ocnt <= nocnt; icnt <= nicnt; othr <= nothr; ithr <= nithr; omsb <= nomsb; oauto <= noauto;
      imsb <= nimsb; iauto <= niauto; LB <= nLB; Z <= nZ; TO <= nTO; INLANE <= nINLANE; ls_known <= nls_known; ls_z <= nls_z; ls_one <= nls_one;
    end
    if (!rst_n || stops) begin                                                 // the start values of ISA section 2
      R <= 128'd0; D <= 16'd0; OSR <= 16'd0; ISR <= 16'd0; othr <= 5'd16; ocnt <= 5'd16; ithr <= 5'd16; icnt <= 5'd0; omsb <= 1'b0; oauto <= 1'b0;
      imsb <= 1'b0; iauto <= 1'b0; LB <= 1'b0; Z <= 1'b0; TO <= 1'b0; INLANE <= 2'd0; ls_known <= 4'd0; ls_z <= 4'd0; ls_one <= 4'd0; F <= 5'd0;
      waiting <= 1'b0; is_halted <= 1'b0;
    end
    if (!rst_n) begin PC <= 8'd0; ld1 <= 1'b0; ld2 <= 1'b0; fetched <= 1'b0; end
  end

  // ---- the state of the core is that of the reference ----
  wire [15:0] s_osr, s_isr; wire [4:0] s_left; wire [3:0] s_icnt, s_drive, s_level, s_othr, s_ithr; wire s_lb, s_z, s_to, s_passed, s_omsb, s_oauto, s_imsb, s_iauto;
  wire [1:0] s_inlane;
  assign {s_osr, s_left, s_isr, s_icnt, s_lb, s_z, s_to, s_passed, s_drive, s_level, s_othr, s_omsb, s_oauto, s_ithr, s_imsb, s_iauto, s_inlane} = \core.state [67*ME +: 67];
  // The registers that hold the low bits of T, each with its own offset, always agree with it.
  (* hierconn *) wire [1:0] \core.x_state ;  (* hierconn *) wire [1:0] \core.x_core ;  (* hierconn *) wire [1:0] \core.x_port ;
  (* hierconn *) wire [1:0] \core.d_thread ;  (* hierconn *) wire [1:0] \core.a_high ;  (* hierconn *) wire [1:0] \core.a_low ;
  (* hierconn *) wire [1:0] \core.b_high ;  (* hierconn *) wire [1:0] \core.b_low ;  (* hierconn *) wire [1:0] \core.l_thread ;
  (* hierconn *) wire [1:0] \core.f_thread ;
  wire copies     = \core.x_state == cyc[1:0] + 2'd0 && \core.x_core == cyc[1:0] + 2'd0 && \core.x_port == cyc[1:0] + 2'd0 && \core.d_thread == cyc[1:0] + 2'd1 &&
    \core.a_high == cyc[1:0] + 2'd1 && \core.a_low == cyc[1:0] + 2'd1 && \core.b_high == cyc[1:0] + 2'd1 && \core.b_low == cyc[1:0] + 2'd1 &&
    \core.l_thread == cyc[1:0] + 2'd2 && \core.f_thread == cyc[1:0] + 2'd3;
  wire same_time  = copies && \core.now == cyc && \core.run_before [ME] == before && held >= 4'd1 && held <= 4'd8;
  wire same_regs  = \core.regs [128*ME +: 128] == R;
  wire same_d     = \core.deadline [16*ME +: 16] == (waiting ? start : D) && \core.again [ME] == waiting;
  wire same_pc    = is_halted || \core.pc [8*ME +: 8] == PC;
  wire same_fault = \core.faults [5*ME +: 5] == F && halted[ME] == is_halted;
  wire same_out   = s_osr == OSR && s_left == othr - ocnt && s_othr == othr - 5'd1 && s_omsb == omsb && s_oauto == oauto;
  wire same_in    = s_isr == ISR && s_icnt == icnt && s_ithr == ithr - 5'd1 && s_imsb == imsb && s_iauto == iauto && s_inlane == INLANE;
  wire same_flags = s_lb == LB && s_z == Z && s_to == TO && s_passed == (waiting && i_wait && reached);
  wire same_lanes = ((s_drive ^ ~ls_z) & ls_known) == 4'd0 && ((s_level ^ ls_one) & ls_known & ~ls_z) == 4'd0;
  wire same_load  = (phase != 2'd1 || (\core.l1_valid == ld1 && (!ld1 || \core.l1_dest == ld_rd)))
                 && (phase != 2'd2 || (\core.l2_valid == ld2 && (!ld2 || (\core.l2_dest == ld_rd && dmem_word == ld_word))));
  wire same_pipe  = (phase != 2'd2 || \core.m_valid == fetched) && (phase != 2'd3 || (\core.d_valid == fetched && (!fetched || pmem_word == newest)))
                 && (phase != 2'd0 || \core.x_valid == fetched);
  // facts about the reference itself that the induction needs
  wire sane = othr >= 5'd1 && othr <= 5'd16 && ocnt <= othr && ithr >= 5'd1 && ithr <= 5'd16 && icnt < ithr && tx_n <= 3'd4 && rx_n <= 3'd4
           && (!waiting || ((i_act || i_wait) && !is_halted && before)) && (phase != 2'd1 || !ld2) && (phase != 2'd2 || !ld1) && (phase != 2'd3 || (!ld1 && !ld2)) && (phase != 2'd0 || (!ld1 && !ld2))
           && (before || (!is_halted && !waiting)) && (!ld1 || !waiting) && (!ld2 || !waiting)
           && (!ld1 || before) && (!ld2 || before || held == 4'd1) && (before || !fetched || held < (phase == 2'd2 ? 4'd1 : phase == 2'd3 ? 4'd2 : phase == 2'd0 ? 4'd3 : 4'd4))
           && (!before || phase == 2'd1 || fetched == (!is_halted && held >= (phase == 2'd2 ? 4'd1 : phase == 2'd3 ? 4'd2 : 4'd3)));
  // a waiting instruction did not end in its last slot, `ago` cycles before this one, and a WAIT that has not reached D' could not have
  wire [15:0] ago = phase == 2'd0 ? 16'd4 : {14'd0, phase};
  wire signed [15:0] d_last = start - cyc + ago;
  wire sane_wait = !waiting || (i_act ? d_last > 16'sd5 : reached || d_last > -16'sd2);
  wire sane_isr = icnt == 5'd0 || (ISR >> icnt) == 16'd0;                      // the bits above the collected ones are 0
  wire same = same_time && same_regs && same_d && same_pc && same_fault && same_out && same_in && same_flags && same_lanes && same_load && same_pipe && sane && sane_wait && sane_isr;
`ifdef COVER
  always @* if (first) assume (!rst_n);
`else
  always @* if (first) assume (!rst_n || (phase == 2'd2 && same));
`endif

`ifdef CHECK
  reg [15:0] rdata_before, drdata_before; always @(posedge clk) begin rdata_before <= pmem_rdata; drdata_before <= dmem_rdata; end
  wire fetches = phase == 2'd1 && on && !is_halted;
  wire uses = exec && (i_ld || i_st);
  always @* if (rst_n && !(first && !same)) begin
    a_time: assert (same_time); a_regs: assert (same_regs); a_d: assert (same_d); a_pc: assert (same_pc); a_fault: assert (same_fault);
    a_out: assert (same_out); a_in: assert (same_in); a_flags: assert (same_flags); a_lanes: assert (same_lanes); a_load: assert (same_load);
    a_pipe: assert (same_pipe); a_sane: assert (sane && sane_wait && sane_isr);
    // ARCH "Module interfaces": host and memories
    assert (x_thread == cyc[1:0] && stop[ME] == stops);
    if (!first) assert (pmem_word == rdata_before && dmem_word == drdata_before);
    if (phase == 2'd1) begin
      assert (pmem_en == (fetches || pmem_req) && pmem_done == (pmem_req && !fetches));
      if (fetches) assert (!pmem_we && pmem_addr == PC);
      else if (pmem_req) assert (pmem_we == host_we && pmem_addr == host_addr && (!host_we || pmem_wdata == host_wdata));
    end
    if (phase == 2'd0) begin
      assert (dmem_en == (uses || dmem_req) && dmem_done == (dmem_req && !uses));
      if (uses) assert (dmem_we == i_st && dmem_addr == address[7:0] && (!i_st || dmem_wdata == a));
      else if (dmem_req) assert (dmem_we == host_we && dmem_addr == host_addr && (!host_we || dmem_wdata == host_wdata));
    end
    if (host_me) assert (stat == {rx_n, tx_n, on, is_halted, F} && rxq_word == (rx_n == 3'd0 ? 16'd0 : rx_head));
    // The FIFOs get what ARCH 4.2 and ISA 4.4 say. A push to a full one and a pop of an empty one do nothing (fifo.sv).
    assert (tx_clear == stops && rx_clear == stops && tx_push == (txq_push && host_me) && (!tx_push || tx_wdata == host_wdata) && rx_pop == (rxq_pop && host_me));
    assert ((tx_pop && !tx_empty) == (exec && pops));
    assert ((rx_push && !rx_full) == (exec && pushes && !rx_full));
    if (rx_push && !rx_full) assert (rx_wdata == push_word);
    // One slot of the thread
    if (phase == 2'd0) begin
      assert (tr_valid == exec && tr_first == (exec && !waiting) && tr_last == (exec && ends) && tr_faults == (exec ? set : 5'd0));
      p1_action: assert (act_valid == (exec && i_act && ends));
      assert (snap_valid == (exec && i_wait && ends) && cfg_valid == (exec && i_cfg && !w[11]));
      assert (tr_we == (exec && ends && writes));
    end
    if (exec) begin
      assert (tr_pc == PC && tr_word == w);
      p3_late: assert (tr_faults[0] == ((i_act && ends && d < 2) || (i_wait && !waiting && d < -13)));
      if (ends) assert (tr_d == nD);
      if (writes) assert (tr_rd == rd && tr_data == res);
      if (i_act && ends) begin
        // On time in σ means on time in ε. In σ itself both are the same slot; an instruction that waited had d(D', σ) > 5.
        if (waiting) p1_in_time: assert (d >= 2 && d <= 5);
        p1_delay: assert (act_delay == delta && act_touch == touch && (late_act || (d >= 2 && d <= 5)));
        for (n = 0; n < 4; n = n + 1) if (touch[n] && drv_known[n]) assert (act_drive[n] == drv[n] && (!drv[n] || act_level[n] == lvl[n]));
      end
      if (i_wait) assert (look_lane == w[7:6]);
      if (i_wait && ends) p4_time: assert (snap_age == found_age && tr_d == cyc - found_age);
      if (i_cfg && !w[11]) assert (cfg_reg == w[10:8] && cfg_data == w[4:0]);
    end
    if (phase == 2'd2) assert (tr_ld_we == (ld2 && on) && (!ld2 || tr_ld_data == ld_word));
  end
`endif
`ifdef COVER
  reg was_waiting; always @(posedge clk) was_waiting <= rst_n && waiting;
  reg dropped; always @(posedge clk) dropped <= rst_n && (dropped || (stops && waiting && phase == 2'd3 && newest != word));
  always @* if (rst_n && !first) begin
    cover (exec && i_act && ends && delta == 2'd3 && waiting && touch != 4'd0);   // on time, after a wait
    cover (exec && i_act && ends && late_act);
    cover (exec && i_wait && ends && !by_limit && waiting && w[11]);              // an edge, found later than the first slot
    cover (exec && i_wait && ends && by_limit && found_age == 4'd3);
    cover (exec && i_wait && too_old);
    cover (ld2 && on && ld_word == 16'h1234);
    cover (exec && i_out && pops && b);                                           // auto-pull
    cover (exec && i_in && pushes && !rx_full);                                   // auto-push
    cover (exec && i_pair && w[11:8] == 4'd11 && nZ);
    cover (is_halted && F[1]);
    cover (F[4]);
    cover (stops && was_waiting);
    cover (dropped && exec && ends && w == 16'h7d00);   // stopped in s - 1 with another word in s - 2; later the thread runs again, up to a HALT
  end
`endif
endmodule
`default_nettype wire
