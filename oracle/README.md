# Oracle

Decides from a waveform whether the pins speak a protocol correctly. It is written from the public
protocol specifications, never from our programs, and imports nothing from `factory/` or a candidate.

```
python -m oracle judge SCENARIO.yaml DUMP.vcd --json OUT.json --junit OUT.xml
```

Exit code 0 accepted, 1 rejected, 2 could not judge. The JSON holds `verdict`, `error` and `findings`.
When it could not judge, `findings` holds one `ORACLE_ERROR`, so an empty list always means accepted.

| File | Contents |
|---|---|
| `trace.py` | VCD reader and cycle-indexed pin levels |
| `check.py` | Shared by the checkers: configuration parsing, undefined and undriven levels, glitches, contention |
| `uart.py`, `spi.py`, `i2c.py`, `quiet.py` | One checker each |
| `onewire.py`, `swd.py`, `dali.py`, `nec.py` | The same for the surprise protocols (W13), written from the sheets in `test/surprise/sheets/` |
| `mdio.py`, `mil1553.py`, `can.py` | The same for MDIO, MIL-STD-1553 and CAN |
| `jtag.py`, `ps2.py`, `usb.py` | The same for a JTAG controller, a PS/2 device and a sender of low-speed USB packets |
| `limits.py` | Limits of a sheet in clock cycles, for the surprise protocols whose sheet gives times |
| `judge.py`, `__main__.py` | Scenario to findings; command line |
| `peers.py` | cocotb bus partners that stimulate the design. They never judge |
| `devices.py`, `mdio_device.py`, `mil1553_device.py`, `can_device.py`, `jtag_device.py`, `ps2_device.py` | The peers of the surprise protocols. They need no simulator, so tests can also run them in plain Python |
| `wavegen.py` | Reference waveforms, clean or with a named defect. Shares no code with the checkers |

## Rules

- Each check reports the **first cause** and stops there. Independent faults (undefined level, glitch,
  contention, output not driven) are reported as well, one per pin.
- `rst_n` must be low, rise exactly once and stay high, or the trace cannot be judged (exit code 2): anything
  before a second reset would go unseen.
- `max_cycles`, when the scenario has it, is the least number of complete cycles after reset. A shorter trace
  cannot be judged, because nobody knows what the design would have done next.
- An output on a bidirectional pin must be driven by the design, to 1 as well: the pull-up of the test bench
  may not exist on a board. This holds for UART data, SPI CS and SCK from the end of reset (or within
  `settle_cycles`) to the end, and for SPI MOSI while CS is low. So a UART check on a `uio` pin is for a line of
  the design, not for one that a peer drives. I2C lines, `quiet` pins and MISO may be released.
- A key that is written twice in a scenario cannot be judged. YAML would silently keep the last one.
- Idle pins must be idle when reset ends. `settle_cycles: N` on a check lets them start at the wrong level
  and go to idle in one change, in cycle N after reset at the latest. No pin may do anything else before
  all are idle; from then on the protocol holds in full. It covers the UART line, SPI CS and SCK, I2C SCL
  and SDA, and quiet pins, which then need a `level`. MOSI and MISO have no idle level.
- `quiet` with `config: {level: 0}` (or 1) also fixes the level, not only that it never changes.
- `clock_hz`, in an I2C config or at the top of a scenario, is compared with the recorded clock from the end
  of reset on. More than 0.1 % off, on average or in one period, cannot be judged (exit code 2), and neither
  can a dump without `$timescale`. One period may be off by one more time unit, because a VCD rounds times.
- `output_delay_ns: D` at the top of a scenario is for netlists whose cells have delays: one change up to D ns
  after the clock edge is fine. Two changes in one cycle are a glitch whatever D is. The default is 0.
- `covers` must be a list of non-empty strings. It changes no verdict.
- Checking starts in the cycle in which `rst_n` goes high and covers all complete clock cycles.
- UART: edge *k* of a frame must be on the cycle nearest to `start + k * cycles_per_bit`. Exactly half a
  cycle may round either way. The line must be high when reset ends.
- UART with a rate that is no whole number of cycles: each frame is timed from its own start edge. So a program
  must **restart its fraction at each start bit**. A baud generator that runs on across frames is rejected.
- `idle_cycles` (UART and SPI) is a list with one entry per expected frame: the exact idle time before its start
  bit or CS edge, within `tolerance_cycles`. The first counts from the end of reset, even with `settle_cycles`,
  the others from the end of the last stop bit or the rise of CS. `null` leaves one free. Without the key any gap
  is legal. After a UART frame of a fractional length, the cycle nearest to the ideal time counts.
