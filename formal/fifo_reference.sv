// The contract of modus_fifo in ARCH "Module interfaces" (ARCH is spec/architecture.md), as a row of 4 words that moves up at each pop.
// While it is empty, `rdata` is any value, new in every cycle: "no meaning if count is 0; the core must not use it then".
// fifo.sby proves that src/fifo.v keeps to it. twins.sby then uses it in the place of src/fifo.v, under the name modus_fifo.
`default_nettype none
module `FIFO_NAME (
  input wire clk, rst_n, clear, push, pop, input wire [15:0] wdata, output wire [15:0] rdata, output reg [2:0] count
);
  reg [63:0] q;                 // the first word lowest; 0 where there is none
  (* anyseq *) wire [15:0] junk;
  assign rdata = count == 3'd0 ? junk : q[15:0];
  wire puts = push && count != 3'd4, takes = pop && count != 3'd0;
  wire [2:0] rest = count - {2'd0, takes};
  always @(posedge clk) begin
    q <= (takes ? q >> 16 : q) | (puts ? {48'd0, wdata} << (16 * rest) : 64'd0);
    count <= rest + {2'd0, puts};
    if (!rst_n || clear) begin q <= 64'd0; count <= 3'd0; end
  end
endmodule
`default_nettype wire
