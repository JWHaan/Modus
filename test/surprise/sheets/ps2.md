# PS/2, the device side

The interface of keyboards and mice of the IBM PS/2. **The chip is the device**, a keyboard or a mouse. The other side, the PC, is the host. Cycles are at 60 MHz: 1 us is 60 cycles.

**Where this comes from.** First written from general knowledge, then compared with these public documents and repaired on 29 December 2026:

| Short name | Document |
|---|---|
| Chapweske | Adam Chapweske, *The PS/2 Mouse/Keyboard Protocol*, <https://www.burtonsys.com/ps2_chapweske.htm>, the description that most others follow |
| IBM | IBM, *Keyboard/Auxiliary Device Controller* (October 1990), read in two transcriptions: <https://aodfaq.wikidot.com/ibm-kadc> and <https://www.networktechinc.com/ps2-prots.html>. We have not seen the original |
| AT | the older text on the IBM PC AT keyboard, <https://github-wiki-see.page/m/mcaple/tmk_keyboard/wiki/IBM-PC-AT-Keyboard-Protocol> |

**Where they disagree:**

| Question | Sources | We follow |
|---|---|---|
| Until when does a stop make a frame of the device void? | Chapweske: before the 11th clock. IBM: during the first 10 clocks. AT, and the data of the ARM PL050 (DDI 0143C): only before the 10th, later the keyboard completes the byte | Chapweske and IBM |
| When does the device take a bit of the host? | IBM: DATA is stable from 1 us after the rising edge on. Its time T9, rising edge to the look, is 5 to 25 us in the first transcription and 30 to 50 us in the second. Chapweske: 15 to 25 us after the edge | 5 to 20 us, which fits the 1 us, the first transcription, and the shortest high half of 30 us |
| When may the host move DATA? | Chapweske: only while CLK is low. IBM: until 1 us after the rising edge | the judge accepts both |

## Wires

CLK and DATA, both **open drain** with a pull-up at the host (1 to 10 kOhm): each side only pulls low or lets go. **Nobody drives a 1.** Both rest at 1.

**The device always makes the clock**, in both directions. The host has only two means: it pulls CLK low to stop the device, and it pulls DATA low to say that it wants to send.

| CLK | DATA | State |
|---|---|---|
| 1 | 1 | idle, the device may send |
| 0 | any | inhibited: the host holds CLK, the device may not send |
| 1 | 0 | request to send: the device must make the clock for the host |

## A frame of the device

11 bits: start `0`; 8 data bits, **least significant first**; **odd parity** (the data bits and the parity bit have an odd number of ones); stop `1`. The host takes each bit at the **falling** edge of CLK, so the device moves DATA while CLK is high.

| Name | Meaning | Min | Max | Cycles |
|---|---|---|---|---|
| idle_before_start | CLK high before DATA falls for the start bit | 50 us | - | 3,000 |
| clock_low, clock_high | each half of the clock; 10 to 16.7 kHz | 30 us | 50 us | 1,800 to 3,000 |
| data_before_fall | from the change of DATA to the falling edge of CLK, also for the start bit | 5 us | 25 us | 300 to 1,500 |
| data_after_rise | from the rising edge of CLK to the change of DATA | 5 us | - | 300 |

## The host stops the device

The host may pull CLK low at any moment, for at least 100 us (6,000 cycles).

- **Before the 11th falling edge**: the frame is void. The device lets go of both lines and sends **the whole byte again** later, when CLK has been high for 50 us.
  The sources differ about the last clock, see above. Before the first falling edge nothing was sent yet, so there is nothing to repeat (Chapweske); the byte simply still waits.
  A key that needs several bytes (a break code, a mouse report) is sent again **from its first byte**, not only from the stopped one (Chapweske). That is a matter of the layer above: the program here knows only single bytes.
- **After the 11th falling edge**: the byte was received. The host often does this while it works on the byte.

The device can notice the host only while it does not pull CLK low itself: it has let CLK go and the line is still 0. **IBM: the device looks at CLK at intervals of at most 100 us (6,000 cycles) while it sends, and a last time at least 5 us (300 cycles) after the 10th clock.**
**Our choices are stricter:** it may still begin one more clock, but not later than 25 us (1,500 cycles, `notice`) after the host pulled CLK, and both lines are free 100 us (`let_go`) after the host pulled, which is the end of the shortest stop.

The host can also pull CLK in the very moment in which the device begins its start bit. Then neither side is at fault: no clock was made, nothing was sent, and the byte simply still waits, as above. How long before the start bit a pull may come unseen depends on the device; for the chip see `ps2.md`.

## A frame of the host

1. The host pulls CLK low for at least 100 us. This also ends whatever the device was sending.
2. It pulls DATA low, and then lets CLK go. DATA = 0 is the start bit.
3. The device begins to make clocks, **at most 15 ms (900,000 cycles) after the falling edge with which the host took CLK low in step 1** (Chapweske), not after step 2: a host that holds CLK for longer leaves less time. It makes **11 clocks**.
   The host puts out a bit after each falling edge: 8 data bits, odd parity, stop. For the stop bit it lets DATA go. The start bit stays on DATA until the first falling edge. **DATA may still move until 1 us (60 cycles) after the rising edge** (IBM), so a look at the rising edge itself can read a wrong bit. The device takes the bit 5 to 20 us (300 to 1,200 cycles) after it.
4. After the 10th clock, while CLK is high, the device pulls DATA low: the **acknowledge**. It makes the 11th clock and then lets DATA go.

| Name | Meaning | Min | Max | Cycles |
|---|---|---|---|---|
| response | from the falling edge with which the host takes CLK low to the first falling edge of the device | - | 15 ms | 900,000 |
| after_release | from CLK let go to the same edge | 5 us, our choice | - | 300 |
| host_settle | the host still moves DATA after the rising edge | 0 | 1 us | 0 to 60 |
| the clock | as above. The packet takes at most 2 ms (Chapweske): 11 clocks of at most 100 us always do | 30 us | 50 us | 1,800 to 3,000 |
| the acknowledge | DATA falls 5 us or more after the 10th rising edge, 5 to 25 us before the 11th falling one | | | as above |
| ack_release | DATA is let go after the 11th rising edge. The limit is our choice | 0 | 50 us | 0 to 3,000 |

The host may stop its own byte by pulling CLK low before the 11th clock. Then the device lets go and forgets it. That the host may do this is in both sources; that the device forgets the bits is **our reading**.

**Wrong parity.** The acknowledge bit says that the 11 clocks took place, not that the byte was good. A keyboard answers a bad byte with the byte `0xFE` (resend). That is a matter of the layer above, here of the host of the chip.

**DATA still low at the stop bit.** The device goes on with clocks until DATA is high (both sources). IBM: then it makes the acknowledge as always, and at the next opportunity asks for the byte again with `0xFE`. Chapweske: then it gives an error. We follow IBM; the `0xFE` is a matter of the layer above.
How many such clocks there may be, no source says.

**Two more times of the device**, both by Chapweske and AT:

| Rule | Limit | Cycles |
|---|---|---|
| It looks for a request to send, also when it has nothing to send, at intervals of at most | 10 ms | 600,000 |
| Its answer to a command, if there is one, comes after the host let CLK go within | 20 ms | 1,200,000 |

## Examples

`0x1C` (the key A, make code of scan code set 2) has three ones: on the wire `0 00111000 0 1`. The command `0xED` (set the lights) has six ones: `10110111 1 1`, then the acknowledge `0`.