- SPI: SCK edges are exact from the first to the last edge of a CS frame, without pauses between words.
  MOSI moves only on the shifting edge; it is free before the first and after the last sampling edge, unless
  one of these keys is given. Then MOSI has no free time in a frame:

  | Key | Time, within `tolerance_cycles` |
  |---|---|
  | `lead_cycles` | CS falls until the first SCK edge |
  | `lag_cycles` | Last SCK edge until CS rises |
  | `first_data_cycles` | Modes 0 and 2: CS falls until MOSI takes the first bit; 0 is together with CS. Left out, MOSI must have the first bit before CS falls. In modes 1 and 3 the first SCK edge does this |

  MISO needs setup and hold only (default 1 cycle each). An undriven pad is pulled to 1, so SCK of
  modes 0 and 1 needs `settle_cycles` if the design drives it only some time after reset. `mosi` or `miso` may be left out of `pins`;
  frames then leave it out too.
- I2C: 7-bit addresses. `speed` is required. `standard`, `fast` or `fast_plus`: minimum times of UM10204,
  rounded up to cycles, including the SCL period (100, 400 or 1000 kHz). Low and high times at their minimum
  together are faster than that. Low times have no upper limit, so clock stretching is legal.
- I2C data and acknowledge bits must be valid at most tVD;DAT after SCL falls (3.45, 0.9 or 0.45 us, rounded
  down to cycles), whoever sends them. This does not apply while the clock is stretched, that is, when the side
  that did not make SCL fall holds it low at the moment SDA changes. SDA before a STOP or repeated START is no data.
- I2C `expect`: `rw` is `read` or `write`. `acks` are booleans, `true` for ACK, one for the address and one
  for each data byte. A read normally ends with `false`. `end` is `stop` or `restart`.
- I2C `exact` is for designs that are the controller. Every change they make then has one legal time, within
  `tolerance_cycles` (default 0). It follows `uio_oe`, because a target that pulls low hides the controller:

  | Key | Time |
  |---|---|
  | `low_cycles` | SCL falls until the controller releases it. Stretching starts after that, so it stays legal |
  | `high_cycles` | SCL is really high until the controller pulls it; also START hold, repeated START setup, STOP setup |
  | `data_offset_cycles` | SCL falls until the controller changes SDA, releasing it for the target included |
  | `idle_cycles` | List: idle time before each START that is no repeated START. The first counts from the end of reset, the others from the STOP before. `null` leaves one free |

  `idle_cycles` may be left out only if there is a single such START, whose time is then not checked. At
  most one SDA change is legal per low phase, and the controller must let go of SDA in every bit that the
  target owns. The minimum times of the specification hold as well.
- **Not checked**, even with every exact key: MOSI while CS is high; MISO outside its setup and hold window; the
  level of MOSI between CS falling and `first_data_cycles`; the delay of an I2C target, apart from tVD;DAT and
  setup; how long a target stretches; what a target does with a line that the controller holds low; analog
  rise and fall times. A UART boundary that falls exactly between two cycles may round either way.
- The surprise protocols: `factory/CONTRACTS.md` has the keys, the sheets have the rules, their sources and the choices of our own.
  **Not checked**: when the design looks at a line (devices at the limits show it, through the words that the host reads); 1-Wire: a 1 that rises
  only just before 15 us counts as a 1; SWD: when the target changes SWDIO, apart from the cycle of the rising edge; DALI: the bus must follow TX
  with the same delay for both edges, and with `judge_device: false` low pulses of up to 100 us are dropped inside an answer too.
- `jtag`: TCK may stay low for longer only before an operation, before each sixteenth bit of a scan and after its last bit. **Not checked**: TDI while no register is shifted, apart from when it moves; TDO away from the rising edge. With `settle_cycles`, TCK, TMS and TDI must be taken over in one change, each at its idle level.
- `ps2`: who pulls a line counts, not only its level. A bit of the host counts from 1 us after the rising edge on; until then DATA may move. The 15 ms for the answer to a request count from when the host pulled CLK low, also if the host then gives up. If the host pulls CLK 0 to 11 cycles before the start bit of the design, that is no fault: the frame counts as stopped, with 0 clocks. **Not checked**: rise times, and what DATA does in the first 100 us of a stop, apart from more than one clock.
- `usb`: the bit rate may be 1.5 percent off, but only 0.05 percent if a token is expected, because only a host sends tokens. The same limit holds for the recorded clock, as an average over the run; a single period may be 0.1 percent off. It judges what the design drives, not the pads, because the bench has no resistors of a USB. It judges a sender: nothing here shows a USB device.
- An expectation that is empty, or a key that is unknown, cannot be judged (exit code 2).

