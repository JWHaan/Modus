# W13: what the CAN scenarios expect of the programs

The protocol is [sheets/can.md](sheets/can.md). This file says only what no protocol document can say: the pins, the words between host and program, and the times that the scenarios hold a program to.
All of it is a choice of this package. Times are cycles of `clk` at 60 MHz.

**No program has been written or assembled against these demands.** The slot counts below are estimates from `spec/isa.md`.

## Two programs

`can_send.asm` sends one frame for each request. `can_receive.asm` receives, acknowledges and reports. Each has its own 171 words.

Why two: a sender needs stuffing, CRC, arbitration and the host words; a receiver needs destuffing, CRC, the length from the DLC, the ACK and the results. One program would need both loops in 171 words,
and on lost arbitration it would have to turn into a receiver within one bit (30 instruction slots) with 8 registers. The price: a node runs one of the two, and **after lost arbitration it does not receive the winner's frame**.

- `programs/can_send.asm` and `programs/can_receive.asm`, each with `.hex` and `.cert.json`, built with `modus-asm build`.
- Each has `.org 85`, **one entry, for thread 2**, at most 171 words, and uses no data memory. So each can run beside `uart.asm` without any change.
- Pins: **TX `uo[6]`** (0 is dominant, rests at 1), **RX `ui[7]`** (the bus, own TX included). `uart.asm` uses neither. Each program may also claim the scratch pin `uio[7]` (below); no other pin is claimed.
- No speedup: a frame lasts at most 3 ms, so every scenario runs at 500 kbit/s. No time is divided, so no `LDW ... in` is required. A program may still load its times with `LDW`.
- No fault flag may be set at the end, and `TX` must be empty.

## The scratch pin `uio[7]`

**The chip can send the host only bits that it sampled from pins**: `PUSH` writes `ISR`, and only `IN` (and the `in` flag) fill it (`spec/isa.md` sections 4.4 and 5.3). A result that is no received bit, such as the result of a frame or the status of a reception, needs a pin to go through.

- The program **may** claim `uio[7]` as a push-pull output, put the wanted bit on it and sample it back through an input lane. `test/surprise/test_programs.py` allows the claim as an optional one and no other pin.
- `uio[7]` may have any level at any time and no check judges it. It needs no part on the board, but **nothing else may be connected to it**.
- A program must not take constants from the pins of the host link (`ui[4]`, `ui[5]`, `ui[6]`, and their copies `ui[0]`, `ui[1]` in the scenarios), because the host may use the link at any moment, nor from an open pin.
- **At least two instructions stand between the `SET` (or `OUT`) and the `IN`.** The first of them is timed and its deadline is at least 4 cycles after the deadline of the `SET` with a step (`SET +A`), at least 8 with `ADV n` before it; the second is any instruction. For example:

      SET  lane=1        ; uio[7] is 1 from cycle D on
      SET  +A            ; keeps every pin; takes the snapshot of cycle D + A, A >= 4 (A >= 8 if an ADV n stands before it)
      NOP                ; the instruction directly after a timed one still sees the older snapshot
      IN   lane          ; sees the snapshot of cycle D + A

  Why: `IN` reads the snapshot of the last timed instruction that ended 8 or more cycles before it starts (`spec/isa.md` section 4.3). With only one instruction between, `IN` gets the snapshot of the `SET` itself,
  taken in cycle D, the cycle in which the pin changes. A program must not rely on seeing its own output in that cycle (`spec/architecture.md` section 5.3: pads add about 10 ns round trip, and the line its rise time).
  The later deadline removes that. **The simulation cannot notice a program that breaks this rule, because it has no pad delay: it is the author's duty.** A `SET` without a step keeps the deadline, is late, and sets `LATE`, so the second timed instruction needs a step or an `ADV` before it.
  In `can_send.asm` and `can_receive.asm` no result has a tight deadline: there are hundreds of cycles.

## `can_send.asm`

The host writes one frame as words. The program computes stuff bits and CRC.

