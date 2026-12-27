# DALI control device (Manchester bus, two ways): protocol sheet

In our own words, from public documents only. It is meant to be enough to write a program without other sources.
The standard itself, IEC 62386-101 and -102, is not free and **was not read**; its numbers are taken from the documents of chip makers below. Cycles are for a clock of 60 MHz.

Sources:
- Renesas R01AN4653, "DALI-2 Communication driver", tables 4-8 and 4-10, which repeat the receiver tables 18 and 19 of IEC 62386-101 edition 2: <https://www.renesas.com/en/document/apn/rl78g13-dali-2-communication-driver-application-notes-rev101>
- Microchip, DALI bus communication (frames, waiting times, coding): <https://onlinedocs.microchip.com/oxy/GUID-0CDBB4BA-5972-4F58-98B2-3F0408F3E10B-en-US-1/GUID-910C4B97-3A38-4F04-A78A-DF74EE1A3612.html>
  and commands: <https://onlinedocs.microchip.com/oxy/GUID-0CDBB4BA-5972-4F58-98B2-3F0408F3E10B-en-US-1/GUID-DA5EBBA5-6A56-4135-AF78-FB1F780EF475.html>
- Silicon Labs AN1220 (bit rate within 10 %), read as a summary only: <https://silabs.com/documents/public/application-notes/an1220-efr32-dali.pdf>
- Beckhoff, "Structure data frame" (stop condition, settling times by priority): <https://infosys.beckhoff.com/content/1033/tcplclib_tc3_dali/12346803211.html>
- Wikipedia, address bytes and levels: <https://en.wikipedia.org/wiki/Digital_Addressable_Lighting_Interface>

## The bus

Two wires, at rest at the high level (about 16 V). Any side sends by pulling them low, so the bus is low if anybody pulls: a wired AND. A transceiver turns this into two logic pins: **TX**, 0 pulls the bus low;
**RX**, the level of the bus, 1 at rest. RX also shows what the device itself sends, a little later. (Some transceivers invert; here none does.)

## Bits and frames

Te is half a bit: 416.7 us, 25,000 cycles. The rate is 1200 bit/s. Each bit has an edge in its middle:

| | first half | second half |
|---|---|---|
| 1 | low | high |
| 0 | high | low |

Two equal bits have one more edge at their boundary, two different ones have none. So the line keeps a level for Te or for 2 Te.

| Frame | Contents, most significant bit first | Length without the stop condition |
|---|---|---|
| forward, from the control device | start bit `1`, address byte, opcode or level byte | 17 bits = 34 Te = 14.2 ms |
| backward, the answer of a gear | start bit `1`, 8 bits | 9 bits = 18 Te = 7.5 ms |

A frame ends with the **stop condition**: the bus stays high for at least 2.4 ms. (Older texts: two stop bits, 4 Te.)

## Times

| Name | Meaning | Min | Typ | Max | Cycles min | Cycles typ | Cycles max |
|---|---|---|---|---|---|---|---|
| send, half | a level that lasts Te, made by a sender | 375.0 us | 416.7 us | 458.3 us | 22,500 | 25,000 | 27,500 |
| send, double | a level that lasts 2 Te | 750.0 us | 833.3 us | 916.7 us | 45,000 | 50,000 | 55,000 |
| receive, half | what a receiver must take for Te | 333.3 us | 416.7 us | 500 us | 20,000 | 25,000 | 30,000 |
| receive, double | what a receiver must take for 2 Te | 666.7 us | 833.3 us | 1000 us | 40,000 | 50,000 | 60,000 |
| violation | a level inside a frame that a receiver must refuse | 1200 us | - | 1400 us | 72,000 | - | 84,000 |
| stop condition | high after the last edge | 2.4 ms | - | - | 144,000 | - | - |
| answer | end of the forward frame to the begin of the backward frame | 5.5 ms | - | 10.5 ms | 330,000 | - | 630,000 |
| after an answer | end of the backward frame to the next forward frame | 13.5 ms | 14.1 ms | - | 810,000 | 846,000 | - |
| without an answer | end of a forward frame to the next forward frame | 13.5 ms | 14.1 ms | - | 810,000 | 846,000 | - |

- The lengths between these ranges are a "gray area" of the standard: a receiver may take or refuse them.
- The limits for a sender are the 10 % of AN1220. The standard may allow a little more; we could not look it up. **Our choice.**
- The "end of a frame" is the end of the second half of its last bit, also where the line has been high since the middle of it. **Our reading.**
- The pause before a forward frame: the public documents do not agree. Beckhoff gives 13.5 to 14.7 ms before each forward frame of the highest priority, and more for the lower ones (up to 21.2 ms). AN1220, after the older edition of the
  standard, gives at least 22 Te = 9.17 ms, also after a backward frame. Microchip names 2.4 ms after a backward frame "received in its entirety". We take 13.5 ms, which satisfies all three. **Our choice**; a longer pause is legal.
  From where it is counted is not stated; we count from the end of the frame, the later of the possible points.
- Beckhoff gives 2.45 ms for the stop condition of a sender; the 2.4 ms are what a receiver must take for one. With the pause above a sender keeps both.

## Address byte and commands

| Address byte | Who |
|---|---|
| `0AAAAAAS` | the gear with the short address A, 0 to 63 |
| `100AAAAS` | group A |
| `1111111S` | all |

S = 0: the second byte is a light level. S = 1: it is a command. Queries get an answer; **no answer means "no"** or that nobody is there.

| Command | Byte | Answer |
|---|---|---|
| OFF | `0x00` | - |
| QUERY STATUS | `0x90` | bit 1 lamp failure, bit 2 lamp on, bit 7 power was off, others see the source |
| QUERY CONTROL GEAR PRESENT | `0x91` | `0xFF` for yes |
| QUERY ACTUAL LEVEL | `0xA0` | the level |

## Errors that a control device must handle

| What | On the bus | It should |
|---|---|---|
| No answer | high until 10.5 ms after the forward frame | report it |
| Damaged answer, or two gears at once | a level of 1200 to 1400 us, or a bit without an edge in its middle | refuse the whole answer, wait for the stop condition, report it |
| Short pulse | low for much less than 333 us | not take it for a start bit |

There is no checksum: a damaged bit that still looks like a bit cannot be noticed.

## Example: QUERY STATUS to the gear with short address 1, answer `0x04` (lamp on)

    forward  0x03 0x90:   1  0 0 0 0 0 0 1 1  1 0 0 1 0 0 0 0   then high for 5.5 to 10.5 ms
    backward 0x04:        1  0 0 0 0 0 1 0 0                    then high for at least 2.4 ms
    line in halves of the first bits, _ low and - high:   _-  -_  -_  ...   (1, 0, 0)
