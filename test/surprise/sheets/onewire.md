# 1-Wire host: protocol sheet

In our own words, from public documents only. It is meant to be enough to write a program without other sources.
Times are for standard speed. Cycles are for a clock of 60 MHz: 1 us is 60 cycles.

Sources:
- Dallas/Maxim DS18B20 data sheet: <https://www.analog.com/media/en/technical-documentation/data-sheets/DS18B20.pdf>, older copy read at
  <https://user-web.icecube.wisc.edu/~kitamura/NK/Datasheets/Dallas_1Wire/DS18B20.pdf>. Times, commands, temperature format.
- Maxim MAX31820 data sheet, the same times and commands: <https://cdn.sparkfun.com/datasheets/Sensors/Temp/MAX31820.pdf>
- Maxim application note 126, "1-Wire Communication Through Software", the recommended times of a host:
  <https://www.analog.com/en/resources/technical-articles/1wire-communication-through-software.html>
- Maxim application note 27, the CRC and its example:
  <https://techwww.in.tu-clausthal.de/site/Dokumentation/OneWire/ApplicationNotes/App27_CRC.pdf>

## The line

One wire, DQ, with a resistor to the supply. It rests at 1. Host and devices only ever pull it to 0 or let go; nobody drives a 1.
Every action begins with the host pulling the line low. A device never begins anything by itself.

## Reset and presence

1. The host pulls the line low for tRSTL and lets go.
2. A device waits tPDHIGH after the line rose, then pulls it low for tPDLOW. This is the presence pulse.
3. The host looks at the line while the pulse must be there, whatever the device: between 60 us (the latest begin) and 75 us (the earliest
   end, 15 + 60) after it let go. The application note uses 70 us. A 1 at this point means that there is no device.
4. The host starts no slot before tRSTH has passed since it let go.

## Bits

Each bit is a time slot, which begins when the host pulls the line low. Bytes go **least significant bit first**.

| Slot | Host | Device |
|---|---|---|
| Write 1 | low for tLOW1, then lets go | looks at the line 15 to 60 us after the slot began |
| Write 0 | low for tLOW0, then lets go | the same |
| Read | low for at least 1 us, lets go, looks at the line before 15 us have passed since the slot began | sends 0: holds the line low until at least 15 us (tRDV) after the slot began, and lets go before the slot ends. Sends 1: does nothing |

A read slot and a write-1 slot look the same on the wire if the device sends a 1. After letting go the line needs time to rise, so a host
should look late in the window: long after it let go, but before 15 us.

## Times

| Name | Meaning | Min | Typical (AN126) | Max | Cycles min | Cycles typ | Cycles max |
|---|---|---|---|---|---|---|---|
| tRSTL | reset, low | 480 us | 480 us | 960 us (see below) | 28,800 | 28,800 | 57,600 |
| tRSTH | from the end of the reset pulse to the first slot | 480 us | 70 + 410 us | - | 28,800 | 28,800 | - |
| tPDHIGH | end of the reset pulse to the presence pulse | 15 us | - | 60 us | 900 | - | 3,600 |
| tPDLOW | length of the presence pulse | 60 us | - | 240 us | 3,600 | - | 14,400 |
| tSLOT | begin of a slot to the begin of the next one | 60 us | 70 us | none; a pause between slots is free | 3,600 | 4,200 | - |
| tREC | line high before the next slot | 1 us | 10 us | - | 60 | 600 | - |
| tLOW1 | write 1, low | 1 us | 6 us | 15 us | 60 | 360 | 900 |
| tLOW0 | write 0, low | 60 us | 60 us | 120 us | 3,600 | 3,600 | 7,200 |
| tINIT | read, low by the host | 1 us | 6 us | below 15 us | 60 | 360 | 899 |
| tRDV | read, data valid after the slot began | - | host looks at 15 us | 15 us | - | - | 900 |
| tCONV | temperature conversion, 12 bits | - | - | 750 ms (9 bits: 93.75 ms) | - | - | 45,000,000 |

The data sheet gives no maximum for tRSTL, but warns that a device that takes its power from the line may restart after more than 960 us.
The judge uses 960 us as a maximum. **This is our choice, stricter than the data sheet.**

The time that AN126 gives for looking at the line in a read slot, 6 + 9 = 15 us, has no reserve: a device may let go just then. Look earlier.

The tables of the DS18B20 and MAX31820 also name a maximum of 120 us for tSLOT. **We read it as the longest time in which a slot itself is over** (60 to 120 us, like tLOW0), not as a limit for the pause after it: the same
data sheets allow any recovery time between slots, as long as the line is high.

## Commands

The first byte after a reset with presence is a ROM command. After it (and after the ROM code, if there is one) follows a function command.

| Byte | Name | Then |
|---|---|---|
| `0x33` | Read ROM | 64 read slots: the ROM code. Only with a single device on the line |
| `0x55` | Match ROM | the host writes a ROM code; only this device goes on |
| `0xCC` | Skip ROM | all devices go on |
| `0x44` | Convert T | the sensor measures. If it has its own supply, read slots give 0 while it is busy and 1 when it is ready |
| `0xBE` | Read scratchpad | 72 read slots: 9 bytes. The host may stop at any time with a reset |
| `0x4E` | Write scratchpad | the host writes 3 bytes: TH, TL, configuration |

Other ROM commands (`0xF0` search, `0xEC` alarm search) are not part of this work.

**ROM code**, in the order on the wire: family code (`0x28` for the DS18B20), 6 bytes serial number, CRC of these 7 bytes.

**Scratchpad**, in the order on the wire: temperature low byte, temperature high byte, TH, TL, configuration (`0x7F`: 12 bits), three
reserved bytes, CRC of the first 8 bytes. The temperature is a signed 16-bit number in 1/16 degree: `0x0191` is +25.0625 degrees, `0xFF5E` is -10.125
degrees, and `0x0550` (+85) is the value before the first conversion.

## CRC

Polynomial x^8 + x^5 + x^4 + 1. The register starts at 0 and takes the bits in the order on the wire. For each bit b: `f = b xor reg[0]`,
`reg = reg >> 1`, and if f is 1 `reg = reg xor 0x8C`. Taking the CRC byte itself as well leaves 0 if all is right. The example of AN27:
the ROM code `02 1C B8 01 00 00 00` has the CRC `A2`.

## Errors that a host must handle

| What | On the wire | A host should |
|---|---|---|
| No device | no low level between 15 and 300 us after the reset pulse | report it and send no command |
| Line stuck at 0 | still low 480 us after the reset pulse | report it |
| Wrong CRC | the register is not 0 after the last byte | report it; read again |
| Sensor still busy | read slots give 0 | go on asking, with a limit |
| Short pulse from outside while the line rests | low for less than 15 us without a slot | ignore it: a host only looks at the line in its own slots |

## Example: one sensor, measured and read

| Host | Device | Meaning |
|---|---|---|
| reset | presence | |
| `CC 44` | | skip ROM, convert |
| read slots | 0 0 ... 0 1 | busy, then ready |
| reset | presence | |
| `CC BE` | | skip ROM, read scratchpad |
| 72 read slots | `91 01 4B 46 7F FF 0C 10` + CRC `70` | +25.0625 degrees |

And reading the ROM code of a single device: reset, presence, `33`, then 64 read slots give for example `28 1C B8 01 00 00 00` + CRC `C6`.
