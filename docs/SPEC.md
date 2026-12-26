# Modus architecture specification

Status: draft 4, accepted by Han on 23 December 2026 as the basis for W1. Gate G1 was accepted on 23 December 2026.
`spec/` was made from this draft and decides; this file stays as a record. [ISA.md](ISA.md) defines the instructions and the timing proof.

"Must" states a requirement. Where this file and the RTL or the model differ, this file decides. Where this file and ISA.md differ, stop and ask.
These two files are the source of `spec/`. Once W1 has landed, `spec/` decides, and a difference between it and these files is a reason to stop and ask.

| | |
|---|---|
| Process | IHP 130 nm CMOS5L, Tiny Tapeout, 8x4 tiles |
| Clock | One clock, 60 MHz (16.67 ns). Every register uses its rising edge |
| Processor | 4 threads, one 16-bit instruction per clock, no stalls, no branch penalty |
| Program memory | 256 words of 16 bits, shared by the threads (one SRAM macro) |
| Data memory | 256 words of 16 bits, shared (one SRAM macro) |
| Pins for programs | 8 inputs, 7 outputs, 8 bidirectional |
| Size | about 8,800 cells estimated, 16,200 allowed by this budget, 30,530 allowed by the factory |

## 1. The idea

An ordinary processor changes a pin when the instruction happens to run. Here a program states **the cycle in which the pin must
change**, and the instruction waits for that cycle by itself. This splits the question "is the timing exact?" into two parts:

1. **Hardware, proved once.** An instruction that starts at least 2 cycles before its deadline changes the pin in exactly that cycle.
2. **Program, proved by the assembler for every program.** Every timed instruction on every path starts at least that early.

Together they give a guarantee for any program, including programs for protocols that nobody knew when the chip was made. No block of
the chip knows a protocol. Prior art exists for parts of this: timed ports in XMOS chips, deadline instructions in the PRET research
processors, programmable pin engines in the RP2040. The claim was to be the combination with an automatic proof for whole
programs. The literature search showed that the combination is not new; [prior-art.md](writeup/prior-art.md) says what may be claimed.

## 2. Structure

```mermaid
flowchart LR
  H[Host link] <--> PM[Program memory] & DM[Data memory] & Q[8 FIFOs]
  PM --> C[Core: 4 threads]
  DM <--> C
  Q <--> C
  C -- timed actions --> P[Pin layer]
  P -- history, snapshots --> C
  P <--> IO[Pins]
```

| Module | File | Contents |
|---|---|---|
| `tt_um_jwhaan_modus` | `src/project.v` | Connections, reset synchroniser, SRAM macros |
| `modus_core` | `src/core.v` | Fetch, decode, registers, arithmetic, shift registers, deadline logic |
| `modus_pins` | `src/pins.v` | Synchronisers, history, snapshots, pending actions, pin registers, pin owners |
| `modus_fifo` | `src/fifo.v` | One FIFO, 4 words of 16 bits; used 8 times |
| `modus_host` | `src/host.v` | Host link and its registers |

## 3. Time

- **Cycle** *n* is the interval from the *n*-th rising edge of `clk` to the next. A register "has value v in cycle *n*" if it holds v during that
  interval. An output pin changes in cycle *n* if its register does. This is also how the oracle counts.
- `rst_n` is asserted at any time and released through two registers. If *m* is the first cycle at whose end `rst_n` is 1 at the pin, **cycle 0** is the cycle *m* + 2. It is the
  first cycle in which the internal reset is inactive.
- `T` is a 16-bit counter: T = *n* mod 65,536 in cycle *n*.
- Thread θ executes in cycles *n* with *n* mod 4 = θ, its **slots**. This is fixed, also for threads that are stopped.

## 4. Core

### 4.1 Pipeline

An instruction with its execute cycle in *x* passes four stages. A thread has one instruction in flight, so no stage ever
depends on an unfinished instruction. That is why there are no hazards, no forwarding and no branch penalty.

| Cycle | Stage | Work |
|---|---|---|
| *x* - 3 | Fetch | The program counter is the address of the SRAM |
| *x* - 2 | Memory | The SRAM reads. Its output is registered before anything uses it: about 5 ns at the slow corner |
| *x* - 1 | Decode | Decode, read two registers, compute D + step, register the results |
| *x* | Execute | All effects of ISA.md, in slot *x*. Results are visible to the thread's next instruction |

- An instruction that waits repeats its execute stage every 4 cycles. One bit per thread tells the first time (slot σ) from the others.
- `LD` and `ST` give the address to the data SRAM in cycle *x*. It reads in *x* + 1, and the result enters the register at the end of *x* + 2,
  before the next instruction reads its operands in *x* + 3.
