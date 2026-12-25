/*
 * Copyright (c) 2026 Han (JWHaan)
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

// Host link, spec/architecture.md section 7: a serial port that loads programs and moves data. An edge at the pad in cycle n is on
// `host_pins` in n + 2. A word that is written acts in n + 3 (`strobe`), so registers are new in n + 4. A read happens in n + 4 (`fetch`).
module modus_host (
    input  wire        clk,
    input  wire        rst_n,
    // pin layer
    input  wire [2:0]  host_pins,
    output reg         host_miso,
    // core
    output reg  [3:0]  run,
    output reg  [31:0] entry,
    output wire [1:0]  host_thread,
    output wire [15:0] host_wdata,
    output wire        txq_push,
    output wire        rxq_pop,
    input  wire [15:0] rxq_word,
    input  wire [12:0] stat,
    output wire [4:0]  stat_clear,
    input  wire [3:0]  halted,
    output wire [7:0]  host_addr,
    output wire        host_we,
    output reg         pmem_req,
    input  wire        pmem_done,
    input  wire [15:0] pmem_word,
    output reg         dmem_req,
    input  wire        dmem_done,
    input  wire [15:0] dmem_word
);

  // --- serial port ------------------------------------------------------------------------------

  wire deselected = host_pins[0];
  wire sck        = host_pins[1];
  wire mosi       = host_pins[2];

  reg        sck_before;
  reg        fall, idle;   // one cycle after `host_pins`: HSCK fell; HCS_N is high
  reg        has_command;  // the command byte of this frame is complete
  reg [7:0]  command;
  reg [4:0]  count;        // rising edges since the frame, the first word or this word began
  reg [14:0] shift;
  reg [15:0] word;         // the word written, or the word to send
  reg        strobe;       // a whole word was written, or the first dummy bit of a read has come
  reg        fetch;

  wire       reading    = command[7];
  wire [6:0] address    = command[6:0];
  wire       rise       = sck & ~sck_before;
  wire       last       = count == (!has_command ? 5'd7 : reading ? 5'd23 : 5'd15);
  wire       word_ready = rise & has_command & (reading ? count == 5'd0 : last);

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      sck_before  <= 1'b1;
      fall        <= 1'b0;
      idle        <= 1'b1;
      has_command <= 1'b0;
      command     <= 8'd0;
      count       <= 5'd0;
      shift       <= 15'd0;
      strobe      <= 1'b0;
      fetch       <= 1'b0;
    end else begin
      sck_before <= sck;
      fall       <= sck_before & ~sck;
      idle       <= deselected;
      strobe     <= word_ready;
      fetch      <= strobe & reading;
      if (rise) shift <= {shift[13:0], mosi};
      if (deselected) begin
        has_command <= 1'b0;
        count       <= 5'd0;
      end else if (rise) begin
        count <= last ? 5'd0 : count + 5'd1;
        if (last & ~has_command) begin
          has_command <= 1'b1;
          command     <= {shift[6:0], mosi};
        end
      end
    end
  end

  // Bit 15 follows the 8th dummy bit. In a write frame the level has no meaning.
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n)    host_miso <= 1'b1;
    else if (idle) host_miso <= 1'b1;
    else if (fall) host_miso <= (count < 5'd8) | word[{count[3], ~count[2:0]}];
  end

  // --- addresses --------------------------------------------------------------------------------

  wire low      = address[6:3] == 4'd0;
  wire high     = address[6:4] == 3'd1;
  wire at_id    = low & (address[2:0] == 3'd0);
  wire at_run   = low & (address[2:0] == 3'd1);
  wire at_herr  = low & (address[2:0] == 3'd2);
  wire at_pptr  = low & (address[2:0] == 3'd4);
  wire at_pdata = low & (address[2:0] == 3'd5);
  wire at_dptr  = low & (address[2:0] == 3'd6);
  wire at_ddata = low & (address[2:0] == 3'd7);
  wire at_stat  = high & (address[3:2] == 2'd0);
  wire at_entry = high & (address[3:2] == 2'd1);
  wire at_tx    = high & (address[3:2] == 2'd2);
  wire at_rx    = high & (address[3:2] == 2'd3);
  wire known    = at_run | at_herr | at_pptr | at_pdata | at_dptr | at_ddata | at_stat | at_entry | (reading ? at_id | at_rx : at_tx);

  wire write = strobe & ~reading;

  // --- registers --------------------------------------------------------------------------------

  reg [7:0] pptr, dptr;
  reg [3:0] herr;
  reg [4:0] waited;  // cycles that `dmem_req` has been 1 before this one

  wire pmem_refused = pmem_req & (&run) & ~(|halted);
  wire dmem_refused = dmem_req & ~dmem_done & (waited == 5'd31);

  assign host_thread = address[1:0];
  assign host_wdata  = word;
  assign host_addr   = address[1] ? dptr : pptr;
  assign host_we     = ~reading;
  assign txq_push    = write & at_tx;
  assign rxq_pop     = fetch & at_rx;
  assign stat_clear  = word[4:0] & {5{write & at_stat}};

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      run      <= 4'd0;
      entry    <= 32'd0;
      pptr     <= 8'd0;
      dptr     <= 8'd0;
      herr     <= 4'd0;
      pmem_req <= 1'b0;
      dmem_req <= 1'b0;
      waited   <= 5'd0;
    end else begin
      if (write & at_run)   run <= word[3:0];
      if (write & at_entry) entry[{host_thread, 3'd0} +: 8] <= word[7:0];

      if (write & at_pptr)  pptr <= word[7:0];
      else if (pmem_done)   pptr <= pptr + 8'd1;
      if (write & at_dptr)  dptr <= word[7:0];
      else if (dmem_done)   dptr <= dptr + 8'd1;

      pmem_req <= (strobe & at_pdata) | (pmem_req & ~pmem_done & ~pmem_refused);
      dmem_req <= (strobe & at_ddata) | (dmem_req & ~dmem_done & ~dmem_refused);
      waited   <= dmem_req ? waited + 5'd1 : 5'd0;

      herr <= (herr & ~(word[3:0] & {4{write & at_herr}})) |
              {strobe & ~known, rxq_pop & (stat[12:10] == 3'd0), txq_push & stat[9], pmem_refused | dmem_refused};
    end
  end

  // --- the word ---------------------------------------------------------------------------------

  reg [1:0]  loading;  // a memory was read 1 or 2 cycles ago
  reg [15:0] value;    // what a read gives; 0 for a memory, until its word comes

  always @(*) begin
    value = 16'd0;
    if (at_id)    value = 16'h4d01;
    if (at_run)   value = {12'd0, run};
    if (at_herr)  value = {12'd0, herr};
    if (at_pptr)  value = {8'd0, pptr};
    if (at_dptr)  value = {8'd0, dptr};
    if (at_stat)  value = {3'd0, stat};
    if (at_entry) value = {8'd0, entry[{host_thread, 3'd0} +: 8]};
    if (at_rx)    value = rxq_word;
  end

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      loading <= 2'd0;
      word    <= 16'd0;
    end else begin
      loading <= {loading[0], reading & (pmem_done | dmem_done)};
      if (word_ready)      word <= {shift, mosi};
      else if (fetch)      word <= value;
      else if (loading[1]) word <= address[1] ? dmem_word : pmem_word;
    end
  end

endmodule
