# Modus

**A programmable protocol emulator with compile-time timing checks.**

Modus is a 60 MHz, four-thread processor for the [Jane Street × Tiny Tapeout competition](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/).
The same hardware can echo UART bytes, send a CAN frame and answer a MIL-STD-1553 command.
The host loads each program without resetting the chip. Before a program runs, the assembler checks that it can meet its pin deadlines.

[Run the simulator](https://jwhaan.github.io/Modus/play/) · [Browse programs](#programs) · [Read the write-up](docs/writeup/index.md) · [Check the evidence](#verification) · [Open the 3D viewer](https://gds-viewer.tinytapeout.com/?pdk=ihp-sg13cmos5l&model=https%3A%2F%2Fjwhaan.github.io%2FModus%2Ftinytapeout.oas)

## Try the simulator

1. [Open the simulator](https://jwhaan.github.io/Modus/play/) or [download the offline ZIP](https://jwhaan.github.io/Modus/Modus-offline.zip), extract it and open **`Modus/index.html`**. In a repository clone, open **`site/index.html`**.
2. Select **Load UART, then CAN, then MIL-STD-1553**. Choose **Skip to the end** to jump to the decoded messages. Select one to see the pin transitions and the instruction that ran in each cycle.
3. Under **Change the program**, choose **CAN sender: One instruction too slow**. Find the missed deadline in the assembler output. Load the rejected example in the simulator to see the `LATE` flag.

![Program memory and waveforms as MIL-STD-1553 replaces the CAN sender on thread 2 while UART continues on threads 0 and 1](docs/images/simulator.png)

*UART keeps running while MIL-STD-1553 replaces the CAN sender on thread 2. The highlighted instruction corresponds to the waveform cursor.*

The [simulator](site/README.md) runs a JavaScript port of the [reference model](model/chip.py) with simulated devices. The [hardware tests](#verification) run separately.

## How it works

A fixed rotation gives each thread one slot every four cycles. Even when an SPI transfer stalls, another thread can echo UART bytes [without moving a single UART edge](test/scenarios/w12_uart_while_spi_hangs.yaml).

```mermaid
flowchart LR
  H[Host link] <--> M[Program and data SRAM]
  H <--> Q[Eight FIFOs]
  M <--> C[Four threads]
  Q <--> C
  C -->|Timed actions| P[Pin layer]
  P -->|Samples and history| C
  P <--> IO[Pins]
```

| Resource | Specification |
|---|---|
| Clock | 60 MHz, one instruction per cycle, each thread every 4 cycles |
| Threads | 4, none can delay another |
| Memory | 256 words of program and 256 words of data, 16 bits each |
| Technology | IHP 130 nm, 8x4 tiles |

[Architecture and memory map](spec/architecture.md) · [Pin mapping](#pin-mapping) · [Host registers](docs/info.md)

## Programs

**Eleven protocol programs cover ten protocol families.** CAN has a separate sender and receiver. A twelfth program records pin changes. The table lists each implementation’s limits and its share of the 256-word program memory.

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

## Timing guarantees

The [UART transmit loop](programs/uart.asm#L54-L55) schedules each bit relative to the preceding deadline. With `A = 60` at 60 MHz, the bit period is 1 µs.

```asm
send:   OUT  TX=d, +A
        JMP  OSN, send
```

```mermaid
flowchart LR
  A[Previous deadline] -->|58 cycles| B[Latest permitted OUT start]
  B -->|2 cycles| C[TX register updates]
  C -->|60 cycles| D[Next bit deadline]
```

The diagram marks the **latest** start. An earlier `OUT` waits for its deadline. The guarantee applies to the digital pin register. [Physical output delays](#layout) are a separate measurement.

Two checks establish the timing guarantee.

1. **Hardware, once.** A `SET` or `OUT` that starts at least 2 cycles before its deadline changes the pin
   in exactly that cycle, and the register holds its value between scheduled changes. Proofs without a depth limit cover this for every thread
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

## Verification

The model, the assembler, the proofs and eleven protocol programs are done. The RTL was frozen on 28 December 2026.
[W19](docs/ai-log/2026-12-29-W19.md) fixes a lost NEC frame during a long host read. The [regression scenario](test/scenarios/w19_nec_long_read.yaml) checks the next frame.

```mermaid
flowchart LR
  S[Scenarios] --> R[RTL and synthesized netlist]
  R --> W[Pin waveforms]
  W --> J[Independent protocol checks]
  A[Assembly] --> T[Timing checker]
  T --> R
  F[Formal properties] --> P[RTL proofs]
```

| Evidence | What it covers |
|---|---|
| [Simulation and mutation tests](https://github.com/JWHaan/Modus/actions/runs/52786944884) | 123 scenarios × 6 runs each across Icarus, Verilator and the synthesized netlist. [Waveform judges](oracle/README.md) check the pins. See the [report by protocol and revision](docs/writeup/verification.md) for coverage and failures. |
| [Formal proofs](formal/manifest.yaml) | Hardware properties and their assumptions. See [proof boundaries](docs/writeup/index.md#what-is-not-checked). |
| [Trial netlist comparison](docs/writeup/index.md#the-layout) | 2,502 compared points agreed under the reset and memory assumptions [below](#layout). |
| [Final GDS at c8112b7](https://github.com/JWHaan/Modus/actions/runs/52926801492) | All 10 Tiny Tapeout prechecks passed. The gate-level smoke test confirmed defined outputs after reset. |

The totals exclude 30 scenarios for JTAG, PS/2 and USB because their programs are unfinished.
The [verification write-up](docs/writeup/index.md#what-was-checked-and-how-far) explains what was measured. [How AI was used](docs/writeup/index.md#how-it-was-built) describes the independent test, implementation and review roles.

## Layout

The [final GDS build](https://github.com/JWHaan/Modus/actions/runs/52926801492) for commit [c8112b7](https://github.com/JWHaan/Modus/commit/c8112b743209dc257a1eb381e924adae776f1123) passed on 31 December 2026. Modus uses 8×4 Tiny Tapeout tiles in IHP 130 nm CMOS5L, with separate program and data SRAMs. Static timing met the 60 MHz target at all three corners.

[Final 3D layout](https://gds-viewer.tinytapeout.com/?pdk=ihp-sg13cmos5l&model=https%3A%2F%2Fjwhaan.github.io%2FModus%2Ftinytapeout.oas) · [Timing, artifacts and checksums](docs/writeup/verification.md)

![Trial layout: a wide die with the logic cells in one cluster left of the middle, two memory macros below them at the bottom edge, and no logic in the right part](docs/images/layout.png)

| Item | Final build |
|---|---|
| Area used | 33.1 % |
| Size | 19,770 logic cells (fillers not counted), 2,296 flip-flops |
| Worst setup slack | +2.84 ns at a 16.6 ns clock period (slow corner) |
| Worst hold slack | +0.266 ns (fast corner) |
| Layout against netlist (LVS) | Match, with the memories as black boxes |
| Antenna, slew and capacitance | Clean |
| Magic rule check | 58,587 boxes, all inside the foundry's memory macros; nothing reported outside them |
| Tiny Tapeout precheck, including KLayout | 10/10 checks passed |
| Tiny Tapeout gate-level job | Passed, but it is only a smoke test: outputs are defined after reset |

The build checks the Magic reports against a fixed list of memory-macro findings. The final run found zero new or missing entries.

**Earlier verification.** On 26 December, 24 scenarios passed on the trial netlist in Icarus without wire delays. These tests used project-written cell models. The final netlist matches the archived simulation netlist byte for byte. The [verification report](docs/writeup/verification.md) separates those experiments from the final build.

With the same cell models, Yosys also compared the finished netlist with the source: all 2,298 registers and all
204 bits that leave the logic stay equal, given a reset of at least 4 cycles. 512 of the registers hold FIFO data and have no
reset; both sides start with the same values there. The memories are black boxes in this comparison.

At power-on, the 512 bits of FIFO data are undefined. No program and no host has to initialise them: each
FIFO counts its words, and a word is only used after it was written. That nothing after a reset depends on
their old contents is proved for all time, for core and pin layer, in [formal/twins.sby](formal/twins.sby)
(with [formal/fifo.sby](formal/fifo.sby) for the FIFO itself). The proof leaves out the host link and assumes
that the word of a waiting instruction does not change. The two memories also have undefined
contents at power-on, and here nothing protects a program: it must write a data word before it reads it.

### Physical limits

- **Bidirectional pins.** On the 26 December netlist, [324 of 327 wire-delay runs](docs/writeup/verification.md#what-the-wire-delay-runs-show) passed across 109 scenarios and three corners. The [same scenario](test/scenarios/w7_all_uio.yaml) in each corner showed [a low pulse of up to 39 ps](docs/writeup/index.md#the-layout) when switching between release and driving high. The effect on external receivers remains unknown.
- IR drop is done only for the typical corner, and only one RC corner is used.
- There is no FPGA run and no silicon.

## Reproduce the checks

Use a full Git clone on Apple silicon macOS or x86-64 Linux with Python 3.11, Rust and an authenticated GitHub CLI. The checker reads commit history to identify completed packages and GitHub Actions results for the current commit. Run it on a clean checkout of `main`.

```bash
git clone https://github.com/JWHaan/Modus.git
cd Modus
scripts/setup.sh
./modus goals
```

To build a UART image and its timing certificate, write both files outside the checkout so it stays clean.

```bash
out=$(mktemp -d)
cargo run --release --target-dir "$out/target" --manifest-path tools/asm/Cargo.toml -- build programs/uart.asm -o "$out/uart.hex" --cert "$out/uart.cert.json"
```

`./modus gate --design` runs the checks for completed packages. `./modus calibrate` checks whether the gates catch deliberately planted bugs. See the [simulator test commands](site/README.md#rebuild-and-verify) for the separate browser suite.

## Where things are

| Path | Contents |
|---|---|
| [site/](site/README.md) | Offline simulator and browser tests |
| [docs/writeup/](docs/writeup/index.md) | Why it is built this way, and the evidence |
| [spec/](spec/architecture.md) | Architecture and instruction set. They decide when anything disagrees |
| `src/` | The chip |
| `model/`, `tools/asm/` | Model in Python, assembler and timing checker in Rust |
| `test/`, [oracle/](oracle/README.md), `formal/` | Tests, judges that see only the waveforms, proofs |
| [factory/](factory/README.md) | The AI agents that wrote most of this, and the gates that judge them |
| [docs/ai-log/](docs/ai-log/) | Every finished run of the factory, also the failed ones, and a report of each accepted run |

[HANDOFF.md](HANDOFF.md) records the original design brief. Use the [specification](spec/architecture.md) for current behavior and the [write-up](docs/writeup/index.md) for results and limits.

## Licence

[Apache-2.0](LICENSE) · [Third-party sources and notices](THIRD_PARTY.md). The build setup comes from the
[Tiny Tapeout IHP template](https://github.com/TinyTapeout/ttihp-verilog-template).
