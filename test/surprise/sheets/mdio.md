# MDIO, clause 22 of IEEE 802.3

The management bus of Ethernet. A controller (the MAC side, called STA) reads and writes 16-bit registers of up to 32 PHYs. **The chip is a PHY, the target.** Cycles are at 60 MHz (16.67 ns).

## Signals

| Line | Driven by | Rest | Notes |
|---|---|---|---|
| MDC | the controller only | low or high, any | The clock. It need not be periodic and may stop at any time |
| MDIO | the controller, or one PHY | 1, by a pull-up | Three-state. 1.5 kOhm pull-up is usual; sources name 1.5 to 10 kOhm |

Both sides look at MDIO at the **rising edge** of MDC. A PHY drives both levels actively (push-pull) while it owns the line, and releases it otherwise. **Our choice:** no open drain for a 1, because a pull-up of
some kOhm is too slow for 400 ns bits on a shared line. LAN8720, and one passage of the Microchip page, call the pin open drain.

## Frame

One frame is a preamble and 32 more clocks. All fields go **most significant bit first**.

| Field | Bits | Read | Write | Driven by |
|---|---|---|---|---|
| Preamble | 32 or more | ones | ones | controller, or the pull-up |
| ST, start | 2 | `01` | `01` | controller |
| OP | 2 | `10` | `01` | controller |
| PHYAD | 5 | address | address | controller |
| REGAD | 5 | register | register | controller |
| TA, turnaround | 2 | `Z0` | `10` | read: nobody, then the PHY. Write: controller |
| DATA | 16 | D15 to D0 | D15 to D0 | read: PHY. Write: controller |

After a frame nobody need drive: the pull-up gives ones. Such clocks count towards the next preamble.

**A read, edge by edge.** Call `R1` the rising edge at which the controller's last REGAD bit is taken.

1. The controller releases MDIO after `R1` (after its hold time).
2. `R2`, first TA bit: nobody drives. The line is 1.
3. After `R2`, within 300 ns, the PHY drives 0. `R3` takes it.
4. After `R3` the PHY drives D15, and so on. Each bit is put out after one edge and taken at the next.
5. `R19` takes D0. Within 300 ns after `R19` the PHY releases the line.

## Times

| Time | Min | Typ | Max | Cycles min / typ / max | Whose |
|---|---|---|---|---|---|
| MDC period | 400 ns | 400 ns (our choice: 2.5 MHz) | none | 24 / 24 / none | controller |
| MDC high | 160 ns | 200 ns (our choice) | none | 10 / 12 / none | controller |
| MDC low | 160 ns | 200 ns (our choice) | none | 10 / 12 / none | controller |
| Setup: MDIO stable before the rising edge | 10 ns | 200 ns (our choice: the controller changes MDIO at the falling edge) | none | 1 / 12 / none | controller |
| Hold: MDIO stable after the rising edge | 10 ns | 200 ns (our choice, as above) | none | 1 / 12 / none | controller |
| PHY output delay: rising edge to a change of what the PHY drives | 0 ns | not found | 300 ns | 0 / - / 18 | PHY |

- Cycles: a minimum is rounded up, a maximum down.
- The output delay holds for every change of the PHY: the start of TA, each data bit and the release.
- The setup and hold of the controller do not apply to what a PHY drives. In the first TA bit nobody has to hold the line.
- Rise and fall times of MDC and MDIO: not found.
- Single PHY chips promise more than the standard asks (DP83848 and LAN8720: at most 30 ns output delay). This sheet judges the 300 ns of the standard.

**What a chip at 60 MHz can meet.** MDIO is taken with the same clock edge of the chip as the one that first sees MDC high. That edge is up to 16.7 ns after the true edge of MDC. So a controller that holds MDIO for only
10 ns may be read wrongly. **Our choice:** the scenarios keep a hold of at least 2 cycles (33 ns), which is legal. A setup of 1 cycle is enough.

## What a PHY does

1. It answers only frames with its own PHYAD. A frame of another PHY is left alone: it never drives MDIO in it.
2. It needs **32 ones in a row** at rising edges before the 0 of ST. After a shorter preamble it does nothing. Ones at the end of the frame before and idle ones are ones on the line too.
   **Not specified by this sheet:** a preamble shorter than 32 that reaches 32 only with ones from before. No scenario does that.
3. Preamble suppression (bit 6 of register 1) is **not supported** (our choice). Every frame has its preamble.
4. MDC may stop anywhere, for any time. The PHY waits and keeps driving what it drives. There is no timeout (our choice; the standard sets no longest period).

## Error cases

| What the controller sends | What the PHY does |
|---|---|
| ST is not `01` (`00` is clause 45) | Ignores it, waits for a new preamble |
| OP is `00` or `11` | The same |
| Preamble shorter than 32 (see rule 2) | Ignores the frame |
| Another PHYAD | Ignores the frame. In a read, another PHY may drive TA and DATA |
| TA of a write is not `10` | Not specified. A PHY need not check it (our choice); no scenario sends it |
| A read that no PHY answers | The controller reads ones: TA `11`, data `0xFFFF` |

**There is no checksum and no parity in clause 22.** The only checks are ST, OP, PHYAD and the 0 of the read turnaround.

## Worked example

PHY address 5 (`00101`). The preamble of 32 ones is left out.

Read register 1, which holds `0x786D`:

```text
         ST OP PHYAD REGAD TA DATA
sent by  01 10 00101 00001 Z                      controller, then nobody
PHY                         0 0111 1000 0110 1101
on wire  01 10 00101 00001 10 0111 1000 0110 1101     (Z reads as 1)
```

Write `0x1200` to register 0:

```text
on wire  01 01 00101 00000 10 0001 0010 0000 0000     all from the controller
```

The 12 bits after ST, read as a number: `10 00101 00001` = `0x8A1` for the read and `01 00101 00000` = `0x4A0` for the write.

## Sources

The text of IEEE 802.3 itself was not read. Its numbers are taken from these documents, which were opened:

- IEEE 802.3 ad hoc presentation that quotes subclauses 22.2.2.13 and 22.3.4 (MDC 160 ns high and low and 400 ns period, setup and hold 10 ns, PHY delay at most 300 ns): https://www.ieee802.org/3/NGAUTO/public/adhoc/perezaranda_NGAUTOah_190417.pdf
- Wikipedia, Management Data Input/Output (frame, 0 to 300 ns, pull-up range): https://en.wikipedia.org/wiki/Management_Data_Input/Output
- TI DP83848-EP data sheet (frame, turnaround, 32 ones after a wrong start or opcode, 1.5 kOhm pull-up, its own times): https://www.ti.com/lit/ds/symlink/dp83848-ep.pdf
- SMSC LAN8720 data sheet (frame, MDC not periodic and without a longest time, rising edge, its own times): https://media.digikey.com/pdf/Data%20Sheets/SMSC/LAN8720.pdf
- Microchip, PHY management techniques (frame, pull-up range): https://onlinedocs.microchip.com/oxy/GUID-E4098E15-180F-4086-BC4A-070E637A8B56-en-US-1/GUID-123B0674-66D9-4BE7-AF33-7A1BFCD50B33.html
