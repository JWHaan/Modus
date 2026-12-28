# CAN 2.0A node at logic level: protocol sheet

In our own words, from public documents only. It is meant to be enough to write a program without other sources.

Sources:
- Robert Bosch GmbH, "CAN Specification 2.0", 1991, Part A: <https://www.ele.uva.es/~jesman/BigSeti/ftp/Comunicaciones/CAN/can2spec.pdf>. Frames, CRC, stuffing, arbitration, bit timing, synchronisation, errors. It gives no absolute times.
- Hartwich and Bassemir, Robert Bosch GmbH, "The Configuration of the CAN Bit Timing": <http://www.oertel-halle.de/files/cia99paper.pdf>. Oscillator tolerance.
- NXP, TJA1051 data sheet, Rev. 9: <https://www.nxp.com/docs/en/data-sheet/TJA1051.pdf>. Loop delay of a transceiver.
- TI, SN65HVD230 data sheet: <https://www.ti.com/lit/ds/symlink/sn65hvd230.pdf>. A second loop delay, for comparison.
- CAN in Automation, "CANopen lower layers": <https://can-cia.org/can-knowledge/canopen-lower-layers>. Recommended sample point of 87.5 %.
- CRC catalogue, entry CRC-15/CAN: <https://reveng.sourceforge.io/crc-catalogue/1-15.htm>. Check value.

ISO 11898-1 is not free; we did not read it.

**This is not a conforming CAN node.** It is a demonstration. Left out: error frames, error flags, error counters and bus-off, overload frames, remote frames, extended (29-bit) frames,
automatic retransmission, bit errors outside arbitration and ACK, form errors in the received EOF, the resynchronisation jump width, and receiving the winner's frame after lost arbitration.

## Signals

The node talks to a transceiver with two logic wires. **0 is dominant, 1 is recessive.** A dominant level of any node wins on the bus.

| Wire | Direction | Meaning |
|---|---|---|
| TX | from the node | 0 makes the bus dominant; 1 at rest |
| RX | to the node | the level of the bus, **including the node's own TX**, later by the loop delay of the transceiver |

## Data frame

Bits in the order on the wire. Every field goes **most significant bit first**.

| Field | Bits | Level | Stuffed | In the CRC |
|---|---|---|---|---|
| Start of frame (SOF) | 1 | 0 | yes | yes |
| Identifier ID10 to ID0 | 11 | the value; ID10 to ID4 are not all 1 | yes | yes |
| RTR | 1 | 0 in a data frame | yes | yes |
| IDE (r1 in the specification) | 1 | 0 | yes | yes |
| r0 | 1 | 0 | yes | yes |
| DLC | 4 | number of data bytes, 0 to 8. We never use 9 to 15 | yes | yes |
| Data | 8 x DLC | first byte first | yes | yes |
| CRC | 15 | see below | yes | - |
| CRC delimiter | 1 | 1 | no | |
| ACK slot | 1 | the sender sends 1; every receiver with a good CRC sends 0 | no | |
| ACK delimiter | 1 | 1 | no | |
| End of frame (EOF) | 7 | 1 | no | |

Then at least 3 recessive bits (intermission) before the next SOF. The arbitration field is the identifier and RTR.

## Bit stuffing

From SOF to the last CRC bit, after **5 equal bits** on the wire the sender adds one bit of the other level. The added bit counts for the next run of 5. It is not data and not part of the CRC. A receiver removes it.
If the last 5 bits of the CRC field are equal, a stuff bit follows them, before the CRC delimiter. A sixth equal bit where a stuff bit must be is a **stuff error**.

## CRC

15 bits, polynomial x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1 (`0x4599`), start value 0, no inversion at the end. Over the bits from SOF to the last data bit, without stuff bits.
For each bit: `next = bit xor register[14]; register = (register << 1) & 0x7FFF; if next: register ^= 0x4599`. The register is then sent, bit 14 first.
The check value over the ASCII text `123456789`, each byte most significant bit first, is `0x059E`.

A shift-right register does the same with the mirrored polynomial `0x4CD1`: `f = (register xor bit) and 1; register >>= 1; if f: register ^= 0x4CD1`. Its bit 0 is sent first.
A receiver that runs the CRC over the data **and** the 15 CRC bits ends with 0 if the frame is good.

## Times

All in cycles of the 60 MHz clock (16.67 ns). The nominal bit is 2000 ns (500 kbit/s). **Our choice:** 500 kbit/s; 1 Mbit/s is not required.

| Name | Meaning | Min ns | Typ ns | Max ns | Min, typ, max cycles | From |
|---|---|---|---|---|---|---|
| Tbit | bit time of any node. **Both hold:** edge number k of bits after SOF lies k x Tbit after SOF, **and** every distance between two edges of a sender is a whole number of bit times within 0.5 % | 1990 | 2000 | 2010 | 119.4, 120, 120.6 | **Our choice** of 0.5 %: the tolerance that Part A section 9 names for the unchanged protocol |
| Tsample | begin of a bit to the point where a node reads it | 1200 | 1500 | 1750 | 72, 90, 105 | **Our choice**; the upper end is the 87.5 % of CiA |
| Tloop | TX edge to the RX edge of the same node | 40 | - | 250 | 3, -, 15 | TJA1051, the version with the VIO pin. SN65HVD230: typ 70 to 155, max up to 185 ns in its two faster modes |
| Tack | each edge of a receiver's ACK against the begin or end of the ACK slot | -200 | 0 | +400 | -12, 0, +24 | **Our choice** |
| Tidle | recessive bus before a node may send SOF (at least; sending rule 1) | 21,890 (11 x 1990) | 22,000 | - | 1314, 1320, - | 11 bits: ACK delimiter, EOF, intermission; Part A sections 3.1 and 3.2 |
| Tpulse | dominant pulse on an idle bus that is not taken for SOF | - | - | 1000 | -, -, 60 | **Our choice**: half a bit |
| Tslow | a receiver accepts an edge to recessive that comes this much late | 0 | 0 | 500 | 0, 0, 30 | **Our choice** |
| Tjoin | another sender's SOF after ours, as seen on the bus | 0 | - | 500 | 0, -, 30 | **Our choice**, at bus level |

