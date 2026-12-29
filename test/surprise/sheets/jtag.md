# JTAG, IEEE 1149.1, the controller

**The chip is the controller**: it makes TCK, TMS and TDI and reads TDO. Cycles are at 60 MHz (16.67 ns).

**Where this comes from.** First written from general knowledge, then compared by an independent reviewer on 29 December 2026 with public descriptions of **IEEE Std 1149.1**. We have not read the standard itself.

| What | Compared with |
|---|---|
| Edges of TCK for TMS, TDI and TDO | <https://www.xjtag.com/about-jtag/jtag-a-technical-overview/>, <https://www.embecosm.com/appnotes/ean5/html/ch02s01s02.html> |
| Five clocks with TMS = 1 reset from every state | the same, and <https://www.fpga4fun.com/JTAG2.html> |
| The way into Shift and out of it, order of the bits | the data sheet of the Microchip ATmega324PB, <https://onlinedocs.microchip.com/> |
| BYPASS captures 0; `01` in the instruction register; bit 0 of IDCODE; TCK stopped at 0; pull-ups; unknown instructions | the same data sheet, and extracts of NXP AN2074, a TI seminar and a copy of the standard that a search showed |
| **Not compared:** the rows Pause, Exit2 and Capture to Exit1 in the table of states; whether TCK may stop at 1 | no page that was read gives them. The table agrees with the device in `oracle/`, which has the same author |

We know of no point where these sources disagree.

## Wires

| Line | Driven by | Rest here | Notes |
|---|---|---|---|
| TCK | controller | 0 | A device must keep its state when TCK stops at 0, for any time. Whether it also may stop at 1 we have not checked, so we do not |
| TMS | controller | any | A device pulls it up, so an open TMS reads 1 |
| TDI | controller | any | The same |
| TDO | the last device of the chain | open, 1 by a pull-up on the board | Driven only in Shift-IR and Shift-DR |

- **TMS and TDI are taken at the rising edge of TCK. TDO changes after the falling edge.** The controller moves TMS and TDI at the falling edge and takes TDO at the rising edge, so each side has half a period.
- The optional fifth line TRST* is not used: five clocks do the same.
- The standard gives **no numbers** for frequency, setup or hold; the data sheet of each device does. Our choice: 1 MHz, and 2 MHz as the second speed.

## The TAP controller

Every device has the same 16 states. TMS at each rising edge chooses the next one.

| State | TMS = 0 | TMS = 1 |
|---|---|---|
| Test-Logic-Reset | Run-Test/Idle | stays |
| Run-Test/Idle | stays | Select-DR-Scan |
| Select-DR-Scan | Capture-DR | Select-IR-Scan |
| Capture-DR | Shift-DR | Exit1-DR |
| Shift-DR | stays | Exit1-DR |
| Exit1-DR | Pause-DR | Update-DR |
| Pause-DR | stays | Exit2-DR |
| Exit2-DR | Shift-DR | Update-DR |
| Update-DR | Run-Test/Idle | Select-DR-Scan |
| Select-IR-Scan | Capture-IR | Test-Logic-Reset |

Capture-IR to Update-IR are the same as for DR.

**Five clocks with TMS = 1 lead to Test-Logic-Reset from every state.** Four are not enough from Shift-DR: Exit1, Update, Select-DR, Select-IR, and only then reset.

## A scan, clock by clock

From Run-Test/Idle, by the shortest way, and back to it:

| Clocks | TMS | What |
|---|---|---|
| IR: 4. DR: 3 | IR `1 1 0 0`, DR `1 0 0` | through Select and Capture into Shift |
| *n* | 0, in the last one 1 | the *n* bits. The rising edge of each clock takes one bit of TDI, and the controller takes one bit of TDO at the same edge |
| 2 | `1 0` | Update, then Run-Test/Idle |

- The clock that enters Shift moves no bit. After its falling edge the device shows the first bit on TDO, which the controller takes at the next rising edge. The last bit moves in the clock that leaves Shift (TMS = 1).
- **The least significant bit goes first** in both directions.
- Capture loads the register: a device with IDCODE as instruction loads its 32-bit number. The instruction register loads a value whose two lowest bits are `01`.
- Update makes a shifted value valid, at the falling edge of TCK in that state.

## Registers that every host uses

| Register | Bits | Contents |
|---|---|---|
| Instruction | 2 or more, by device | after a reset IDCODE, or BYPASS if the device has no IDCODE |
| BYPASS | 1 | captures 0. The instruction is all ones; an instruction that a device does not know is BYPASS too |
| IDCODE | 32 | bit 0 is 1; bits 11 to 1 the maker; 27 to 12 the part; 31 to 28 the version |

Because BYPASS gives a 0 first and IDCODE a 1, a host can read the numbers of an unknown chain right after a reset: a first bit 0 is a device without IDCODE.

## Several devices

TDO of one device goes to TDI of the next. TCK and TMS go to all of them, so all are in the same state. A scan shifts through all registers in a row:
**the bits of the device nearest to TDO come out first**, and the bits that are to end in it must go in first. The devices that are not wanted get BYPASS and cost one bit each.

## Errors

JTAG has no checksum and no answer. A missing device shows as ones on TDO (the pull-up), a line that is stuck at 0 as zeros. The two bits `01` of each instruction register are the only test of the chain that is always there.

## Example: reset and read `0x4BA00477`

    TMS  1 1 1 1 1 0   1 0 0   0 x 31, 1   1 0
    TDO                        1 1 1 0 1 1 1 0  0 0 1 0 0 0 0 0  0 0 0 0 0 1 0 1  1 1 0 1 0 0 1 0
