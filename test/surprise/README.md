# W13: what the scenarios expect of the programs for the surprise protocols

The programs are written later, blind: from the sheets in `sheets/`, this file and `spec/` alone. The sheets say what the protocol is. **This file says only
what no protocol document can say**: the pins, the words between host and program, and which legal time a program uses where a sheet leaves a choice. These points are choices of this package; the owner signs
them with the tests. Times are cycles of `clk` at 60 MHz.

## All programs

- **Which package writes which program:** W13 wrote `onewire.asm`, `swd.asm` and `dali.asm`. W16 writes `nec.asm` and `mdio.asm`, W17 `mil1553.asm`, W18 `can_send.asm` and `can_receive.asm`, W20 `jtag.asm` and `ps2.asm`, W21 `usb.asm`. Write only those of your package and do not change the others.
  `nec_send.asm` is in reserve: do not write it, the tests refuse it while its scenarios wait.
- `programs/onewire.asm`, `swd.asm` and `dali.asm`, and those in reserve if they are chosen later, each with its `.hex` and `.cert.json`, built with `modus-asm build` like those of W12.
- Each has `.org 85` and **one entry, for thread 2**, at most 171 words, and uses no data memory. So each can run beside `uart.asm` (85 words, threads 0 and 1), without any change.
- The host writes words into `TX` of thread 2 and reads `RX` of thread 2. A program waits for a word with its pins at rest. Results go to `RX` in the order in which they arise.
  The host never puts more than 4 words into `TX`, and it reads `RX` before a fifth result comes. No fault flag may be set at the end.
- **Times.** Every duration of a protocol comes from `LDW ... in lo..hi` words, never from `ADV`, `NOW` or the length of the code. Every such value is a multiple of the largest *speedup* below, and the range holds the value divided by it. The scenarios
  load each of these values divided by the speedup (`speed N` in the script of the host), so that a slow protocol runs in a short simulation; the judge divides its limits in the same way. There is at least one scenario with speedup 1 for each protocol. `NOW` before the first event of a transfer is fine, because the pause before a transfer is free.
- An `LDW` that holds no duration has no `in`.

| Program | Pins | Largest speedup |
|---|---|---|
| `onewire.asm` | DQ `uio[4]`, only pulled low or released | 4 |
| `swd.asm` | SWCLK `uio[5]`, always driven; SWDIO `uio[6]` | 2 |
| `dali.asm` | TX `uo[6]`, 0 pulls the bus low; RX `ui[7]`, the level of the bus | 50 |
| `nec.asm`, receives | the output of the receiver module, `ui[2]`, 0 in a burst | 50 |
| `nec_send.asm`, sends; optional | the light with its carrier, `uo[7]`, 0 is light, rests at 1 | 20 |

## MDIO, MIL-STD-1553 and CAN

Their words, pins and times are in [mdio.md](mdio.md), [mil1553.md](mil1553.md) and [can.md](can.md). The programs are `mdio.asm`, `mil1553.asm`, `can_send.asm` and `can_receive.asm`; "All programs" above holds for them too,
except for two points. None of their times is slowed or divided (largest speedup 1), so no `LDW ... in` is asked for. And for `can_send.asm` the host writes all words of one frame in one write, up to 6, which is more than
the 4 that `TX` holds ([can.md](can.md) says how soon the program must take them). Their 42 scenarios are in `test/scenarios/`.

## JTAG, PS/2 and low-speed USB

Their words, pins and times are in [jtag.md](jtag.md), [ps2.md](ps2.md) and [usb.md](usb.md). The programs are `jtag.asm` and `ps2.asm` (W20) and `usb.asm` (W21); "All programs" above holds for them too, except for two points.
`usb.asm` has largest speedup 1, so no `LDW ... in` is asked for, and the host writes all words of one packet in one write, up to 5. `usb.asm` **sends packets; it is no USB device**. Their 30 scenarios are in `test/scenarios/`.
Their sheets were written from general knowledge and then compared with public documents. They name the documents, where these disagree, and what nobody has compared.

## `onewire.asm`

Words of the host, `n` = bits 7 to 0:

| Bits 10 to 8 | The program | Result in `RX` |
|---|---|---|
| 0 | writes the byte `n`, least significant bit first | - |
| 1 | reads `n` bits, 1 to 16 | the bits, first one in bit 0; the unused bits are 0 |
| 2 | sends a reset pulse and looks for a presence pulse | 1 if there is a device, else 0 |
| 3 | makes read slots until one gives 1, at most `n` | 1 if one gave 1, else 0 |
| 4 | - | the CRC register over all bits that word 1 has read since the last reset pulse: 0 if the last byte was the right CRC |

Its times. Each is legal by the sheet, and the judge wants exactly these where a value is given:

| Time | Cycles | Judged |
|---|---|---|
| Reset pulse | 30,000 (500 us) | exactly |
| End of the reset pulse to the look at the presence pulse | 4,200 (70 us) | by devices with the shortest and the latest pulse |
| End of the reset pulse to the first slot | at least 28,800 | as a minimum |
| Low time of write 1, of write 0, of read | 360, 3,600, 360 | exactly |
| Begin of a read slot to the look at the line | 780 (13 us) | by a device that lets go at 15 us, and by a line that rises only 10 us after the slot began |
| Begin of a slot to the begin of the next one in the same word | 4,200 (70 us) | exactly inside a byte |
| The same between two words | at least 4,200 | as a minimum of the sheet |

## `swd.asm`

Words of the host, `n` = bits 7 to 0:

| Bits 10 to 8 | The program | Result in `RX` |
|---|---|---|
| 0 | clocks `n` bits with SWDIO = 1 (1 to 255) | - |
| 1 | clocks `n` bits with SWDIO = 0 (1 to 255) | - |
| 2 | takes the next word from `TX` and sends its 16 bits, bit 0 first | - |
| 3 | sends the request `n`, bit 0 first, and reads | the status; after the answer OK also the data, bits 15 to 0, then bits 31 to 16 |
| 4 | takes the next two words from `TX`, data bits 15 to 0 and 31 to 16, sends the request `n` and writes | the status |

- **Status**: bits 2 to 0 are the ACK, the first bit on the wire in bit 0: 1 is OK, 2 WAIT, 4 FAULT, 7 no answer. Bit 3 is 1 if the answer was OK and the data of a read had wrong parity; the data still follows.
- The host computes the request with its parity; the program sends it as it is. The program computes the parity of the data of a write.
- After WAIT and FAULT the program makes one turnaround clock and drops the data words of a write. After any other answer that is not OK it leaves SWDIO undriven for 33 clocks and one turnaround clock, then reports
  the status. It does not try again and makes no line reset by itself: the host sends the words for that.
- Within 1,000 cycles after its start the program drives SWCLK = 1. It lets SWDIO alone until the first clock.
- Half a clock period is 30 cycles (1 MHz), exactly. SWCLK rests at 1, and while the program waits for a word it stays there, at least half a period. SWDIO changes only together with a falling edge of SWCLK. So at rest it keeps what it had in the last clock.
- The program looks at SWDIO in the cycle in which SWCLK rises. Targets that change it 1 cycle after a rising edge and 1 cycle before the next one show whether it does.
- With speedup 2 half a period is 15 cycles (2 MHz). The limits of the sheet are not divided; `half_period_cycles` in the check says what is expected.

## `dali.asm`

Each word of the host is a forward frame: the address byte in bits 15 to 8, the second byte in bits 7 to 0. The program sends it, waits for an answer in any case, and gives one result:

| Result | Meaning |
|---|---|
| `0x100` + byte | a complete answer |
| `0x000` | no answer |
| `0x200` | something came, but it was no legal backward frame |

| Time | Cycles | Judged |
|---|---|---|
| Te of the forward frame | 25,000 | every edge, exactly, counted from the first one |
| Where an answer may begin | the whole window of the sheet, 330,000 to 630,000 after the end of the forward frame. What comes earlier is not specified, except for pulses | by gears at both ends |
| When the program gives up | 640,000 to 690,000 after the end of the forward frame; then `0x000` | by the time of the host's read |
| Pulse that is not a start bit | low for up to 6,000 (100 us), also before and in the window. The program goes on waiting; the window does not begin again. **Our choice.** | by pulses |
| A level inside the answer | 20,000 to 30,000 is one half, 40,000 to 60,000 two halves, 72,000 and more refuses the answer. In between is free | by gears with the shortest, longest and uneven halves |
| End of an answer, legal or not | the bus has been high for 144,000; then the result | by the time of the host's read |
| Begin of the next forward frame, with or without an answer | 840,000 to 870,000 (14.0 to 14.5 ms) after the last edge on the bus, pulses not counted, if its word is there. The program keeps this pause by itself | as a minimum of the sheet, and by the time of the host's read |

