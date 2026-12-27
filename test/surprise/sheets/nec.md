# NEC infrared remote control: protocol sheet

In our own words, from public documents only. It is meant to be enough to write a program without other sources. NEC's own document is not public in a form that we could find.

Sources:
- SB-Projects, "NEC Protocol": <https://www.sbprojects.net/knowledge/ir/nec.php>. Coding, frame, repeat code, extended address.
- Altium Techdocs, "NEC Infrared Transmission Protocol", read as an excerpt in a web search only: <https://techdocs.altium.com/display/FPGA/NEC+Infrared+Transmission+Protocol>. 562.5 us, 108 ms.
- Vishay TSOP382.. data sheet, how a receiver module changes the lengths: <https://www.electrokit.com/upload/product/41004/41004439/tsop382.pdf>

The sources differ in small points: 560 or 562.5 us for a burst, 110 or 108 ms for the repeat. We take 562.5 us and 108 ms, which fit the total times of 1.125 and 2.25 ms.

## The signal

A frame is a row of bursts of infrared light with dark spaces between them. In a burst the light blinks with 38 kHz, on for 1/4 to 1/3 of each period. A receiver module (TSOP) removes the blinking: **its output is 0 during a burst
and 1 in a space**, and 1 at rest. T is the unit, 562.5 us, 33,750 cycles at 60 MHz: **more than one step of 32,767 cycles**.

| Part | Burst | Space | Total |
|---|---|---|---|
| leader of a frame | 16 T = 9 ms | 8 T = 4.5 ms | 13.5 ms |
| bit 0 | 1 T | 1 T | 1.125 ms |
| bit 1 | 1 T | 3 T = 1.6875 ms | 2.25 ms |
| end of the last bit | 1 T | rest | |
| repeat code | 16 T = 9 ms, 4 T = 2.25 ms space, 1 T burst | rest | |

Frame: leader, address byte, address byte inverted, command byte, command byte inverted, the burst that ends the last bit. Each byte goes out **least significant bit first**. With both inverted bytes there are always 16 ones and 16 zeros, so
a frame lasts 13.5 + 16 x 1.125 + 16 x 2.25 + 0.5625 = 68.06 ms.

Extended: the first two bytes are one 16-bit address, low byte first, and are not each other's inverse. So **only the command bytes can be checked** by a receiver that knows no address.

While a key is held, the frame is sent once, and then a repeat code every 108 ms, counted from the begin of the frame and of each repeat code.

## Limits

The documents give no tolerance. These numbers are **our choice**, made of two parts: a remote control may be 5 % wrong, and a receiver module makes each burst up to 5 carrier periods shorter or 6 longer (from the data sheet; 131.6 and 157.9 us at
38 kHz), and the space next to it longer or shorter by the same.

| | Sender, light (5 %) | cycles | What a receiver must accept, after the module | cycles |
|---|---|---|---|---|
| burst of a bit | 534.4 to 590.6 us | 32,063 to 35,437 | 402.8 to 748.5 us | 24,168 to 44,911 |
| space of a 0 | the same | | 376.5 to 722.2 us | 22,589 to 43,332 |
| space of a 1 | 1603.1 to 1771.9 us | 96,188 to 106,312 | 1445.2 to 1903.5 us | 86,714 to 114,207 |
| leader burst | 8550 to 9450 us | 513,000 to 567,000 | 8418.4 to 9607.9 us | 505,106 to 576,473 |
| leader space | 4275 to 4725 us | 256,500 to 283,500 | 4117.1 to 4856.6 us | 247,027 to 291,394 |
| repeat space | 2137.5 to 2362.5 us | 128,250 to 141,750 | 1979.6 to 2494.1 us | 118,777 to 149,644 |
| begin to begin | 102.6 to 113.4 ms | 6,156,000 to 6,804,000 | the same, and one module error | |

Carrier of a sender: 36 to 40 kHz (our choice, 5 %), on for 25 to 33.4 % of the period.

## Errors that a receiver must handle

| What | On the line | It should |
|---|---|---|
| Nothing there | 1 for ever | wait |
| Short pulses at rest: light, noise | bursts far shorter than a leader | ignore them |
| Wrong length inside a frame, a pulse in a space, a frame that stops | | throw all of it away and wait for the next leader |
| Command bytes that are not inverse | right times, wrong bits | not use the command |

## Example: address `0x59`, command `0x16`

Bytes `59 A6 16 E9`. On the wire after the leader: `10011010 01100101 01101000 10010111`, then the last burst.
