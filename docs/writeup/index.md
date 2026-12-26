# Modus: protocols as programs, with time as part of the instruction

**Status, 26 December 2026.** Trial layout 5 meets 60 MHz (72.7 MHz in the slow corner) and passes Tiny Tapeout's precheck.
Its netlist equals the source in all 2,502 compared points (2,298 registers, 204 bits to pins or memories), given a reset of at
least 4 cycles. It is a trial layout, and its settings are not on `main` yet. There is no silicon.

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
  threads cannot disturb each other's timing, and four protocols can run at once.
- **Every instruction takes one slot**, taken branches too. There is no stall and no branch penalty, which is what makes it possible to
  count a program's time.
- **Inputs keep a short history.** `WAIT` does not only see that a level came; it gives the exact cycle in which it came, and the next
  output can be timed from there.
- **Pins have owners.** A thread claims an output pin. No other thread can move it.
- **A host link** loads one thread while the others run. It is fixed hardware and not one of the emulated protocols.

[spec/architecture.md](../../spec/architecture.md) and [spec/isa.md](../../spec/isa.md) define all of it to the cycle.

## What was checked, and how far

### Proofs

The manifest lists 109 proof tasks. For each there is a check that the interesting case can be reached, and each
planted bug must make its proof fail; there are 299 of these in [formal/manifest.yaml](../../formal/manifest.yaml).

| Property | Result |
|---|---|
| An action that starts in time moves its pin in the named cycle, for each pin and thread | Proved for all time in [pins.sby](../../formal/pins.sby) and [core.sby](../../formal/core.sby) |
| A pin changes only by its owner's action, its owner's stop or reset | Proved for all time in [pins.sby](../../formal/pins.sby) and [core.sby](../../formal/core.sby) |
| No pin has two owners | Proved for all time in [owners.sby](../../formal/owners.sby) |
| Each word does what the specification says | Proved for all time, from any state, in [core.sby](../../formal/core.sby) |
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

- The three programs are tested with tolerance 0 in scenarios such as [this one for UART](../../test/scenarios/w12_uart_115200.yaml): a
  judge that knows only the protocol compares every edge with the cycle it should be in. The judges are in [oracle](../../oracle/README.md).
- Each scenario runs on the RTL in Icarus and in Verilator, and on the netlist that synthesis makes.
- UART and SPI are tested at the same time in one chip, with tolerance 0 for both, in [w12_uart_and_spi](../../test/scenarios/w12_uart_and_spi.yaml).
  Then [SPI hangs in its first frame](../../test/scenarios/w12_uart_while_spi_hangs.yaml), and then
  [the UART input gets garbage](../../test/scenarios/w12_spi_while_uart_gets_garbage.yaml): the other bus must not move by a cycle.
  We planted twelve faults that let one thread disturb another, seven in the chip and five in the model, and these tests found all twelve.
  The two programs share the data memory, so one of them had to be moved to other words. The chip does not check that.
- Random programs run on the RTL and on a separate Python model, and the two traces must agree in every cycle. See
  [test/random](../../test/random).

### What is not checked

- There is no silicon, and the chip has not run on an FPGA.
- The final layout is not built. No timing number of a trial layout is a result of the final chip.
- No run with delays was made on the netlist of a finished layout.
- IR drop was done only for the typical corner, and the trial used one RC corner.
- The assembler's method, section 7 of [spec/isa.md](../../spec/isa.md), has a machine-checked proof in
  [formal/method](../../formal/method/README.md), with its assumptions listed there. Outside it are the search in the assembler,
  whose results are checked for our programs and for random ones only, and the induction over the length of a run, which is argued
  in words.
- The guarantee ends at the pin register. Delay in pads and on the board comes on top.

## The layout

Trial layout 5 of 26 December 2026 is 8x4 tiles in IHP 130 nm with two SRAM macros. GitHub Actions built it on a trial
branch, and all jobs were green. It is a trial: its settings (`src/config.json`, `info.yaml`, `src/ram_256x16.v`) are not
on `main` yet.

![Trial layout: a wide die with the logic cells in one cluster left of the middle, two memory macros below them at the bottom edge, and no logic in the right part](../images/layout.png)

It is a drawing made from the layout file, not a photo.

| What one sees | What it is |
|---|---|
| Two orange and yellow blocks at the bottom | The two memories, ready-made by the foundry, 256 words each: one for programs and one for data |
| The speckled green cloud | Our logic, 19,770 cells. Nobody drew its shape: the tool puts cells that exchange signals close together, because short wires are faster |
| The paler patch in the cloud | Fewer logic cells |
| The grey area, mostly on the right | Filler cells that compute nothing |
| The thin frame | The edge of the 8x4 tiles, about 1.72 mm x 0.71 mm |

| Item | Result of the trial |
|---|---|
| Area used | 33.1 %, with 19,770 logic cells (fillers not counted) and 2,296 flip-flops |
| Speed, slow corner | 72.7 MHz for a target of 60 MHz (setup slack +2.84 ns at a period of 16.6 ns) |
| Smallest hold slack | 0.27 ns, in the fast corner |
| Layout against netlist (LVS) | Match |
| Antenna, slew and capacitance | Clean |
| Magic rule check | 58,587 boxes, all inside the foundry's memory macros |
| Tiny Tapeout precheck, with the full KLayout rule check | Passed |

The build compares the Magic boxes with a fixed list, and any other box fails it. Afterwards, all 21 test scenarios (UART,
SPI, I2C, UART and SPI at once, host link, all threads and pins) ran on the finished netlist in Icarus on a Mac and passed the same judges as the
RTL.

Yosys also compared the finished netlist with the source, register by register: 2,298 registers and 204 bits that go to pins or
memories, no difference. This needs a reset of at least 4 cycles, and the 512 bits of FIFO data, which have no reset, start with
the same values on both sides. We then put one wrong gate into each of eight copies of the netlist. The comparison refused all eight.
Up to six of the scenarios per copy noticed only four, so a netlist that passes its scenarios can still be wrong.

What these results do not show:

- They are not results of the final chip, and the logs of these runs are not in this repository.
- LVS treats the memories as black boxes, so it does not compare their insides.
- The netlist runs and the comparison had no delays. Their cell models were written by the project from the cells' names, not by the foundry.
- Tiny Tapeout's gate-level job is only a smoke test: it looks for defined outputs after reset.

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

Each accepted run is in [docs/ai-log](../ai-log), with its cost and the attempts that were refused.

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

10 Mbit Ethernet needs an event every 3 cycles and is out of reach.
