// The whole chip, driven only at its pads. It judges nothing: w7_rtl.py does. ARCH (spec/architecture.md) fixes the names u_core, u_host, u_pmem, u_dmem
// and all ports that are logged. Both memories start unknown, as in silicon: a word that nobody wrote shows as x.
// In each row the pads change 1 after the clock edge that begins it, everything is read at 8, and the clock rises at 10.
`timescale 1ns/1ns
`default_nettype none
module top_bench_w7;
  reg clk = 0, rst_n = 0, ena = 1;
  reg [7:0] ui = 8'h10, uio = 8'hff;
  wire [7:0] uo_out, uio_out, uio_oe;
  wire [7:0] pads = (uio_out & uio_oe) | (uio & ~uio_oe);
  tt_um_jwhaan_modus dut (.ui_in(ui), .uo_out(uo_out), .uio_in(pads), .uio_out(uio_out), .uio_oe(uio_oe), .ena(ena), .clk(clk), .rst_n(rst_n));
  reg [8*512-1:0] name;
  integer ops, log, got, next, rows, b;
  reg next_rst, next_ena;
  reg [7:0] next_ui, next_uio;
  initial begin
    if (!$value$plusargs("rows=%d", rows)) $finish;
    if (!$value$plusargs("log=%s", name)) $finish;
    log = $fopen(name, "w");
    if (!$value$plusargs("ops=%s", name)) $finish;
    ops = $fopen(name, "r");
    got = $fscanf(ops, "%d %b %b %h %h\n", next, next_rst, next_ena, next_ui, next_uio);
    for (b = 0; b < rows; b = b + 1) begin
      #1 if (got == 5 && next == b) begin
        rst_n = next_rst; ena = next_ena; ui = next_ui; uio = next_uio;
        got = $fscanf(ops, "%d %b %b %h %h\n", next, next_rst, next_ena, next_ui, next_uio);
      end
      #4 clk = 0;
      #3 $fwrite(log, "%h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h\n", uo_out, uio_out, uio_oe,
        dut.u_host.run, dut.u_host.entry, dut.u_host.host_thread, dut.u_host.host_wdata, dut.u_host.txq_push, dut.u_host.rxq_pop, dut.u_host.rxq_word,
        dut.u_host.stat, dut.u_host.stat_clear, dut.u_host.halted, dut.u_host.host_addr, dut.u_host.host_we, dut.u_host.pmem_req, dut.u_host.pmem_done,
        dut.u_host.pmem_word, dut.u_host.dmem_req, dut.u_host.dmem_done, dut.u_host.dmem_word, dut.u_core.tr_valid, dut.u_core.tr_word, dut.u_core.x_thread);
      #2 clk = 1;
    end
    $fclose(log);
    if (!$value$plusargs("pmem=%s", name)) $finish;
    $writememh(name, dut.u_pmem.memory);
    if (!$value$plusargs("dmem=%s", name)) $finish;
    $writememh(name, dut.u_dmem.memory);
    $finish;
  end
endmodule
`default_nettype wire
