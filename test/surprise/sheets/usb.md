# Low-speed USB packets, sending

USB 2.0 at its lowest speed, 1.5 Mbit/s, as mice and keyboards use it. **This sheet is about sending packets only. It does not make a USB device:** a device must also receive, recognise its address and answer within a few bit times.
Cycles are at 60 MHz; one bit is exactly 40 cycles.

**Where this comes from.** First written from general knowledge, then compared by an independent reviewer on 29 December 2026 with the **USB 2.0 Specification**, chapters 7 (electrical and timing) and 8 (packets), read at <https://www.pjrc.com/tmp/usb20.pdf>
(official place: <https://www.usb.org/document-library/usb-20-specification>). The section numbers below are those of that document. The check bits were compared with published examples: <https://www.oguchi-rd.com/technology/crc5.pdf> and <https://www.oguchi-rd.com/technology/crc16.pdf>.
**Not from a document:** `0xDD 0x94` as a recorded packet; it was only worked out, by two programs that share no code. We know of no point where these sources disagree.

## Wires

| State | D+ | D- | |
|---|---|---|---|
| J | 0 | 1 | the idle level at low speed. A 1.5 kOhm resistor on D- of the device holds it when nobody drives |
| K | 1 | 0 | |
| SE0 | 0 | 0 | both low: the end of a packet |
| SE1 | 1 | 1 | not allowed |

At full speed J and K are the other way round. Both lines change together. Nobody drives between packets.

## Bits

- **NRZI**: a 0 changes from J to K or back, a 1 keeps the level.
- **Bit stuffing**: after six ones in a row a 0 is put in, also if a 0 follows anyway, and **also right before the end of the packet**. The count begins with SYNC, whose last bit is a 1 (7.1.9).
- Every field goes **least significant bit first**, except the check bits.

## Packets

    SYNC   PID   payload   check bits   end of packet

| Part | Contents |
|---|---|
| SYNC | 8 bits `00000001`: from idle the lines go K J K J K J K K |
| PID | 4 bits, then the same 4 bits inverted |
| payload and check bits | by the kind of the packet, below |
| end of packet | SE0 for 2 bit times (80 cycles; 1.25 to 1.50 us are allowed, 75 to 90 cycles, 7.1.13.2), J for 1 bit time, then both lines are let go together |

| Kind | PID, bits 3 to 0 | Payload | Check bits |
|---|---|---|---|
| token | OUT `0001`, IN `1001`, SETUP `1101` | 7 bits address, 4 bits endpoint | CRC5 |
| data | DATA0 `0011`, DATA1 `1011` | 0 to 8 bytes at low speed (5.5.3, 5.7.3) | CRC16 |
| handshake | ACK `0010`, NAK `1010`, STALL `1110` | none | none |

A host sends tokens, both sides send data and handshakes. SOF is not used at low speed.

**What a host does besides, and this program does not:** it keeps a low-speed device awake with a **keep-alive**, a low-speed end of packet in each frame of 1 ms (table 7-2, note 4); without any a device goes to sleep, after 3 ms **[this number from memory, to be checked]**. And in front of each low-speed packet that goes down through a full-speed hub
it sends a **preamble** at full speed (chapter 8, near 8.6.5). So sending tokens alone does not make the chip a host.

**Check bits.** They cover the payload only, not SYNC, not the PID and no stuffed bits.

| | Polynomial | Start | Sent |
|---|---|---|---|
| CRC5 | x^5 + x^2 + 1 | all ones | inverted, the highest power first |
| CRC16 | x^16 + x^15 + x^2 + 1 | all ones | the same |

In a register that shifts to the right (the lowest bit first) the polynomials are `0x14` and `0xA001`, and the inverted register goes out lowest bit first.

## Times of a sender

| What | Limit | Cycles |
|---|---|---|
| Bit rate of a low-speed **device** | 1.5 Mbit/s, 1.5 %: 1.4775 to 1.5225 (7.1.11) | 40, exactly; the contract allows no error |
| Bit rate of a **host**, which alone sends tokens | 1.5 Mbit/s, **0.05 %**: 1.49925 to 1.50075 (7.1.11) | the same. The program cannot reach this by itself: **the oscillator of the board has to be right to 500 ppm** |
| Time to the next packet of the same sender, from the J at the end of the packet to the first K | at least 2 bit times (7.1.18) | 80 |
| Driving J before a packet | our choice: at most 2 bit times | 0 to 80 |

## Examples

- SETUP to address 0, endpoint 0: PID `0x2D`, then `0x00 0x10` with the CRC5 in the upper five bits.
- DATA0 with `80 06 00 01 00 00 40 00`: PID `0xC3`, check bits `0xDD 0x94` (each byte lowest bit first).
- DATA1 without data: PID `0x4B`, check bits all 0.
- ACK: PID `0xD2`.
