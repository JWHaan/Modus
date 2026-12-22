// Trusted simulation model of the 256 x 16 single-port SRAM macro, written for this project.
//
// Checked in simulation against IHP's own model, RM_IHPSG13_1P_256x16_c2_bm_bist.v with
// RM_IHPSG13_1P_core_behavioral_bm_bist.v from IHP-GmbH/IHP-Open-PDK at commit e73adb40, in
// ihp-sg13g2/libs.ref/sg13g2_sram/verilog. TinyTapeout/ttihp-cmos5l-sram-example uses the same files.
// Same behaviour as long as A_DLY is 1 and A_BIST_EN is 0, which the `structure` gate enforces:
//   - nothing happens at a clock edge without A_MEN; A_DOUT keeps the word that was read last;
//   - A_WEN writes the bits whose A_BM bit is 1; contents are unknown until written;
//   - A_WEN with A_REN returns the new word (write-through); A_WEN alone leaves A_DOUT as it is.
// Different on purpose: any other A_DLY or A_BIST_EN makes A_DOUT unknown.
`default_nettype none
/* verilator lint_off UNUSEDSIGNAL */
module RM_IHPSG13_1P_256x16_c2_bm_bist (
    input  wire        A_CLK,
    input  wire        A_MEN,
    input  wire        A_WEN,
    input  wire        A_REN,
    input  wire [7:0]  A_ADDR,
    input  wire [15:0] A_DIN,
    input  wire        A_DLY,
    output reg  [15:0] A_DOUT,
    input  wire [15:0] A_BM,
    input  wire        A_BIST_CLK,
    input  wire        A_BIST_EN,
    input  wire        A_BIST_MEN,
    input  wire        A_BIST_WEN,
    input  wire        A_BIST_REN,
    input  wire [7:0]  A_BIST_ADDR,
    input  wire [15:0] A_BIST_DIN,
    input  wire [15:0] A_BIST_BM
);
  reg [15:0] memory [0:255];
  wire [15:0] written = (A_DIN & A_BM) | (memory[A_ADDR] & ~A_BM);

  always @(posedge A_CLK) begin
    if (A_DLY !== 1'b1 || A_BIST_EN !== 1'b0) A_DOUT <= 16'hxxxx;
    else if (A_MEN) begin
      if (A_WEN) memory[A_ADDR] <= written;
      if (A_REN) A_DOUT <= A_WEN ? written : memory[A_ADDR];
    end
  end
endmodule
/* verilator lint_on UNUSEDSIGNAL */
`default_nettype wire
