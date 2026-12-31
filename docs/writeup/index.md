# Modus: protocols as programs, with time as part of the instruction

The host can replace a protocol by loading new instructions. Each program names the cycles when its pins should change. The assembler checks the deadlines before the program runs.

[Watch three protocols on one simulated chip](../../site/README.md) · [Write a first program](guide.md) · [Review the evidence](#what-was-checked-and-how-far) · [See the limits](#limits)

**Final layout, 31 December 2026.** The [final GDS build](https://github.com/JWHaan/Modus/actions/runs/52926801492) at [c8112b7](https://github.com/JWHaan/Modus/commit/c8112b743209dc257a1eb381e924adae776f1123) passed all 10 Tiny Tapeout prechecks, the gate-level reset test and the project's physical checks. Static timing met the 60 MHz target across all three corners. There are no silicon measurements yet.

The [verification report](verification.md) distinguishes the final build from the 738 RTL and synthesis simulations and the 327 archived wire-delay runs. Three wire-delay runs exposed the same [bidirectional pin limitation](#limits).

## The problem

A protocol emulator has to do two things that pull in opposite directions. It must be programmable, because nobody knows
which protocol comes next. And it must be exact, because a pin that moves one cycle late can break a bus.

An ordinary processor is programmable but not exact: a pin changes when the instruction happens to run. A bit loop then needs
hand-counted delays, and one new instruction moves every edge after it. A hardware block is exact but knows one protocol.

## The idea

In Modus **the program names the cycle in which a pin changes.** Each thread has a deadline register, D. `OUT TX=d, +A`
means: move D on by A, then put the next bit on the pin in exactly cycle D. The instruction waits by itself.

This splits the question "is the timing right?" in two:

| Question | Who answers it | When |
|---|---|---|
| Does an instruction that starts in time hit its cycle? | Proofs about the hardware | Once |
| Does every timed instruction start in time? | The assembler | For each program, in its build |

The second answer is a certificate: a file that lists each timed event of the program and how many cycles it had to spare. A program
that could be late on any path gets no output file, only the line and the number of missing cycles.

## The machine

- **Four threads in a fixed rotation.** Each has one slot every 4 cycles, also when others are stopped. So the
  threads cannot disturb each other's timing. How many protocols fit at once depends on the 256 words of program and on the pins; we have run two at once, not more.
- **Every instruction takes one slot**, taken branches too. There is no stall and no branch penalty, which is what makes it possible to
  count a program's time.
- **Inputs keep a short history.** `WAIT` does not only see that a level came; it gives the exact cycle in which it came, and the next
  output can be timed from there.
- **Pins have owners.** A thread claims an output pin. No other thread can move it.
- **A host link** loads one thread while the others run. It is fixed hardware and not one of the emulated protocols.

[spec/architecture.md](../../spec/architecture.md) and [spec/isa.md](../../spec/isa.md) define all of it to the cycle.

## What was checked, and how far

See the [verification report](verification.md) for exact revisions, scenario counts, proof limits and commands.

### Proofs

The manifest lists 109 proof tasks. For each there is a check that the interesting case can be reached, and each
planted bug must make its proof fail; there are 299 of these in [formal/manifest.yaml](../../formal/manifest.yaml).
97 of the tasks have no depth limit. The other 12 are bounded: the last row of the table.

| Property | Result |
|---|---|
| An action that starts in time moves its pin in the named cycle, for each pin and thread | Proved for all time in [pins.sby](../../formal/pins.sby) and [core.sby](../../formal/core.sby) |
| A pin changes only by its owner's action, its owner's stop or reset | Proved for all time in [pins.sby](../../formal/pins.sby) and [core.sby](../../formal/core.sby) |
| No pin has two owners | Proved for all time in [owners.sby](../../formal/owners.sby) |
| Each word does what the specification says | Proved for all time, from any state, in [core.sby](../../formal/core.sby). Two cases that the specification leaves open are not checked: the shown state of a lane that was never set up, and the program counter after a halt |
| Other threads do not change a thread's pins or time | Proved for all time in [twins.sby](../../formal/twins.sby), for a thread that does not load from the shared data memory, reads no pin that the others influence and claims no pin that another thread claims |
| Nothing from before a reset can be seen after it, in core and pin layer | Proved for all time in [twins.sby](../../formal/twins.sby) |
| The host link on its own does what the specification says, for each host that keeps to its timing | Proved for all time in [host.sby](../../formal/host.sby), against a reference model and with the rules for the core's side assumed |
| A `RUN` bit keeps its value for at least 8 cycles, whatever happens on the host's pins | Proved for all time in [host.sby](../../formal/host.sby) |
| The same timing rules again, with core and pin layer together | Checked only up to 22 or 26 cycles, in [core_pins.sby](../../formal/core_pins.sby) |

The proofs assume that the word of an instruction does not change while the instruction waits. The host link is not part of the reset proof, and neither are
the contents of the two memories, which a reset does not clear.

The proof of the host link covers `src/host.v` alone. No proof covers host link and core together, or the wiring between the blocks in
`src/project.v`; simulation does that. The two synchroniser registers in front of the link are assumed there and
checked only in the proofs of the pin layer. The level of `HMISO` while a word is written is not specified and not checked.

### Memory at power-on

- The 512 bits of FIFO data have no reset. Their contents at power-on are undefined. No program and no host has to initialise
  them: each FIFO counts its words, and a word is only used after it was written. That nothing after a reset depends on their
  old contents is proved for all time, for core and pin layer, in [formal/twins.sby](../../formal/twins.sby) (with
  [formal/fifo.sby](../../formal/fifo.sby) for the FIFO itself).
- The two memories also have undefined contents at power-on, and here nothing protects a program: it must write a data word
  before it reads it.
- The netlist comparison under [The layout](#the-layout) needs a reset of at least 4 cycles and starts both sides with the same
  values in the 512 bits.

### Simulation

- UART, SPI and I2C are tested with tolerance 0 in scenarios such as [this one for UART](../../test/scenarios/w12_uart_115200.yaml): a
  judge that knows only the protocol compares every edge with the cycle it should be in. The judges are in [oracle](../../oracle/README.md).
- Each scenario runs on the RTL in Icarus and in Verilator, and on the netlist that synthesis makes. The devices on the other side of the bus and the judges are ours, written from the protocol documents; no real device was connected.
- UART and SPI are tested at the same time in one chip, with tolerance 0 for both, in [w12_uart_and_spi](../../test/scenarios/w12_uart_and_spi.yaml).
  Then [SPI hangs in its first frame](../../test/scenarios/w12_uart_while_spi_hangs.yaml), and then
  [the UART input gets garbage](../../test/scenarios/w12_spi_while_uart_gets_garbage.yaml): the other bus must not move by a cycle.
  We planted twelve faults that let one thread disturb another, seven in the chip and five in the model, and these tests found all twelve.
  That was one experiment; the faults are not kept in the repository, and neither are the eleven below.
  The two programs share the data memory, so one of them had to be moved to other words. The chip does not check that.
- UART and I2C are tested in the same way in [w12_uart_and_i2c](../../test/scenarios/w12_uart_and_i2c.yaml), also with a target that
  [holds the clock low for good](../../test/scenarios/w12_uart_while_i2c_hangs.yaml). Eleven planted faults, all found.
- Random programs run on the RTL and on a separate Python model, and the two traces must agree in every cycle. See
  [test/random](../../test/random).

### What is not checked

- There is no silicon, and the chip has not run on an FPGA.
- The regular gates shorten NEC and DALI timing. The optional full-speed [NEC](../../test/surprise/slow/w13_nec_real_time.yaml) and [DALI](../../test/surprise/slow/w13_dali_real_time.yaml) cases are separate.
- Layout simulations check the other pins while the recorder runs. They do not check the recorded data words or cover the 14 additional whole-chip scenarios.
- The run with wire delays, under [The layout](#the-layout), leaves out Tiny Tapeout's multiplexer and the pads.
- IR drop was done only for the typical corner, and the final build used one RC corner.
- The assembler's method, section 7 of [spec/isa.md](../../spec/isa.md), has a machine-checked proof in
  [formal/method](../../formal/method/README.md), with its assumptions listed there. Outside it are the search in the assembler,
  whose results are checked for our programs and for random ones only, and the induction over the length of a run, which is argued
  in words.
- The guarantee ends at the pin register. Delay in pads and on the board comes on top.

## The layout

The [final layout](https://github.com/JWHaan/Modus/actions/runs/52926801492) occupies 8×4 tiles in IHP 130 nm CMOS5L. Two SRAM macros hold programs and data. The [3D viewer](https://gds-viewer.tinytapeout.com/?pdk=ihp-sg13cmos5l&model=https%3A%2F%2Fjwhaan.github.io%2FModus%2Ftinytapeout.oas) loads the final OAS file. The image below illustrates the earlier placement from trial 5.

![Trial layout: a wide die with the logic cells in one cluster left of the middle, two memory macros below them at the bottom edge, and no logic in the right part](../images/layout.png)

The table gives the final build results from 31 December.

| What one sees | What it is |
|---|---|
| Two orange and yellow blocks at the bottom | The two memories, ready-made by the foundry, 256 words each: one for programs and one for data |
| The speckled green cloud | Our logic, 19,770 cells. Nobody drew its shape: the tool puts cells that exchange signals close together, because short wires are faster |
| The paler patch in the cloud | Fewer logic cells |
| The grey area, mostly on the right | Filler cells that compute nothing |
| The thin frame | The edge of the 8x4 tiles, about 1.72 mm x 0.71 mm |

| Item | Final build |
|---|---|
| Area used | 33.1 %, with 19,770 logic cells (fillers not counted) and 2,296 flip-flops |
| Worst setup slack | +2.84 ns at a 16.6 ns clock period (slow corner) |
| Worst hold slack | +0.266 ns (fast corner) |
| Layout against netlist (LVS) | Match |
| Antenna, slew and capacitance | Clean |
| Magic rule check | 58,587 boxes, all inside the foundry's memory macros |
| Tiny Tapeout precheck, including KLayout | 10/10 checks passed |

The final build matched all 58,587 entries on the fixed list of Magic findings inside the SRAMs. It reported zero new findings and zero LVS errors. LVS treats the SRAMs as black boxes.

### Earlier netlist experiments

On 26 December, 24 scenarios ran on trial layout 5 in Icarus without wire delays. They passed the same checks as the RTL.

Yosys also compared the finished netlist with the source, register by register: 2,298 registers and 204 bits that go to pins or
memories, no difference. This needs a reset of at least 4 cycles, and the 512 bits of FIFO data, which have no reset, start with
the same values on both sides. We then put one wrong gate into each of eight copies of the netlist. The comparison refused all eight.
Up to six of the scenarios per copy noticed only four, so a netlist that passes its scenarios can still be wrong.

For the wire-delay experiments we ran the 26 December main-branch netlist in Icarus at the slow, typical and fast corners. Its netlist matches the final build byte for byte. The three delay files differ only in their date headers. The first 24 scenarios produced 72 runs.

- 69 of the 72 pass, and no run has a setup, hold or other timing violation. Outputs change between 0.67 and 2.57 ns after the clock edge.
- The other three are one scenario, `w7_all_uio`, in the three corners. The value and the enable of a `uio` pin come from two registers and arrive up to
  39 ps apart. A pin with a pull-up can show a 0 for that long, when the host stops a thread that drives 1 or when a released pin starts
  to drive 1. A bus that only pulls low or releases, such as I2C, cannot show it. We left the check as it is and list this as a [limit](#limits).

The later eight protocol programs and the recorder contributed 85 more scenarios. All 85 passed without delays and in each timing corner. Across both sets, **324 of 327 wire-delay runs passed**. The [corner results](verification.md#what-the-wire-delay-runs-show) retain all three failures. The [fault experiments](verification.md#5-planted-faults) include a delayed wire that only the UART judge caught.

What these results do not show:

- The wire-delay scenarios were run on the archived files. The final workflow ran its own reset smoke test. The earlier simulation logs and comparison scripts are outside this repository.
- LVS treats the memories as black boxes, so it does not compare their insides.
- The netlist runs and the comparison of trial layout 5 had no delays. The cell models of all these runs were written by the project from the cells' names, not by the foundry.
- Tiny Tapeout's gate-level job is only a smoke test: it looks for defined outputs after reset.

## Protocols that came after the chip

A programmable chip should be able to do a protocol that nobody had in mind when it was designed. So 1-Wire, SWD and DALI were chosen
late, and later NEC infrared, MDIO, MIL-STD-1553 and CAN. Their programs were written without access to the RTL, the model or the trial programs. The agent had the specification of
the chip, the programs that were there before, [a sheet for each protocol](../../test/surprise/README.md), written from public documents, a contract with pins, words and times, and the scenarios that would judge it.

**What "without access" does not mean.** Feasibility trials came first and shaped the contracts. For MDIO, MIL-STD-1553 and CAN we wrote
throwaway programs before the contracts were signed. [The contract for MDIO](../../test/surprise/mdio.md) mentions its trial; the other two trials are not recorded in this repository. We know of none for the other four. The contracts count the instructions between two edges, and the one for MIL-STD-1553 shows how to use a scratch pin. The agent did not
see the trial programs, but it knew from the contract that the task could be done, and roughly how. We also chose the protocols, and we knew the chip. So this shows that new
protocols fit without a change of the chip. It does not show that any protocol would.

| Program | State | Words | Record |
|---|---|---|---|
| `onewire.asm`, `swd.asm`, `dali.asm` | On `main` | 95, 143, 126 | [W13](../ai-log/2026-12-27-W13-20261227-180202-e746.md) |
| `nec.asm`, `mdio.asm` | NEC updated in [W19](../ai-log/2026-12-29-W19.md) | 109, 77 | [W16](../ai-log/2026-12-28-W16-20261228-235344-53ea.md) |
| `mil1553.asm` | On `main` | 157 | [W17](../ai-log/2026-12-28-W17-20261228-235344-0539.md) |
| `can_send.asm`, `can_receive.asm` | On `main` | 113, 124 | [W18](../ai-log/2026-12-29-W18-20261229-015632-d54c.md) |

"Accepted" means that the gates passed and that a second agent, which reads the result, found no open problem. No person had reviewed these programs when their records were written.
All four runs were accepted at the first attempt, and the chip did not change since it was frozen on 28 December. In each run the gates ran every scenario of the programs on `main` and of the new ones six
times: on the RTL once in Icarus and four times in Verilator, with different contents of the registers at the start, and once on the netlist of synthesis. Each program uses only thread 2, no data memory and the
words from 85 on, so it fits beside `uart.asm` without a change, and one scenario of each does that.

| Program | Pins | Scenarios | What it does and does not do |
|---|---|---|---|
| `nec.asm` | `ui[2]`, from an infrared receiver module | 12 | Reports frames, repeat codes and signals of a wrong length. Checks that the two command bytes are inverse, not the address bytes. Only receives |
| `mdio.asm` | MDC `ui[2]`, MDIO `uio[6]` | 11 | Clause 22, one PHY address, MDC up to 2.5 MHz. The host gives the values of reads in advance, without being told the register; a read without a value is reported and not answered |
| `mil1553.asm` | RXP `ui[2]`, RXN `ui[7]`, TXP `uo[6]`, TXN `uo[7]`, scratch `uio[7]` | 15 | Remote terminal. Receives, transmits, and takes broadcasts. The scenarios receive 1 or 2 and transmit 1 to 4 words. No mode commands, and the status word on the bus never carries a flag |
| `can_send.asm` | TX `uo[6]`, RX `ui[7]`, scratch `uio[7]` | 7 | Sends one frame with arbitration, stuff bits and CRC, and reports whether it was acknowledged or lost. Does not send again by itself. Not a complete node |
| `can_receive.asm` | the same | 9 | Checks stuff bits and CRC, acknowledges, and reports the frame. No error frames |

**Attacked after they were accepted.** Random legal traffic on the model of the chip: 1,000 messages each for MDIO, MIL-STD-1553 and the CAN sender, 900 for the CAN receiver, 300 for NEC, without a failure.
This is a sample, not a proof. A targeted attack then found the fault of `nec.asm` that is in the [limits](#limits). Every gate and the reviewing agent had missed it.

The work also showed a weakness. No instruction of the frozen chip can bring a computed value to the host's queue. 1-Wire, SWD, DALI and NEC work around this by reading
the levels of the host's own clock and select pins, which has a price: see the limits. MIL-STD-1553 and CAN spend a pin on it. MDIO reports only bits that it received.

## How it was built

AI agents wrote most of the code, in a loop that treats them as untrusted. One agent writes the tests from the specification,
a person signs them, and another agent writes the design and cannot change them. A third reads the result. Only gates
decide, and the gates are judged themselves: a set of planted bugs must be caught before anybody believes a pass.

Two examples of why this was worth it:

- The first attempt at the UART program passed every gate, but would have dropped all its waiting bytes when its queue ran full. The
  reviewing agent found this by reading the code, and the attempt was refused. Tests for a full queue came afterwards, in
  [test_uart_queue.py](../../test/programs/test_uart_queue.py).
- Our check of the power grid reported 20 faults in a trial layout that were allowed crossings. It expected the words of a tool's report in another
  order, and its test had not noticed, because we had written the test's report ourselves. The test now uses a report from the real tool.

Every finished run is in [docs/ai-log](../ai-log/README.md), also the failed ones, with its cost and the attempts that were refused. [Three refusals](refusals.md) are told in full.

## Prior art

The parts of this idea are known, and so is their combination. XMOS chips have timed ports, the PRET research processors have
deadline instructions, and quantum control systems start pulses in named cycles. Other public entries in this competition also combine
timed pin events, a timing check of whole programs and hardware proofs, each in its own form.

What is particular to Modus is the form: one pin instruction carries its own deadline and waits for it, four threads share one core,
and the assembler itself refuses a program that could be late. In a short search on 26 December 2026 we found no public design in exactly this form.
[What we searched and found](prior-art.md) has the table, and says what we could not check.

## Limits

| Limit | Value at 60 MHz |
|---|---|
| Time between two events of a thread | 4 cycles or more |
| Fastest reaction to an edge | 11 cycles, 183 ns |
| SPI clock of the supplied program | 3.75 MHz |
| Program memory for all threads together | 256 words |
| Host clock `HSCK` for `onewire.asm`, `swd.asm`, `dali.asm` and `nec.asm` | It must rest at 0 while `HCS_N` is 1. With a clock wire shared with another device, `onewire.asm` and `swd.asm` gave wrong results in the model, without a fault flag. With the clock resting at 1, `dali.asm` reported 1 instead of 0 for "no answer", and `nec.asm` reported a frame only after the next one had begun, and lost that one |
| `nec.asm`, long host reads | The original receiver sampled every 32 cycles while looking for a high bit. It could miss every high of a 1.875 or 3.75 MHz host clock and lose the next frame. [W19](../ai-log/2026-12-29-W19.md) uses a bounded wait for the high level. The regression covers one broken frame followed by a good one during an eight-word read. A gap remains: if the host holds `HCS_N` and `HSCK` both low for more than about 1.6 ms while the next leader arrives, after a broken frame, that next frame can be lost without a fault flag |
| `nec.asm`, short pulses | Light or dark shorter than 60 cycles (1 us) can go unnoticed at the borders of its time limits |
| `mdio.asm` on a board | MDC is not in step with the chip, so a controller that holds MDIO for less than one cycle (16.7 ns) after the rising edge cannot be served safely. The answer changes 11 or 12 cycles after that edge, plus the delay of the pads |
| `mil1553.asm` | `uio[7]` must stay unconnected. After a message with too few data words, a command at the shortest gap may be missed; the contract allows it for the shortest gap; in the model it was reliable from 296 cycles on. Several pulses close together just before a command can hide that command |
| `recorder.asm`, a tool that writes down the changes of `uio[2]` and `uio[3]` | Changes of a pin must be at least 17 cycles (283 ns) apart. Faster ones can be lost, and nothing warns of it. A pulse of 16 cycles is lost if it begins in the very cycle in which a search runs out, about 1.1 ms after the search began. Each pin has room for about 115 changes, or for about 60 ms of silence. The decoder takes zeros at the end for unused memory, so it leaves out a last change that falls in the cycle where the counter `T` is 0. It uses threads 2 and 3, so it cannot run as it is beside a program in thread 2. [test_recorder.py](../../test/more/test_recorder.py) runs it in the model, and in RTL simulation beside `uart.asm` and `i2c.asm`; not checked beside `spi.asm` |
| `uio` pins that drive a 1 | A pulse to 0 of up to 39 ps is possible when driving starts or is stopped, in the simulated layout of 26 December |

10 Mbit Ethernet needs an event every 3 cycles and is out of reach.
