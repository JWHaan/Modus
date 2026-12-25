// P6 of ARCH 10.1 (spec/architecture.md) for modus_pins alone and any core that keeps to interface.sv: no pin has two owners, and no action of
// a thread reaches a pin that it does not own: a pin changes only in the cycle in which an action of its owner is due, and then it has exactly the
// level and enable that this action gives it. So an action of another thread can neither move a pin nor spoil an action under way. For all time, for the four pins of each task; the four tasks together cover all 16.
// uo[5], which no thread may own, is among the pins of own_uo4_7: only there do host_only and the uo[5] part of not_twice say anything.
// Owners and lanes are seen from the ports only: a thread owns the pin from a CFG OUTn that is not refused until its stop (ARCH 5.4). A lane of the
// owner is on the pin from its claim until the lane goes to another pin or to none (ARCH `cfg_valid`, isa.md 5.4).
`default_nettype none
module owners_proof (
  input wire        clk, rst_n, host_miso,
  input wire [7:0]  ui_in, uio_in,
  input wire [3:0]  run,
  input wire        act_valid, snap_valid, cfg_valid,
  input wire [1:0]  act_delay, look_lane,
  input wire [3:0]  act_touch, act_level, act_drive, snap_age,
  input wire [2:0]  cfg_reg,
  input wire [4:0]  cfg_data
);
  wire [1:0] x_thread; wire [3:0] stop, snap; wire [7:0] uo_out, uio_out, uio_oe; wire [12:0] look; wire [2:0] host_pins; wire cfg_refused;
  interface_rules rules (.*, .may());
  wire [15:0] owned, pending, level, drive; wire [31:0] owner; wire [63:0] lanes; wire [7:0] left;
  pins_peek peek (.*, .map(), .shot(), .seen(), .ins(), .line_valid(), .line_wait(), .line());
`ifdef PINS
  (* anyconst *) wire [1:0] which;
  wire [3:0] pin = {2'd`PINS, which};
`else
  (* anyconst *) wire [3:0] pin;
`endif
  reg known = 1'b0; always @(posedge clk) known <= 1'b1;
  wire claims = rst_n && cfg_valid && !cfg_reg[2] && cfg_data[4] && cfg_data[3:0] == pin;
  reg  [3:0] owns;                                  // bit t: thread t owns the pin
  wire [3:0] me = 4'd1 << x_thread;
  reg  [3:0] on_pin;                                // lanes of the owner that are on the pin
  wire       by_me = (owns & me) != 4'd0;
  wire [3:0] hit = act_touch & on_pin;              // if several lanes are on the pin, the lowest one wins (isa.md 5.4)
  wire [1:0] lane = hit[0] ? 2'd0 : hit[1] ? 2'd1 : hit[2] ? 2'd2 : 2'd3;
  // The last five actions: made in ε = c - k, by an owner of the pin, with a lane that is on it, and δ = act_delay. The pins change in ε + 2 + δ.
  // to_level and to_drive are what the action asks for (ARCH `act_level`, `act_drive`).
  reg [5:1] by_owner, to_level, to_drive; reg [3:0] actor [1:5]; reg [1:0] delay [1:5];
  reg was, was_on, rests; reg [3:0] owned_before; integer k;
  wire is = pin[3] ? uio_out[pin[2:0]] : uo_out[pin[2:0]], is_on = pin[3] && uio_oe[pin[2:0]];
  always @(posedge clk) begin
    owns <= (owns | (claims && !cfg_refused ? me : 4'd0)) & ~stop;
    by_owner <= {by_owner[4:1], act_valid && hit != 4'd0 && by_me};
    to_level <= {to_level[4:1], act_level[lane]}; to_drive <= {to_drive[4:1], act_drive[lane]};
    if (claims && !cfg_refused) on_pin[cfg_reg[1:0]] <= 1'b1;
    else if (cfg_valid && !cfg_reg[2] && !cfg_refused && by_me) on_pin[cfg_reg[1:0]] <= 1'b0;
    if (!rst_n || (owns & stop) != 4'd0) on_pin <= 4'd0;
    actor[1] <= me; delay[1] <= act_delay;
    for (k = 2; k <= 5; k = k + 1) begin actor[k] <= actor[k-1]; delay[k] <= delay[k-1]; end
    was <= is; was_on <= is_on; owned_before <= owns; rests <= !rst_n || (owns & stop) != 4'd0;
    if (!rst_n) begin owns <= 4'd0; by_owner <= 5'd0; end
  end
  reg reached, due_level, due_drive;                // an action of the owner is due in this cycle, and what it asks for
  always @* begin
    reached = 1'b0; due_level = 1'b0; due_drive = 1'b0;
    for (k = 2; k <= 5; k = k + 1) if (by_owner[k] && delay[k] == k - 2 && (actor[k] & owned_before) != 4'd0) begin
      reached = 1'b1; due_level = to_level[k]; due_drive = to_drive[k];
    end
  end
  always @* if (rst_n && known) begin
    one_owner: assert ((owns & (owns - 4'd1)) == 4'd0);
    if (claims && ((owns & ~me) != 4'd0 || pin == 4'd5)) not_twice: assert (cfg_refused);
    if (pin == 4'd5) host_only: assert (owns == 4'd0 && is == host_miso);
    else begin
      if ({is, is_on} != {was, was_on} && !rests) only_the_owner: assert (reached);
      // ARCH 5.2: a release drives a uo pin to 1; a uio pin keeps its value and turns its enable off
      if (reached && !rests) the_owners_value: assert (pin[3] ? is_on == due_drive && is == (due_drive ? due_level : was) : is == (due_level || !due_drive));
      if (owns == 4'd0) at_rest: assert (is == !pin[3] && !is_on);
    end
  end
  // Registers of the design, only to carry the induction: who owns the pin, and which action a pending one is.
  wire [1:0] its = owner[2*pin +: 2]; wire [1:0] its_left = left[2*its +: 2];
  // Its level and drive are those of that action.
  reg known_action, in_step; reg [1:0] who;
  always @* begin
    known_action = 1'b0; in_step = 1'b1; who = 2'd0;
    for (k = 1; k <= 5; k = k + 1) begin
      who = x_thread - k[1:0];
      if (by_owner[k] && actor[k] != 4'd1 << who) in_step = 1'b0;
      if (k <= 4 && by_owner[k] && actor[k] == owns && k <= delay[k] + 1 && its_left == delay[k] + 1 - k
          && (pin[3] ? drive[pin] == to_drive[k] && (!to_drive[k] || level[pin] == to_level[k]) : level[pin] == (to_level[k] || !to_drive[k]))) known_action = 1'b1;
    end
    if (rst_n && known && pin != 4'd5) begin
      h_owner: assert (owned[pin] == (owns != 4'd0) && (!owned[pin] || owns == 4'd1 << its));
      h_lanes: assert (lanes[4*pin +: 4] == on_pin && (owns != 4'd0 || on_pin == 4'd0));
      h_pending: assert (in_step && (!pending[pin] || (owned[pin] && known_action)));
    end
  end
`ifdef COVER
  reg [3:0] last; always @(posedge clk) if (!rst_n) last <= 4'd0; else if (owns != 4'd0) last <= owns;
  always @* if (rst_n && known) begin
    cover (claims && owns != 4'd0 && (owns & me) == 4'd0);                       // a second thread claims the pin
    cover (act_valid && act_touch != 4'd0 && owns != 4'd0 && (owns & me) == 4'd0);  // a thread acts, another one owns the pin
    cover (reached && {is, is_on} != {was, was_on} && pin[3]);
    // a thread acts on a lane number that the owner has on the pin, with another level, while an action of the owner is under way
    cover (act_valid && hit != 4'd0 && owns != 4'd0 && !by_me && by_owner[1] && delay[1] == 2'd1 && to_drive[1] && act_drive[lane] && act_level[lane] != to_level[1]);
    cover (last != 4'd0 && owns != 4'd0 && (owns & last) == 4'd0);               // the pin has a new owner
  end
`endif
endmodule
`default_nettype wire