- Execute has one 16-bit subtractor for D' - T, one for the limit of `WAIT`, one for its result T - age, and one arithmetic unit.
- The registers have two write ports: one for execute, one for load results. In a given cycle they always belong to different threads.

### 4.2 Shift registers and FIFOs

ISA.md section 4.4 is the full definition. Summary:

| Feature | Definition |
|---|---|
| Width | 16 bits, threshold 1 to 16 bits for each direction |
| Direction | LSB or MSB first, chosen for each direction. Data is always right-aligned |
| Auto-pull | An empty `OSR` loads the next word when a bit is needed. No extra time |
| Auto-push | A full `ISR` goes to the FIFO with its last bit. No extra time |
| FIFOs | `TX` and `RX` for each thread, 4 words of 16 bits |
| Empty or full | Never waits. The fault flag `UNDER` or `OVER` is set and the timing stays exact |

A FIFO word written at the end of cycle *n* is visible from cycle *n* + 1. A FIFO may be written and read in the same cycle. Writing a
full FIFO loses the new word, even if a word is read in the same cycle.

### 4.3 Isolation

What a thread does cannot change the timing of another. Slots are fixed, each thread has its own registers, FIFOs and pins, and both
memories serve a thread in its own slot only. Three things are shared on purpose: the data memory, a pin that one thread drives and another reads, and the
pins themselves. The first thread to claim an output pin keeps it. The assembler must refuse a file in which two threads claim the same pin.

## 5. Pin layer

### 5.1 Primitives

| Primitive | How a program uses it |
|---|---|
| Drive 0 or 1, release, toggle | `SET lane=0/1/z/t`, in exactly the cycle D |
| Data push-pull, inverted or open-drain | `OUT lane=d/n/o` |
| Direction | Part of the same action: value and output enable change at the same clock edge |
| Several pins at once | Up to 4 lanes in one instruction, in the same cycle |
| Sample | Every timed instruction takes a snapshot of 4 input lanes in cycle D |
| Edge or level | `WAIT`, exact to the cycle, with a time limit |
| Delay | Steps `+A`, `+B`, `+C` and `ADV`; the hardware counts down to the deadline |
| **Pull-up or pull-down** | **Not available.** Tiny Tapeout pads give a design no control over pulls. A released pin needs a resistor on the board |

### 5.2 Outputs

- An instruction that ends in slot ε gives the pin layer an action and a delay δ = D' - ε - 2, 0 to 3. The pin registers change at the
  end of cycle ε + 1 + δ, so the new value is there in cycle D'. A late instruction uses δ = 0.
- Each thread has one pending action. The next one arrives at the end of cycle ε + 4 at the earliest, when the last possible action
  (δ = 3) leaves. So the register can never be overwritten too early, and there is no queue that could be full.
- A pin register changes only through an action of its owner, a stop of its owner, or reset. There is no logic between it and the pad, so a pin changes at most once per cycle.
- On a `uio` pin, a release (`z`, or `o` with a 1) turns only the output enable off; the value register keeps its value. On a `uo` pin it drives 1. A line that is only ever driven to 0 therefore
  keeps the value 0 all the time, and switching between "0" and "released" can never drive a 1.
- **At rest**, `uo` pins are 1 and `uio` pins are released with value 0. This holds in reset and for pins without an owner. It is the idle level of most lines, and a chip
  that is still being loaded does not send a false start.

### 5.3 Inputs

- All 16 inputs (`ui[7:0]`, `uio[7:0]`) pass two synchroniser registers at all times. No other logic reads a pin.
- In cycle *c* the pin layer knows the levels of the cycles up to *c* - 2. It keeps 13 of them per pin, *c* - 14 to *c* - 2.
- `WAIT` looks at cycles *c* - 13 to *c* - 2 in its first slot and at *c* - 5 to *c* - 2 in each later one. It ignores cycles before D' only until D' ≤ *c* - 2 has been
  true once. After that every new cycle counts, so a wait may last longer than the 16-bit counter.
