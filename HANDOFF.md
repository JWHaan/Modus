# Handoff: programmable protocol emulator chip

**For:** a software factory (a set of coding agents working in parallel) building this project end to end.
**Owner:** Han (GitHub `JWHaan`). **Written:** 22 Dec 2026.
**Hard deadline:** 18 Jan 2027, 11:59 pm Anywhere on Earth, which is **19 Jan 2027, 7:59 pm Singapore time**.
**History:** this is the brief of 22 December, and "State today" below means that day. For the present state see [README.md](README.md).
**State today:** research is done. No repository, RTL, assembler or tests exist yet. The chip has no name yet, so this file uses `protoemu`.

How to read this file: sections 1 to 3 are the goal and fixed facts. Section 4 is a **proposed** design that must pass gate G1 before it is frozen. Sections 5 to 9 are how the factory builds and checks it. Section 10 lists what only Han can decide.

---

## 1. What we are building

An open-source chip for the Jane Street / Tiny Tapeout protocol emulator competition. It is a tiny processor whose only job is to read pins, drive pins and hit exact clock cycles. A protocol such as UART is a **program loaded into it**, not a circuit on it.

The main judging question: **can the chip be reprogrammed after fabrication to speak protocols nobody designed it for?**

### Deliverables

| # | Deliverable | Required by the rules? |
|---|---|---|
| D1 | Public repository with RTL and tests, and a passing GDS build and precheck in the Tiny Tapeout flow | Yes |
| D2 | Architecture and instruction set documentation | Yes |
| D3 | Assembler or toolchain, with an example program for each supported protocol | Yes |
| D4 | Verification write-up | Yes |
| D5 | Description of how AI was used | Yes, since we use AI tools |
| D6 | Gate-level simulation | Strongly recommended |
| D7 | Video or demo | Optional |

### Scope

| Tier | Contents |
|---|---|
| **Must** | UART TX and RX, SPI controller (modes 0 to 3), I2C controller with ACK and clock stretching; assembler; formal proofs; constrained random tests; hardened 8x4 layout; write-up |
| **Should** | SPI and I2C target (device) side; several protocols running at once; at least 3 "surprise" protocols written after the instruction set is frozen (section 7) |
| **Stretch, in this order** | Low-speed USB device; 10 Mbit Ethernet transmit; FPGA demo |
| **Out of scope** | Ethernet receive, a general-purpose CPU, analog blocks, chip art, any protocol-specific hardware block |

### Hard rule on hardware

No block in the RTL may be named after, or only useful for, one protocol. Shared helpers such as a shift register, edge timestamp or configurable CRC step are allowed only if at least three unrelated protocols use them. Each needs a written reason in `docs/decisions/`.

---

## 2. Fixed constraints

