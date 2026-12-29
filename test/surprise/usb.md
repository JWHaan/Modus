# What the scenarios w13_usb_* expect of `usb.asm`

The protocol is in [sheets/usb.md](sheets/usb.md). This file says what no protocol document can say. The rules of "All programs" in [README.md](README.md) hold too. These points are choices of this package (W21).

**This program sends packets. It is not a USB device and must not be called one**, in no text: it does not look at the bus, does not receive and cannot answer.

**A throwaway program was written against these demands, tried on the model and on the RTL.** It is not in the repository, so that the builder writes its own; what the trial showed about sizes and spare cycles is said below. It had 84 words and passed all scenarios; its tightest event had 0 spare cycles. The program in `spec/isa.md` section 8.5 sends bytes with check bits that the host has worked out. Here **the chip does the protocol work**: the PID with its inverse, the check bits, the stuffed bits and the end of the packet.

- `programs/usb.asm` with its `.hex` and `.cert.json`: `.org 85`, one entry, thread 2, at most 171 words, no data memory. Largest speedup 1: a bit is always 40 cycles, so no `LDW ... in` is asked for.

| Signal | Pin | Use |
|---|---|---|
| D+ | `uio[4]` | driven during a packet, else released |
| D- | `uio[5]` | the same, always together with D+ |

## Words of the host (`TX`)

| Word | Contents |
|---|---|
| 1 | bits 3 to 0: the PID without its inverse. Bits 14 to 8: number of payload bits: 11 for a token, 8 x bytes (0 to 64) for data, 0 for a handshake. The others are 0 |
| 2 and more | the payload, 16 bits in each word, **bit 0 first on the wire**: `(bits + 15) / 16` words, rounded down. The unused high bits of the last word are 0 |

- A token: address in bits 6 to 0, endpoint in bits 10 to 7. Data: the first byte in bits 7 to 0, the second in bits 15 to 8.
- The PID says which check bits follow: bits 1 to 0 are `01` for a token (CRC5), `11` for data (CRC16), `10` for a handshake (none). Other PIDs never come.
- **The host writes all words of one packet in one write**, 1 to 5. They arrive 256 cycles apart and `TX` holds 4, so the program takes the first word within 700 cycles of its arrival. It need not wait for the others: SYNC and PID last 640 cycles, and
  each payload word lasts at least 640.
- The host writes the next packet after it has read the result, or at once behind the first one if both together have at most 4 words.

## Results (`RX`)

One word for each packet, **2**, after its end. It is what the program saw on its own lines in the last J: D+ (0) in bit 0, D- (1) in bit 1. So no scratch pin is needed.
Look in the middle of that J, not in the cycle in which the level changes: pads and wires have a delay, which **the simulation does not show**.

## Times

| Time | Cycles | Judged |
|---|---|---|
| Each edge of a packet | exactly a multiple of 40 after the first one; both lines in the same cycle | every edge, tolerance 0 |
| SE0, last J | exactly 80 and 40, then both lines are released in the same cycle | exactly |
| J before the first K | 0 to 80. The lines were released before, so the first change of the outputs may already be the K | as an upper limit |
| First word in `TX` to the first K | at most 1,000 | loosely, by the reads of the host |
| Last J to the next K | at least 80 | as a minimum |
| Result | in `RX` at most 400 after the last J began | loosely |

The host must know that the bus is free. The program does not look.

**The bit rate depends on the board.** 40 cycles at 60 MHz are exactly 1.5 Mbit/s. A low-speed device may be 1.5 % off, a host only 0.05 %. Tokens come only from a host, so a board on which this program sends them needs a clock that is right to 500 ppm. The judge uses the limit of a host as soon as a token is expected.
It applies it to the numbers of the scenario and to the clock that was recorded, as an average over the whole run after reset. A single period may be 0.1 % off, as with all protocols. The clock of the test bench says nothing about the one on a board.