## Finding codes

| Code | Meaning |
|---|---|
| `ORACLE_ERROR` | The waveform or the scenario could not be judged (exit code 2) |
| `PIN_UNDEFINED` | `x` or `z` after reset, on the pin or on its output enable |
| `PIN_GLITCH` | More than one change in a cycle, or a change later than `output_delay_ns` after the clock edge |
| `PIN_CONTENTION` | Design and peer drive different levels |
| `PIN_NOT_DRIVEN` | An output of the design is left to the pull-up |
| `PIN_NOT_SETTLED`, `PIN_SETTLES_TWICE` | Not idle after `settle_cycles`; an idle pin moves before all are idle |
| `QUIET_CHANGED`, `QUIET_LEVEL` | A quiet pin changed, or is quiet at the wrong level |
| `UART_IDLE_LEVEL` | Line low when reset ends |
| `UART_IDLE_TIME`, `SPI_IDLE_TIME` | A frame does not start at the time that `idle_cycles` gives |
| `UART_BIT_TIMING` | An edge is not on a bit boundary |
| `UART_SHORT_PULSE` | Pulse shorter than half a bit |
| `UART_DATA`, `UART_PARITY` | Wrong value, wrong parity bit |
| `UART_STOP_MISSING`, `UART_STOP_SHORT` | Stop bit is 0, or the next frame starts too early |
| `UART_MISSING_DATA`, `UART_EXTRA_DATA`, `UART_TRUNCATED` | Too few frames, too many, trace ends inside one |
| `SPI_CS_ACTIVE_AT_START`, `SPI_IDLE_LEVEL` | CS low, or SCK not at CPOL, when reset ends |
| `SPI_CLOCK_WHILE_DESELECTED` | SCK leaves its idle level while CS is high |
| `SPI_CS_TIMING` | First or last SCK edge too close to a CS edge, or not `lead_cycles` or `lag_cycles` from it |
| `SPI_HALF_PERIOD`, `SPI_BIT_COUNT` | SCK edge off its time; wrong number of SCK edges in a frame |
| `SPI_DATA_EDGE` | MOSI changes away from the shifting edge, or from `first_data_cycles` |
| `SPI_SETUP`, `SPI_HOLD` | Data changes too close to the sampling edge |
| `SPI_MOSI_DATA`, `SPI_MISO_DATA` | Wrong word |
| `SPI_MISSING_FRAME`, `SPI_EXTRA_FRAME`, `SPI_TRUNCATED` | Too few frames, too many, trace ends inside one |
| `I2C_BUS_NOT_IDLE`, `I2C_CLOCK_WHILE_IDLE` | A line is low when reset ends; SCL falls without a START |
| `I2C_DATA_WHILE_SCL_HIGH` | SDA changes while SCL is high and it is no legal START or STOP |
| `I2C_DRIVES_HIGH` | The design drives a 1 instead of releasing the line |
| `I2C_THD_STA`, `I2C_TLOW`, `I2C_THIGH`, `I2C_TSU_STA`, `I2C_TSU_DAT`, `I2C_TSU_STO`, `I2C_TBUF`, `I2C_CLOCK_RATE` | Shorter than the specified minimum |
| `I2C_TVD_DAT` | A data or acknowledge bit is valid too late after SCL falls |
| `I2C_EXACT_LOW`, `I2C_EXACT_HIGH`, `I2C_EXACT_DATA`, `I2C_EXACT_START_HOLD`, `I2C_EXACT_START_SETUP`, `I2C_EXACT_STOP_SETUP`, `I2C_EXACT_IDLE` | With `exact`: a change of the controller is off its time, or should not exist |
| `I2C_EXACT_DRIVER` | With `exact`: the wrong side makes a change or pulls SDA in a bit |
| `I2C_ADDRESS`, `I2C_DATA`, `I2C_ACK`, `I2C_END` | Wrong address or direction, data, acknowledge, or STOP and restart swapped |
| `I2C_MISSING_BYTE`, `I2C_EXTRA_BYTE` | Transfer too short or too long |
| `I2C_MISSING_STOP`, `I2C_TRUNCATED` | Trace ends after the last byte without STOP, or inside a transfer |
| `I2C_MISSING_TRANSFER`, `I2C_EXTRA_TRANSFER` | Too few or too many transfers |
| `ONEWIRE_BUS_NOT_IDLE`, `ONEWIRE_DRIVES_HIGH`, `ONEWIRE_DEVICE_LOW` | The line is low when reset ends; the design drives a 1; another side pulls the line when it may not |
| `ONEWIRE_TRSTL`, `ONEWIRE_TRSTH`, `ONEWIRE_TSLOT`, `ONEWIRE_TREC`, `ONEWIRE_LOW_TIME`, `ONEWIRE_READ_WINDOW` | A time of the host is outside the sheet |
| `ONEWIRE_PRESENCE`, `ONEWIRE_NO_PRESENCE`, `ONEWIRE_UNEXPECTED_PRESENCE`, `ONEWIRE_DEVICE_HOLD` | A time of the device is outside the sheet; a presence pulse is missing, or there is one and none is expected |
| `ONEWIRE_EXACT_RESET`, `ONEWIRE_EXACT_LOW`, `ONEWIRE_EXACT_SLOT` | With `exact`: a time of the host is off |
| `ONEWIRE_DATA`, `ONEWIRE_NOT_READY` | A wrong bit; still busy in the last status slot |
| `ONEWIRE_MISSING_RESET`, `ONEWIRE_EARLY_RESET`, `ONEWIRE_MISSING_SLOT`, `ONEWIRE_EXTRA_SLOT`, `ONEWIRE_EXTRA`, `ONEWIRE_TRUNCATED` | Too little, too much, a reset in the place of a slot, or the trace ends inside something |
| `SWD_IDLE_LEVEL`, `SWD_CLOCK` | A line is not 1 before the first clock; a half of the clock is off or longer than 500 us |
| `SWD_DATA_EDGE`, `SWD_SETUP`, `SWD_DRIVER`, `SWD_BOTH_DRIVE` | SWDIO changes at the wrong edge, or the wrong side drives it |
| `SWD_DATA`, `SWD_ACK`, `SWD_PARITY` | A wrong bit |
| `SWD_MISSING_CLOCK`, `SWD_EXTRA_CLOCK`, `SWD_TRUNCATED` | Too few clocks, too many, or the trace ends inside one |
| `DALI_IDLE_LEVEL`, `DALI_BUS`, `DALI_COLLISION` | A line is low when reset ends; the bus is low when it may not be, or does not follow TX |
| `DALI_BIT_TIMING`, `DALI_EXACT`, `DALI_CODE`, `DALI_DATA`, `DALI_LENGTH`, `DALI_STOP` | An edge is off, a bit has none in its middle, a bit is wrong, too few or too many bits, no stop condition |
| `DALI_GAP`, `DALI_ANSWER_TIME` | The time before a forward frame or before the answer |
| `DALI_NO_ANSWER`, `DALI_NOT_DAMAGED` | The scenario expects an answer, or a damaged one, and the bus shows something else |
| `DALI_MISSING_FRAME`, `DALI_EXTRA_FRAME`, `DALI_TRUNCATED` | Too few forward frames, too many, or the trace ends too early |
| `NEC_IDLE_LEVEL`, `NEC_CARRIER`, `NEC_DUTY` | Light when reset ends; a wrong period of the carrier, or a wrong part of it with light |
| `NEC_BURST`, `NEC_SPACE`, `NEC_PERIOD`, `NEC_EXACT` | A length outside the sheet, or not the exact one |
| `NEC_DATA`, `NEC_SHORT_FRAME`, `NEC_MISSING`, `NEC_EXTRA`, `NEC_TRUNCATED` | A wrong bit, a frame that stops, too few signals, too many, or the trace ends too early |
| `MDIO_DRIVE`, `MDIO_DELAY`, `MDIO_BOTH_DRIVE`, `MDIO_MDC_DRIVEN` | The design drives when it may not, or does not when it must; changes later than 300 ns; drives together with the other side, or drives MDC |
| `MDIO_BIT`, `MDIO_DATA`, `MDIO_TA` | A wrong bit, data bit or turnaround bit |
| `MDIO_CLOCK`, `MDIO_SETUP`, `MDIO_HOLD`, `MDIO_TURNAROUND` | The stimulus breaks the sheet |
| `MDIO_MISSING_CLOCK`, `MDIO_EXTRA_CLOCK`, `MDIO_TRUNCATED` | Too few clocks, too many, or the trace ends too early |
| `MIL1553_IDLE_LEVEL`, `MIL1553_BOTH_HIGH`, `MIL1553_UNWANTED`, `MIL1553_NO_REPLY` | A line is 1 at the start; both lines 1; an answer where none is due, or a second one; no answer |
| `MIL1553_SYNC`, `MIL1553_MANCHESTER`, `MIL1553_PARITY`, `MIL1553_STATUS`, `MIL1553_DATA` | A wrong word |
| `MIL1553_BIT_TIMING`, `MIL1553_BIT_RATE`, `MIL1553_WORD_LENGTH`, `MIL1553_WORD_GAP`, `MIL1553_WORD_COUNT` | A crossing off its time, drift, a word that is not 20 bit times, a gap inside an answer, too few or too many words |
| `MIL1553_RESPONSE_TIME`, `MIL1553_GAP`, `MIL1553_COLLISION` | The time before the answer; the stimulus breaks the gap, or both sides send |
| `MIL1553_CONTROLLER` | The controller sends other words than `expect.sent` lists |
| `MIL1553_MISSING_MESSAGE`, `MIL1553_EXTRA_MESSAGE`, `MIL1553_TRUNCATED` | Too few messages of the controller, too many, or the trace ends too early |
| `CAN_IDLE_LEVEL`, `CAN_BUS_BUSY`, `CAN_BUS_UNSTABLE`, `CAN_TX_UNEXPECTED` | A line is 0 at the start; a start of frame on a busy bus; the bus changes where it is sampled; TX is dominant where it may not be |
| `CAN_SOF`, `CAN_ID`, `CAN_RTR`, `CAN_CONTROL`, `CAN_DLC`, `CAN_DATA`, `CAN_CRC`, `CAN_STUFF`, `CAN_FORM`, `CAN_ACK_DRIVEN` | A wrong bit in that field; the sender drives the ACK slot |
| `CAN_BIT_TIME`, `CAN_EXACT`, `CAN_ARBITRATION` | An edge off its time; TX dominant after lost arbitration |
| `CAN_ACK_MISSING`, `CAN_ACK_FORBIDDEN`, `CAN_ACK_EARLY`, `CAN_ACK_LATE`, `CAN_ACK_SHORT`, `CAN_ACK_LONG` | The ACK of a receiver is missing, forbidden or off its time |
| `CAN_OUTCOME`, `CAN_FRAME`, `CAN_MISSING_FRAME`, `CAN_EXTRA`, `CAN_TRUNCATED` | The bus shows another outcome or frame than expected; too few, too many, or the trace ends too early |
| `JTAG_READY` | The design does not take TCK, TMS and TDI over in the same cycle, or one of them not at its idle level |
| `JTAG_IDLE_LEVEL`, `JTAG_CLOCK`, `JTAG_DATA_EDGE` | TCK is not 0, or TMS or TDI not 1, before the first clock; a half of the clock is off, or it rests where it may not; TMS or TDI moves while TCK is high, too late, or twice |
| `JTAG_TMS`, `JTAG_TDI`, `JTAG_TDO`, `JTAG_TDO_SETUP` | A wrong level at a rising edge; TDO changes there |
| `JTAG_MISSING_CLOCK`, `JTAG_EXTRA_CLOCK`, `JTAG_TRUNCATED` | Too few clocks, too many, or the trace ends inside one |
| `PS2_IDLE_LEVEL`, `PS2_DRIVES_HIGH`, `PS2_NOT_IDLE`, `PS2_DRIVER` | A line is low at the start; the design drives a 1; it sends too early or against a request; it pulls DATA in a bit of the host |
| `PS2_START`, `PS2_DATA`, `PS2_PARITY`, `PS2_STOP` | A wrong bit of the design |
| `PS2_TIME`, `PS2_DATA_TIME`, `PS2_EXACT` | A half of the clock, or the time from CLK let go or from CLK pulled low by the host to the first clock, is outside the sheet; DATA moves too early, too late, twice or while CLK is low; not the exact time |
| `PS2_INHIBIT_IGNORED`, `PS2_LET_GO`, `PS2_CLOCKS`, `PS2_OUTCOME` | The design goes on although the host stops it, or holds a line; stopped after another number of clocks; stopped or complete against the scenario |
| `PS2_NO_ANSWER`, `PS2_ACK_MISSING`, `PS2_ACK_SHORT`, `PS2_ACK_LONG` | No clock after a request, or none before the host gives up after the 15 ms; the acknowledge is missing, too short or too long |
| `PS2_HOST`, `PS2_HOST_BIT` | The stimulus breaks the sheet, or sends something else than the scenario says |
| `PS2_MISSING`, `PS2_MISSING_CLOCK`, `PS2_EXTRA`, `PS2_TRUNCATED` | Too few frames or clocks, too many, or the trace ends too early |
| `USB_HALF_DRIVEN`, `USB_SE1`, `USB_BOTH_DRIVE`, `USB_REST` | Only one line is driven; both are high; something else drives them; the idle level is driven for too long before a packet |
| `USB_SYNC`, `USB_PID`, `USB_DATA`, `USB_CRC`, `USB_STUFF` | A wrong bit in that part, or a stuffed bit that is missing |
| `USB_BIT_TIME`, `USB_EOP`, `USB_GAP` | An edge off its time; a wrong end of packet; two packets too close |
| `USB_LENGTH`, `USB_MISSING`, `USB_EXTRA`, `USB_TRUNCATED` | A packet too short or too long; too few packets, too many, or the trace ends too early |