- The limit of `WAIT` is found by equality: the wait ends at the first cycle *t* that counts and has (*t* - D') mod 65,536 = lim. An ordering test would fail for limits near 65,535.
- The snapshot of an event in cycle D' is known at the end of cycle D' + 2 ≤ ε + 7. It becomes visible in cycle ε + 8, always, so that the result never
  depends on D' mod 4.

**Snapshot hardware.** Two snapshots of one thread can be under way at once, so the pending action cannot hold this information. A delay line of 7 stages, shared by all threads because only one instruction ends per
cycle, carries δ for `SET` and `OUT`. In cycle ε + 7 the levels of cycle D' are 2 to 5 cycles old; they are chosen from the history and written to `S`. For a `WAIT` they are chosen in cycle ε, or one cycle later at an
age one higher, and travel in the same delay line. `CFG INn` reaches the lane mapping at the end of cycle *x* + 3. So a snapshot always uses the mapping of slot ε, and the next instruction already uses the new one.

**What "exact" means for inputs.** An event on a pin that is synchronous to `clk` gets its exact cycle. For any other event the recorded cycle is the true one or the next.
Metastability is made unlikely by the two registers, not impossible. In silicon a pin that the chip drives itself is seen after the
delay of the pads, estimated by the organisers at 10 ns for the round trip, plus the rise time of the line. A program must not rely on seeing its own output in the same cycle.

### 5.4 Pin owners

Each output pin has at most one owner, set by `CFG OUTn` and ended by a stop of the thread. An action on a pin that the thread does not own has no effect. `uo[5]` belongs to the host link for ever.

## 6. Pins

| Pin | Use | Pin | Use |
|---|---|---|---|
| `ui[0..3]`, `ui[7]` | free inputs | `uo[0..4]`, `uo[6..7]` | free outputs |
| `ui[4]` | host link `HCS_N` | `uo[5]` | host link `HMISO` |
| `ui[5]` | host link `HSCK` | `uio[0..7]` | free, bidirectional |
| `ui[6]` | host link `HMOSI` | `clk`, `rst_n`, `ena` | as in Tiny Tapeout; `ena` is ignored |

Threads may read the host pins, but not drive `uo[5]`. The reference programs use the Tiny Tapeout conventions: UART receive `ui[3]`, transmit `uo[4]`;
SPI CS, MOSI, MISO, SCK on `uio[0..3]`; I2C SCL `uio[2]`, SDA `uio[3]`. This is the choice of the programs. Any lane can use any free pin.

## 7. Host link

A fixed serial port loads programs and moves data. It is not one of the emulated protocols, and the write-up must say so.

**Signals.** `HCS_N` frames a transfer. `HMOSI` is sampled at the rising edge of `HSCK`, `HMISO` changes after the falling edge, `HSCK` rests at 0, and bits go MSB
first. `HSCK` must be high and low for at least 8 cycles of `clk` each (3.75 MHz at most). `HCS_N` must fall at least 8 cycles before the first rising edge, rise at
least 8 cycles after the last falling edge, and stay high for at least 8 cycles. `HMISO` is 1 while `HCS_N` is high and during command and dummy bits.

**Frame.** A command byte, then words of 16 bits: bit 7 is 1 for read and 0 for write; bits 6 to 0 are the register. All words of a frame go to the same register.

- Write: each word takes effect once, after its 16th rising edge. An incomplete word has no effect.
- Read: each word is preceded by 8 dummy bits. The read happens once, after the first rising edge of the dummy bits.

**Exact times.** Let *n* be the first cycle in which the pin has its new level (section 3).

| Event at the pin | Effect |
|---|---|
| Falling edge of `HSCK` in *n* | `HMISO` changes in cycle *n* + 4 |
| Rising edge of `HCS_N` in *n* | `HMISO` is 1 from cycle *n* + 4 on |
| 16th rising edge of a written word in *n* | The register, or the word in `TX`, has its new value from cycle *n* + 4 |
| The same, for a `RUN` bit from 0 to 1 | The first slot of the thread is its first slot in or after cycle *n* + 7 |
| The same, for a `RUN` bit from 1 to 0 | The thread executes nothing from cycle *n* + 4 on. From *n* + 5 its pins are at rest and without owner, and all its state has the start values |
| First rising edge of the dummy bits in *n* | A register is read, and a word is taken from `RX`, in cycle *n* + 4 |
| An access to the program memory | In cycle *n* + 4 it is refused if all four threads run and none of them is halted. Otherwise it is done in the first cycle from *n* + 4 on that is a fetch cycle of a stopped or halted thread |
| An access to the data memory | Done in the first cycle from *n* + 4 to *n* + 35 in which no `LD` or `ST` uses it. If there is none, it is refused in cycle *n* + 35 |
| A refusal in cycle *k* | `HERR[0]` is 1 from cycle *k* + 1 on |
| No pin: a thread halts in slot *x* | Its fetch cycles are free from cycle *x* + 1 on |

| Address | Name | Access | Contents |
|---|---|---|---|
| `0x00` | `ID` | R | `0x4d01` |
| `0x01` | `RUN` | R/W | `[3:0]` one bit per thread. Reset: 0 |
| `0x02` | `HERR` | R, W1C | `[0]` memory access refused; `[1]` word for a full `TX` lost; `[2]` read of an empty `RX`; `[3]` unknown address |
| `0x04`, `0x05` | `PPTR`, `PDATA` | R/W | Program memory: address `[7:0]`, and the word there. Each `PDATA` access adds 1 to `PPTR`, modulo 256 |
| `0x06`, `0x07` | `DPTR`, `DDATA` | R/W | Data memory, in the same way |
| `0x10` + θ | `STAT` | R, W1C | `[0]` LATE, `[1]` ILL, `[2]` UNDER, `[3]` OVER, `[4]` PIN (these five W1C); `[5]` halted; `[6]` the `RUN` bit, which stays 1 when halted; `[9:7]` words in `TX`; `[12:10]` words in `RX` |
| `0x14` + θ | `ENTRY` | R/W | `[7:0]` address of the first instruction. Reset: 0 |
| `0x18` + θ | `TX` | W | Adds a word to `TX` |
| `0x1c` + θ | `RX` | R | Removes a word from `RX`; 0 if it is empty |

Unnamed bits read as 0 and are ignored when written. W1C: writing a 1 clears the bit; if the chip sets it in the same cycle, it stays set. Reading `TX` or writing `RX`, `ID` or an address that is not
listed sets `HERR[3]` and does nothing else; the read returns 0.

**Starting and stopping.** Setting a `RUN` bit from 0 to 1 starts the thread at `ENTRY` with the start values of ISA.md section 2. Its `TX` may be filled before.
Clearing the bit stops the thread, also in the middle of a wait: a pending action, snapshots under way, the result of an `LD` and a `CFG INn` that is not yet in force are dropped, also if they would arrive on the same clock edge; both FIFOs become empty, the faults and all lane mappings return to their start
values, and its pins are released. A thread that executed `HALT` or an illegal word is *halted*: it keeps its pins and faults until it is stopped.

**Simultaneous events.** If the host and a thread use a FIFO in the same cycle, both see the state at the beginning of the cycle, and both take effect, except that a write to a full FIFO is lost.

**Memory access.** The program SRAM has one port. The host uses the fetch cycles of a thread that is stopped or halted. If all four threads run, the access is refused and
`HERR[0]` is set. So a new program can be loaded and started while up to three other threads keep running, without a reset and without disturbing them. The data
SRAM serves the host in any cycle that no `LD` or `ST` uses. If there is none within 32 cycles, the access is refused in the same way. A refused read returns 0, and the pointer does not move.

**Loading a program:** stop the thread; write `base` from the certificate to `PPTR`, then all words to `PDATA`; read them back; write `ENTRY`; set the `RUN` bit. The chip loses its memory when
another Tiny Tapeout design is selected, so the host loads it each time.

## 8. Reset

- Reset clears all control state: every register listed in ISA.md section 2, `T`, FIFO pointers, pending actions, pin registers and owners, the
  synchronisers and the history (to 1), and the host link. The SRAMs and the words in the FIFOs are not cleared, and nothing can read a FIFO word that was not written.
- After reset all threads are stopped and all pins are at rest. No program runs until the host starts it.

## 9. Size and speed

### 9.1 Cells

Unit: cells of the `budget` gate (two-input gates, multiplexers, flip-flops). This was an estimate from counted registers and multiplexers, **not a synthesis result**: it was
made before there was RTL. The limit for each block is what its work package must stay under.

| Block | Flip-flops | Other cells | Estimate | Limit |
|---|---|---|---|---|
| General registers, 4 x 8 x 16 bits, two read ports | 512 | 1,120 | 1,632 | 2,800 |
| FIFOs, 8 x 4 x 16 bits | 552 | 600 | 1,152 | 2,000 |
| Shift registers and counters | 164 | 260 | 424 | 900 |
| Thread state and faults | 220 | 200 | 420 | 900 |
| Configuration | 200 | 150 | 350 | 700 |
| Arithmetic unit | 0 | 400 | 400 | 900 |
| Deadline logic and `T` | 16 | 650 | 666 | 1,500 |
| Input synchronisers, history, snapshots | 320 | 630 | 950 | 1,500 |
| Pending actions, pin selection, owners, pin registers | 129 | 1,650 | 1,779 | 2,800 |
| Pipeline registers, decode, control | 100 | 250 | 350 | 900 |
| Host link | 100 | 600 | 700 | 1,300 |
| **Total** | **2,313** | **6,510** | **8,823** | **16,200** |

*Check against measured designs.* Two generated designs of similar style measured 5.2 and 6.2 cells per flip-flop in the same gate. At that ratio, 2,313 flip-flops
mean 12,000 to 14,300 cells. The limit of 16,200 covers this too.

*Fit.* The factory allows 32,000 cells less the share of the macros. Two macros take 2 x 28,127 µm² of 1,225,260 µm², or 4.6 %. This leaves 30,530 cells, so the
limit uses 53 % of it. This shows that the design fits by count; only the trial layout can show that it can be placed, wired and closed at 60 MHz.

### 9.2 Paths that decide the clock

| Path | Work in one cycle | If it is too slow |
|---|---|---|
| End of a `WAIT`, probably the longest | Choose a pin, find the first match among 12 cycles, compare with the limit, take the earlier one, subtract its age from T | Find the end in slot ε and write D one cycle later; the next instruction reads D in ε + 3 at the earliest |
| Deadline | D' minus T, compare with 2 and 5, enable the action | Compute the difference to the next slot ahead of time |
| `OUT` with auto-pull | FIFO word, choose a bit, drive the pending action | Register the first FIFO word |
| Program SRAM | Read time and wire to the pipeline register | None needed: it has a stage of its own |

The pin number may be decoded into select lines in the decode stage, but the levels themselves must be chosen in execute. Otherwise the newest level would come from the first synchroniser register.
If the select lines are decoded early, they must already use a `CFG INn` that executes in the slot before.

If 60 MHz fails, 48 MHz is the fallback. Cycle counts in certificates stay valid; bit rates scale with the clock.

### 9.3 Slots per bit

The five loops that `spec/budgets.yaml` must list. One slot is 4 cycles.

| Loop | Cycles per bit | Slots available | Slots needed | Longest way through a data bit in the middle of a word |
|---|---|---|---|---|
| `uart_tx`, 115,200 baud | 521 | 130 | 2 | `OUT`, `JMP` |
| `uart_rx`, 115,200 baud | 521 | 130 | 2 | `SET`, `DJNZ`. The first data bit needs 3; from the middle of the stop bit to the next start bit it is 7 |
| `spi_controller`, 3.75 MHz | 16 | 4 | 3 | `OUT`, `SET`, `JMP` |
| `i2c_controller`, 400 kHz | 150 | 37 | 11 | `OUT`, `GET`, `SWAP`, `TSTI`, 3 `SET`, `WAIT`, 2 `JMP`, `IN`. The acknowledge bit needs 14, or 16 before a repeated START. After a NACK that goes on it needs 18, or 20 before a repeated START. The 20 are the reason for the least OFS of 48 |
| `usb_low_speed`, sending | 40 | 10 | at most 6 | W1 writes the loop and lists its path. The one that was tried has `BIT`, 2 `JMP`, `SET`, `LDI`, `DJNZ` |

### 9.4 If the SRAM fails

The trial layout must place both macros before the RTL freeze. First fallback: no data memory, `LD` and `ST` illegal. Second: also a program memory of 64 words made
of flip-flops, about 1,024 flip-flops and 1,100 other cells. The I2C program in ISA.md has 72 words and would have to be shortened; the others fit one at a time. Nothing else changes.

## 10. How it is judged

### 10.1 Properties to prove (package W9)

σ, ε, D', δ are defined in ISA.md section 4. "For all time" means an unbounded proof. A bounded result must be reported with its depth.

| ID | Property | Depth |
|---|---|---|
| P1 On time | If a `SET` or `OUT` starts in σ with d(D', σ) ≥ 2, then d(D', ε) is 2 to 5 and each of its pins has the new value in cycle D' | for all time |
| P2 No surprises | A pin register changes only by an action of the pin's owner in its cycle, a stop of the owner, or reset | for all time |
| P3 No silent failure | `LATE` is set at the end of ε for a `SET` or `OUT` exactly if d(D', ε) < 2, and at the end of σ for a `WAIT` exactly if d(D', σ) < -13 | for all time |
| P4 True time | After a `WAIT`, D is the *t\** of ISA.md section 4.5. A snapshot holds the levels of cycle D' (`SET`, `OUT`), ε + 2 (the same, late) or *t\** (`WAIT`) | for all time |
| P5 No interference | Two copies of the chip with equal inputs, programs and host actions for thread θ, and different ones for the others, give the same pins, D and ε for θ, if θ neither loads from the data memory, nor reads a pin that differs, nor claims a pin that another thread claims | for all time; if it does not finish, bounded |
| P6 One owner | No pin has two owners, and no action of a thread reaches a pin that it does not own | for all time |
| P7 Clean reset | After reset, no output and no control state depends on the state before | for all time |
| P8 Decode | Each word has the effect that ISA.md gives it, and each word without a meaning sets `ILL` | per instruction, from any state |

### 10.2 Tests

| ID | What must be shown | Exact criterion |
|---|---|---|
| V1 | Deadline boundary | For each thread and each D' - σ from -3 to 9: on time from 2 on, with the pin change in cycle D'. Below 2, `LATE` and a pin change in cycle σ + 2 |
| V2 | `WAIT` boundary | For each thread and each σ - D' from 10 to 16: a match in cycle D' is found up to 13. From 14 on, `LATE` is set |
| V3 | `WAIT` precision | Pulses of 1, 2, 3 and 4 cycles in every phase give the exact cycle; a limit and a match in the same cycle give `TO` = 1; a late `WAIT` with a limit; two `WAIT ... edge` in a row |
| V4 | Counter wrap | V1 to V3 again with D' and T on both sides of 65,535; a deadline 32,767 cycles ahead; a `WAIT` of more than 65,536 cycles; limits of 0, 1, 32,767, 32,768 and 65,532 to 65,535 on a quiet line |
| V5 | Snapshot | `IN` directly after an event gives the older snapshot, one instruction later the newer one, in every phase, also if the instruction in between waits, and with `CFG INn` directly after the event |
| V6 | FIFOs | Empty, full, write with read in the same cycle; `UNDER` and `OVER` never move a pin edge |
| V6a | Stop | A thread stopped 1 to 4 cycles after an `LD`, a `CFG INn`, a `SET` and in a `WAIT`, then started again: every register, lane and pin has its start value |
| V7 | Isolation | The pin trace of a thread is identical with 0, 1, 2 and 3 random programs beside it and random host traffic |
| V8 | Loading | A second program, from a file with its own `.org`, is loaded and started while three threads run, without reset, and their traces do not change |
| V9 | Checker accepts | Every reference program and at least 1,000 random programs that it accepts run without `LATE` in the model and in the RTL, in all phases |
| V10 | Checker rejects | Refused: each reference program with one step below its least value; one with an instruction added where 0 to 3 cycles were spare; `JR` with a register that something other than `JAL` wrote; a jump to the second word of an `LDW`; a path that leaves the file; no `NOW` before the first event; a step with an unknown value; two steps lowered together below what is proved; every other case of ISA.md section 6 |
| V11 | Model against RTL | Random programs, also refused ones, equal traces in every cycle. One record per instruction at the end of ε: σ, ε, thread, PC, word, register writes, D, faults. Every instruction, every pair of neighbours, all conditions, all faults are covered |
| V12 | Protocols | The oracle accepts UART, SPI modes 0 to 3 and I2C in RTL and netlist, tolerance 0 cycles, with the tags of `factory/CONTRACTS.md` |

Suggested scenarios for V12 at 60 MHz, all inside the certified ranges:

| Protocol | Setting |
|---|---|
| UART | 521 cycles per bit (115,200 baud, 0.03 % off) and 60 (1 Mbaud); a sender that is 2 % fast and one that is 2 % slow; frames without a gap |
| SPI | Half periods of 15 (2 MHz) and 8 cycles (3.75 MHz), all modes, three words in one frame |
| I2C | 400 kHz: low 90, high 60, data offset 50. 100 kHz: low 300, high 300, data offset 50. Target that stretches by 400 cycles; refused address; refused byte; repeated START |

## 11. Evidence so far

The design was tried before it was written down, with a throwaway simulator, assembler and timing checker in Python. They are not in the repository, on purpose: model, assembler and tests must
be written from these documents by separate agents. The results are a reason to believe the design, not a verification of it.

| Trial | Result |
|---|---|
| UART, SPI in four modes, I2C with stretching, refusal, NACK at the end of a read and repeated START | The project's oracle accepted every run at the settings of the table above, tolerance 0 |
| UART receiver with a framing error and with a short pulse | Both dropped. The next byte is right if it begins at least one bit time after the beginning of the pulse, or after a high level that follows the framing error |
| I2C with a slow host | Data, acknowledges and faults are right. The oracle reports `I2C_TVD_DAT`, see section 15 |
| 22,332 random programs with branches, loops, `WAIT`, subroutines, computed steps, `LDW` ranges and jumps to any address | The checker with the rules of this draft accepted 8,945. None of them was late in simulation. It refused 13,387; 11,011 of these were late in the single run that was tried |
| Differential bit-stuffed output at 1.5 Mbit/s | Decoded correctly, all edges on multiples of 40 cycles, certified from 24 cycles per bit |
| Encodings | No two overlap; all required groups are present, by the check of the factory's `spec` gate |
| Second, independent simulator and checker, written by a reviewer from draft 1 | Lemmas 1 and 2 hold in all cases tried; 168,000 short programs searched completely, none accepted and late. It found that draft 1 accepted wrong `JR` programs. Closed in draft 2 |
| Third, independent simulator and checker, written by another reviewer from draft 2 | 110,445 accepted programs, none late, as long as nothing jumps into an `LDW`. Such a jump was accepted and late. Closed in draft 3 |
| Assembler and simulator written by a third reviewer from draft 2 alone | All words of the listings match. It found that the I2C program held SCL low too long after a NACK. Closed in draft 3 |
| The same work again, by two fresh reviewers, from draft 3 | 5,613 long and 130,475 short accepted programs, none late. The oracle accepted all 76 I2C runs that it was given with `TX` filled. They found that correct programs with many subroutine calls were refused. Closed in draft 4 |

The first simulator and checker had the same author as this text, so they can share its mistakes. All this is simulation of a model, not of a chip.

## 12. Room for protocols nobody planned

| Kind of signal | Needs | Limit of this design at 60 MHz |
|---|---|---|
| Any waveform from a program | 4 cycles between events of a thread | 15 million events per second and thread |
| Repeating bit loop, two events per bit | 3 slots, 8 cycles per half | 3.75 Mbit/s; 7.5 Mbit/s unrolled |
| Pulse widths that carry data | 3 events and 5 slots per bit | 1.25 µs bits use 75 cycles; at least 24 are needed |
| Two-phase codes | 2 events per bit, 8 cycles per half | 3.75 Mbit/s |
| Toggle code with bit stuffing | At most 6 slots per bit | At least 2.5 Mbit/s |
| Unknown bit rate | Measure it with `WAIT`, limit it, use it as a step | Certified for the whole range to which it is limited |
| One wire in both directions | Release and sample are timed events | Any slot of 0.2 µs or more |
| Pulse measurement | Two `WAIT` | 1 cycle (16.7 ns) resolution, 546 µs without extra code, longer in steps |
| Reaction to an edge | `WAIT`, then `SET` | 11 cycles (183 ns) |
| Several protocols at once | One thread each | 4, sharing 256 instructions |

**Out of reach:** 10 Mbit Ethernet, which needs an event every 3 cycles; clock rates above 7.5 MHz as a controller; analog levels. Two opcode groups are free, so that a shift
engine that runs by itself could be added before the freeze if there is time.

This table names kinds of signals and leaves out programs for them. The agents that later write the surprise protocols see these documents, and a ready-made program would spoil that test.

## 13. The seven design questions

| Question (HANDOFF.md section 4) | Answer |
|---|---|
| 1. Does it fit in 16 bits? | Yes: 37 instructions, all one word. Long periods are in the step registers, not in the instruction |
| 2. How deep is the output queue? What if it is full? | There is no queue. A timed instruction waits until its deadline is at most 5 cycles away, and one pending action per thread is enough (section 5.2) |
| 3. What counts as a missed deadline? | d(D', ε) < 2 with signed 16-bit differences. The checker keeps every deadline at most 32,767 cycles ahead |
| 4. What delay does the synchroniser add? | Two cycles, and it is invisible: times always refer to the pin, not to the synchroniser. It limits the reaction time and nothing else |
| 5. How are open-drain pins released without a glitch? | The value stays 0 and only the output enable moves (section 5.2) |
| 6. Can one thread send low-speed USB? | Sending: yes, at most 6 of 10 slots per bit, tried in simulation. The reply within 7.5 bit times is 300 cycles or 75 slots, which looks enough, but a receiver has **not** been written or tried |
| 7. Can the checker handle loops, edges and waits? | Yes. No loop with a `SET` or `OUT` needs a bound, because each on-time `SET` or `OUT` resets the lag. A `WAIT` does not, so loops with only `WAIT` and without `NOW` need steps that are long enough (ISA.md section 7.3). A loop without an event needs `NOW` after it, or enough `ADV` in it |

## 14. Interface between core and pin layer

Tests of W5 and proofs of W6 are written from this table. All signals are synchronous to `clk`. "x" is the execute cycle. Lanes are packed with lane 0 lowest.

| Port of `modus_pins` | Direction | Width | Meaning |
|---|---|---|---|
| `clk`, `rst_n` | in | 1 | `rst_n` is the synchronised reset, active low |
| `ui_in`, `uio_in` | in | 8 | Pads, not synchronised |
| `uo_out`, `uio_out`, `uio_oe` | out | 8 | Pin registers. `uo_out[5]` is `host_miso` |
| `host_miso` | in | 1 | A register of the host link |
| `x_thread` | in | 2 | Thread that executes in this cycle |
| `act_valid` | in | 1 | 1 in cycle ε of every `SET` and `OUT`, also if no lane is touched. The pins change in cycle ε + 2 + `act_delay`, and the snapshot is taken for the same cycle |
| `act_delay` | in | 2 | δ |
| `act_touch`, `act_level`, `act_drive` | in | 4 | For each lane: change it; new value; 1 drive, 0 release. For a release, `act_level` is ignored: a `uio` pin keeps its value and turns its enable off, a `uo` pin becomes 1 |
| `snap_valid`, `snap_age` | in | 1, 4 | In cycle ε of a `WAIT`: take the snapshot of cycle ε - `snap_age`, 2 to 13 |
| `snap` | out | 4 | `S` of the thread `x_thread`, as defined in ISA.md section 4.3 |
| `look_lane` | in | 2 | Input lane of the thread that is examined in this cycle |
| `look` | out | 13 | Bit *k*: its level in cycle x - 2 - *k*, in the same cycle |
| `cfg_valid`, `cfg_reg`, `cfg_data` | in | 1, 3, 5 | In cycle x: `CFG` of `OUTn` (0 to 3), in force from x + 1, and of `INn` (4 to 7), in force from x + 4 |
| `cfg_refused` | out | 1 | In the same cycle: the claim is refused. Always 0 if `cfg_data[4]` is 0, which unmaps the lane and claims nothing |
| `stop` | in | 4 | One bit per thread. At the end of this cycle: its pins are at rest and have no owner, its pending action, the snapshots under way and a `CFG INn` not yet in force are dropped, its lanes are unmapped, its input lanes are on `ui[0]`, and its `S` is 0 |
| `host_pins` | out | 3 | `ui_in[6:4]` after the synchroniser |

`snap_age` always fits: ε - D ≤ 13 by lemma 2, and a late `WAIT` puts σ - 13 in the place of D'.
W1 must add the ports of the other modules to `spec/architecture.md` in the same form.

## 15. Changes from the draft design, and open points

| Changed from HANDOFF.md section 4 | Why |
|---|---|
| No queue of pin actions; the instruction waits instead | No "queue full" case, smaller, and the timing proof becomes one inequality. Price: work cannot be done far ahead of an event |
| No shift engine that runs by itself | It would only serve the stretch goal of 10 Mbit Ethernet, first on the list of cuts |
| 256 instead of 512 instructions | One macro less to place. The three reference programs, with all four SPI modes, use 204 words together |
| The three step registers take the place of `ADDD` | One slot saved for each event |
| No queues from thread to thread | The data memory does this. It keeps the threads independent, which P5 needs |
| Trace records have a start and an end cycle | `SET`, `OUT` and `WAIT` can last longer than a slot |
| The USB loop is given here only as a slot count | W1 writes it out in `spec/`, as `factory/packages.yaml` demands. A receiver has not been tried |

Han accepted points 1 to 4 on 23 December 2026. Gate G1 was accepted on the same day, after W1.

1. These changes instead of the output queue.
2. 10 Mbit Ethernet is out.
3. The top module name is `tt_um_jwhaan_modus`, with the host pins of section 6.
4. `uo` pins rest at 1.
5. **File name.** Settled in the factory: the generated table is `docs/isa-table.md`, because `docs/isa.md` and `docs/ISA.md` are one file on a Mac.
6. **Oracle and slow I2C hosts.** If the controller itself holds SCL low between two bytes, the oracle still wants the next bit within tVD;DAT and reports a fault. As we read the I2C specification, this limit does not
   apply while the clock is held low. This is still open. Until Han decides, the oracle stays as it is, and scenarios must keep `TX` filled.
7. **Programs gate.** Settled in the factory: a certificate with an empty `threads` list is refused, so no file in `programs/` can use `.raw`.

The weakest points: closing the `WAIT` path at 60 MHz, placing two SRAM macros that are unproven in silicon, and a USB receiver that has not been tried.