| Word | Contents |
|---|---|
| 1 | the first 16 bits of the frame, bit 15 first: SOF (0), ID10 to ID0, RTR (0), IDE (0), r0 (0), DLC3 |
| 2 | bits 14 to 8: number of data bits, 8 x DLC (0 to 64); bits 2 to 0: DLC2, DLC1, DLC0; the others 0 |
| 3 to 6 | `(DLC + 1) / 2` data words, rounded down: the first byte in bits 15 to 8, the next in bits 7 to 0. With an odd DLC the last low byte is 0 |

Example, identifier `0x123` with `0x11 0x22`: `0x1230 0x1002 0x1122`.

**The host writes all words of one frame in one write, up to 6.** This differs from the other W13 programs, where the host never puts more than 4 words into `TX`. The words arrive 256 cycles apart and `TX` holds 4,
so the program must take each of the first two words **within 500 cycles** of its arrival while it waits for a frame. (The fifth word arrives 1,024 cycles after the first.) The data words may stay in `TX` until they are sent.
The host writes the next frame only after it has read the result.

One result in `RX` for each frame:

| Result | Meaning |
|---|---|
| 1 | sent, and the ACK slot was 0 |
| 2 | sent, and the ACK slot was 1. The program does not send again |
| 3 | arbitration lost. The program does not send again. **All words of this frame are out of `TX` before the result is in `RX`** |

| Time | Demand | Judged | What the chip can do, and the reserve |
|---|---|---|---|
| SOF | recessive RX for **17 bit times (2,040 cycles)** before it, whatever was on the bus before (see below). Up to 60 cycles before its SOF the program need not see a dominant level any more; no scenario depends on it. At most 2,700 cycles after the later of: word 2 in `TX`, bus recessive | the judge wants 1,314 cycles and, after a frame that it saw, also the winner's after lost arbitration, 3 bit times after its EOF (`w13_can_send_after_unacked`: together 17 bit times); the upper end only loosely, the read comes over 20,000 cycles after the write | `WAIT RX=0, to=r` with r = 2,040 finds a quiet bus. About 650 cycles of reserve |
| Each edge of TX in a frame | **exactly** 120 x k cycles after the SOF edge | every edge, tolerance 0 | `OUT` and `SET` are exact. A stuff bit is `SET TX=t` |
| Look at RX (arbitration, ACK) | once in cycles 72 to 105 of the bit, counted from the program's own bit begin | partly: pulses on the bus at cycles 15 to 71 and 108 to 115 of single bits | With the look at 90: from `OUT` to the look, 90 cycles, room for 21 instructions; from the look to the next `OUT`, 30 cycles, room for 6. Estimated need: 10 to 14 for CRC, stuffing and counting, 3 for the arbitration test. Reserve about one third |
| After lost arbitration | TX stays 1 from the next bit on, until the program's next SOF | every cycle | The lost bit is recessive already, so there is 1 bit time to stop: ample |
| No resynchronisation while sending | pulses on RX change nothing on TX | by pulses | Do not time TX from `WAIT` after SOF |
| Result 1 or 2 | in `RX` at most 240 cycles after the end of the ACK slot | loosely, by a later read | 270 cycles after the look: ample |
| Result 3 | in `RX` at most 2,000 cycles after the end of the winner's EOF | loosely, by a later read | The program may wait for 11 recessive bits, then empty `TX`. Over 1,500 cycles of reserve |

### Why 17 bit times before a start of frame

Sending rule 1 of the sheet wants 11 recessive bits **and** 3 bits of intermission after the EOF of any frame that the sender saw end. `can_send.asm` does not receive the frames of others, so it cannot know where such a frame ends.
It can only count recessive bits from the last dominant one:

| The frame that was on the bus | Recessive bits from its last dominant bit to the earliest legal SOF |
|---|---|
| acknowledged: the last dominant bit is the ACK slot | ACK delimiter 1 + EOF 7 + intermission 3 = **11** |
| not acknowledged (nobody there, or a bad CRC): the last dominant bit is in the CRC, followed by *t* recessive CRC bits | *t* + CRC delimiter 1 + ACK slot 1 + 11 = **13 + *t***, *t* = 0 to 4 |

