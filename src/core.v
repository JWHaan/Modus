/*
 * Copyright (c) 2026 Han (JWHaan)
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

`include "isa_defs.vh"

// Four threads on one pipeline, spec/architecture.md section 4. An instruction that executes in cycle x is fetched in x - 3, is on
// `pmem_rdata` in x - 2 and is decoded in x - 1. In each cycle the four stages hold four different threads.
module modus_core (
    input  wire        clk,
    input  wire        rst_n,
    // memories
    output wire        pmem_en,
    output wire        pmem_we,
    output wire [7:0]  pmem_addr,
    output wire [15:0] pmem_wdata,
    input  wire [15:0] pmem_rdata,
    output wire        dmem_en,
    output wire        dmem_we,
    output wire [7:0]  dmem_addr,
    output wire [15:0] dmem_wdata,
    input  wire [15:0] dmem_rdata,
    // host
    input  wire [3:0]  run,
    input  wire [31:0] entry,
    input  wire [1:0]  host_thread,
    input  wire [15:0] host_wdata,
    input  wire        txq_push,
    input  wire        rxq_pop,
    output wire [15:0] rxq_word,
    output wire [12:0] stat,
    input  wire [4:0]  stat_clear,
    output reg  [3:0]  halted,
    input  wire [7:0]  host_addr,
    input  wire        host_we,
    input  wire        pmem_req,
    output wire        pmem_done,
    output reg  [15:0] pmem_word,
    input  wire        dmem_req,
    output wire        dmem_done,
    output reg  [15:0] dmem_word,
    // pin layer
    output wire [1:0]  x_thread,
    output wire        act_valid,
    output wire [1:0]  act_delay,
    output wire [3:0]  act_touch,
    output wire [3:0]  act_level,
    output wire [3:0]  act_drive,
    output wire        snap_valid,
    output wire [3:0]  snap_age,
    input  wire [3:0]  snap,
    output wire [1:0]  look_lane,
    input  wire [12:0] look,
    output wire        cfg_valid,
    output wire [2:0]  cfg_reg,
    output wire [4:0]  cfg_data,
    input  wire        cfg_refused,
    output wire [3:0]  stop,
    // trace
    output wire        tr_valid,
    output wire        tr_first,
    output wire        tr_last,
    output wire [7:0]  tr_pc,
    output wire [15:0] tr_word,
    output wire [4:0]  tr_faults,
    output wire [15:0] tr_d,
    output wire        tr_we,
    output wire [2:0]  tr_rd,
    output wire [15:0] tr_data,
    output wire        tr_ld_we,
    output wire [15:0] tr_ld_data
);

  // --- time, start and stop ---------------------------------------------------------------------

  reg  [15:0] now;                       // T
  reg  [3:0]  run_before;

  // The low bits of T choose a thread in hundreds of places. One register for all of them would need a slow tree of buffers,
  // so each group of places has its own. Each is set from another one, and no two bits have the same input, or synthesis would
  // make them one again. All are right after four cycles, whatever they held before.
  reg [1:0] x_state, x_core, x_port;        // executes now, T: for `state`, for the rest of the core, for the pin layer
  reg [1:0] d_thread;                       // is decoded now, T + 1
  reg [1:0] a_high, a_low, b_high, b_low;   // the same, for the halves of the two registers that are read
  reg [1:0] l_thread;                       // executed 2 cycles ago, its load ends now: T + 2
  reg [1:0] f_thread;                       // has its fetch cycle now, T + 3

  assign x_thread = x_port;
  assign stop     = run_before & ~run;

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      {x_state, x_core, x_port}                <= 6'd0;
      {d_thread, a_high, a_low, b_high, b_low} <= {5{2'd1}};
      l_thread                                 <= 2'd2;
      f_thread                                 <= 2'd3;
    end else begin
      d_thread <= now[1:0] + 2'd2;
      x_port   <= d_thread;
      f_thread <= d_thread + 2'd3;
      x_state  <= x_port   + 2'd1;
      a_high   <= x_port   + 2'd2;
      x_core   <= f_thread + 2'd2;
      b_high   <= f_thread + 2'd3;
      l_thread <= x_core   + 2'd3;
      a_low    <= x_core   + 2'd2;
      b_low    <= b_high   + 2'd1;
    end
  end

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      now        <= 16'd0;
      run_before <= 4'd0;
    end else begin
      now        <= now + 16'd1;
      run_before <= run;
    end
  end

  // --- state of the threads, thread 0 lowest ----------------------------------------------------

  reg [31:0]  pc;
  reg [511:0] regs;      // register r of thread t is word 8t + r
  reg [63:0]  deadline;  // D; while an instruction waits, its D' with the step already added (late WAIT: first slot - 13)
  reg [3:0]   again;     // the instruction has executed before and waits
  reg [19:0]  faults;

  // Everything else that only the execute stage uses.
  localparam [66:0] START = {
      16'd0, 5'd0, 16'd0, 4'd0, 4'd0,  // osr, left, isr, icnt; lb, z, timeout, passed
      8'd0,                            // last lane values: released
      6'b1111_00, 6'b1111_00, 2'd0};   // threshold - 1, MSB first and auto for OSR and ISR; INLANE
  reg  [267:0] state;
  wire [66:0]  state_next;

  wire [15:0] osr, isr;
  wire [4:0]  left;                  // bits that OSR still has: threshold - ocnt
  wire [3:0]  icnt;
  wire        lb, z, timeout;
  wire        passed;                // WAIT: D' <= c - 2 was true in an earlier slot
  wire [3:0]  last_drive, last_level;  // LS0 to LS3; the level of a released lane is 0
  wire [3:0]  othr, ithr;            // threshold - 1
  wire        omsb, oauto, imsb, iauto;
  wire [1:0]  inlane;
  assign {osr, left, isr, icnt, lb, z, timeout, passed, last_drive, last_level,
          othr, omsb, oauto, ithr, imsb, iauto, inlane} = state[x_state * 67 +: 67];

  // --- fetch ------------------------------------------------------------------------------------

  wire fetch = run[f_thread] & ~halted[f_thread];
  reg  m_valid, d_valid, x_valid;

  assign pmem_done  = pmem_req & ~fetch;
  assign pmem_en    = fetch | pmem_req;
  assign pmem_we    = ~fetch & host_we;
  assign pmem_addr  = fetch ? pc[{f_thread, 3'd0} +: 8] : host_addr;
  assign pmem_wdata = host_wdata;

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) {m_valid, d_valid, x_valid} <= 3'd0;
    else        {m_valid, d_valid, x_valid} <= {fetch, m_valid, d_valid};
  end

  always @(posedge clk) begin
    pmem_word <= pmem_rdata;
    dmem_word <= dmem_rdata;
  end

  // --- decode -----------------------------------------------------------------------------------

  wire [15:0] w = pmem_word;

  wire d_set  = (w & ISA_MASK_SET)  == ISA_VALUE_SET;
  wire d_out  = (w & ISA_MASK_OUT)  == ISA_VALUE_OUT;
  wire d_wait = (w & ISA_MASK_WAIT) == ISA_VALUE_WAIT;
  wire d_cfg  = (w & ISA_MASK_CFG)  == ISA_VALUE_CFG && w[ISA_FIELD_LSB_r_CFG +: 4] <= 4'd10;
  wire d_ldi  = (w & ISA_MASK_LDI)  == ISA_VALUE_LDI;
  wire d_ldih = (w & ISA_MASK_LDIH) == ISA_VALUE_LDIH;
  wire d_addi = (w & ISA_MASK_ADDI) == ISA_VALUE_ADDI;
  wire d_cmpi = (w & ISA_MASK_CMPI) == ISA_VALUE_CMPI;
  wire d_mov  = (w & ISA_MASK_MOV)  == ISA_VALUE_MOV;
  wire d_add  = (w & ISA_MASK_ADD)  == ISA_VALUE_ADD;
  wire d_sub  = (w & ISA_MASK_SUB)  == ISA_VALUE_SUB;
  wire d_and  = (w & ISA_MASK_AND)  == ISA_VALUE_AND;
  wire d_or   = (w & ISA_MASK_OR)   == ISA_VALUE_OR;
  wire d_xor  = (w & ISA_MASK_XOR)  == ISA_VALUE_XOR;
  wire d_shl  = (w & ISA_MASK_SHL)  == ISA_VALUE_SHL;
  wire d_shr  = (w & ISA_MASK_SHR)  == ISA_VALUE_SHR;
  wire d_crc  = (w & ISA_MASK_CRC)  == ISA_VALUE_CRC;
  wire d_swap = (w & ISA_MASK_SWAP) == ISA_VALUE_SWAP;
  wire d_cmp  = (w & ISA_MASK_CMP)  == ISA_VALUE_CMP;
  wire d_ltu  = (w & ISA_MASK_LTU)  == ISA_VALUE_LTU;
  wire d_get  = (w & ISA_MASK_GET)  == ISA_VALUE_GET && w[ISA_FIELD_LSB_p_GET +: 3] <= 3'd4;
  wire d_put  = (w & ISA_MASK_PUT)  == ISA_VALUE_PUT && w[ISA_FIELD_LSB_p_PUT +: 3] <= 3'd1;
  wire d_pull = (w & ISA_MASK_PULL) == ISA_VALUE_PULL;
  wire d_push = (w & ISA_MASK_PUSH) == ISA_VALUE_PUSH;
  wire d_bit  = (w & ISA_MASK_BIT)  == ISA_VALUE_BIT;
  wire d_in   = (w & ISA_MASK_IN)   == ISA_VALUE_IN;
  wire d_jr   = (w & ISA_MASK_JR)   == ISA_VALUE_JR;
  wire d_halt = (w & ISA_MASK_HALT) == ISA_VALUE_HALT;
  wire d_jmp  = (w & ISA_MASK_JMP)  == ISA_VALUE_JMP;
  wire d_djnz = (w & ISA_MASK_DJNZ) == ISA_VALUE_DJNZ;
  wire d_jal  = (w & ISA_MASK_JAL)  == ISA_VALUE_JAL;
  wire d_ld   = (w & ISA_MASK_LD)   == ISA_VALUE_LD;
  wire d_st   = (w & ISA_MASK_ST)   == ISA_VALUE_ST;
  wire d_now  = (w & ISA_MASK_NOW)  == ISA_VALUE_NOW;
  wire d_adv  = (w & ISA_MASK_ADV)  == ISA_VALUE_ADV;
  wire d_andi = (w & ISA_MASK_ANDI) == ISA_VALUE_ANDI;
  wire d_tsti = (w & ISA_MASK_TSTI) == ISA_VALUE_TSTI;

  wire d_pair = d_mov | d_add | d_sub | d_and | d_or | d_xor | d_shl | d_shr | d_crc | d_swap | d_cmp | d_ltu;
  wire d_imm  = d_ldi | d_ldih | d_addi | d_cmpi | d_andi | d_tsti;
  wire d_ill  = ~(d_set | d_out | d_wait | d_cfg | d_imm | d_pair | d_get | d_put | d_pull | d_push | d_bit | d_in | d_jr
                  | d_halt | d_jmp | d_djnz | d_jal | d_ld | d_st | d_now | d_adv);

  // Fields have the same place in all instructions of one kind: SET, OUT and WAIT; d_imm; d_pair; LD and ST.
  wire       d_timed = d_set | d_out | d_wait;
  wire [1:0] d_step  = w[ISA_FIELD_LSB_s_SET +: 2];
  wire [2:0] d_reg_a = d_timed        ? {1'b1, d_step}  // steps 1 to 3 are r5 to r7
                     : d_imm          ? w[ISA_FIELD_LSB_d_LDI +: 3]
                     : d_put          ? w[ISA_FIELD_LSB_s_PUT +: 3]
                     : d_djnz         ? w[ISA_FIELD_LSB_r_DJNZ +: 3]
                     : d_jr           ? w[ISA_FIELD_LSB_s_JR +: 3]
                     : (d_ld | d_st)  ? w[ISA_FIELD_LSB_s_LD +: 3]
                                      : w[ISA_FIELD_LSB_d_MOV +: 3];
  wire [2:0] d_reg_b = d_wait ? w[ISA_FIELD_LSB_t_WAIT +: 3]
                     : d_st   ? w[ISA_FIELD_LSB_d_ST +: 3]
                              : w[ISA_FIELD_LSB_s_MOV +: 3];
  wire [2:0] d_dest  = d_imm                      ? w[ISA_FIELD_LSB_d_LDI +: 3]
                     : d_get                      ? w[ISA_FIELD_LSB_d_GET +: 3]
                     : (d_djnz | d_jal | d_ld)    ? w[ISA_FIELD_LSB_r_JAL +: 3]
                                                  : w[ISA_FIELD_LSB_d_MOV +: 3];
  wire       d_write = d_ldi | d_ldih | d_addi | d_andi | (d_pair & ~d_cmp & ~d_ltu) | d_get | d_djnz | d_jal;

  wire [15:0] d_a = {regs[{a_high, d_reg_a, 4'd8} +: 8], regs[{a_low, d_reg_a, 4'd0} +: 8]};
  wire [15:0] d_b = {regs[{b_high, d_reg_b, 4'd8} +: 8], regs[{b_low, d_reg_b, 4'd0} +: 8]};

  // D + step, D + n, or for NOW the T of the next cycle + n. Without a step it is D.
  wire [15:0] d_base   = d_now ? now : deadline[{d_thread, 4'd0} +: 16];
  wire [15:0] d_addend = (d_now | d_adv)                                         ? {4'd0, w[ISA_FIELD_LSB_n_NOW +: 12]}
                       : (d_timed & (d_step != 2'd0) & ~again[d_thread]) ? d_a : 16'd0;

  reg [15:0] x_word, x_a, x_b, x_due;
  reg [2:0]  x_dest;
  reg        x_write;
  reg x_set, x_out, x_wait, x_cfg, x_ldi, x_ldih, x_addi, x_cmpi, x_mov, x_sub, x_and, x_or, x_xor, x_shl, x_shr, x_crc, x_swap,
      x_cmp, x_ltu, x_get, x_put, x_pull, x_push, x_bit, x_in, x_jr, x_halt, x_jmp, x_djnz, x_jal, x_ld, x_st, x_andi,
      x_tsti, x_pair, x_ill;

  always @(posedge clk) begin
    x_word  <= w;
    x_a     <= d_a;
    x_b     <= d_b;
    x_due   <= d_base + d_addend + {15'd0, d_now};
    x_dest  <= d_dest;
    x_write <= d_write;
    {x_set, x_out, x_wait, x_cfg, x_ldi, x_ldih, x_addi, x_cmpi, x_mov, x_sub, x_and, x_or, x_xor, x_shl, x_shr, x_crc, x_swap,
     x_cmp, x_ltu, x_get, x_put, x_pull, x_push, x_bit, x_in, x_jr, x_halt, x_jmp, x_djnz, x_jal, x_ld, x_st, x_andi,
     x_tsti, x_pair, x_ill} <=
    {d_set, d_out, d_wait, d_cfg, d_ldi, d_ldih, d_addi, d_cmpi, d_mov, d_sub, d_and, d_or, d_xor, d_shl, d_shr, d_crc, d_swap,
     d_cmp, d_ltu, d_get, d_put, d_pull, d_push, d_bit, d_in, d_jr, d_halt, d_jmp, d_djnz, d_jal, d_ld, d_st, d_andi,
     d_tsti, d_pair, d_ill};
  end

  // --- execute: when does the instruction end? --------------------------------------------------

  wire        exec  = x_valid & run[x_core];
  wire        first = ~again[x_core];
  wire        pin_event = x_set | x_out;
  wire [15:0] ahead = x_due - now;                  // d(D', c)
  wire        near  = $signed(ahead) <= 16'sd5;
  wire        late  = $signed(ahead) < 16'sd2;

  // WAIT looks at ages 2 to `reach`: age j is cycle c - j. Before D' <= c - 2 has been true, `reach` is the age of D' itself.
  wire        too_old = first & ($signed(ahead) < -16'sd13);
  wire        counts  = passed | ($signed(ahead) < -16'sd1);
  wire [3:0]  reach   = too_old ? 4'd13 : passed ? 4'd5 : 4'd0 - ahead[3:0];
  wire        level   = x_word[ISA_FIELD_LSB_v_WAIT];
  wire        edges   = x_word[ISA_FIELD_LSB_e_WAIT];
  wire [11:0] match   = ~(look[11:0] ^ {12{level}}) & (~{12{edges}} | (look[12:1] ^ {12{level}}));  // bit j - 2: age j

  reg         match_hit;
  reg  [3:0]  match_age;  // the oldest one that counts
  reg  [3:0]  j;
  always @* begin
    match_hit = 1'b0;
    match_age = 4'd2;
    for (j = 4'd2; j <= 4'd13; j = j + 4'd1) begin
      if (counts & (j <= reach) & match[j - 4'd2]) begin
        match_hit = 1'b1;
        match_age = j;
      end
    end
  end

  // The limit is at age now - (D' + limit), found by equality: the age must be one that is looked at.
  wire [15:0] limit_ahead = (too_old ? -16'sd13 : ahead) + x_b;
  wire [3:0]  limit_age   = 4'd0 - limit_ahead[3:0];
  wire        limit_hit   = (x_word[ISA_FIELD_LSB_t_WAIT +: 3] != 3'd0) & counts & (&limit_ahead[15:4])
                          & (limit_age >= 4'd2) & (limit_age <= reach);

  wire        by_limit = limit_hit & (~match_hit | (limit_age >= match_age));
  wire        found    = match_hit | limit_hit;
  wire [3:0]  age      = ~found ? 4'd13 : by_limit ? limit_age : match_age;

  wire        last  = exec & (pin_event ? near : x_wait ? found : 1'b1);
  wire [15:0] d_new = (x_wait & (found | too_old)) ? now - {12'd0, age}
                    : (x_put & ~x_word[0])         ? x_a
                                                   : x_due;

  assign act_valid  = last & pin_event;
  assign act_delay  = late ? 2'd0 : ahead[1:0] - 2'd2;
  assign snap_valid = last & x_wait;
  assign snap_age   = age;
  assign look_lane  = x_word[ISA_FIELD_LSB_l_WAIT +: 2];

  // --- execute: FIFOs and shift registers -------------------------------------------------------

  wire [63:0] tx_word, rx_word;
  wire [11:0] tx_count, rx_count;
  wire [15:0] tx_head  = tx_word[{x_core, 4'd0} +: 16];
  wire        tx_empty = tx_count[x_core * 3 +: 3] == 3'd0;
  wire        rx_full  = rx_count[x_core * 3 + 2];

  // Take a bit
  wire        take   = x_bit | (x_out & last);
  wire        refill = (left == 5'd0) & oauto & ~tx_empty;
  wire        dry    = (left == 5'd0) & ~refill;
  wire [4:0]  full   = {1'b0, othr} + 5'd1;
  wire [4:0]  held   = refill ? full : left;
  wire [15:0] source = refill ? tx_head : osr;
  wire [3:0]  place  = omsb ? held[3:0] - 4'd1 : full[3:0] - held[3:0];
  wire        bit_out = dry | source[place];
  wire        keep   = dry | (x_out & ~x_word[ISA_FIELD_LSB_k_OUT]);

  // Shift a bit in
  wire        shift    = x_in | (pin_event & first & x_word[ISA_FIELD_LSB_u_SET]);
  wire        bit_in   = snap[x_in ? x_word[ISA_FIELD_LSB_l_IN +: 2] : inlane];
  wire [15:0] isr_old  = (icnt == 4'd0) ? 16'd0 : isr;
  wire [15:0] isr_new  = imsb ? {isr_old[14:0], bit_in} : isr_old | ({15'd0, bit_in} << icnt);
  wire        complete = icnt == ithr;

  wire        tx_pop  = exec & ((take & refill) | (x_pull & ~tx_empty));
  wire        rx_push = exec & ((shift & complete & iauto) | x_push);

  // --- execute: compute -------------------------------------------------------------------------

  wire [7:0]  imm    = x_word[ISA_FIELD_LSB_i_LDI +: 8];
  wire        minus  = x_sub | x_cmp | x_ltu | x_cmpi;
  wire [15:0] y      = x_pair ? x_b : {{8{x_addi & imm[7]}}, imm};
  wire [15:0] addend = x_djnz ? 16'hffff : (x_ld | x_st) ? {11'd0, x_word[ISA_FIELD_LSB_o_LD +: 5]} : y ^ {16{minus}};
  wire [16:0] sum    = {1'b0, x_a} + {1'b0, addend} + {16'd0, minus};
  wire [7:0]  pc_now  = pc[{x_core, 3'd0} +: 8];
  wire [7:0]  pc_step = pc_now + 8'd1;

  reg  [15:0] result;
  always @* begin
    case (1'b1)
      x_mov:          result = x_b;
      x_and, x_andi, x_tsti: result = x_a & y;
      x_or:           result = x_a | y;
      x_xor:          result = x_a ^ y;
      x_shl:          result = {x_b[14:0], 1'b0};
      x_shr:          result = {1'b0, x_b[15:1]};
      x_crc:          result = {1'b0, x_a[15:1]} ^ (x_b & {16{x_a[0] ^ lb}});
      x_swap:         result = {x_b[7:0], x_b[15:8]};
      x_ldi:          result = {8'd0, imm};
      x_ldih:         result = {imm, x_a[7:0]};
      x_jal:          result = {8'd0, pc_step};
      x_get: begin
        case (x_word[ISA_FIELD_LSB_p_GET +: 3])
          3'd0:       result = x_due;
          3'd1:       result = osr;
          3'd2:       result = isr;
          3'd3:       result = {12'd0, snap};
          default:    result = {14'd0, x_core};
        endcase
      end
      default:        result = sum[15:0];
    endcase
  end

  wire result_zero = result == 16'd0;
  wire tests       = (x_pair & ~x_mov & ~x_swap & ~x_crc) | x_addi | x_andi | x_cmpi | x_tsti;

  // --- execute: configuration and lanes ---------------------------------------------------------

  wire [3:0] cfg_index = x_word[ISA_FIELD_LSB_r_CFG +: 4];
  wire       cfg_osr   = x_cfg & (cfg_index == 4'd8);
  wire       cfg_isr   = x_cfg & (cfg_index == 4'd9);
  wire       cfg_in    = x_cfg & (cfg_index == 4'd10);
  wire       cfg_out   = x_cfg & (cfg_index[3:2] == 2'd0);

  assign cfg_valid = exec & x_cfg & ~cfg_index[3];
  assign cfg_reg   = cfg_index[2:0];
  assign cfg_data  = imm[4:0];

  wire       claimed = cfg_out & cfg_data[4] & ~cfg_refused;
  wire [3:0] drive_next, level_next;

  genvar n;
  generate
    for (n = 0; n < 4; n = n + 1) begin : g_lane
      // Lane 0 has the highest two bits. Codes 1 and 2 drive 0 and 1; lanes 0 and 1 of an OUT put the data bit in their place.
      wire [1:0] code = x_word[6 - 2 * n +: 2];
      wire       data = x_out & (n < 2);
      wire       flip = x_set & x_word[ISA_FIELD_LSB_m_SET];
      wire       drive = (code != 2'd3) | (data ? ~bit_out : flip & last_drive[n]);
      wire       value = (code == 2'd3) ? ~data & flip & last_drive[n] & ~last_level[n] : code[1] ^ (data & bit_out);
      wire       here  = claimed & (cfg_index[1:0] == n);

      assign act_touch[n] = code != 2'd0;
      assign act_drive[n] = drive;
      assign act_level[n] = value;
      assign drive_next[n] = (act_valid & act_touch[n]) ? drive : here ? ~cfg_data[3] : last_drive[n];
      assign level_next[n] = (act_valid & act_touch[n]) ? value : here ? ~cfg_data[3] : last_level[n];
    end
  endgenerate

  // --- execute: flow ----------------------------------------------------------------------------

  wire more = left != 5'd0;
  reg  holds;
  always @* begin
    case (x_word[ISA_FIELD_LSB_c_JMP +: 4])
      4'd0:    holds = 1'b1;
      4'd1:    holds = z;
      4'd2:    holds = ~z;
      4'd3:    holds = timeout;
      4'd4:    holds = ~timeout;
      4'd5:    holds = lb;
      4'd6:    holds = ~lb;
      4'd7:    holds = tx_empty;
      4'd8:    holds = rx_full;
      4'd9:    holds = more;
      4'd10:   holds = snap[0];
      4'd11:   holds = snap[1];
      4'd12:   holds = snap[2];
      4'd13:   holds = snap[3];
      4'd14:   holds = ~tx_empty;
      default: holds = more | ~tx_empty;
    endcase
  end

  wire       jump    = x_jal | (x_jmp & holds) | (x_djnz & ~result_zero);
  wire [7:0] pc_next = x_jr ? x_a[7:0] : jump ? x_word[ISA_FIELD_LSB_a_JMP +: 8] : pc_step;

  // --- execute: results -------------------------------------------------------------------------

  wire [4:0] set_faults = {5{exec}} & {
      cfg_out & cfg_data[4] & cfg_refused,                             // PIN
      ((shift & complete & iauto) | x_push) & rx_full,                 // OVER
      (take & dry) | (x_pull & tx_empty),                              // UNDER
      x_ill,                                                           // ILL
      (pin_event & late) | (x_wait & too_old)};                        // LATE

  wire        put_osr = x_put & x_word[0];
  wire [15:0] osr_next  = put_osr ? x_a : ((take & refill) | (x_pull & ~tx_empty)) ? tx_head : osr;
  wire [4:0]  left_next = (put_osr | (x_pull & ~tx_empty)) ? full
                        : (x_pull | cfg_osr)               ? 5'd0
                        : take                             ? held - {4'd0, ~keep}
                                                           : left;
  wire [3:0]  icnt_next = (x_push | cfg_isr | (shift & complete)) ? 4'd0 : icnt + {3'd0, shift};

  assign state_next = {
      osr_next, left_next, shift ? isr_new : isr, icnt_next,
      take ? bit_out : shift ? bit_in : lb,
      x_ltu ? ~sum[16] : tests ? result_zero : z,
      (x_wait & last) ? by_limit : timeout,
      x_wait & ~last & counts,
      drive_next, level_next,
      cfg_osr ? {imm[3:0], imm[4], imm[5]} : {othr, omsb, oauto},
      cfg_isr ? {imm[3:0], imm[4], imm[5]} : {ithr, imsb, iauto},
      cfg_in ? imm[1:0] : inlane};

  // --- data memory ------------------------------------------------------------------------------

  wire uses_dmem = exec & (x_ld | x_st);
  assign dmem_done  = dmem_req & ~uses_dmem;
  assign dmem_en    = uses_dmem | dmem_req;
  assign dmem_we    = uses_dmem ? x_st : host_we;
  assign dmem_addr  = uses_dmem ? sum[7:0] : host_addr;
  assign dmem_wdata = uses_dmem ? x_b : host_wdata;

  reg       l1_valid, l2_valid;  // an LD executed 1 or 2 cycles ago
  reg [2:0] l1_dest, l2_dest;
  wire      load = l2_valid & run[l_thread];

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) {l1_valid, l2_valid} <= 2'd0;
    else        {l1_valid, l2_valid} <= {exec & x_ld, l1_valid};
  end

  always @(posedge clk) begin
    l1_dest <= x_dest;
    l2_dest <= l1_dest;
  end

  // --- registers of each thread -----------------------------------------------------------------

  genvar t, r;
  generate
    for (t = 0; t < 4; t = t + 1) begin : g_thread
      wire        mine    = exec & (x_core == t);
      wire        loads   = load & (l_thread == t);
      wire [4:0]  cleared = stat_clear & {5{host_thread == t}};

      always @(posedge clk or negedge rst_n) begin
        if (!rst_n)            pc[8 * t +: 8] <= 8'd0;
        else if (!run[t])      pc[8 * t +: 8] <= entry[8 * t +: 8];
        else if (mine & last)  pc[8 * t +: 8] <= pc_next;
      end

      always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
          state[67 * t +: 67]    <= START;
          deadline[16 * t +: 16] <= 16'd0;
          again[t]               <= 1'b0;
          halted[t]              <= 1'b0;
          faults[5 * t +: 5]     <= 5'd0;
        end else if (stop[t]) begin
          state[67 * t +: 67]    <= START;
          deadline[16 * t +: 16] <= 16'd0;
          again[t]               <= 1'b0;
          halted[t]              <= 1'b0;
          faults[5 * t +: 5]     <= 5'd0;
        end else begin
          faults[5 * t +: 5] <= (faults[5 * t +: 5] & ~cleared) | (set_faults & {5{mine}});
          if (mine) begin
            state[67 * t +: 67]    <= state_next;
            deadline[16 * t +: 16] <= d_new;
            again[t]               <= ~last;
            halted[t]              <= x_halt | x_ill;
          end
        end
      end

      // Execute and a load never write registers of the same thread in one cycle, so each thread needs one write port.
      wire [15:0] value = stop[t] ? 16'd0 : loads ? dmem_word : result;
      for (r = 0; r < 8; r = r + 1) begin : g_reg
        wire write = stop[t] | (loads & (l2_dest == r)) | (mine & x_write & (x_dest == r));
        always @(posedge clk or negedge rst_n) begin
          if (!rst_n)     regs[128 * t + 16 * r +: 16] <= 16'd0;
          else if (write) regs[128 * t + 16 * r +: 16] <= value;
        end
      end

      modus_fifo u_tx (
          .clk(clk), .rst_n(rst_n), .clear(stop[t]),
          .push(txq_push & (host_thread == t)), .wdata(host_wdata),
          .pop(tx_pop & (x_core == t)), .rdata(tx_word[16 * t +: 16]), .count(tx_count[3 * t +: 3]));

      modus_fifo u_rx (
          .clk(clk), .rst_n(rst_n), .clear(stop[t]),
          .push(rx_push & (x_core == t)), .wdata(x_push ? isr : isr_new),
          .pop(rxq_pop & (host_thread == t)), .rdata(rx_word[16 * t +: 16]), .count(rx_count[3 * t +: 3]));
    end
  endgenerate

  // --- host -------------------------------------------------------------------------------------

  wire [2:0] rx_words = rx_count[host_thread * 3 +: 3];
  assign rxq_word = (rx_words == 3'd0) ? 16'd0 : rx_word[{host_thread, 4'd0} +: 16];
  assign stat = {rx_words, tx_count[host_thread * 3 +: 3], run[host_thread], halted[host_thread], faults[host_thread * 5 +: 5]};

  // --- trace ------------------------------------------------------------------------------------

  assign tr_valid   = exec;
  assign tr_first   = exec & first;
  assign tr_last    = last;
  assign tr_pc      = pc_now;
  assign tr_word    = x_word;
  assign tr_faults  = set_faults;
  assign tr_d       = d_new;
  assign tr_we      = exec & x_write;
  assign tr_rd      = x_dest;
  assign tr_data    = result;
  assign tr_ld_we   = load;
  assign tr_ld_data = dmem_word;

endmodule