## Peers

| `kind` | Pins | Config |
|---|---|---|
| `i2c_target` | `scl`, `sda` | `address`; `registers` (initial bytes), `stretch_cycles`, `nack_byte` |
| `spi_target` | `cs`, `sck`, `miso` | `mode`, `miso` (words); `bits`, `msb_first` |
| `uart_sender` | `data` | `cycles_per_bit`, `bytes`; frame format as in the checker, `baud_offset_percent`, `delay_cycles` |
| `onewire_device` | `dq` | `rom`; `scratchpad`, `converted`, `busy_slots`, `present`, `reset_cycles`, `presence_delay_cycles`, `presence_low_cycles`, `sample_cycles`, `hold_cycles`, `one_high_cycles`, `glitches` |
| `swd_target` | `swclk`, `swdio` | `dpidr`; `answers`, `wrong_parity`, `delay_cycles`, `ap`, `jtag`, `spikes` |
| `dali_gear` | `tx`, `rx` | `te_cycles`, `delay_cycles`; `address`, `answers`, `half_cycles`, `raw`, `pulses`, `wire_delay_cycles`. It also makes the bus |
| `nec_remote` | `ir` | `unit_cycles`, `signals`; `longer_cycles`, `pulses` |
| `mdio_controller` | `mdc`, `mdio` | `dut_phy`, `sequence`; `low_cycles`, `high_cycles`, `hold_cycles`, `setup_cycles`, `delay_cycles`, `phy_delay_cycles`, `glitches` |
| `mil1553_controller` | `rxp`, `rxn`, `txp`, `txn` | `messages` (with `gaps` for a quiet bus inside one); `delay_cycles`, `gap_cycles`, `timeout_cycles`, `rate_ppm`, `offsets` |
| `can_node` | `tx`, `rx` | `loop_delay_cycles`, `ack`, `ack_begin_cycles`, `ack_end_cycles`, `frames`, `join`, `pulses`, `bit_cycles`, `bit_pulses`. It also makes the bus |
| `jtag_chain` | `tck`, `tms`, `tdi`, `tdo` | `devices` (`ir_bits`, `idcode`, `idcode_ir`, `capture_ir`, `user_ir`, `user_bits`, `user_value`), from TDI to TDO; `delay_cycles`, `hold_cycles`, `state`, `spikes` |
| `ps2_host` | `clk`, `data` | `script` of `wait`, `until`, `take`, `stop`, `send`; `data_cycles`, `hold_cycles` |

`devices.py` explains the keys of `onewire_device` to `nec_remote`; `mdio_device.py`, `mil1553_device.py`, `can_device.py`, `jtag_device.py` and `ps2_device.py` those of the others.

Call `await oracle.peers.start(dut, peers)` before reset ends. A peer answers one cycle after the level it saw.
A bit of `ui_in` that no peer owns keeps its level, or becomes 0 if it is still undefined. The call
may come at time 0, and right after the bench wrote to `ui_in`: it waits, without using time, until that has arrived.
Several peers may run at once, but no two may drive the same pin, so an I2C bus takes one target.