*t* is at most 4, because a fifth equal bit is followed by a stuff bit. So one wait that is always legal is **17 bit times**. 13 would be right only for *t* = 0 (about half of all CRCs), 14 only for *t* up to 1 (about three quarters).
The program uses 17 also after its own frames, which keeps one rule and one number.

**The price:** another sender that leaves only the minimum gap sends its SOF 11 bit times after the ACK slot (1,314 to 1,327 cycles). A program that waits longer than that never gets in while such a sender has frames waiting.
No single wait is both always legal (at least 17) and never starved (at most 11). We take the legal one. **So no scenario puts `can_send.asm` behind a sender with minimum gaps**, and a scenario must not demand both.
Joining such a sender's SOF after 11 bits would avoid the starving and is legal CAN, but the judge does not accept it and the program has no words for it.

## `can_receive.asm`

It takes no words from the host. It begins to listen at its start, after the bus was idle (below), and reports each frame as it arrives, so that no more than a few words wait:

| Word | When it is complete | Contents |
|---|---|---|
| identifier | after ID0 | 0 to 0x7FF |
| DLC | after DLC0 | 0 to 8 |
| data | after each second byte, and after an odd last byte | first byte in bits 15 to 8, second in bits 7 to 0; **an odd last byte alone in bits 7 to 0** |
| status | at the ACK, or at the stuff error | 1: CRC good, ACK given; 2: CRC wrong, no ACK; 3: stuff error |

**A word whose last bit is followed by a wrong stuff bit is still reported:** when the bit that completes the identifier, the DLC or a data word is the fifth equal bit and the stuff bit after it is wrong, that word is in `RX` before status 3.
So the program pushes a word when its last bit is in, and does not wait for the next bit.

**The wait for an idle bus** (at the start, and after a stuff error) **must be shorter than 1,313 cycles.** The fastest sender has 119.4 cycles a bit and may put its next SOF 11 recessive bit times after the ACK slot:
11 x 119.4 = 1,313.4 cycles. A receiver that waits longer is not yet listening when that SOF comes, and loses the frame. It should also be longer than 965 cycles, the 8 bits of ACK delimiter and EOF of the slowest sender (8 x 120.6),
so that it does not take the end of a good frame for an idle bus. 1,200 cycles (10 bit times) is in the middle. This is the receiver's wait only; a sender waits longer (above).

A frame with 8 bytes gives 7 words. **The host reads while the frame runs**, at the latest when 4 words wait. After a stuff error the words already given stay, and 3 follows them. RTR, IDE and r0 are not checked: no scenario sends a remote or extended frame.

| Time | Demand | Judged | What the chip can do, and the reserve |
|---|---|---|---|
| Sample | cycles 72 to 105 after the begin of the bit | partly: a look before cycle 30 fails on the slow edges; 30 to 71 is not caught | See the slot count below |
| Resynchronisation | at every edge from recessive to dominant before the next sample; the jump may have any size | by senders at 119.4 and 120.6 cycles a bit | `WAIT RX=0, edge, to=r` gives the cycle of the edge exactly |
| Pulses on the idle bus | a pulse of at most 60 cycles gives no result and no TX, and the program listens again at once. The next SOF comes at least 240 cycles after the beginning of a pulse. A pulse after a bad frame is one that the sender sees too, so its SOF comes at least 1,314 cycles after it | pulses of 1, 30 and 60 cycles | The look at cycle 72 or later reads 1 |
| ACK | TX falls -12 to +24 cycles from the begin of the ACK slot and rises -12 to +24 cycles from its end | by the judge, from the edges on RX before it | Counted from the program's last resynchronisation the error is at most about 7 cycles (up to 11 bits at 0.5 %, plus rounding). Reserve 5 cycles early, 17 late |
| CRC wrong or stuff error | TX stays 1 | every cycle | - |
| Next SOF | 3 bit times after EOF, so 11 bit times after the ACK slot, 1,313 cycles of the fastest sender | by `receive_smallest_gaps` | about 1,300 cycles to listen again: ample |
| Each word of a result | in `RX` at most 240 cycles after the end of the bit that completes it (status 1 and 2: the end of the ACK slot; 3: the end of the sixth equal bit) | by the host's reads, with about 100 cycles or more to spare | At least 2 bit times: ample |

