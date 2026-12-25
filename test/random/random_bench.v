// modus_core and modus_pins as the chip connects them, between a host and two memories that follow the tables of spec/architecture.md,
// "Module interfaces". It writes down what happens and judges nothing: w10_run.py makes the records of section "Trace" from it.
//
// Section "Trace" allows this bench: input files that no frames of the host link could produce are valid "for the model and for a bench around
// modus_core and modus_pins".
//
// One cycle has 10 time units. The clock rises at 0, inputs change at 1, everything is read at 8. Cycle 0 is the first one with rst_n = 1.
// Inputs that have no meaning in a cycle carry noise.
`timescale 1ns/1ns
`default_nettype none
module random_bench;
  reg clk = 0, rst_n = 0;
  reg [3:0] run = 0;
  reg [31:0] entry = 0;
  reg [1:0] host_thread = 0;
  reg [15:0] host_wdata = 0;
  reg txq_push = 0, rxq_pop = 0, host_we = 0, pmem_req = 0, dmem_req = 0, host_miso = 1;
  reg [4:0] stat_clear = 0;
  reg [7:0] host_addr = 0, ui = 8'hff, uio = 8'hff;
  wire [15:0] rxq_word, pmem_word, dmem_word, pmem_wdata, dmem_wdata, tr_word, tr_d, tr_data, tr_ld_data;
  reg [15:0] pmem_rdata = 0, dmem_rdata = 0;
  wire [12:0] stat, look;
  wire [7:0] pmem_addr, dmem_addr, tr_pc, uo_out, uio_out, uio_oe;
  wire [4:0] cfg_data, tr_faults;
  wire [3:0] halted, act_touch, act_level, act_drive, snap_age, stop, snap;
  wire [2:0] cfg_reg, tr_rd, host_pins;
  wire [1:0] x_thread, act_delay, look_lane;
  wire pmem_en, pmem_we, dmem_en, dmem_we, pmem_done, dmem_done, act_valid, snap_valid, cfg_valid, cfg_refused;
  wire tr_valid, tr_first, tr_last, tr_we, tr_ld_we;
  wire [7:0] pads = (uio_out & uio_oe) | (uio & ~uio_oe);

  modus_core u_core (
    .clk(clk), .rst_n(rst_n), .pmem_en(pmem_en), .pmem_we(pmem_we), .pmem_addr(pmem_addr), .pmem_wdata(pmem_wdata), .pmem_rdata(pmem_rdata),
    .dmem_en(dmem_en), .dmem_we(dmem_we), .dmem_addr(dmem_addr), .dmem_wdata(dmem_wdata), .dmem_rdata(dmem_rdata),
    .run(run), .entry(entry), .host_thread(host_thread), .host_wdata(host_wdata), .txq_push(txq_push), .rxq_pop(rxq_pop), .rxq_word(rxq_word),
    .stat(stat), .stat_clear(stat_clear), .halted(halted), .host_addr(host_addr), .host_we(host_we),
    .pmem_req(pmem_req), .pmem_done(pmem_done), .pmem_word(pmem_word), .dmem_req(dmem_req), .dmem_done(dmem_done), .dmem_word(dmem_word),
    .x_thread(x_thread), .act_valid(act_valid), .act_delay(act_delay), .act_touch(act_touch), .act_level(act_level), .act_drive(act_drive),
    .snap_valid(snap_valid), .snap_age(snap_age), .snap(snap), .look_lane(look_lane), .look(look),
    .cfg_valid(cfg_valid), .cfg_reg(cfg_reg), .cfg_data(cfg_data), .cfg_refused(cfg_refused), .stop(stop),
    .tr_valid(tr_valid), .tr_first(tr_first), .tr_last(tr_last), .tr_pc(tr_pc), .tr_word(tr_word), .tr_faults(tr_faults), .tr_d(tr_d),
    .tr_we(tr_we), .tr_rd(tr_rd), .tr_data(tr_data), .tr_ld_we(tr_ld_we), .tr_ld_data(tr_ld_data)
  );
  modus_pins u_pins (
    .clk(clk), .rst_n(rst_n), .ui_in(ui), .uio_in(pads), .uo_out(uo_out), .uio_out(uio_out), .uio_oe(uio_oe),
    .host_miso(host_miso), .host_pins(host_pins),
    .x_thread(x_thread), .act_valid(act_valid), .act_delay(act_delay), .act_touch(act_touch), .act_level(act_level), .act_drive(act_drive),
    .snap_valid(snap_valid), .snap_age(snap_age), .snap(snap), .look_lane(look_lane), .look(look),
    .cfg_valid(cfg_valid), .cfg_reg(cfg_reg), .cfg_data(cfg_data), .cfg_refused(cfg_refused), .stop(stop)
  );

  reg [31:0] noise = 32'h6b43_a9d5;
  task stir;
    begin noise = noise ^ (noise << 13); noise = noise ^ (noise >> 17); noise = noise ^ (noise << 5); end
  endtask

  reg [15:0] pmem [0:255], dmem [0:255];
  reg [15:0] next_p, next_d;
  integer c, cycles, events, log, got, at, kind, a, b, i, p_from, d_from, p_read, d_read;
  reg p_end, d_end;
  reg want_stat, want_rx;
  reg [23:0] shown;
  reg [8*512-1:0] name;

  task next_event;
    begin
      got = $fscanf(events, "%d %d %h %h\n", at, kind, a, b);
      if (got != 4) at = -1;
    end
  endtask

  initial begin
    if (!$value$plusargs("cycles=%d", cycles)) $finish;
    if (!$value$plusargs("pmem=%s", name)) $finish;
    $readmemh(name, pmem);
    for (i = 0; i < 256; i = i + 1) dmem[i] = 0;
    if (!$value$plusargs("events=%s", name)) $finish;
    events = $fopen(name, "r");
    if (!$value$plusargs("log=%s", name)) $finish;
    log = $fopen(name, "w");
    next_event;
    p_from = 0; d_from = 0; p_read = -9; d_read = -9;
    shown = 24'hff0000;
    repeat (4) begin #5 clk = 0; #5 clk = 1; end
    #1 rst_n = 1;
    for (c = 0; c < cycles; c = c + 1) begin
      // at 1
      stir;
      txq_push = 0; rxq_pop = 0; stat_clear = 0; want_stat = 0; want_rx = 0;
      host_thread = noise[1:0]; host_miso = noise[3];
      if (!pmem_req && !dmem_req) begin host_wdata = noise[31:16]; host_addr = noise[15:8]; host_we = noise[2]; end
      while (at == c) begin
        case (kind)
          0: run = a[3:0];
          1: entry[8 * a[1:0] +: 8] = b[7:0];
          2: begin txq_push = 1; host_thread = a[1:0]; host_wdata = b[15:0]; end
          3: begin rxq_pop = 1; want_rx = 1; host_thread = a[1:0]; end
          4: begin want_stat = 1; host_thread = a[1:0]; end
          5: begin stat_clear = b[4:0]; host_thread = a[1:0]; end
          6: begin pmem_req = 1; p_from = c; host_we = 0; host_addr = a[7:0]; end
          7: begin pmem_req = 1; p_from = c; host_we = 1; host_addr = a[7:0]; host_wdata = b[15:0]; end
          8: begin dmem_req = 1; d_from = c; host_we = 0; host_addr = a[7:0]; end
          9: begin dmem_req = 1; d_from = c; host_we = 1; host_addr = a[7:0]; host_wdata = b[15:0]; end
          default: begin ui = a[7:0]; uio = b[7:0]; end
        endcase
        next_event;
      end
      #4 clk = 0;
      #3;  // at 8
      if ({uo_out | 8'h20, uio_out, uio_oe} !== shown) begin
        shown = {uo_out | 8'h20, uio_out, uio_oe};
        $fwrite(log, "P %0d %h %h %h\n", c, shown[23:16], shown[15:8], shown[7:0]);
      end
      if (uo_out[5] !== host_miso) $fwrite(log, "M %0d %b %b\n", c, uo_out[5], host_miso);
      if (want_stat) $fwrite(log, "H %0d %h\n", c, {3'b000, stat});
      if (want_rx) $fwrite(log, "H %0d %h\n", c, rxq_word);
      if (c == p_read + 2) $fwrite(log, "W %0d %h\n", c, pmem_word);
      if (c == d_read + 2) $fwrite(log, "W %0d %h\n", c, dmem_word);
      p_end = 0; d_end = 0;
      if (pmem_done !== 1'b0) begin
        $fwrite(log, "A %0d %b%b\n", c, pmem_done, pmem_req);
        if (!host_we) p_read = c;
        p_end = 1;
      end else if (pmem_req && c == p_from && (&run) && !(|halted)) begin $fwrite(log, "A %0d refused\n", c); p_end = 1; end
      if (dmem_done !== 1'b0) begin
        $fwrite(log, "A %0d %b%b\n", c, dmem_done, dmem_req);
        if (!host_we) d_read = c;
        d_end = 1;
      end else if (dmem_req && c == d_from + 31) begin $fwrite(log, "A %0d refused\n", c); d_end = 1; end
      if (tr_valid !== 1'b0)
        $fwrite(log, "I %0d %b %h %b %b %h %h %h %h %b %h %h\n", c, tr_valid, x_thread, tr_first, tr_last, tr_pc, tr_word, tr_faults, tr_d, tr_we, tr_rd, tr_data);
      if (tr_ld_we !== 1'b0) $fwrite(log, "L %0d %b %h\n", c, tr_ld_we, tr_ld_data);
      stir;
      next_p = noise[15:0]; next_d = noise[31:16];
      if (pmem_en) begin if (pmem_we) pmem[pmem_addr] = pmem_wdata; else next_p = pmem[pmem_addr]; end
      if (dmem_en) begin if (dmem_we) dmem[dmem_addr] = dmem_wdata; else next_d = dmem[dmem_addr]; end
      #2 clk = 1;
      #1 pmem_rdata = next_p; dmem_rdata = next_d;
      if (p_end) pmem_req = 0;
      if (d_end) dmem_req = 0;
    end
    $fwrite(log, "END\n");
    $fclose(log);
    $finish;
  end
endmodule
`default_nettype wire
