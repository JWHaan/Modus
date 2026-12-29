<!--- Tiny Tapeout datasheet page. The Writer role keeps this true to the evidence. -->

## How it works

Modus is a programmable protocol emulator. Protocols such as UART, SPI and I2C are programs loaded
into it, not circuits on it.

- **Processor.** Four threads share one pipeline and execute one 16-bit instruction per clock in a fixed
  rotation, so each thread has a slot every 4 cycles and none can delay another. The clock is 60 MHz.
- **Exact timing.** A program states the cycle in which a pin must change or be sampled, and the
  instruction waits for that cycle by itself. If it comes too late, a fault flag tells the host.
- **Memory.** 256 words of program and 256 words of data, 16 bits each, in two SRAM macros. All threads
  share them. Each thread also has a queue from the host (`TX`) and one to the host (`RX`), 4 words each.
- **Pins.** A program can use any free pin. It can drive `uio` pins high or low, or release them.
  After reset all `uo` pins are 1 and all `uio` pins are released.
- **Host link.** A fixed serial port loads programs and moves data. It is part of the chip and not one of
  the emulated protocols.

| Signal | Pin | Use |
|---|---|---|
| `HCS_N` | `ui[4]` | Host link: 0 during a frame |
| `HSCK` | `ui[5]` | Host link: clock from the host, 0 at rest |
| `HMOSI` | `ui[6]` | Host link: data to the chip |
| `HMISO` | `uo[5]` | Host link: data from the chip |
| free inputs | `ui[0]` to `ui[3]`, `ui[7]` | for programs |
| free outputs | `uo[0]` to `uo[4]`, `uo[6]`, `uo[7]` | for programs |
| free, both directions | `uio[0]` to `uio[7]` | for programs |

`ena` is ignored.

Do not share the wire of `HSCK` with another device while `onewire.asm`, `swd.asm`, `dali.asm` or `nec.asm` runs. These programs need it at 0 whenever
`HCS_N` is 1; otherwise their results can be wrong, late or missing, and no flag shows it.

**Programs and their pins**

| Program | Pins | Words |
|---|---|---|
| `uart.asm`, echo | receives on `ui[3]`, sends on `uo[4]` | 85 |
| `spi.asm`, controller | CS, MOSI, MISO, SCK on `uio[0]` to `uio[3]` | 161 |
| `i2c.asm`, controller | SCL on `uio[2]`, SDA on `uio[3]` | 72 |
| `onewire.asm`, host | DQ on `uio[4]` | 95 |
| `swd.asm`, host | SWCLK on `uio[5]`, SWDIO on `uio[6]` | 143 |
| `dali.asm`, control device | sends on `uo[6]`, receives on `ui[7]` | 126 |
| `nec.asm`, infrared receiver | receives on `ui[2]` | 106 |
| `mdio.asm`, target | MDC on `ui[2]`, MDIO on `uio[6]` | 77 |
| `mil1553.asm`, remote terminal | receives on `ui[2]` and `ui[7]`, sends on `uo[6]` and `uo[7]`; `uio[7]` is a scratch pin, connect nothing to it | 157 |
| `can_send.asm`, sender | TX on `uo[6]`, RX on `ui[7]`; `uio[7]` is a scratch pin, connect nothing to it | 113 |
| `can_receive.asm`, receiver | the same | 124 |

## How to test

Give the chip a 60 MHz clock, keep `HCS_N` at 1 and `HSCK` at 0, and release `rst_n`. Nothing runs until the
host starts it. If a reset comes during a frame, abandon that frame: after the reset, hold `HCS_N` at 1 for at least 8 clock
cycles before you send anything. Otherwise the chip reads the rest of the frame as a new command, which can overwrite a
memory or start threads.

**Frames.** Pull `HCS_N` to 0, send a command byte, then 16-bit words, all MSB first, and return `HCS_N` to 1. Bit 7 of the
command is 1 to read and 0 to write; the other bits are the register. All words of a frame go to the same
register. The chip samples `HMOSI` at the rising edge of `HSCK` and changes `HMISO` after the falling edge. When
reading, 8 dummy bits come before each word. `HSCK` must be high and low for at least 8 clock cycles each, so
its limit is 3.75 MHz at 60 MHz. `HCS_N` needs 8 cycles before the first rising edge, 8 after the last
falling edge, and 8 between frames.

| Address | Register | Contents |
|---|---|---|
| `0x00` | `ID` | Reads `0x4d01` |
| `0x01` | `RUN` | Bits 3 to 0: one for each thread, 1 runs it |
| `0x02` | `HERR` | Errors of the link; write a 1 to clear. Bit 0: memory access refused; 1: `TX` was full; 2: `RX` was empty; 3: unknown address |
| `0x04`, `0x05` | `PPTR`, `PDATA` | Program memory: address, and the word there. Each access moves the address on by one |
| `0x06`, `0x07` | `DPTR`, `DDATA` | Data memory, in the same way |
| `0x10` to `0x13` | `STAT` | One for each thread. Bits 0 to 4: faults late, illegal instruction, `TX` empty, `RX` full, pin refused; write a 1 to clear. Bit 5: halted; 6: its `RUN` bit; 9 to 7: words in `TX`; 12 to 10: words in `RX` |
| `0x14` to `0x17` | `ENTRY` | One for each thread: address of its first instruction |
| `0x18` to `0x1b` | `TX` | One for each thread: write a word for the program |
| `0x1c` to `0x1f` | `RX` | One for each thread: read a word from the program |

**Loading a program.**

1. Write 0 to the thread's bit in `RUN`. The other bits must keep their values.
2. Write the first address to `PPTR`, then all words to `PDATA` in one frame.
3. Write the first address to `PPTR` again and read the words back from `PDATA`.
4. Write the address of the first instruction to the thread's `ENTRY`.
5. Write 1 to the thread's bit in `RUN`.

A later program is loaded in the same way, without a reset, while up to three other threads keep running. If all
four run and none has halted, access to the program memory is refused. The memories lose their contents when
another Tiny Tapeout design is selected. Load them again after a reset too: what a reset does to a memory access
in progress has not been checked.

**While threads run.** Do not write a different word to the address at which a thread waits in `SET`, `OUT` or `WAIT`;
what that thread then does is undefined. Change the value of an `LDW` only while its thread is stopped: the two words
arrive one after the other, and in between the thread would run with a mixed value. Access to the data memory waits for a cycle without `LD` or `ST`. If
there is none for 32 cycles, it is refused, and `DPTR` does not move, so the later words of the frame land at
lower addresses. This takes all four threads doing nothing but `LD` and `ST` for that time. Read `HERR` after a
transfer; if bit 0 is set, repeat it.

**A first check.** Read `ID`; it gives `0x4d01`. Then load the words `0x3014`, `0xb008`, `0x0040`, `0x7d00` at address 0 and write 1 to
`RUN`. Thread 0 claims `uo[4]`, drives it from 1 to 0 and halts: `STAT` of thread 0 (`0x10`) reads `0x0060`. Write 0 to `RUN`, and `uo[4]`
returns to 1.

## External hardware

A host that drives the three inputs of the host link and reads `HMISO`, for example a microcontroller. The
chip has no pull-up or pull-down resistors: a line that programs release, such as an open-drain bus, needs a resistor on the board.
NEC needs an infrared receiver module, whose output is 0 during a burst. DALI and MIL-STD-1553 need their bus interface or transceiver; the pins carry logic levels only.

When a `uio` pin starts to drive a 1, or its thread is stopped while it drives a 1, it may show a 0 for a few hundredths of a nanosecond (39 ps in
our simulation of a layout, without the pads).
