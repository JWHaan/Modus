// The host link written from spec/architecture.md section 7, section 8 and "Module interfaces", not from src/host.v.
// One position counter per frame (0..31), bits stored by index, events as delayed pulses, one record per memory access.
// Cycle names: m is a cycle on `host_pins` (= n + 2 for an edge at the pad in n). So "n + 3" is m + 1, "n + 4" is m + 2.
`default_nettype none
module host_model (
    input  wire        clk, rst_n,
    input  wire        hcs_n, sck, mosi,          // host_pins [0], [1], [2]
    input  wire [3:0]  halted,
    input  wire        pmem_done, dmem_done,
    input  wire [15:0] pmem_word, dmem_word, rxq_word,
    input  wire [12:0] stat,
    output reg  [3:0]  run,
    output reg  [31:0] entry,
    output reg  [7:0]  pptr, dptr,
    output reg  [3:0]  herr,
    output wire        push, pop,
    output wire [4:0]  clear,
    output wire [1:0]  thread,
    output reg         p_on, d_on,                // a memory access is outstanding
    output wire        miso_fixed,                // the spec fixes the level of HMISO in this cycle
    output reg         miso
);
  reg       sck_old;
  wire      rise = sck && !sck_old;
  wire      fall = !sck && sck_old;
  wire      clocked = rise && !hcs_n;

  reg [5:0]  pos;          // number of the next rising edge: 0..7 command; then words of 16 (write) or 8 + 16 (read) from 8 on
  reg [7:0]  cmd, sel;     // command bits as they arrive; the last complete command
  reg [15:0] din;          // bits of the word being written, stored by index
  reg [15:0] wdata;        // the last complete written word
  reg [15:0] rdata;        // the word being sent
  wire       rd = sel[7];
  wire [6:0] adr = sel[6:0];
  assign     thread = adr[1:0];

  wire last_pos = rd ? pos == 6'd31 : pos == 6'd23;
  wire word_in  = clocked && !rd && pos == 6'd23;          // 16th rising edge of a written word
  wire word_ask = clocked &&  rd && pos == 6'd8;           // first rising edge of the dummy bits

  reg w1, r1, r2;          // one cycle after word_in; one and two cycles after word_ask
  reg fell, gone;          // fall, hcs_n one cycle ago
  reg free_level;          // a write frame has passed its command: HMISO not fixed

  wire is_id    = adr == 7'h00, is_run = adr == 7'h01, is_herr = adr == 7'h02;
  wire is_pptr  = adr == 7'h04, is_pdata = adr == 7'h05, is_dptr = adr == 7'h06, is_ddata = adr == 7'h07;
  wire is_stat  = adr >= 7'h10 && adr <= 7'h13;
  wire is_entry = adr >= 7'h14 && adr <= 7'h17;
  wire is_tx    = adr >= 7'h18 && adr <= 7'h1b;
  wire is_rx    = adr >= 7'h1c && adr <= 7'h1f;
  wire common   = is_run || is_herr || is_pptr || is_pdata || is_dptr || is_ddata || is_stat || is_entry;
  wire listed   = common || (rd ? is_id || is_rx : is_tx);

  wire act = w1 || r1;                                     // cycle n + 3 of a word
  assign push  = w1 && is_tx;
  assign clear = (w1 && is_stat) ? wdata[4:0] : 5'd0;
  assign pop   = r2 && is_rx;

  reg       p_new;         // first cycle of a program access (n + 4)
  reg [4:0] d_age;         // cycles since n + 4
  wire p_refuse = p_on && p_new && run == 4'hf && halted == 4'h0;
  wire d_refuse = d_on && d_age == 5'd31 && !dmem_done;

  reg got1, got2, from_d1, from_d2;   // a read access was done 1 and 2 cycles ago, and on which memory

  wire [15:0] regval =
      is_id    ? 16'h4d01 :
      is_run   ? {12'd0, run} :
      is_herr  ? {12'd0, herr} :
      is_pptr  ? {8'd0, pptr} :
      is_dptr  ? {8'd0, dptr} :
      is_stat  ? {3'd0, stat} :
      is_entry ? {8'd0, entry[8 * thread +: 8]} :
      is_rx    ? rxq_word : 16'd0;

  wire [3:0] cause = {act && !listed, pop && stat[12:10] == 3'd0, push && stat[9:7] == 3'd4, p_refuse || d_refuse};
  wire [3:0] w1c   = (w1 && is_herr) ? wdata[3:0] : 4'd0;

  assign miso_fixed = !free_level;

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      sck_old <= 1'b1; pos <= 6'd0; cmd <= 8'd0; sel <= 8'd0; din <= 16'd0; wdata <= 16'd0; rdata <= 16'd0;
      w1 <= 1'b0; r1 <= 1'b0; r2 <= 1'b0; fell <= 1'b0; gone <= 1'b1; free_level <= 1'b0; miso <= 1'b1;
      run <= 4'd0; entry <= 32'd0; pptr <= 8'd0; dptr <= 8'd0; herr <= 4'd0;
      p_on <= 1'b0; d_on <= 1'b0; p_new <= 1'b0; d_age <= 5'd0;
      got1 <= 1'b0; got2 <= 1'b0; from_d1 <= 1'b0; from_d2 <= 1'b0;
    end else begin
      sck_old <= sck;
      // the frame
      if (hcs_n) pos <= 6'd0;
      else if (rise) pos <= (pos >= 6'd8 && last_pos) ? 6'd8 : pos + 6'd1;
      if (clocked && pos < 6'd8) cmd[3'd7 - pos[2:0]] <= mosi;
      if (clocked && pos == 6'd7) sel <= {cmd[7:1], mosi};
      if (clocked && !rd && pos >= 6'd8) din[4'd15 - (pos[3:0] - 4'd8)] <= mosi;
      if (word_in) wdata <= {din[15:1], mosi};
      w1 <= word_in; r1 <= word_ask; r2 <= r1;
      // HMISO
      fell <= fall; gone <= hcs_n;
      if (gone) begin miso <= 1'b1; free_level <= 1'b0; end
      else if (fell) begin
        miso <= (rd && pos >= 6'd16) ? rdata[4'd15 - pos[3:0]] : 1'b1;
        if (!rd && pos >= 6'd8) free_level <= 1'b1;
      end
      // registers
      if (w1 && is_run)   run <= wdata[3:0];
      if (w1 && is_entry) entry[8 * thread +: 8] <= wdata[7:0];
      if (w1 && is_pptr)       pptr <= wdata[7:0];
      else if (p_on && pmem_done) pptr <= pptr + 8'd1;
      if (w1 && is_dptr)       dptr <= wdata[7:0];
      else if (d_on && dmem_done) dptr <= dptr + 8'd1;
      herr <= (herr & ~w1c) | cause;          // set wins
      // memory accesses
      p_new <= act && is_pdata;
      if (act && is_pdata) p_on <= 1'b1;
      else if (pmem_done || p_refuse) p_on <= 1'b0;
      if (act && is_ddata) d_on <= 1'b1;
      else if (dmem_done || d_refuse) d_on <= 1'b0;
      d_age <= (d_on && !dmem_done && !d_refuse) ? d_age + 5'd1 : 5'd0;
      got1 <= rd && ((p_on && pmem_done) || (d_on && dmem_done));
      from_d1 <= d_on && dmem_done;
      got2 <= got1; from_d2 <= from_d1;
      // the word to send
      if (r2) rdata <= regval;                 // a memory gives 0 until its word comes, and for ever if refused
      else if (got2) rdata <= from_d2 ? dmem_word : pmem_word;
    end
  end
endmodule
`default_nettype wire