An answer is legal if it has a start bit, 8 bits with an edge in the middle of each, and then the stop condition. RX follows TX with a small delay (1 cycle in the scenarios, up to 100 us in the sheet's sense), so the program looks at RX only some time after its own last edge.
The program does not look for collisions while it sends.

## `nec.asm`

It takes no words from the host. It begins to listen at its start and reports what it sees:

| Result | Meaning |
|---|---|
| 1, then two words | a frame whose command bytes are each other's inverse: byte 0 + 256 x byte 1, then byte 2 + 256 x byte 3 |
| 2 | a repeat code. The program does not check whether a frame came before |
| 3, then two words | a frame with legal times whose command bytes are not inverse |
| 4 | a leader burst and then something illegal. Once for each leader; then the program waits for the next leader burst |

The address bytes are not checked, because the extended form is legal.

| Time | Must accept | Must refuse |
|---|---|---|
| leader burst, while waiting for one | the range of the sheet | up to 360,000 (6 ms): ignored without a result |
| space after it | leader space and repeat space of the sheet, told apart | up to 90,000 (1.5 ms), from 360,000 (6 ms): result 4 |
| burst of a bit | the range of the sheet | up to 18,000 (300 us), from 60,000 (1 ms): result 4 |
| space of a bit | both ranges of the sheet, told apart | up to 18,000 (300 us), from 150,000 (2.5 ms): result 4 |

What lies between is free. A result comes at most 480,000 cycles (8 ms) after the last edge of what it reports.

A burst that breaks a frame may itself be the next leader. The host may read at any moment and for any time in one transfer, so no result may wait for a level of its pins:
a frame that follows is received all the same. `w19_nec_long_read` (package W19) shows it.

## `nec_send.asm`

The word 1 and then two data words, packed as above, send a frame; the word 2 sends a repeat code. When the last burst is over the program gives the word (1 or 2) back as a result. The program sends the four bytes as they are.

| Time | Cycles | Judged |
|---|---|---|
| Carrier period, light in it | 1,580 (37.97 kHz) and 520 (0.329) | exactly |
| Leader burst, burst of a bit | 342 and 21 periods (540,360 and 33,180 cycles) | exactly |
| Leader, begin to begin | 810,000, in a repeat code 675,000 | exactly |
| Bit, begin to begin | 0: 67,500; 1: 135,000 | exactly |
| Frame or repeat code to the next one, begin to begin | 6,480,000 (108 ms) if the word for the next one is there in time | exactly |

## Where the scenarios are, and what the owner does with them

| Folder | Scenarios | Who runs them |
|---|---|---|
| `test/surprise/scenarios/` | 3, those of `nec_send.asm` in reserve | nobody, until they are moved |
| `test/scenarios/` | 29 of W13: 10 of 1-Wire, 11 of SWD, 8 of DALI. 22 of W16: 11 of NEC, 11 of MDIO. 15 of W17, MIL-STD-1553. 16 of W18: 7 of `can_send.asm`, 9 of `can_receive.asm`. 24 of W20: 11 of JTAG, 13 of PS/2. 6 of W21, USB | the `sim` gate |
| `test/surprise/slow/` | 3 at the real speed of DALI and NEC, 0.9 to 2.3 million cycles each | a person: `nice .venv/bin/python test/surprise/run_slow.py` |

**Those in reserve wait outside `test/scenarios/`** because a scenario there needs its program at once. `./modus goals`, and `./modus gate sim` without a package, run every scenario in that folder and stop with
`PROGRAM_MISSING` at the first one without a program. The deliverable "programs" would be open until every program exists, also the optional `nec_send.asm`, although no package asks for it. (`./modus gate --design`
would leave them out until W13 has landed.) No check is changed for this, and none is weaker:

- The loop does not start W13 while `test/scenarios/` has no scenario of W13.
- `test_programs.py` refuses a program whose scenarios are not all in `test/scenarios/`. So none can land unjudged, and none can be forgotten here.

**The owner chose** 1-Wire, SWD and DALI after gate G2, and later NEC (receiver), MDIO, MIL-STD-1553 and CAN. Each time the scenarios moved to `test/scenarios/` in the signed commit of the choice. For `nec_send.asm` it would be:

    git mv test/surprise/scenarios/w13_nec_send_*.yaml test/scenarios/

From this commit until W16, W17 and W18 have landed `./modus goals` shows "programs" as open. That is true: scenarios wait for programs. `./modus gate --design` leaves out the scenarios of a package that has not landed.
The same holds again until W20 and W21 have landed. Their tests in `test/more/` fail until then too, and run only for these two packages and once they have landed.
**A package that is dropped must have its scenarios moved back**, or the entry cannot pass `./modus goals`.

**The slow ones** are in no gate: together they have 4.4 million cycles, and each would run six times at every commit. The longest needs about 3 minutes in Icarus on the laptop, and the gate stops a simulation after 5, so on a slower
machine it may fail for its time alone. No gate reminds of them, only this file. They are the only ones that show `dali.asm`, `nec.asm` and `nec_send.asm` with their times undivided. **Run them before W13 is accepted, and again after each change of these programs or of the chip.** 1-Wire (`w13_onewire_rom`) and
SWD have scenarios at real speed among the others.

**Time in the `sim` gate**, which runs each scenario six times. The scenarios of W7, W12 and W13 have 6.0 million cycles together and take 3.5 minutes on the owner's laptop. Those of W16 to W18 have 6.9 million more, so
expect 4 minutes more there, and more on GitHub, where each part of the job `gates` except the proofs has 180 minutes.
