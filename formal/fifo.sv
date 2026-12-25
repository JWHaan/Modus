// src/fifo.v against its contract in fifo_reference.sv, for all time. Part of P8 (PULL, PUSH, auto-pull, auto-push), and P5 and P7 rest on it.
// Nothing is assumed but a reset at the first clock edge. The names after `dut.` are registers of src/fifo.v and carry the induction.
`default_nettype none
module fifo_proof (input wire clk, rst_n, clear, push, pop, input wire [15:0] wdata);
  wire [15:0] rdata, model_rdata; wire [2:0] count, model_count;
  modus_fifo dut (.*);
  fifo_model model (.*, .rdata(model_rdata), .count(model_count));
  (* hierconn *) wire [15:0] \dut.words[0] ; (* hierconn *) wire [15:0] \dut.words[1] ;
  (* hierconn *) wire [15:0] \dut.words[2] ; (* hierconn *) wire [15:0] \dut.words[3] ;
  (* hierconn *) wire [1:0] \dut.first ; (* hierconn *) wire [63:0] \model.q ;
  wire [127:0] twice = {2{\dut.words[3] , \dut.words[2] , \dut.words[1] , \dut.words[0] }};
  reg first = 1'b1; always @(posedge clk) first <= 1'b0;
  always @* if (first) assume (!rst_n);
  integer i;
  always @* if (rst_n && !first) begin
    assert (count == model_count && count <= 3'd4);
    if (count != 3'd0) assert (rdata == model_rdata);
    assert ((\model.q >> (16 * count)) == 64'd0);
    for (i = 0; i < 4; i = i + 1) if (i < count) assert (twice[16 * (\dut.first + i) +: 16] == \model.q [16*i +: 16]);
  end
`ifdef COVER
  reg was_full; always @(posedge clk) was_full <= rst_n && count == 3'd4 && push && pop;
  always @* if (!first) begin
    cover (was_full && count == 3'd3);                    // a push to a full FIFO is lost, also with a pop
    cover (count == 3'd0 && push && pop);
    cover (count == 3'd2 && push && pop && \dut.first == 2'd3);
    cover (count == 3'd4 && clear);
  end
`endif
endmodule
`default_nettype wire
