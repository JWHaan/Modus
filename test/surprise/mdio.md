# What the scenarios w13_mdio_* expect of `mdio.asm`

The protocol is in `sheets/mdio.md`. This file says what no protocol document can say. The rules of "All programs" in `README.md` hold too. These points are choices of this package.

## `mdio.asm`

- `programs/mdio.asm` with its `.hex` and `.cert.json`: `.org 85`, one entry, thread 2, at most 171 words, no data memory.
- The chip is one PHY. The registers live in the host: it gives the values of reads in advance and hears of each write.

| Signal | Pin | Use |
|---|---|---|
| MDC | `ui[2]` | input only |
| MDIO | `uio[6]` | released, except while the program answers a read |

`uart.asm` uses `ui[3]` and `uo[4]`, so these pins are free beside it.

### Words of the host (`TX`)

| Word | Meaning |
|---|---|
| the first one after the start | the PHY address in bits 4 to 0; the other bits are 0 |
| every later one | the 16-bit value for the next read of our address, in the order given |

The host does not say which register a value is for: it knows the order of the reads.

- The program takes one value for each read of its address that it answers, and none for anything else.
- **A read with no value in `TX`** is not answered: MDIO stays released and the controller reads `0xFFFF`. It is still reported. A value that comes later is for the next read. Taking from an empty `TX` sets a fault, so look first.
- The scenarios put a value into `TX` before the first preamble bit of its read, or after that frame has ended. So the program may look and take at any time between the end of REGAD and the first TA bit, or earlier.
- The address does not change after it was taken.

### Results (`RX`)

| Frame | Words |
|---|---|
| read of our address, answered or not | one: the 12 bits after ST as a number, first bit on the wire highest: `0x800` + 32 x address + register |
| write to our address | two: `0x400` + 32 x address + register, then the data |
| anything else | none |

Words come in the order of the frames. Each one is in `RX` within 300 cycles after the last rising edge of its frame. The host reads before a fifth word comes.

### Times

| Time | Cycles | Judged |
|---|---|---|
| Ready: the address is in `TX` to the first rising edge of MDC that counts | at most 800 | by the first frame |
| Rising edge of MDC to each change of the program on MDIO (TA 0, data, release) | 0 to 18. Any value, and it may differ from bit to bit | every change |
| MDIO of the controller is taken | at the rising edge. It is stable from at least 1 cycle before it to 2 cycles after it | by the controllers with setup 1 and hold 2 |
| MDC | high and low at least 10, period at least 24, and it may stop for any time | by controllers at these ends and at 150 kHz with stops |
| Preamble that must be enough | exactly 32 ones, also directly after our own read or write | by frames without a gap |

- **Speedup.** MDIO is fast and no time of it is divided or slowed: the largest speedup is 1 and no scenario uses `speed`. So this contract asks for no `LDW ... in`. The delay after MDC is the program's own choice inside the limit.
- A preamble count must not lose a clock after a frame of our own. After a frame that is left alone, the program may take some clocks to start again, as long as it counts the 32 ones of the next preamble.
- A wrong ST or OP, a short preamble or another address: no drive, no result, no value taken. Wait for a new preamble.
- The TA bits of a write are not checked.
- No fault flag may be set at the end.

### What the chip can do, and the reserve

From `spec/isa.md` sections 4 and 7.4. One instruction is 4 cycles.

| Demand | What the chip needs | Reserve |
|---|---|---|
| Change MDIO within 18 cycles of MDC | From a `WAIT` for the edge to a `SET` or `OUT`: 11 cycles with no instruction between, 15 with one. **Two instructions give 19: too late** | with 11: 7 cycles; with 15: 3 cycles in the simulation |
| The same on a board | MDC is not in step with the chip. Count one cycle more: 12 or 16 cycles = 200 or 267 ns. Pads and wires come on top (round trip about 10 ns by `spec/architecture.md` section 5.3) | 100 or 33 ns |
| Take MDIO at the edge | The snapshot of the `WAIT` that found the edge. The instruction directly after the `WAIT` does not see it yet | setup 1 cycle: 0 to spare. Hold 2 cycles: 1 to spare |
| Follow MDC at 2.5 MHz | 24 cycles per bit: a `WAIT` and up to 5 other instructions | depends on the code |
| Lose no clock after our own frame | After the release, or after the last data bit of a write, the next rising edge can be 6 to 24 cycles away | small; see below |
| Report within 300 cycles | a `PUSH` | more than 250 cycles |

On a board a controller with less than 16.7 ns of hold cannot be served safely. The sheet explains why. No scenario asks for it.

**Feasibility, checked by the assembler only.** A throwaway program that follows these rules (about 100 words, output delay 15 cycles, unrolled around the last bit of a write) was accepted with all its deadlines. It was not
run, and it is not part of this package. It had no spare cycle in the first `WAIT` after a write. A `WAIT` in a loop without `NOW` needs a step of at least 4 cycles per instruction of the loop.

## The scenarios

| File `w13_mdio_` | What it shows |
|---|---|
| `registers` | normal use at 2.5 MHz, frames back to back, a second value given between |
| `short_high` | MDC high 10 cycles; setup 1, hold 2; the line is wrong in between |
| `short_low` | MDC low 10 cycles; the same setup and hold |
| `clock_stops` | 150 kHz, MDC stops in every part of a frame |
| `other_phys` | other addresses, one bit apart too; another PHY that drives 1 cycle after the edge |
| `wrong_frames` | ST 00, OP 11, OP 00, 31 ones (MDIO has no checksum or parity) |
| `nobody_there` | reads that nobody answers, among them ours without a value |
| `glitches` | wrong levels on MDIO between rising edges |
| `address_31` | address 31, registers 0 and 31, data all 0 and all 1 |
| `address_0` | address 0, beside frames for 1 and 16 |
| `beside_uart` | beside `uart.asm` |

## Not checked

- **When a result is in `RX`**: the 300 cycles are seen only through reads of the host that come much later.
