# What the scenarios w13_ps2_* expect of `ps2.asm`

The protocol is in [sheets/ps2.md](sheets/ps2.md). This file says what no protocol document can say. The rules of "All programs" in [README.md](README.md) hold too. These points are choices of this package (W20).

**A throwaway program was written against these demands, tried on the model and on the RTL.** It is not in the repository, so that the builder writes its own; what the trial showed about sizes and spare cycles is said below. It had 103 words and passed all scenarios.

- `programs/ps2.asm` with its `.hex` and `.cert.json`: `.org 85`, one entry, thread 2, at most 171 words, no data memory. Largest speedup 10.
- The chip is the **device**. What a key or a command means is the business of the host of the chip: the program moves bytes.

| Signal | Pin | Use |
|---|---|---|
| CLK | `uio[2]` | only pulled low or released |
| DATA | `uio[3]` | only pulled low or released |

These are the pins of SCL and SDA of `i2c.asm`: a board that has pull-ups for I2C has them for PS/2 too.

## Words

| Direction | Word | Meaning |
|---|---|---|
| `TX` | bits 7 to 0, the others 0 | send this byte. **The program computes the parity** |
| `RX`, bit 11 is 0 | `0x400` + 512 x parity bit + 2 x byte | the byte was sent: the host did not stop it before the 11th falling edge |
| `RX`, bit 11 is 1 | `0xC00` + 512 x parity bit + 2 x byte | a byte from the host was received and acknowledged |

**The words are what was on DATA**, first bit in bit 0: start, 8 data bits, parity, stop, and after a reception one look more. The chip can give the host only bits that it sampled from pins (`spec/isa.md` section 5.3), and these serve without a scratch pin:

| Bit | A byte sent, 11 looks | A byte received, 12 looks |
|---|---|---|
| 0 | start bit, 0 | DATA after the host let CLK go: its start bit, 0 |
| 1 to 8 | data | data |
| 9 | parity | parity, as the host sent it |
| 10 | stop bit, 1 | stop bit, 1; **0 if DATA was still low there** |
| 11 | no look: 0 | DATA after the acknowledge, when both sides have let go: 1 |

- Look at DATA at least 5 us after it was let go: a real line rises slowly. **The simulation does not show this**, its lines rise at once.
- **DATA low at the stop bit:** the word has 12 looks as always. The clocks that are added leave nothing in it. The host sees 0 in bit 10 and should send `0xFE`, as IBM asks.
- A byte with wrong parity is acknowledged and reported like any other. The host sees the bit and can send `0xFE`.

## What the program does

- **Idle.** Both lines released. A word in `TX` is sent when CLK has been high for 60 us and DATA is 1.
- **Stopped while it sends.** It lets go of both lines, keeps the byte, and sends the whole byte again when the lines are idle again. No result until the byte is through. The word is taken from `TX` once.
- **Asked to receive**, CLK = 1 and DATA = 0 after a stop: this goes first. It receives, reports, and then sends what waits, also a byte that was stopped.
- **DATA still low at the stop bit:** no acknowledge yet. It makes more clocks with the same times, looks at DATA in each high half, and acknowledges in the clock after the first one with DATA = 1. It has no limit for their number: the host ends them by letting DATA go, or by a stop.
- **Stopped while it receives**, before the falling edge of the acknowledge clock (the 11th, or later with a low stop bit): it lets go and forgets the bits. No result.
- A stop that ends without a request, while nothing is to be sent, changes nothing.

## Times

At speedup 1. The scenarios divide them by 10, one does not.

| Time | Cycles | Judged |
|---|---|---|
| CLK low, CLK high between two clocks | 2,400 each (40 us, 12.5 kHz) | exactly |
| DATA moves after the rising edge, also for the acknowledge and its end | 1,200 (20 us) | exactly |
| Start bit to the first falling edge | 1,200 | exactly |
| CLK high before the start bit | 3,600 (60 us) or more; at most 12,000 if the word is there and the lines stay idle | against the 3,000 of the sheet; the upper limit loosely, by the reads of the host |
| The first clock after a request | 1,200 to 12,000 after the host let CLK go. The sheet counts its 900,000 from the moment the host **pulled** CLK, so this keeps it as long as the host holds CLK for at most 888,000 (14.8 ms) | against the sheet; the 12,000 loosely, by the reads |
| **Look at CLK while sending and receiving** | in every high half between two clocks, also in those that a low stop bit adds, 900 to 1,200 after the rising edge. If CLK is 0 then, no more clock, and both lines are free within 600 more | by hosts that pull CLK up to 1,500 before a falling edge |
| **Look at DATA while receiving** | **300 to 1,200 after the rising edge (5 to 20 us), never at the edge**: the host may move DATA until 60 after it. The look at the stop bit decides about the acknowledge, which begins at 1,200, so it comes a little earlier: 300 to 1,000 | by hosts that move DATA 1 cycle after the falling edge, late in the low half, and 56 after the rising edge |
| Result | in `RX` within 6,000 after the last rising edge | by the reads of the host, loosely |