## What the chip can do, and the reserve

One bit is 10 instructions. From `spec/isa.md` sections 7.4 and 8.5:

| Way | Instructions | Reserve |
|---|---|---|
| A payload bit | the 5 of section 8.5 (`BIT`, `JMP`, `SET`, the count of ones, the end of the loop) and `CRC` | 6 of 10 |
| A stuffed bit | has a bit time of its own | ample |
| From the last bit of a field to the first of the next: load the count, start the check register or invert it, `PUT OSR` | at most 9 between two events, with the parts of the next bit | **the tight place**, all 9 used in the trial where a data packet has no payload; prepare values in registers before the packet |
| Size | 84 words in the trial | 87 |

`CRC rd, rs` steps a register over the last bit taken (`LB`), with `0x14` or `0xA001` in `rs`. **The check bits need stuffing like all others**, so they should go through the same loop.
Registers: count of ones, check register, polynomial, count of bits, step, and what the program keeps for the change of field: 6 to 8 of 8.

## The scenarios

| File `w13_usb_` | What it shows |
|---|---|
| `handshakes` | ACK, NAK, STALL |
| `tokens` | SETUP, IN and OUT with different addresses, published check bits, one with a stuffed bit |
| `data` | 8 bytes with published check bits, 0 bytes, 1 and 3 bytes, DATA0 and DATA1 |
| `stuffing` | ones only; check bits that are stuffed; a stuffed bit right before the end of the packet |
| `two_waiting` | a second packet is in `TX` when the first one ends; both together have at most 4 words |
| `beside_uart` | beside `uart.asm` |

## Could the chip receive and answer? Slot arithmetic, nothing built or tried

At low speed one bit is 40 cycles = 10 instructions of one thread.

**The turnaround looks possible.** A device must begin its answer at most 6.5 bit times after the end of the packet (7.1.18 of the specification; 7.5 with a fixed cable), and not before 2.
6.5 bit times are 260 cycles = **65 slots**. Noticing the end costs up to 2 slots (`WAIT` ends 2 to 5 cycles after the edge). To decide: compare the address (3), tell the PIDs apart (6), choose what to send (6), and drive J (2), together about 20. If the CRC5 of a token is checked only now, it adds 16 bits x 3 = 48 slots in a loop,
together 68, **too many**; unrolled 16 x 2 = 32, together about 52 of 65. A CRC16 over 8 bytes does not fit here at all and has to run along with the bits.

**Receiving every bit in one thread looks not possible** with a plain loop:

| For each bit | Slots |
|---|---|
| find the edge or its absence: `WAIT` with a limit, `JMP TO` | 2 |
| see SE0: look at both lines | 2 to 3 |
| count ones, drop a stuffed bit | 2 |
| put the decoded bit into a word: `ISR` takes only levels of pins, not the difference of two levels, so this needs `SHR` and `ADDI` or `OR` | 2 |
| CRC: `CRC` works on `LB`, which also comes only from pins or `OSR`; by hand it is a test, a shift and an `XOR` | 3 |
| count bits, store a word at its end | 2 |
| together | **13 to 14, of 10** |

Two ways out, both open: split the work between two threads that hand over through data memory (one finds bits, the other one checks and answers), or put the raw levels into `ISR` and decode a word at a time, where the stuffed bits are the trouble.
Either takes most of the 256 words, so **not beside `uart.asm`**, and the 171 words of this package are not enough for a device. A sender in the same chip also has to be ready within the same 65 slots.
So: the time to answer is not the obstacle, the work for each bit is. A clear answer needs a trial.

## Not checked

- Voltage, slew rates and the crossing point of the two lines. The pins of the chip are no USB drivers.
- That the bus is free.
- Everything else that a host does: the keep-alive in each frame, the preamble in front of a hub (sheet). **Sending tokens does not make the chip a host.**
- PIDs that a program does not know, and payloads of other lengths.