Rules were read from the [competition page](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/) and [Jane Street's post](https://blog.janestreet.com/protocol-emulator-asic-competition/) as stored on 21 Dec 2026. **Re-read both weekly**, because the final submission form had not been published.

| Topic | Constraint |
|---|---|
| Process | IHP 130 nm CMOS5L, through Tiny Tapeout, March 2027 shuttle |
| Area | At most 8x4 tiles, about 1 mm². Budget about 1K logic cells per tile, so about 32K |
| Pins | 8 in (`ui_in`), 8 out (`uo_out`), 8 bidirectional (`uio`), plus `clk` and `rst_n`. No analog pads |
| Clock | Comes from the demo board's RP2350. 60 MHz is confirmed acceptable |
| Pads | Organizer estimates, not measurements: about 10 ns round trip, about 66 MHz maximum output |
| Reset | Flops do not power up to a known value. All control state needs `rst_n` |
| Memory loss | Deselecting the design loses its state, so programs must be reloadable |
| Build time | GitHub Actions stops at 6 hours. Beyond that, harden locally and use the custom GDS action |
| Licence | Open source. Use Apache-2.0, matching the template |
| Entries | One per team. The repository may stay private until submission |
| Winners | About four designs, announced early February 2027 |

**Judging:** there are no fixed weights. Reprogrammability is the main criterion. The write-up is weighted heavily. Verification quality, the protocols shown and unique architecture also count. A design with fewer protocols but strong architecture and verification can still compete.

### Starting points

- Template: [ttihp-verilog-template](https://github.com/TinyTapeout/ttihp-verilog-template). Its workflows use `tt-gds-action@ttihp27a` with PDK `ihp-sg13cmos5l`, and its tests use cocotb 2.1.0, pytest 8.4.2 and Icarus Verilog.
- SRAM: [ttihp-cmos5l-sram-example](https://github.com/TinyTapeout/ttihp-cmos5l-sram-example) shows how to place `RM_IHPSG13_1P_256x16_c2_bm_bist` (256 words of 16 bits, 236.8 x 118.78 µm, one port). Its power hookup needs special scripts and is **not yet proven in silicon**.
- The PDK links the CMOS5L SRAM folder to the older G2 process's folder, which also holds larger macros such as 512x16 and 1024x16. Only 256x16 is used in the Tiny Tapeout example, so treat other sizes as unproven here.
- Pin conventions: [Tiny Tapeout pinouts](https://www.tinytapeout.com/specs/pinouts). UART RX `ui_in[3]`, TX `uo_out[4]`. SPI on `uio[0..3]` = CS, MOSI, MISO, SCK. I2C on `uio[2]` = SCL, `uio[3]` = SDA.

---

## 3. The competition we have to beat

Two public entries are already far along. The facts below come from their own repositories, read on 22 Dec 2026. We did not re-run their tests.

| | [2AMLogic](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator) | [PRISM](https://github.com/kdp1965/ihp-um-janestreet-prism) |
|---|---|---|
| Idea | Four small CPUs where every instruction has a fixed cycle cost | A loadable 32-state machine with a helper datapath, plus a RISC-V CPU |
| Strength | Very deep verification: Lean and solver-based proofs, gate-level timing runs, 15 protocols | Very wide reach: 10BASE-T both ways, USB, CAN, SpaceWire, VGA |
| Gap | Cannot wait for a pin edge. Assembling a received SPI byte takes 10 cycles per bit. USB is transmit only. Inputs have no synchronizer | Reports missing setup timing by 6.2 ns at the slow corner. We found formal files only in its CPU, not the protocol engine |

**Consequence:** we will not win by listing more protocols or more proofs than these two. We need one clear idea that neither has. Read their documents for lessons, but **do not copy their code, tests or text**.

---

## 4. Proposed architecture (draft until gate G1)

### The one idea: deadlines instead of instruction counting

In a normal bit-banging processor, a pin changes when its instruction happens to run, so timing depends on every instruction before it. Here, a program states **the clock cycle at which a pin must change**, and small hardware at the pin makes it happen on exactly that cycle. The code only has to arrive early enough.

This splits "is the timing bit-exact?" into two parts:

1. **Hardware proof, done once.** A pin action accepted before its deadline happens on exactly that cycle, and pins never change at any other time.
2. **Program check, automatic for every program.** The assembler proves that every path through the program reaches each pin action before its deadline, and prints the spare cycles. If it cannot prove it, the build fails.

Together they give a timing guarantee for **any** program that passes, including protocols written after the chip is made. That is the main judging criterion, stated as a proof.

Be honest about prior art in the write-up. Timed ports exist in XMOS chips, deadline instructions in the PRET research processors, and programmable pin engines in the RP2040's PIO. Our claim is the combination: a small open chip, a proven pin layer and automatic timing certificates. **Check that claim with a proper literature search before publishing it.**

### Main parts

| Part | Proposal | Why |
|---|---|---|
| Clock | 60 MHz target | Low-speed USB is exactly 40 cycles per bit and a 10BASE-T half-bit is exactly 3. At 50 MHz these are 33.3 and 2.5 |
| Threads | 4 hardware threads taking strict turns, one instruction each every 4 clocks | One memory serves all four, and no thread can disturb another's timing. Pin actions still have 1-clock precision |
| Time | One free-running 16-bit cycle counter shared by all threads | Deadlines may be up to 32,767 cycles ahead (546 µs). Longer waits are chained |
| Pin output | Per-thread queue of {deadline, pin mask, value, direction}, feeding registered outputs | This is where exact timing and glitch-freedom are proved |
| Pin input | Two-flop synchronizer on every pin, then edge detection with a timestamp | A receiver can align to the true edge time, not to when software noticed it |
| Shifter | Timed shift in and out: N bits, one every P cycles | Needed for fast protocols. Generic, not tied to one protocol |
| Memory | Two 256x16 SRAMs for program (512 instructions), one 256x16 for data | Uses the only macro with a Tiny Tapeout example |
| Pin ownership | Each output pin belongs to at most one thread | Rules out two threads fighting over a pin |
| Fault flag | Sticky "deadline missed" flag per thread, readable by the host | A timing failure is reported, never silent |
| Host link | Small SPI-like port for loading programs and moving data | Proposed pins: `ui_in[4..6]` and `uo_out[5]`, clear of the UART, SPI and I2C pins above |

A fixed loader is allowed because it is not one of the emulated protocols. State that clearly in the write-up.

### Draft instruction set

16-bit instructions. Each thread has a program counter, eight 16-bit registers, a zero flag and a deadline register `D`.

| Group | Instructions | Meaning |
|---|---|---|
| Time | `SYNC n`, `ADDD n/reg` | Set `D` to now + n; move `D` forward |
| Pin out | `OUTAT`, `DIRAT` | Change pins, or their direction, exactly at `D` |
| Pin in | `INAT` | Sample pins exactly at `D` |
| Edges | `WAITE pin, edge, timeout` | Wait for an edge, then set `D` to the time it happened. Sets a flag on timeout |
| Shift | `SHOUT n, period`, `SHIN n, period` | Timed serial shift beginning at `D` |
| Compute | `MOV`, `LDI`, `ADD`, `SUB`, `AND`, `OR`, `XOR`, `SHL`, `SHR`, `CRCSTEP` | Ordinary work; `CRCSTEP` has a loadable polynomial |
| Flow | `JMP`, `BZ`, `BNZ`, `DJNZ`, `HALT` | Branches |
| Data | `LD`, `ST`, `PUSH`, `POP` | Data memory, host and thread-to-thread queues |

Illustration only, since the syntax is not frozen. UART transmit at 115,200 baud is 521 cycles per bit at 60 MHz (0.03% error):

```asm
        POP   r0              ; byte from host
        SYNC  64              ; first edge is 64 cycles from now
        OUTAT TX, 0           ; start bit
        LDI   r1, 8
bit:    ADDD  521             ; next edge, exactly one bit later
        OUTAT TX, r0.0        ; data bit, LSB first
        SHR   r0, 1
        DJNZ  r1, bit
        ADDD  521
        OUTAT TX, 1           ; stop bit
```

### Questions that G1 must answer

1. Does it all encode in 16 bits? In particular, large periods such as 521 may need a register or a second word.
2. How deep is the output queue, and what happens when it is full? (Proposal: the thread waits.)
3. What exactly counts as a missed deadline, given counter wrap-around?
4. What fixed delay does the input synchronizer add, and how is it included in timestamps? An outside signal always has one clock of uncertainty.
5. How are open-drain pins (I2C) released without a glitch when value and direction change together?
6. Can one thread handle low-speed USB, at 10 instructions per bit? Does USB's reply-time limit fit?
7. Can the assembler's checker handle loops, `WAITE` and queue waits? What loop bounds must the programmer write?

**Fallback:** if G1 fails by 28 Dec, keep the four threads and use fixed-cost instructions without deadlines. That is less novel but buildable. Han makes this call.

---

## 5. Repository layout and contracts

Keep the Tiny Tapeout template's files in place, because its build depends on them.

```text
info.yaml              tile size "8x4", top module tt_um_jwhaan_protoemu, pin names
src/                   RTL and config.json (every file also listed in info.yaml)
spec/isa.yaml          single source of truth for the instruction set
spec/architecture.md   exact cycle-level behaviour
tools/asm/             assembler, disassembler, timing checker
model/                 Python golden model
programs/<protocol>/   .asm source, expected hex, timing certificate
test/                  cocotb tests (template Makefile extended)
test/protocols/        independent protocol checkers
formal/                properties and SymbiYosys files
docs/info.md           Tiny Tapeout datasheet page
docs/decisions/        one short file per design decision
docs/writeup/          submission write-up
docs/ai-log.md         running record of AI use, for D5
```

Four contracts let agents work in parallel:

| Contract | Rule |
|---|---|
| `spec/isa.yaml` | Encodings live only here. The assembler, model, RTL decoder constants and documentation tables are generated from it |
| Trace format | The model and RTL emit the same record for each executed instruction: `cycle, thread, pc, instr, reg writes, D, fault`; and for each pin change: `cycle, pins, dir` |
| Program image | Text hex, one 16-bit word per line, loadable with `$readmemh` and through the host link |
| Timing certificate | JSON per program: source hash, every timed action, worst-case spare cycles, declared loop bounds |

---

## 6. Work packages

Each package is one agent's job. "Done when" is the acceptance test.

| ID | Package | Needs | Done when |
|---|---|---|---|
| W0 | Repository from template, CI, one-command setup | Repo from Han | The untouched template design passes `test`, `gds`, `precheck` and `gl_test` |
| W1 | Instruction set and architecture spec | None | All 7 questions in section 4 are answered; UART, SPI, I2C and USB inner loops are hand-written with cycle budgets |
| W2 | Python golden model | W1 | Runs the four hand-written loops and emits the trace format |
| W3 | Assembler and disassembler | W1 | Assemble then disassemble is identical for every legal instruction; bad input gives a line number |
| W4 | Timing checker | W1, W3 | Accepts good programs; rejects a set of programs each broken by one cycle |
| W5 | Core RTL | W1 | Matches the model's trace on directed tests; lint clean |
| W6 | Pin layer RTL (queue, synchronizer, timestamps, shifter) | W1 | Section 7's P1 to P4 pass |
| W7 | Top level, SRAM, host loader | W5, W6 | A program loads through pins and runs; reload after reset works |
| W8 | Physical build | W0, then W7 | 8x4 GDS passes precheck, with positive setup and hold slack at all corners at 60 MHz |
| W9 | Formal proofs | W5, W6 | All properties in section 7 pass, and each one fails on a planted bug |
| W10 | Constrained random testing | W2, W5 | Coverage goals in section 7 met with zero mismatches |
| W11 | Independent protocol checkers | None | Accept known-good waveforms; reject each listed kind of bad one |
| W12 | UART, SPI, I2C programs | W3, W7, W11 | Pass checkers in RTL and gate-level simulation, with certificates |
| W13 | Surprise protocols | G2 | At least 3 pass with **no RTL change** |
| W14 | Stretch: USB, Ethernet transmit | W12 | Pass checkers. Dropped without debate if late |
| W15 | Write-up, datasheet, AI log | Starts with W1 | A newcomer can follow it, and every claim links to a test or proof |

```mermaid
flowchart LR
  W0[W0 repo] --> W8[W8 physical]
  W1[W1 spec] --> W2[W2 model] & W3[W3 assembler] & W5[W5 core] & W6[W6 pins]
  W3 --> W4[W4 timing checker]
  W5 & W6 --> W7[W7 top] --> W8
  W5 & W6 --> W9[W9 formal]
  W2 & W5 --> W10[W10 random]
  W11[W11 checkers] --> W12[W12 programs]
  W3 & W7 --> W12 --> W13[W13 surprise] & W14[W14 stretch]
```

**Can start now, in parallel:** W1, W11, and W0 once the repository exists. **After G1:** W2, W3, W5, W6 and the W8 trial build.

---

## 7. Verification plan

### Properties to prove

| ID | Property, in plain words |
|---|---|
| P1 | **On time:** an action accepted before its deadline changes the pin on exactly that cycle |
| P2 | **No surprises:** pin value and direction registers change only because of an accepted action or reset |
| P3 | **No silent failure:** a late action always sets the fault flag |
| P4 | **True timestamps:** the recorded edge time equals the real sampled edge plus a fixed, documented delay |
| P5 | **No interference:** what one thread does cannot change another thread's pin timing |
| P6 | **No fights:** no pin is ever driven by two threads |
| P7 | **Clean reset:** all control state is defined after reset, whatever it was before |
| P8 | **Correct decode:** each instruction does what `spec/isa.yaml` says |

Say for each result whether it is proved for all time or only to a bounded depth. Prove P1 to P3 for all time.

P5 needs a careful definition: threads that share a queue on purpose can affect each other's data. The proof covers threads that do not communicate.

"No glitches" means the registered outputs change at most once per clock edge. Pad and wire delays are a physical matter, covered by timing analysis and gate-level simulation. Do not claim more than that.

### Random testing

- Generate legal random programs and random pin activity, then run the model and RTL side by side and compare traces cycle by cycle.
- Cover every instruction, every pair of neighbouring instructions, all four threads active, counter wrap-around, a full queue, deadlines exactly one cycle early and late, and edges arriving at each phase.
- Save the seed of every failure as a permanent regression test.

### Protocol checks

Checkers are written from the public protocol specifications, never from our programs. Each must also reject bad waveforms: wrong baud, missing stop bit, wrong SPI edge, I2C data changing while the clock is high, missing ACK. Test receivers with a sender whose clock is off by 2%.

### Surprise protocol test

This is the best evidence for the main criterion. After the RTL freeze, a **new agent that sees only the public documentation and tools** writes programs for protocols not mentioned during design. Candidates are PS/2, 1-Wire, WS2812, SWD, JTAG, CAN and Manchester-coded links. Ask Han to pick at least one. Record how long each took and publish failures too.

---

## 8. Factory operating rules

### Roles

| Role | Job | Must not |
|---|---|---|
| Lead | Owns the plan, contracts and merge order | Write RTL |
| Builder | Implements one package | Edit the tests, checkers or properties that judge it |
| Verifier | Writes tests and proofs from the spec, without reading the implementation first | Fix the design to make a test pass |
| Breaker | Plants bugs and confirms the checks catch them | Merge anything |
| Writer | Keeps documents true to the evidence | Claim anything without a link to a test or proof |

### Loop for each package

1. Restate the "done when" line as a failing test.
2. Build the smallest thing that passes.
3. Run the package's own checks, then the full CI.
4. A different agent reviews it, and the Breaker plants at least 3 bugs. All must be caught.
5. Merge, update `docs/ai-log.md`, and record any decision.

### Rules that never bend

- Never weaken, skip or delete a check to get a pass. If a check is wrong, change the spec first and say why.
- When the RTL and model disagree, the spec decides. If the spec is unclear, fix the spec, then both sides.
- After 3 failed attempts at the same problem, stop and escalate with the smallest failing example.
- One package per branch, small pull requests, main always green.
- Report results as they are: "bounded to depth 40" is not "proved".
- After G2, instruction set or RTL changes need a decision record and a full re-run.
- Agents do not publish the repository, submit the entry, contact the organizers or spend money. Those are Han's.

### Tools

Icarus Verilog, Verilator, Yosys, SymbiYosys with an SMT solver, cocotb, Python 3.11 or later, and Docker for local LibreLane builds. Pin versions in W0, using the same ones as CI. The repository's setup script must install everything on a clean machine.

---

## 9. Schedule and gates

28 days remain. Dates are Singapore time.

| Dates | Focus | Gate at the end |
|---|---|---|
| 22 to 27 Dec | W0, W1, W11 | **G1, 27 Dec: design accepted.** Section 4's questions answered; budgets work on paper for UART, SPI, I2C and USB |
| 28 Dec to 3 Jan | W2, W3, W5, W6; trial 8x4 build with SRAM | **First light, 3 Jan:** assembled UART program runs on the RTL and decodes correctly |
| 4 to 9 Jan | W4, W7, W9, W10, W12 | **G2, 9 Jan: RTL freeze.** UART, SPI and I2C pass; P1 to P8 pass; layout passes precheck |
| 10 to 14 Jan | W13, gate-level tests, stretch goals | **G3, 14 Jan: feature freeze.** Nothing new after this |
| 15 to 17 Jan | Write-up, clean-machine rebuild, video | **G4, 17 Jan: submission candidate** |
| 18 to 19 Jan | Buffer | **Submit by 18 Jan**, with the 19th as a safety margin only |

**If time runs short, cut in this order:** Ethernet, USB, video, FPGA, target-side SPI and I2C, fourth surprise protocol onward. Never cut the P1 to P3 proofs, the three core protocols, the clean layout or the write-up.

### Main risks

| Risk | Early warning | Response |
|---|---|---|
| SRAM power hookup or placement fails | Trial build in the week of 28 Dec | Copy the example's placement exactly; use fewer macros; last resort is a small flop memory |
| 60 MHz not met at the slow corner | First synthesis of W5 | Add a pipeline stage, which the four-thread design has room for; 48 MHz still gives exactly 32 cycles per USB bit |
| Timing checker is too hard | W4 not working by 5 Jan | Restrict programs to loops with declared bounds and reject the rest |
| Proofs do not finish | P1 unproved by 6 Jan | Prove the pin layer alone, with a shorter counter, and state that limit |
| Agents agree on a shared mistake | Bugs found only by the Breaker | Keep spec, model and checkers with separate agents |
| Han cannot explain the design | Weekly check | The Writer keeps a plain-language page current; Han reviews each gate |

---

## 10. Decisions only Han can make

| Decision | Needed by | Recommendation |
|---|---|---|
| Project name | Before the repository is created | Any short name; `protoemu` is a placeholder |
| Create the GitHub repository from the template | Now, blocks W0 | Private until submission, which the rules allow |
| Accept the deadline-based design, or use the fallback | G1, 27 Dec | Accept if all 7 questions have answers |
| Solo or team | Early January | The organizers strongly recommend teams |
| Pick a surprise protocol | After G2 | Something with odd timing |
| Make it public and submit | G4 | 18 Jan, Singapore time |

---

## 11. First instructions to give the factory

> Read this file in full. Start W1 and W11 now in separate agents, and W0 as soon as the repository exists. Do not write RTL until gate G1 is accepted by Han. For W1, produce `spec/architecture.md` and `spec/isa.yaml`, answer the seven questions in section 4, and write the UART, SPI, I2C and low-speed USB inner loops with a cycle budget for each. Report at G1 with your recommendation, the weakest part of the design, and what you would cut.

## 12. Short glossary

| Term | Meaning |
|---|---|
| RTL | The Verilog description of the hardware |
| GDS | The final layout file sent to the factory that makes the chip |
| Harden | Turn RTL into a GDS |
| Precheck | Tiny Tapeout's automatic check of a layout before it is accepted |
| Gate-level simulation | Running tests on the real gates after synthesis, not the RTL |
| Slow corner | The worst case of low voltage and high temperature |
| Setup / hold slack | Spare time before a signal arrives too late / changes too early |
| Golden model | A simple software version of the chip used as the reference |
| Formal proof | A tool showing a property holds for every possible input, not just tested ones |
| Open-drain | A pin that only pulls low or lets go, as I2C needs |
