// Plays a file of inputs on modus_pins alone and writes its outputs before each clock edge. It judges nothing: w6_rtl.py does.
// Inputs change at 1, outputs are read at 8, the clock rises at 10.
`timescale 1ns/1ns
`default_nettype none
module pins_bench;
  reg clk = 0;
  reg rst_n = 0, miso = 1, act_valid = 0, snap_valid = 0, cfg_valid = 0;
  reg [7:0] ui = 0, uio = 0;
  reg [1:0] x = 0, delay = 0, look_lane = 0;
  reg [3:0] touch = 0, level = 0, drive = 0, age = 0, stop = 0;
  reg [2:0] cfg_reg = 0;
  reg [4:0] cfg_data = 0;
  wire [7:0] uo_out, uio_out, uio_oe;
  wire [3:0] snap;
  wire [12:0] look;
  wire refused;
  wire [2:0] host;
  modus_pins dut (.clk(clk), .rst_n(rst_n), .ui_in(ui), .uio_in(uio), .uo_out(uo_out), .uio_out(uio_out), .uio_oe(uio_oe), .host_miso(miso),
    .x_thread(x), .act_valid(act_valid), .act_delay(delay), .act_touch(touch), .act_level(level), .act_drive(drive), .snap_valid(snap_valid), .snap_age(age),
    .snap(snap), .look_lane(look_lane), .look(look), .cfg_valid(cfg_valid), .cfg_reg(cfg_reg), .cfg_data(cfg_data), .cfg_refused(refused), .stop(stop), .host_pins(host));
  reg [8*512-1:0] name;
  integer ops, log, got;
  reg [59:0] v;
  initial begin
    if (!$value$plusargs("ops=%s", name)) $finish;
    ops = $fopen(name, "r");
    if (!$value$plusargs("log=%s", name)) $finish;
    log = $fopen(name, "w");
    got = $fscanf(ops, "%h\n", v);
    while (got == 1) begin
      #1 {rst_n, ui, uio, miso, x, act_valid, delay, touch, level, drive, snap_valid, age, look_lane, cfg_valid, cfg_reg, cfg_data, stop} = v[54:0];
      #4 clk = 0;
      #3 $fwrite(log, "%b %b %b %b %b %b %b\n", uo_out, uio_out, uio_oe, snap, look, refused, host);
      #2 clk = 1;
      got = $fscanf(ops, "%h\n", v);
    end
    $fclose(log);
    $finish;
  end
endmodule
`default_nettype wire