**Slot count of the receiving loop**, the tight part. One bit is 30 instructions. Look at cycle 96 of the bit (the last safe choice before 105):

- From the look (`SET +A`) to the `WAIT` for the next edge: at most 4 instructions if the `WAIT` looks from 8 cycles after the look (`ADV 8`; it may start 13 cycles late). One of them must come before `IN`, which reads the look.
- From an edge found by `WAIT` to the next look at 96: room for 19 instructions.
- If no edge comes, let the `WAIT` end 8 cycles after the expected begin of the bit (a sender 0.5 % slow is at most 6 cycles late). From there to the look, 88 cycles: room for 19 instructions.
- After a dominant bit no such edge can come: the next look is simply 120 cycles later, room for 29.
- Estimated need: CRC 1, stuff history 6 to 7, bit count and field end 3, `PUSH` or call and return 3 to 4: about 14. **Reserve about 5 instructions, a quarter.** A program that looks at cycle 90 has 1 or 2 fewer.

Registers are the tighter limit than slots: CRC, polynomial, stuff history, bit count, a step register, the limit of `WAIT`, a return address and the DLC fill all 8. Times that are fixed can be `ADV n`, which needs no register.
Words: we expect 100 to 150 for each program. This is not proven.

## The scenarios

`test/scenarios/w13_can_*.yaml`, package W18. `test/surprise/test_programs.py` refuses a program whose scenarios are not all there.

| Scenario | What it shows |
|---|---|
| `send_frames` | the worked example, 0 and 8 bytes, many stuff bits, an odd length; transceiver with 3 cycles |
| `send_extremes` | transceiver with 15 cycles, the shortest ACK, pulses on recessive bits outside the sample window |
| `send_lost` | arbitration lost in an early and in the last identifier bit, then sent again by the host. The winners are acknowledged |
| `send_no_ack` | nobody acknowledges, then somebody does |
| `send_waits` | pulses that keep the bus from being idle; a CRC that ends in five equal bits (identifier 0x009) |
| `send_after_unacked` | another node's frame without ACK, then ours: 3 bit times of intermission after its EOF |
| `send_beside_uart` | two frames while `uart.asm` echoes 8 bytes |
| `receive_frames` | 8, 0, 1 and 3 bytes, once with only 3 bit times of intermission |
| `receive_fast_sender`, `receive_slow_sender` | 119.4 and 120.6 cycles a bit, long frames, slow recessive edges |
| `receive_smallest_gaps` | a fast sender: the next SOF 11 bit times after an ACK slot, and 1,314 cycles after a pulse that follows a bad frame |
| `receive_errors` | wrong CRC, stuff error, and good frames after each |
| `receive_glitch` | pulses on the idle bus |
| `receive_beside_uart` | two frames while `uart.asm` echoes 8 bytes |
| `receive_stuff_after_a_word` | a wrong stuff bit right after the identifier, the DLC, an odd last byte |
| `receive_busy_link` | the host reads STAT and RX without a pause while results arise, with all three statuses |

## Not checked

- **An early SOF after lost arbitration, if nobody acknowledges the winner.** The judge would refuse it (`test_the_intermission_after_the_frame_that_won`), but no scenario provokes it, because the host waits for result 3 before it writes the next frame.
- **When a result is in `RX`**: the 240 cycles (`can_send`, `can_receive`) and the 2,000 cycles (result 3) are seen only through reads of the host that come much later.