The worst case: the host pulls CLK right after a look at 900. The program makes one more clock, looks again at most 5,100 cycles after the host pulled, and has let go after 5,700. The shortest stop lasts 6,000.

A stop that begins less than 25 us before a falling edge may be noticed one clock later. **If that falling edge is the 11th, both sides may disagree** whether the byte went through; the protocol has this gap by itself. No scenario stops there.

**A stop right before the start bit** has a gap too. By `spec/isa.md` sections 4.3 and 7.4 a certified program needs at least 12 cycles from the last look at CLK that can still hold the start bit back to the start bit itself: the look, one instruction, a `JMP`, the change of the pin. So a pull 0 to 11 cycles before the start bit is no fault.
The judge takes that frame as stopped with 0 clocks, and the stop must be noticed like any other. These are cycles of the chip, which the speedup does not divide. The model showed the same: the quickest program that the assembler accepts still started for a pull 11 cycles before, and no longer for one 12 before.
From 12 cycles on the judge refuses the start bit, although a program that looks less often may not see the host in time there. **So a scenario must not pull CLK on an idle line while a byte waits, when the start bit can be due.** None does.

**For the durations** one `LDW ... in` with 1,200 in a step register serves: all times that are judged exactly are multiples of it. It must hold the range 120 to 1,200. The look at the stop bit needs a shorter step; the trial used a second one, 600 with the range 60 to 600.

## What the chip can do, and the reserve

| Demand | Estimate |
|---|---|
| The time between two events | 1,200 cycles are 300 slots, with speedup 10 still 30. Nothing here is tight |
| Parity | `CRC rd, rs` with 1 in `rs` keeps the parity of all bits taken so far in bit 0 of `rd` |
| Idle: wait for CLK high for 60 us, and see a request or a word meanwhile | `WAIT CLK=0, to=r` finds a stop; a loop with `NOW` and `SET` looks at both lines. The most difficult part to write, not to time |
| Size | 103 words in the trial, 68 below the limit |

## The scenarios

| File `w13_ps2_` | What it shows |
|---|---|
| `send` | bytes with all kinds of parity, back to back |
| `real_time` | one byte in each direction with the times undivided. The first waits while the host holds CLK. With divided times the instructions between two events take so long in comparison that a pause of only 40 us passes; here it does not |
| `inhibit_idle` | the host holds CLK while a byte waits, and lets go for too short a time in between |
| `inhibit_frame` | stops after the 1st, 5th and 10th falling edge: each time the whole byte comes again |
| `inhibit_after` | a stop right after the 11th falling edge: the byte went through |
| `receive` | bytes of the host with all kinds of parity, DATA moved early |
| `receive_late_data` | the same with DATA moved late in the low half |
| `receive_settling_data` | the times undivided, and DATA moved just before 1 us after the rising edge |
| `receive_low_stop` | DATA still low at the stop bit, for 3 clocks and for 1; one byte is stopped in such a clock. Then `0xFE`, and the byte again |
| `receive_wrong_parity` | acknowledged and reported with its parity bit |
| `receive_stopped` | the host stops its own byte, and sends another one |
| `command` | a command that comes in the middle of a frame: it is received, then the stopped byte comes again. Another command, and an answer to it |
| `beside_uart` | beside `uart.asm` |

## Not checked

- **What a PC makes of a stopped byte that comes before the answer to its command.** Real hosts may take the next byte for the answer. The words have no way to drop a waiting byte; the host of the chip can only avoid it by waiting.
- **The answer to a command within 20 ms** after the host of the bus let CLK go (sheet). What a command means is the business of the host of the chip, so keeping this limit is too. The program leaves it most of the time: the word is in `RX` at most 68,400 cycles (1.14 ms) after CLK was let go, plus 4,800 for each clock with a low stop bit, and a byte in `TX` begins
  at most 0.2 ms after it arrived if the lines are idle.
- That a look at a request comes at least every 10 ms while the program is idle. The program looks all the time; the scenarios show it only by an answer within 12,000 cycles.
- Rise times of the lines. A program that looks at a line right after it let go would pass here and fail on a board.
- That a stopped reception leaves no word: seen only because the next word that the host reads is the right one.
- What DATA does in the first 100 us of a stop, while the host holds CLK: nobody looks at it then.
