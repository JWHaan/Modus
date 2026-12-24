/*
 * Copyright (c) 2026 Han (JWHaan)
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

// 4 words of 16 bits. `push` counts only if there is room at the beginning of the cycle, `pop` only if there is a word.
module modus_fifo (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clear,
    input  wire        push,
    input  wire [15:0] wdata,
    input  wire        pop,
    output wire [15:0] rdata,
    output reg  [2:0]  count
);

  reg [15:0] words [0:3];  // not reset: `count` says which of them were written
  reg [1:0]  first;

  wire       push_ok = push & ~count[2];
  wire       pop_ok  = pop & (count != 3'd0);
  wire [1:0] free    = first + count[1:0];

  assign rdata = words[first];

  always @(posedge clk) begin
    if (push_ok) words[free] <= wdata;
  end

  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      first <= 2'd0;
      count <= 3'd0;
    end else if (clear) begin
      first <= 2'd0;
      count <= 3'd0;
    end else begin
      first <= first + {1'b0, pop_ok};
      count <= count + {2'b00, push_ok} - {2'b00, pop_ok};
    end
  end

endmodule
