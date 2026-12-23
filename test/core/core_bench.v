// Bench around modus_core alone. It plays the host link, both SRAMs and the pin layer, and writes the value of every
// port but clk and rst_n in every cycle to a file, with the digit x or z where it is unknown. It judges nothing: w5_rtl.py does.
// So the pin layer below may take an unknown value for a 0: check_ports in w5_rtl.py has seen it in the file.
//
// All of it is written from spec/architecture.md, "Module interfaces": the pin layer from "modus_core and modus_pins" and
// sections 5.2 to 5.4, the memories from "modus_core: memories", the host from "modus_core and modus_host".
// It is not modus_pins or modus_host of the chip, which belong to W6 and W7.
//
// One cycle has 10 time units. The clock rises at 0. Inputs of the core change at 1, answers that depend on its outputs in the
// same cycle (look, snap, cfg_refused) are renewed at 4 and 6, and everything is read at 8.
// The memories and pins take over at 9, unseen by the core.
// What a port gives while it has no meaning is noise, so that a core that uses it at a wrong time is found.
`timescale 1ns/1ns
`default_nettype none
module core_bench;
  reg clk = 0, rst_n = 0;

  // host side
  reg  [3:0]  run = 0;
  reg  [31:0] entry = 0;
  reg  [1:0]  host_thread = 0;
  reg  [15:0] host_wdata = 0;
  reg         txq_push = 0, rxq_pop = 0;
  reg  [4:0]  stat_clear = 0;
  reg  [7:0]  host_addr = 0;
  reg         host_we = 0, pmem_req = 0, dmem_req = 0;
  wire [15:0] rxq_word, pmem_word, dmem_word;
  wire [12:0] stat;
  wire [3:0]  halted;
  wire        pmem_done, dmem_done;
  // memories
  wire        pmem_en, pmem_we, dmem_en, dmem_we;
  wire [7:0]  pmem_addr, dmem_addr;
  wire [15:0] pmem_wdata, dmem_wdata;
  reg  [15:0] pmem_rdata = 0, dmem_rdata = 0;
  // pin layer
  wire [1:0]  x_thread, act_delay, look_lane;
  wire        act_valid, snap_valid, cfg_valid;
  wire [3:0]  act_touch, act_level, act_drive, snap_age, stop;
  wire [2:0]  cfg_reg;
  wire [4:0]  cfg_data;
  reg  [3:0]  snap = 0;
  reg  [12:0] look = 13'h1fff;
  reg         cfg_refused = 0;
  // trace
  wire        tr_valid, tr_first, tr_last, tr_we, tr_ld_we;
  wire [7:0]  tr_pc;
  wire [15:0] tr_word, tr_d, tr_data, tr_ld_data;
  wire [4:0]  tr_faults;
  wire [2:0]  tr_rd;

  modus_core u_core (
    .clk(clk), .rst_n(rst_n),
    .pmem_en(pmem_en), .pmem_we(pmem_we), .pmem_addr(pmem_addr), .pmem_wdata(pmem_wdata), .pmem_rdata(pmem_rdata),
    .dmem_en(dmem_en), .dmem_we(dmem_we), .dmem_addr(dmem_addr), .dmem_wdata(dmem_wdata), .dmem_rdata(dmem_rdata),
    .run(run), .entry(entry), .host_thread(host_thread), .host_wdata(host_wdata), .txq_push(txq_push), .rxq_pop(rxq_pop),
    .rxq_word(rxq_word), .stat(stat), .stat_clear(stat_clear), .halted(halted), .host_addr(host_addr), .host_we(host_we),
    .pmem_req(pmem_req), .pmem_done(pmem_done), .pmem_word(pmem_word),
    .dmem_req(dmem_req), .dmem_done(dmem_done), .dmem_word(dmem_word),
    .x_thread(x_thread), .act_valid(act_valid), .act_delay(act_delay), .act_touch(act_touch), .act_level(act_level),
    .act_drive(act_drive), .snap_valid(snap_valid), .snap_age(snap_age), .snap(snap), .look_lane(look_lane), .look(look),
    .cfg_valid(cfg_valid), .cfg_reg(cfg_reg), .cfg_data(cfg_data), .cfg_refused(cfg_refused), .stop(stop),
    .tr_valid(tr_valid), .tr_first(tr_first), .tr_last(tr_last), .tr_pc(tr_pc), .tr_word(tr_word), .tr_faults(tr_faults),
    .tr_d(tr_d), .tr_we(tr_we), .tr_rd(tr_rd), .tr_data(tr_data), .tr_ld_we(tr_ld_we), .tr_ld_data(tr_ld_data)
  );

  integer c;            // the cycle, as in section 3
  reg [31:0] noise = 32'h2a6d_3e01;  // a fixed sequence, the same in every simulator
  integer t, l, p, i;

  // --- memories: the word read in c is on rdata in c + 1, and only then ---------------------------------------
  reg [15:0] pmem [0:255];
  reg [15:0] dmem [0:255];

  // --- pin layer ----------------------------------------------------------------------------------------------
  reg [7:0]  ui, uio;                      // levels that the outside gives
  reg [7:0]  uo_out, uio_out, uio_oe;      // pin registers
  wire [15:0] pads = {(uio_out & uio_oe) | (uio & ~uio_oe), ui};
  reg [15:0] past [0:63];                  // levels of cycle n at n mod 64
  reg [12:0] seen [0:15];                  // for each pin: bit k is its level in cycle c - 2 - k
  reg [15:0] newest;                       // levels of cycle c - 1
  reg        own_v [0:15];                 // owner of pins 0-7 = uo, 8-15 = uio
  reg [1:0]  own_t [0:15];
  reg        omap_v [0:15];                // output lane l of thread t at 4t + l
  reg [3:0]  omap [0:15];
  reg [3:0]  imap [0:15];                  // input lanes, in the same way
  reg        pend_v [0:3];                 // one pending action for each thread
  integer    pend_at [0:3];
  reg [15:0] pend_touch [0:3], pend_level [0:3], pend_drive [0:3];
  reg        sn_v [0:15];                  // snapshots under way, at the cycle at whose end S takes them, mod 16
  reg [1:0]  sn_t [0:15];
  integer    sn_c [0:15];
  reg [15:0] sn_map [0:15];
  reg        cf_v [0:15];                  // CFG INn not yet in force, in the same way
  reg [1:0]  cf_t [0:15];
  reg [1:0]  cf_l [0:15];
  reg [3:0]  cf_p [0:15];
  reg [3:0]  s [0:3];
  reg [15:0] touch, level, drive;

  task stir;
    begin noise = noise ^ (noise << 13); noise = noise ^ (noise >> 17); noise = noise ^ (noise << 5); end
  endtask

  task pins_reset;
    begin
      uo_out = 8'hff; uio_out = 0; uio_oe = 0;
      for (i = 0; i < 64; i = i + 1) past[i] = 16'hffff;
      newest = 16'hffff;
      for (i = 0; i < 16; i = i + 1) begin
        own_v[i] = 0; own_t[i] = 0; omap_v[i] = 0; omap[i] = 0; imap[i] = 0; seen[i] = 13'h1fff; sn_v[i] = 0; cf_v[i] = 0;
      end
      for (i = 0; i < 4; i = i + 1) begin pend_v[i] = 0; s[i] = 0; end
    end
  endtask

  task answer;  // look, snap and cfg_refused belong to the outputs of the same cycle
    begin
      p = imap[{x_thread, look_lane}];
      look = seen[p];
      snap = s[x_thread];
      p = cfg_data[3:0];
      cfg_refused = cfg_valid & ~cfg_reg[2] & cfg_data[4] & (p == 5 || (own_v[p] && own_t[p] != x_thread));
    end
  endtask

  task pins_edge;  // the clock edge that ends cycle c
    begin
      past[c % 64] = pads;
      for (p = 0; p < 16; p = p + 1) seen[p] = {seen[p][11:0], newest[p]};
      newest = pads;
      for (t = 0; t < 4; t = t + 1)
        if (pend_v[t] && pend_at[t] == c + 1) begin
          for (p = 0; p < 8; p = p + 1) begin
            if (pend_touch[t][p]) uo_out[p] = pend_drive[t][p] ? pend_level[t][p] : 1'b1;
            if (pend_touch[t][p + 8]) begin
              uio_oe[p] = pend_drive[t][p + 8];
              if (pend_drive[t][p + 8]) uio_out[p] = pend_level[t][p + 8];
            end
          end
          pend_v[t] = 0;
        end
      if (sn_v[c % 16]) begin
        for (l = 0; l < 4; l = l + 1) s[sn_t[c % 16]][l] = past[(sn_c[c % 16] + 64) % 64][sn_map[c % 16][4 * l +: 4]];
        sn_v[c % 16] = 0;
      end
      if (act_valid || snap_valid) begin
        i = (c + 7) % 16;
        sn_v[i] = 1; sn_t[i] = x_thread;
        sn_c[i] = act_valid ? c + 2 + act_delay : c - snap_age;
        for (l = 0; l < 4; l = l + 1) sn_map[i][4 * l +: 4] = imap[{x_thread, l[1:0]}];
      end
      if (act_valid) begin
        touch = 0; level = 0; drive = 0;
        for (l = 3; l >= 0; l = l - 1)  // the lower lane wins
          if (act_touch[l] && omap_v[{x_thread, l[1:0]}]) begin
            p = omap[{x_thread, l[1:0]}];
            touch[p] = 1; level[p] = act_level[l]; drive[p] = act_drive[l];
          end
        pend_v[x_thread] = 1; pend_at[x_thread] = c + 2 + act_delay;
        pend_touch[x_thread] = touch; pend_level[x_thread] = level; pend_drive[x_thread] = drive;
      end
      if (cf_v[c % 16]) begin
        imap[{cf_t[c % 16], cf_l[c % 16]}] = cf_p[c % 16];
        cf_v[c % 16] = 0;
      end
      if (cfg_valid && cfg_reg[2]) begin
        i = (c + 3) % 16;
        cf_v[i] = 1; cf_t[i] = x_thread; cf_l[i] = cfg_reg[1:0]; cf_p[i] = cfg_data[3:0];
      end
      if (cfg_valid && !cfg_reg[2] && !cfg_refused) begin
        i = {x_thread, cfg_reg[1:0]};
        omap_v[i] = cfg_data[4];
        if (cfg_data[4]) begin
          omap[i] = cfg_data[3:0]; own_v[cfg_data[3:0]] = 1; own_t[cfg_data[3:0]] = x_thread;
        end
      end
      if (stop != 0) for (t = 0; t < 4; t = t + 1)
        if (stop[t]) begin
          pend_v[t] = 0; s[t] = 0;
          for (l = 0; l < 4; l = l + 1) begin omap_v[4 * t + l] = 0; imap[4 * t + l] = 0; end
          for (i = 0; i < 16; i = i + 1) begin
            if (sn_t[i] == t) sn_v[i] = 0;
            if (cf_t[i] == t) cf_v[i] = 0;
            if (own_v[i] && own_t[i] == t) begin
              own_v[i] = 0;
              if (i < 8) uo_out[i] = 1; else begin uio_out[i - 8] = 0; uio_oe[i - 8] = 0; end
            end
          end
        end
    end
  endtask

  // --- host ---------------------------------------------------------------------------------------------------
  // A line of the events file: the cycle in which the ports move, a kind, and two numbers in hexadecimal.
  integer events, got, next_c, kind;
  reg [15:0] arg_a, arg_b;
  integer p_age, d_age;
  reg p_end, d_end;
  reg [15:0] next_p, next_d;
  wire p_refused = pmem_req && p_age == 0 && (&run) && !(|halted);
  wire d_refused = dmem_req && d_age == 31 && !dmem_done;

  task next_event;
    begin
      got = $fscanf(events, "%d %d %h %h\n", next_c, kind, arg_a, arg_b);
      if (got != 4) next_c = -1;
    end
  endtask

  task host_edge;
    begin
      if (p_end) pmem_req = 0;
      if (d_end) dmem_req = 0;
      p_age = p_age + 1; d_age = d_age + 1;
      txq_push = 0; rxq_pop = 0; stat_clear = 0;
    end
  endtask

  task host_drive;
    begin
      stir; host_thread = noise[1:0];
      if (!pmem_req && !dmem_req) begin
        host_wdata = noise[31:16]; host_addr = noise[15:8]; host_we = noise[2];
      end
      while (next_c == c) begin
        case (kind)
          0: run = arg_a[3:0];
          1: entry[8 * arg_a[1:0] +: 8] = arg_b[7:0];
          2: begin txq_push = 1; host_thread = arg_a[1:0]; host_wdata = arg_b; end
          3: begin rxq_pop = 1; host_thread = arg_a[1:0]; end
          4: host_thread = arg_a[1:0];
          5: begin stat_clear = arg_b[4:0]; host_thread = arg_a[1:0]; end
          6: begin pmem_req = 1; p_age = 0; host_we = 0; host_addr = arg_a[7:0]; end
          7: begin pmem_req = 1; p_age = 0; host_we = 1; host_addr = arg_a[7:0]; host_wdata = arg_b; end
          8: begin dmem_req = 1; d_age = 0; host_we = 0; host_addr = arg_a[7:0]; end
          9: begin dmem_req = 1; d_age = 0; host_we = 1; host_addr = arg_a[7:0]; host_wdata = arg_b; end
          default: begin ui = arg_a[7:0]; uio = arg_b[7:0]; end
        endcase
        next_event;
      end
    end
  endtask

  // --- run ----------------------------------------------------------------------------------------------------
  integer log;
  task play(input integer cycles, input integer resets, input logging);
    begin
      rst_n = 0;
      txq_push = 0; rxq_pop = 0; stat_clear = 0; pmem_req = 0; dmem_req = 0; p_age = 0; d_age = 0;
      ui = 8'hff; uio = 8'hff;
      c = 0;
      pins_reset;
      look = 13'h1fff; snap = 0; cfg_refused = 0;
      next_event;
      // `run` and `entry` are registers of the host. With a synchronous reset they fall only at the first edge, so the core sees no stop
      // before its own reset. If they fell with rst_n, that stop would clear every register that the core's reset forgets.
      repeat (resets) begin #4 clk = 0; #5 clk = 1; #1 run = 0; entry = 0; end
      rst_n = 1;
      for (c = 0; c < cycles; c = c + 1) begin
        host_drive;
        #3 answer; #1 clk = 0; #1 answer; #2;
        if (logging) begin
          $fwrite(log, "%h %h %h %h %h %h %h %h ", run, host_thread, txq_push, rxq_pop, stat_clear, host_addr, host_we, host_wdata);
          $fwrite(log, "%h %h %h %h %h %h ", pmem_req, p_refused, pmem_done, dmem_req, d_refused, dmem_done);
          $fwrite(log, "%h %h %h %h %h ", rxq_word, stat, halted, pmem_word, dmem_word);
          $fwrite(log, "%h %h %h %h %h ", pmem_en, pmem_we, pmem_addr, pmem_wdata, pmem_rdata);
          $fwrite(log, "%h %h %h %h %h ", dmem_en, dmem_we, dmem_addr, dmem_wdata, dmem_rdata);
          $fwrite(log, "%h %h %h %h %h %h %h %h %h ", x_thread, act_valid, act_delay, snap_valid, snap_age, cfg_valid, cfg_reg, cfg_data, stop);
          $fwrite(log, "%h %h %h %h %h %h ", tr_valid, tr_first, tr_last, tr_pc, tr_word, tr_faults);
          $fwrite(log, "%h %h %h %h %h %h ", tr_d, tr_we, tr_rd, tr_data, tr_ld_we, tr_ld_data);
          $fwrite(log, "%h %b %b %b %h %h %h %h ", entry, act_touch, act_level, act_drive, look_lane, look, snap, cfg_refused);
          $fwrite(log, "%h %h %h\n", uo_out | 8'h20, uio_out, uio_oe);
        end
        // What the edge does to the memories and pins, from the values before it; the core sees it only after the edge.
        #1 memories_edge; pins_edge;
        p_end = pmem_done || p_refused; d_end = dmem_done || d_refused;
        #1 clk = 1;
        #1 host_edge;
        pmem_rdata = next_p; dmem_rdata = next_d;
      end
    end
  endtask

  task memories_edge;
    begin
      stir; next_p = noise[15:0]; next_d = noise[31:16];
      if (pmem_en) begin if (pmem_we) pmem[pmem_addr] = pmem_wdata; else next_p = pmem[pmem_addr]; end
      if (dmem_en) begin if (dmem_we) dmem[dmem_addr] = dmem_wdata; else next_d = dmem[dmem_addr]; end
    end
  endtask

  reg [8*512-1:0] name;
  integer cut, cycles;
  initial begin
    if (!$value$plusargs("pmem=%s", name)) $finish;
    $readmemh(name, pmem);
    for (i = 0; i < 256; i = i + 1) dmem[i] = 0;
    // First, if asked for: another run, cut off by a reset. The memories keep what it left.
    if ($value$plusargs("before=%d", cut)) begin
      if (!$value$plusargs("events0=%s", name)) $finish;
      events = $fopen(name, "r");
      play(cut, 4, 1'b0);
      $fclose(events);
      if (!$value$plusargs("resets=%d", p)) $finish;
      i = p;
    end else i = 4;
    if (!$value$plusargs("events=%s", name)) $finish;
    events = $fopen(name, "r");
    if (!$value$plusargs("log=%s", name)) $finish;
    log = $fopen(name, "w");
    if (!$value$plusargs("cycles=%d", cycles)) $finish;
    play(cycles, i, 1'b1);
    $fclose(log);
    $finish;
  end
endmodule
`default_nettype wire