A cycle number that is not whole is rounded inwards: edge k of bits lies from `ceil(k x 119.4)` to `floor(k x 120.6)` cycles after SOF. So the first bit is exactly 120 cycles.
Two edges n bits apart, neither of them SOF, lie from `ceil(n x 119.4)` to `floor(n x 120.6)` cycles apart, and never with less room than 1 cycle around 120 n: 119 to 121 for one bit, 359 to 361 for three.
In whole cycles of this clock that leaves a sender at most 1 cycle in 3 bits (0.28 %) over short distances.

The specification gives no percentages for the bit rate or the sample point: its bit is made of time quanta that each node sets up (Part A section 8). The Bosch paper gives at most 1.58 % oscillator tolerance for the best setting.

## Synchronisation (receiver)

- **Hard synchronisation:** the edge from recessive to dominant of SOF starts the bit timing.
- **Resynchronisation:** every later edge from recessive to dominant is at the begin of a bit; the receiver moves its timing to it. Edges to recessive are not used.
  A sender sends at least one such edge in every 10 bits of a stuffed field.
- Real controllers move by a limited jump (SJW) per edge. **Our choice:** a program may move by the whole difference.
- **Section 9 of Part A is not applied.** Its first change would take a dominant third bit of the intermission for a SOF. Here the intermission is 3 recessive bits, and no sender may start in it.
- A node that is **sending** does not resynchronise in its own frame (our choice; it is the node that set the timing).
- If the level at the sample point of a SOF is recessive, it was noise: go back to waiting.

## Sending and arbitration

1. Wait until the bus has been recessive for Tidle, **and**, after any frame that the node saw end, until 3 bits of intermission have passed after its EOF: whichever is later. Any dominant level starts the count of Tidle again.
   After an acknowledged frame both give the same time (ACK delimiter 1 + EOF 7 + 3 = 11 bits after the ACK slot). After a frame without ACK they differ: with a CRC that ends in four recessive bits, 11 recessive bits are over
   inside the EOF, and the SOF must wait until 17 bits after the last dominant one.
2. Send SOF and the frame. At the sample point of each bit of the arbitration field (stuff bits included) compare: **sent 1, read 0 means another node won.** Stop at once: TX stays 1.
3. In the ACK slot send 1 and read at the sample point. 0: somebody has the frame. 1: nobody does.

When two nodes start together, the lower identifier wins, because its 0 comes first. A real node then receives the winner's frame and sends its own again later; see "left out".

## Receiving

Destuff from SOF on. DLC gives the length. After the CRC sequence (and its stuff bit, if due) come the CRC delimiter and the ACK slot. With a good CRC, drive TX to 0 for the ACK slot, then 1.
With a wrong CRC, do not drive. After a stuff error drive nothing and wait until the bus is idle again. (A real node would send an error flag; see "left out".)
**A receiver's wait for an idle bus must be shorter than 11 bits of the fastest sender, 1,313 cycles** (11 x 119.4 = 1,313.4): the next SOF may come that soon after the ACK slot. This is less than Tidle, which is for senders.
A real receiver takes a frame as valid only at the last but one bit of EOF. This node reports at the ACK.

## Error cases

| Case | On the wire | The node |
|---|---|---|
| Nobody else there | ACK slot reads 1 | reports it; does not send again by itself |
| Lost arbitration | sent 1, read 0 in identifier or RTR | stops driving, reports it |
| CRC error | received CRC differs | no ACK, reports it |
| Stuff error | 6 equal bits in a stuffed field | no ACK, reports it, waits for an idle bus |
| Glitch on the idle bus | dominant pulse up to Tpulse | nothing |
| Glitch while sending | dominant pulse on a recessive bit, not at the sample point | nothing |

## Worked example

Identifier `0x123`, two bytes `0x11 0x22`.

    field     SOF  identifier   RTR IDE r0  DLC   data               CRC = 0x4B7
    unstuffed 0    00100100011  0   0   0   0010  00010001 00100010  000010010110111

Stuffing adds two bits, both 1: after `00000` that ends in the DLC (wire bit 17, counted from 0 = SOF), and after `00000` at the start of the CRC (wire bit 40). The 52 bits on the wire:

    00010010001100000 1 1000010001001000100000 1 10010110111
    ^SOF              ^stuff (17)              ^stuff (40)

Then CRC delimiter `1` (bit 52), ACK slot (bit 53: sender 1, receiver 0), ACK delimiter `1`, EOF `1111111` (bits 55 to 61). The next SOF may be bit 65 or later.
With SOF at cycle s and 120 cycles a bit, bit k begins at s + 120 k, so the ACK slot begins at s + 6360.
