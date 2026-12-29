# Modus

**A chip whose protocols are programs, with exact timing that is checked before a program runs.**

Modus is an open-source protocol emulator for the
[Jane Street x Tiny Tapeout competition](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/).
Four small threads read pins, drive pins and hit exact clock cycles. UART, SPI and I2C are loaded into
the chip, not built into it: no block of the hardware knows a protocol.

A program names the cycle in which a pin must change, and the instruction waits for that cycle by itself:

```asm
send:   OUT  TX=d, +A        ; put the next data bit on the pin exactly A cycles after the last event
        JMP  OSN, send       ; loop while bits are left
```

The bit time is A cycles, whatever else is in the loop and whatever the other threads do. The assembler
refuses a program if it cannot show that every such instruction, on every path, starts in time.

**Status, 29 December 2026.** The RTL is frozen since 28 December. The model, the assembler, the proofs and eleven
protocol programs are done; a twelfth program, a pin recorder, is a tool. [W19](docs/ai-log/2026-12-29-W19.md) fixes a lost NEC frame during a long host read. Trial layout 5 meets 60 MHz (72.7 MHz in the slow corner) and passes Tiny Tapeout's precheck. Its
netlist equals the source in all 2,502 compared points (2,298 registers, 204 bits to pins or memories),
given a reset of at least 4 cycles. It is a trial layout, not the final one. The [build of ef97f1c](https://github.com/JWHaan/Modus/actions/runs/52463752528) passed precheck, GDS checks and the gate-level test. There is no FPGA run and no silicon.

| | |
|---|---|
| Clock | 60 MHz, one instruction per cycle, each thread every 4 cycles |
| Threads | 4, none can delay another |
| Memory | 256 words of program and 256 words of data, 16 bits each |
| Technology | IHP 130 nm, 8x4 tiles |

## Try it

You need macOS on Apple silicon or Linux on x86-64, Python 3.11 and Rust. The first command installs the
pinned tools inside this folder.

```bash
scripts/setup.sh
```

```bash
./modus goals
```

The second command checks the five deliverables of the competition and says which are open. GitHub checks require a login. The [NEC regression](test/scenarios/w19_nec_long_read.yaml) counts toward the programs goal.

To assemble a program and get its timing certificate:

```bash
cargo run --release --manifest-path tools/asm/Cargo.toml -- build programs/uart.asm -o uart.hex --cert uart.cert.json
```

`./modus gate --design` runs every gate of the finished packages on the chip. `./modus calibrate` shows
that the gates still catch planted bugs.

## Instruction set

37 instructions of 16 bits. All take one slot of 4 cycles, taken branches included. Only `SET`, `OUT` and
`WAIT` can take longer, because they wait for a point in time.

| Group | Instructions |
|---|---|
| Change pins in an exact cycle | `SET`, `OUT` |
| Find the exact cycle of a level or an edge | `WAIT` |
| Move the time base | `NOW`, `ADV` |
| Shift bits | `IN`, `BIT`, `PULL`, `PUSH` |
| Compute | `LDI`, `LDIH`, `ADDI`, `CMPI`, `ANDI`, `TSTI`, `MOV`, `ADD`, `SUB`, `AND`, `OR`, `XOR`, `SHL`, `SHR`, `CRC`, `SWAP`, `CMP`, `LTU` |
| Data and set-up | `LD`, `ST`, `GET`, `PUT`, `CFG` |
| Flow | `JMP`, `DJNZ`, `JAL`, `JR`, `HALT` |

New here? [docs/writeup/guide.md](docs/writeup/guide.md) goes from an idea to a first checked program. The full reference is [spec/isa.md](spec/isa.md), the encodings are in [docs/isa-table.md](docs/isa-table.md).

| Program | What it does | Words |
|---|---|---|
| [uart.asm](programs/uart.asm) | Echo, 8N1, 115,200 baud to 1 Mbaud. Drops a byte with a wrong stop bit, and one that comes while 6 wait, without telling the host | 85 |
| [spi.asm](programs/spi.asm) | Controller, modes 0 to 3, full duplex, up to 3.75 MHz. Sends one to four words of the host, then the words that came in meanwhile | 161 |
| [i2c.asm](programs/i2c.asm) | Controller at 100 and 400 kHz with ACK, NACK and clock stretching | 72 |
| [recorder.asm](programs/recorder.asm) | A tool, not a protocol: writes down when `uio[2]` and `uio[3]` change, up to about 115 changes each, at least 17 cycles (283 ns) apart. [decode.py](tools/recorder/decode.py) reads the result. Faster changes can be lost [without a warning](docs/writeup/index.md#limits) | 21 |
| [onewire.asm](programs/onewire.asm) | 1-Wire host at standard speed, with presence pulse and CRC | 95 |
| [swd.asm](programs/swd.asm) | Serial Wire Debug host: reads and writes, parity, WAIT and FAULT | 143 |
| [dali.asm](programs/dali.asm) | DALI control device: sends a forward frame, reports the answer | 126 |
| [nec.asm](programs/nec.asm) | NEC infrared receiver: frames, repeat codes, wrong lengths | 109 |
| [mdio.asm](programs/mdio.asm) | MDIO target, clause 22, one PHY address, MDC up to 2.5 MHz | 77 |
| [mil1553.asm](programs/mil1553.asm) | MIL-STD-1553 remote terminal, without mode commands and status flags | 157 |
| [can_send.asm](programs/can_send.asm) | CAN 2.0A sender, 500 kbit/s, with arbitration, stuff bits and CRC. Does not send again by itself | 113 |
| [can_receive.asm](programs/can_receive.asm) | CAN 2.0A receiver, 500 kbit/s: checks stuff bits and CRC, acknowledges | 124 |

The last eight were written without access to the RTL, the model or the trial programs. `nec.asm` was repaired
later, in W19, after a simulation had shown a lost frame. That does not
make them blind in every sense: for MDIO, MIL-STD-1553 and CAN, feasibility trials came first and shaped the contracts. [How, and how they were checked](docs/writeup/index.md#protocols-that-came-after-the-chip).
1-Wire, SWD, DALI and NEC need a host clock that rests at 0: [limits](docs/writeup/index.md#limits).

Try the [UART and 1-Wire comparison](docs/writeup/guide.md#does-another-program-change-the-uart-echo) to see how a second protocol affects UART timing.

## Timing guarantees

The guarantee has two halves:

1. **Hardware, once.** A `SET` or `OUT` that starts at least 2 cycles before its deadline changes the pin
   in exactly that cycle, and a pin changes at no other time. Proofs without a depth limit cover this for every thread
   and pin: [formal/](formal/manifest.yaml).
2. **Program, every time.** The assembler follows all paths of a program and refuses it if an instruction could
   start too late. Otherwise it writes a certificate with the spare cycles of each event, such as
   [uart.cert.json](programs/uart.cert.json).

Together: if the assembler accepts a program, each pin register changes in the named cycle, for all input
data and any programs in the other threads. This needs what the loader must ensure: the certified words are loaded and stay
unchanged, the thread starts at its certified entry, the host does not stop it, and it got its pins. An
input that is not synchronous to the clock may be seen one cycle later. If an event is late in spite of
all this, a sticky flag tells the host.

The assembler may refuse a program that would have been in time. It does not accept one on a guess. Its method has a
machine-checked proof; its own code does not: [what is outside the proof](docs/writeup/index.md#what-is-not-checked).

## Pin mapping

| Pins | Use |
|---|---|
| `ui[4]`, `ui[5]`, `ui[6]`, `uo[5]` | Host link: select, clock, data in, data out. It loads programs and is not an emulated protocol |
| `ui[0]` to `ui[3]`, `ui[7]` | Inputs for programs |
| `uo[0]` to `uo[4]`, `uo[6]`, `uo[7]` | Outputs for programs |
| `uio[0]` to `uio[7]` | Both directions, also open drain |

What the programs use:

| Program | Pins |
|---|---|
| UART | receives on `ui[3]`, sends on `uo[4]` |
| SPI | CS, MOSI, MISO, SCK on `uio[0]` to `uio[3]` |
| I2C | SCL on `uio[2]`, SDA on `uio[3]`, each with a pull-up on the board |
| 1-Wire | DQ on `uio[4]`, with a pull-up on the board |
| SWD | SWCLK on `uio[5]`, SWDIO on `uio[6]` |
| DALI | sends on `uo[6]`, receives on `ui[7]` |
| NEC | receives on `ui[2]`, from an infrared receiver module |
| MDIO | MDC on `ui[2]`, MDIO on `uio[6]` |
| MIL-STD-1553 | receives on `ui[2]` and `ui[7]`, sends on `uo[6]` and `uo[7]`. `uio[7]` is a scratch pin: connect nothing to it |
| CAN, sender and receiver | TX on `uo[6]`, RX on `ui[7]`. `uio[7]` is a scratch pin: connect nothing to it |

These are logic levels. DALI, MIL-STD-1553 and CAN also need their bus interface or transceiver on the board.

[docs/info.md](docs/info.md) has the registers of the host link and how to load a program.

UART and SPI run at the same time in [this scenario](test/scenarios/w12_uart_and_spi.yaml), and every edge that the
two protocols judge is in its exact cycle. In [another one](test/scenarios/w12_uart_while_spi_hangs.yaml) SPI hangs in its first frame, and no
edge of the UART moves. For this, `spi.asm` is moved to another thread and to other words of program and data
memory: [how](test/programs/README.md). UART and I2C are tested
in the same way ([scenario](test/scenarios/w12_uart_and_i2c.yaml)). UART, SPI and I2C together do not fit, they have 318 words.
Each of the last eight programs in the list has a scenario beside the UART. They all use thread 2 and the words from 85 on, so only one of them can be loaded at a time as it is.

## Layout

8x4 Tiny Tapeout tiles in IHP 130 nm, with two SRAM macros for program and data. These results are from
trial layout 5 of 26 December 2026. GitHub Actions built it on a trial branch, and all jobs were green.
**It is a trial, not the final layout.**

![Trial layout: a wide die with the logic cells in one cluster left of the middle, two memory macros below them at the bottom edge, and no logic in the right part](docs/images/layout.png)

| Item | Result of the trial |
|---|---|
| Area used | 33.1 % |
| Size | 19,770 logic cells (fillers not counted), 2,296 flip-flops |
| Speed, slow corner | 72.7 MHz for a target of 60 MHz (setup slack +2.84 ns at a period of 16.6 ns) |
| Smallest hold slack | 0.27 ns, in the fast corner |
| Layout against netlist (LVS) | Match, with the memories as black boxes |
| Antenna, slew and capacitance | Clean |
| Magic rule check | 58,587 boxes, all inside the foundry's memory macros; nothing reported outside them |
| Tiny Tapeout precheck, with the full KLayout rule check | Passed |
| Tiny Tapeout gate-level job | Passed, but it is only a smoke test: outputs are defined after reset |

The build compares the Magic boxes with a fixed list, and any other box fails it. After the build, the 24
test scenarios of that day (UART, SPI, I2C, UART with SPI and with I2C at once, host link, all threads and pins) ran on the finished netlist in Icarus on a
Mac and passed the same judges as the RTL. No delays were simulated, and the project wrote the cell models
from the cells' names; they are not the foundry's. The other eight protocol programs and the recorder came later and
have not run on the netlist of any layout. The logs of these runs are not in this repository.

With the same cell models, Yosys also compared the finished netlist with the source: all 2,298 registers and all
204 bits that leave the logic stay equal, given a reset of at least 4 cycles. 512 of the registers hold FIFO data and have no
reset; both sides start with the same values there. The memories are black boxes in this comparison.

At power-on, the 512 bits of FIFO data are undefined. No program and no host has to initialise them: each
FIFO counts its words, and a word is only used after it was written. That nothing after a reset depends on
their old contents is proved for all time, for core and pin layer, in [formal/twins.sby](formal/twins.sby)
(with [formal/fifo.sby](formal/fifo.sby) for the FIFO itself). The proof leaves out the host link and assumes
that the word of a waiting instruction does not change. The two memories also have undefined
contents at power-on, and here nothing protects a program: it must write a data word before it reads it.

Still open:

- The final layout. The [build of ef97f1c](https://github.com/JWHaan/Modus/actions/runs/52463752528) passed the precheck, but the last build has to follow the last change. On the netlist of the build of 26 December, with the wire
  delays of the layout, 69 of 72 runs passed; the other three show [a pulse of up to 39 ps](docs/writeup/index.md#the-layout).
- IR drop is done only for the typical corner, and only one RC corner is used.
- There is no FPGA run and no silicon.

## Where things are

| Path | Contents |
|---|---|
| [docs/writeup/](docs/writeup/index.md) | Why it is built this way, and the evidence |
| [spec/](spec/architecture.md) | Architecture and instruction set. They decide when anything disagrees |
| `src/` | The chip |
| `model/`, `tools/asm/` | Model in Python, assembler and timing checker in Rust |
| `test/`, [oracle/](oracle/README.md), `formal/` | Tests, judges that see only the waveforms, proofs |
| [factory/](factory/README.md) | The AI agents that wrote most of this, and the gates that judge them |
| [docs/ai-log/](docs/ai-log/) | Every finished run of the factory, also the failed ones, and a report of each accepted run |

## Licence

Apache-2.0. The build setup comes from the
[Tiny Tapeout IHP template](https://github.com/TinyTapeout/ttihp-verilog-template).
