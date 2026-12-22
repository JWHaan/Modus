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
| `check.py` | Shared by the checkers: configuration parsing, undefined levels, glitches, contention |
| `uart.py`, `spi.py`, `i2c.py`, `quiet.py` | One checker each |
| `judge.py`, `__main__.py` | Scenario to findings; command line |
| `peers.py` | cocotb bus partners that stimulate the design. They never judge |
| `wavegen.py` | Reference waveforms, clean or with a named defect. Shares no code with the checkers |

## Rules

- Each check reports the **first cause** and stops there. Independent faults (undefined level, glitch,
  contention) are reported as well, one per pin.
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
  cycle may round either way. A gap between frames is legal. The line must be high when reset ends.
- SPI: SCK edges are exact from the first to the last edge of a CS frame, without pauses between words.
  MOSI moves only on the shifting edge; it is free before the first and after the last sampling edge.
  MISO needs setup and hold only (default 1 cycle each). An undriven pad is pulled to 1, so SCK of
  modes 0 and 1 needs `settle_cycles` if the design drives it only some time after reset. `mosi` or `miso` may be left out of `pins`;
  frames then leave it out too.
- I2C: 7-bit addresses. `speed` is required. Minimum times of UM10204, rounded up to cycles, including the
  SCL period (100 or 400 kHz). Low and high times at their minimum together are faster than that. Low
  times have no upper limit, so clock stretching is legal.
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
- An expectation that is empty, or a key that is unknown, cannot be judged (exit code 2).

## Finding codes

| Code | Meaning |
|---|---|
| `ORACLE_ERROR` | The waveform or the scenario could not be judged (exit code 2) |
| `PIN_UNDEFINED` | `x` or `z` after reset, on the pin or on its output enable |
| `PIN_GLITCH` | More than one change in a cycle, or a change later than `output_delay_ns` after the clock edge |
| `PIN_CONTENTION` | Design and peer drive different levels |
| `PIN_NOT_SETTLED`, `PIN_SETTLES_TWICE` | Not idle after `settle_cycles`; an idle pin moves before all are idle |
| `QUIET_CHANGED`, `QUIET_LEVEL` | A quiet pin changed, or is quiet at the wrong level |
| `UART_IDLE_LEVEL` | Line low when reset ends |
| `UART_BIT_TIMING` | An edge is not on a bit boundary |
| `UART_SHORT_PULSE` | Pulse shorter than half a bit |
| `UART_DATA`, `UART_PARITY` | Wrong value, wrong parity bit |
| `UART_STOP_MISSING`, `UART_STOP_SHORT` | Stop bit is 0, or the next frame starts too early |
| `UART_MISSING_DATA`, `UART_EXTRA_DATA`, `UART_TRUNCATED` | Too few frames, too many, trace ends inside one |
| `SPI_CS_ACTIVE_AT_START`, `SPI_IDLE_LEVEL` | CS low, or SCK not at CPOL, when reset ends |
| `SPI_CLOCK_WHILE_DESELECTED` | SCK leaves its idle level while CS is high |
| `SPI_CS_TIMING` | First or last SCK edge too close to a CS edge |
| `SPI_HALF_PERIOD`, `SPI_BIT_COUNT` | SCK edge off its time; wrong number of SCK edges in a frame |
| `SPI_DATA_EDGE` | MOSI changes away from the shifting edge |
| `SPI_SETUP`, `SPI_HOLD` | Data changes too close to the sampling edge |
| `SPI_MOSI_DATA`, `SPI_MISO_DATA` | Wrong word |
| `SPI_MISSING_FRAME`, `SPI_EXTRA_FRAME`, `SPI_TRUNCATED` | Too few frames, too many, trace ends inside one |
| `I2C_BUS_NOT_IDLE`, `I2C_CLOCK_WHILE_IDLE` | A line is low when reset ends; SCL falls without a START |
| `I2C_DATA_WHILE_SCL_HIGH` | SDA changes while SCL is high and it is no legal START or STOP |
| `I2C_DRIVES_HIGH` | The design drives a 1 instead of releasing the line |
| `I2C_THD_STA`, `I2C_TLOW`, `I2C_THIGH`, `I2C_TSU_STA`, `I2C_TSU_DAT`, `I2C_TSU_STO`, `I2C_TBUF`, `I2C_CLOCK_RATE` | Shorter than the specified minimum |
| `I2C_EXACT_LOW`, `I2C_EXACT_HIGH`, `I2C_EXACT_DATA`, `I2C_EXACT_START_HOLD`, `I2C_EXACT_START_SETUP`, `I2C_EXACT_STOP_SETUP`, `I2C_EXACT_IDLE` | With `exact`: a change of the controller is off its time, or should not exist |
| `I2C_EXACT_DRIVER` | With `exact`: the wrong side makes a change or pulls SDA in a bit |
| `I2C_ADDRESS`, `I2C_DATA`, `I2C_ACK`, `I2C_END` | Wrong address or direction, data, acknowledge, or STOP and restart swapped |
| `I2C_MISSING_BYTE`, `I2C_EXTRA_BYTE` | Transfer too short or too long |
| `I2C_MISSING_STOP`, `I2C_TRUNCATED` | Trace ends after the last byte without STOP, or inside a transfer |
| `I2C_MISSING_TRANSFER`, `I2C_EXTRA_TRANSFER` | Too few or too many transfers |

## Peers

| `kind` | Pins | Config |
|---|---|---|
| `i2c_target` | `scl`, `sda` | `address`; `registers` (initial bytes), `stretch_cycles`, `nack_byte` |
| `spi_target` | `cs`, `sck`, `miso` | `mode`, `miso` (words); `bits`, `msb_first` |
| `uart_sender` | `data` | `cycles_per_bit`, `bytes`; frame format as in the checker, `baud_offset_percent`, `delay_cycles` |

Call `await oracle.peers.start(dut, peers)` before reset ends. A peer answers one cycle after the level it saw.
Several peers may run at once, but no two may drive the same pin, so an I2C bus takes one target.
