# What the scenarios w13_jtag_* expect of `jtag.asm`

The protocol is in [sheets/jtag.md](sheets/jtag.md). This file says what no protocol document can say. The rules of "All programs" in [README.md](README.md) hold too. These points are choices of this package (W20).

**A throwaway program was written against these demands, tried on the model and on the RTL.** It is not in the repository, so that the builder writes its own; what the trial showed about sizes and spare cycles is said below. It had 74 words, passed all scenarios, and its tightest event had 2 spare cycles at 2 MHz.

- `programs/jtag.asm` with its `.hex` and `.cert.json`: `.org 85`, one entry, thread 2, at most 171 words, no data memory. Largest speedup 2.

| Signal | Pin | Use |
|---|---|---|
| TCK | `uio[5]` | always driven once the program runs, rests at 0 |
| TMS | `uio[6]` | always driven once the program runs |
| TDI | `uio[7]` | always driven once the program runs |
| TDO | `ui[2]` | input only |

TCK and TMS are on the pins on which `swd.asm` has SWCLK and SWDIO, because debug connectors share them. They are `uio` pins on purpose: before the program runs they are released, and the pull-ups hold TMS at 1. A `uo` pin would drive a level that nobody chose.
Do not connect a real CAN or MIL-STD-1553 board at the same time: their programs use `uio[7]` as a scratch pin.

## Words of the host (`TX`)

Bits 15 to 12 of a command say what to do, bits 11 to 0 are a number *n*.

| Bits 15 to 12 | The program | Then come | Results in `RX` |
|---|---|---|---|
| 0 | five clocks with TMS = 1, then one with TMS = 0. *n* is 0 | - | - |
| 1 | shifts *n* bits, 1 to 4,095, through the instruction registers | `(n + 15) / 16` data words for TDI, rounded down | as many words from TDO |
| 2 | the same through the data registers | the same | the same |
| 3 | *n* clocks, 1 to 4,095, with TMS = 0 | - | - |

- Bit 0 of the first word goes first, in both directions. In the last word the unused high bits are 0, for TDI by the host and for TDO by the program.
- The host begins with a reset. Every operation ends in Run-Test/Idle, by the shortest way through the states (the sheet has it).
- **A long scan is a stream.** The host never has more than 4 words in `TX`; it adds words while the scan runs. If the next word is not there yet, **TCK rests at 0** until it comes.
- **If `RX` is full**, the program rests with TCK at 0 until there is room. Here the host may be as slow as it likes, unlike with the other programs. A word may not be lost.
- TCK may rest only at the begin of an operation, before each sixteenth bit of a scan (bits 0, 16, 32, ...), and after the last bit of a scan before the way to Update. The judge refuses a rest at any other place.

## Times

| Time | Cycles | Judged |
|---|---|---|
| Ready: TCK = 0, TMS = 1, TDI = 1, driven, in one change | within 1,000 after its start | the time as an upper limit; the one change exactly: all three are driven from the same cycle on, at these levels |
| TCK high | 30, exactly | every clock |
| TCK low | 30, exactly; at least 30 where it may rest | every clock |
| TMS and TDI move | together with the falling edge of TCK, or after a rest at least 30 before the rising edge. **Each of them at most once between two rising edges**, also where TCK rests | every change |
| TCK goes on after a rest | within 400 when the word is there and `RX` has room | loosely, by the reads and writes of the host |
| TDO is taken | in the cycle in which TCK rises | by devices that move TDO 1 cycle after the falling edge, and 1 cycle before the rising one, and by a TDO that is wrong from 2 cycles after the rising edge on |

With speedup 2 all of these are 15 (2 MHz). The words that hold these times are `LDW ... in`, as README.md asks.

While no operation runs, TMS and TDI may have any level, but they move only as the table says.

## What the chip can do, and the reserve

From `spec/isa.md` sections 4 and 7.4. One instruction is 4 cycles, and between two pin events that are 15 cycles apart there is room for 2 other instructions, with 30 cycles for 6.

| Demand | Estimate | Reserve |
|---|---|---|
| One bit: `OUT` with TDI, TCK = 0 and the `in` flag; `SET` TCK = 1; a count of the bits; the test for the end of a word | 2 timed instructions, 2 others | at 2 MHz 2 of the 4 free slots |
| The last bit needs TMS = 1 together with its TDI | the count must be tested one bit ahead | the tight place: one more way through the loop |
| TDO in the cycle of the rising edge | the snapshot of the `SET` that raises TCK | exact |
| The next word, or `RX` full | TCK rests, `NOW` begins a new time base | none needed |
| Size | 74 words in the trial | 97 |

On a board the pads and the wires add their delay to TDO, about 10 ns round trip in the chip by `spec/architecture.md` section 5.3. At 2 MHz the device has 250 ns less that; the scenario with the late device leaves nothing for it.

## The scenarios

| File `w13_jtag_` | What it shows |
|---|---|
| `idcode` | reset and IDCODE at 1 MHz, once more at the end |
| `registers` | instructions, BYPASS, a data register that is written and read back, idle clocks, at 2 MHz |
| `chain` | three devices, one without IDCODE: the numbers of all, then BYPASS in two and a register in the third |
| `lengths` | scans of 1, 15, 16, 17, 31 and 33 bits |
| `long_scan` | 300 bits, more words than the FIFOs hold; the host is slow in writing and in reading |
| `late_device`, `early_device` | TDO moves 1 cycle before the rising edge, and 1 cycle after the falling one; at 2 MHz |
| `from_shift` | the device begins in Shift-DR, so four clocks are no reset |
| `spikes` | TDO has the wrong level for a moment between the edges, in the low and in the high half. A look 2 cycles before the rising edge or 2 after it fails here, one of 1 cycle before or after is still right |
| `no_device` | nobody drives TDO |
| `beside_uart` | beside `uart.asm` |

## Not checked

- A choice by the TAP states that is legal but longer than the shortest way is refused, though a device would not mind.
- Pause-IR and Pause-DR are never used: the clock rests instead. A device that needs a running TCK is not served.
- When the results are in `RX`, apart from the reads of the host that come later.
