# Serial Wire Debug host: protocol sheet

In our own words, from public documents only. It is meant to be enough to write a program without other sources.

Sources:
- ARM Debug Interface Architecture Specification ADIv5.0 to ADIv5.2, ARM IHI 0031C, chapters 2, 4 and 5: <https://documentation-service.arm.com/static/5f900b1af86e16515cdc0642>, copy read at
  <https://www.pjrc.com/tmp/ARM_debug.v5.2.pdf>. Packets, answers, line reset, switching from JTAG.
- Arm DSTREAM target interface, "SWD timing requirements": <https://www.manualslib.com/manual/2490558/Arm-Ds-5.html?page=26>, and the same numbers for a microcontroller:
  <https://onlinedocs.microchip.com/oxy/GUID-2BBF0A73-A043-4A40-A6CA-0FF154E4BFFE-en-US-11/GUID-14BFA25C-89F5-4535-94E7-287AC9E867FB.html>. The ADI specification itself gives no times.

## Wires

SWCLK is always driven by the host. SWDIO is driven by one side at a time and has a weak pull-up: undriven, it reads 1. **Both sides look at SWDIO at the rising edge** of SWCLK.
The host changes SWDIO at the falling edge; the target changes it after a rising edge. Everything is sent **least significant bit first**.

| Name | Meaning | Min | Max | Cycles at 60 MHz |
|---|---|---|---|---|
| Thigh, Tlow | each half of the clock | 10 ns | 500 us | 1 to 30,000 |
| Tos | falling edge to the host's change of SWDIO, also to drive or let go | -5 ns | 5 ns | 0: in the same cycle |
| Tis | SWDIO of the target stable before the rising edge | 4 ns | - | 1 |
| Tih | the same after the rising edge | 1 ns | - | 1 (it is still there in the cycle of the edge) |

The clock may stop between two transfers; the 500 us are for the halves inside one. The judge treats a pause with SWCLK = 1 between two operations as legal, however long. **This is our reading**: the specification says that a host continues at
once or inserts idle clocks, and does not say how long a clock may last.

## Clocks of a transfer

| Clocks | Who drives | Contents |
|---|---|---|
| 8 | host | request: start `1`; APnDP; RnW; A[2]; A[3]; parity; stop `0`; park `1` |
| 1 | nobody | turnaround |
| 3 | target | ACK: OK is `1 0 0` on the wire, WAIT `0 1 0`, FAULT `0 0 1` |

The request parity makes the number of ones in APnDP, RnW, A[2], A[3] and parity even. Then, if the answer was OK:

| | Clocks | Who drives | Contents |
|---|---|---|---|
| read | 33 | target, without a turnaround before it | 32 data bits, then their even parity |
| | 1 | nobody | turnaround |
| write | 1 | nobody | turnaround |
| | 33 | host | 32 data bits, then their even parity |

After WAIT or FAULT there is no data phase, only one turnaround clock, and the host has the line again. (This holds while overrun detection is off, as after a power-up. We never switch it on.)

After any transfer the host either starts the next one at once or clocks **idle** bits, SWDIO = 0. A 1 would be a start bit. It is good practice to send 8 idle clocks after the last transfer, so that the target can finish it.

## Connecting

1. **Line reset**: at least 50 clocks with SWDIO = 1, then at least 2 idle clocks.
2. The first transfer after it must be a read of DPIDR. Anything else has no defined answer.

Most chips wake up speaking JTAG on the same pins. Then the host sends: at least 50 clocks with 1; the 16 bits `0xE79E`, least significant first (on the wire `0111 1001 1110 0111`); again at least 50 clocks with 1; at least 2 idle clocks; read DPIDR.

## Registers of the debug port (APnDP = 0)

| A[3:2] address | Read | Write |
|---|---|---|
| `0x0` | DPIDR | ABORT. Bit 3 clears WDATAERR |
| `0x4` | CTRL/STAT | CTRL/STAT. Bits 28 and 30 ask for power; bits 29 and 31 answer. Bit 7 (WDATAERR): a write had wrong parity |
| `0x8` | RESEND | SELECT |
| `0xC` | RDBUFF: the result of the last read of an access port | - |

DPIDR: bit 0 is 1; bits 11 to 1 name the designer (Arm: `0x23B`); bits 15 to 12 the version. Older texts call it IDCODE. An example is `0x2BA01477`.

Requests, as bytes whose bit 0 goes first: read DPIDR `0xA5`, write ABORT `0x81`, read CTRL/STAT `0x8D`, write CTRL/STAT `0xA9`, write SELECT `0xB1`, read RDBUFF `0xBD`. For an access port, address `0xC`: read `0x9F`.

Reads of an access port (APnDP = 1) are posted: each gives the result of the one before, and RDBUFF gives the last one.

## Errors that a host must handle

| What | On the wire | A host should |
|---|---|---|
| WAIT | ACK `0 1 0`, no data | ask again later |
| FAULT | ACK `0 0 1`, no data | read CTRL/STAT, clear the flag through ABORT |
| No answer: no target, or it lost track after wrong parity, stop or park bit | nobody drives, the ACK reads `1 1 1` | leave SWDIO undriven for as long as a data phase could last, 33 clocks, then make a line reset |
| Wrong parity in the data of a read | parity bit | throw the data away, read again |

A target that saw wrong parity in the data of a write has already said OK. It drops the data and answers FAULT from then on, except to DPIDR, CTRL/STAT and ABORT.

## Example: line reset and reading `0x2BA01477`

    SWDIO  1 x 50 or more, 0 0,  1 0 1 0 0 1 0 1,  -,  1 0 0,  1 1 1 0 1 1 1 0  0 0 1 0 1 0 0 0  0 0 0 0 0 1 0 1  1 1 0 1 0 1 0 0,  P,  -
    who    host                  host = 0xA5       nobody  target ............................................................... nobody

`0x2BA01477` has 14 ones, so the parity bit P is 0.
