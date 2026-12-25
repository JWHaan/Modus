/*
 * Copyright (c) 2026 Han (JWHaan)
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

// The top level only connects. It holds the reset synchroniser and the two SRAM macros, spec/architecture.md "Module interfaces".
module tt_um_jwhaan_modus (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);

  // `rst_n` may fall at any time, and is released through two registers. `ready` is the reset of all blocks.
  reg meta, ready;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      meta  <= 1'b0;
      ready <= 1'b0;
    end else begin
      meta  <= 1'b1;
      ready <= meta;
    end
  end

  // A wire connects the ports of its name.
  wire pmem_en;
  wire pmem_we;
  wire [7:0] pmem_addr;
  wire [15:0] pmem_wdata;
  wire [15:0] pmem_rdata;
  wire dmem_en;
  wire dmem_we;
  wire [7:0] dmem_addr;
  wire [15:0] dmem_wdata;
  wire [15:0] dmem_rdata;
  wire [3:0] run;
  wire [31:0] entry;
  wire [1:0] host_thread;
  wire [15:0] host_wdata;
  wire txq_push;
  wire rxq_pop;
  wire [15:0] rxq_word;
  wire [12:0] stat;
  wire [4:0] stat_clear;
  wire [3:0] halted;
  wire [7:0] host_addr;
  wire host_we;
  wire pmem_req;
  wire pmem_done;
  wire [15:0] pmem_word;
  wire dmem_req;
  wire dmem_done;
  wire [15:0] dmem_word;
  wire [1:0] x_thread;
  wire act_valid;
  wire [1:0] act_delay;
  wire [3:0] act_touch;
  wire [3:0] act_level;
  wire [3:0] act_drive;
  wire snap_valid;
  wire [3:0] snap_age;
  wire [3:0] snap;
  wire [1:0] look_lane;
  wire [12:0] look;
  wire cfg_valid;
  wire [2:0] cfg_reg;
  wire [4:0] cfg_data;
  wire cfg_refused;
  wire [3:0] stop;
  wire host_miso;
  wire [2:0] host_pins;
  wire tr_valid;
  wire tr_first;
  wire tr_last;
  wire [7:0] tr_pc;
  wire [15:0] tr_word;
  wire [4:0] tr_faults;
  wire [15:0] tr_d;
  wire tr_we;
  wire [2:0] tr_rd;
  wire [15:0] tr_data;
  wire tr_ld_we;
  wire [15:0] tr_ld_data;

  modus_core u_core (
      .clk(clk),
      .rst_n(ready),
      .pmem_en(pmem_en),
      .pmem_we(pmem_we),
      .pmem_addr(pmem_addr),
      .pmem_wdata(pmem_wdata),
      .pmem_rdata(pmem_rdata),
      .dmem_en(dmem_en),
      .dmem_we(dmem_we),
      .dmem_addr(dmem_addr),
      .dmem_wdata(dmem_wdata),
      .dmem_rdata(dmem_rdata),
      .run(run),
      .entry(entry),
      .host_thread(host_thread),
      .host_wdata(host_wdata),
      .txq_push(txq_push),
      .rxq_pop(rxq_pop),
      .rxq_word(rxq_word),
      .stat(stat),
      .stat_clear(stat_clear),
      .halted(halted),
      .host_addr(host_addr),
      .host_we(host_we),
      .pmem_req(pmem_req),
      .pmem_done(pmem_done),
      .pmem_word(pmem_word),
      .dmem_req(dmem_req),
      .dmem_done(dmem_done),
      .dmem_word(dmem_word),
      .x_thread(x_thread),
      .act_valid(act_valid),
      .act_delay(act_delay),
      .act_touch(act_touch),
      .act_level(act_level),
      .act_drive(act_drive),
      .snap_valid(snap_valid),
      .snap_age(snap_age),
      .snap(snap),
      .look_lane(look_lane),
      .look(look),
      .cfg_valid(cfg_valid),
      .cfg_reg(cfg_reg),
      .cfg_data(cfg_data),
      .cfg_refused(cfg_refused),
      .stop(stop),
      .tr_valid(tr_valid),
      .tr_first(tr_first),
      .tr_last(tr_last),
      .tr_pc(tr_pc),
      .tr_word(tr_word),
      .tr_faults(tr_faults),
      .tr_d(tr_d),
      .tr_we(tr_we),
      .tr_rd(tr_rd),
      .tr_data(tr_data),
      .tr_ld_we(tr_ld_we),
      .tr_ld_data(tr_ld_data)
  );

  RM_IHPSG13_1P_256x16_c2_bm_bist u_pmem (
      .A_CLK(clk), .A_MEN(pmem_en), .A_WEN(pmem_we), .A_REN(~pmem_we), .A_ADDR(pmem_addr), .A_DIN(pmem_wdata),
      .A_DLY(1'b1), .A_DOUT(pmem_rdata), .A_BM(16'hffff),
      .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0),
      .A_BIST_ADDR(8'd0), .A_BIST_DIN(16'd0), .A_BIST_BM(16'd0));

  RM_IHPSG13_1P_256x16_c2_bm_bist u_dmem (
      .A_CLK(clk), .A_MEN(dmem_en), .A_WEN(dmem_we), .A_REN(~dmem_we), .A_ADDR(dmem_addr), .A_DIN(dmem_wdata),
      .A_DLY(1'b1), .A_DOUT(dmem_rdata), .A_BM(16'hffff),
      .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0),
      .A_BIST_ADDR(8'd0), .A_BIST_DIN(16'd0), .A_BIST_BM(16'd0));

  modus_pins u_pins (
      .clk(clk),
      .rst_n(ready),
      .ui_in(ui_in),
      .uio_in(uio_in),
      .uo_out(uo_out),
      .uio_out(uio_out),
      .uio_oe(uio_oe),
      .host_miso(host_miso),
      .host_pins(host_pins),
      .x_thread(x_thread),
      .act_valid(act_valid),
      .act_delay(act_delay),
      .act_touch(act_touch),
      .act_level(act_level),
      .act_drive(act_drive),
      .snap_valid(snap_valid),
      .snap_age(snap_age),
      .snap(snap),
      .look_lane(look_lane),
      .look(look),
      .cfg_valid(cfg_valid),
      .cfg_reg(cfg_reg),
      .cfg_data(cfg_data),
      .cfg_refused(cfg_refused),
      .stop(stop)
  );

  modus_host u_host (
      .clk(clk),
      .rst_n(ready),
      .host_pins(host_pins),
      .host_miso(host_miso),
      .run(run),
      .entry(entry),
      .host_thread(host_thread),
      .host_wdata(host_wdata),
      .txq_push(txq_push),
      .rxq_pop(rxq_pop),
      .rxq_word(rxq_word),
      .stat(stat),
      .stat_clear(stat_clear),
      .halted(halted),
      .host_addr(host_addr),
      .host_we(host_we),
      .pmem_req(pmem_req),
      .pmem_done(pmem_done),
      .pmem_word(pmem_word),
      .dmem_req(dmem_req),
      .dmem_done(dmem_done),
      .dmem_word(dmem_word)
  );

  wire _unused = &{
      tr_valid, tr_first, tr_last, tr_pc, tr_word, tr_faults, tr_d, tr_we, tr_rd, tr_data, tr_ld_we,
      tr_ld_data, ena, 1'b0};

endmodule
