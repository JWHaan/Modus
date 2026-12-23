# 0004: Shared hardware helpers

`HANDOFF.md` section 1 allows a helper in hardware only if at least three unrelated protocols use it, and wants the reason written down.

| Helper | Used by | Why not in software |
|---|---|---|
| Shift registers with auto-pull and auto-push | UART, SPI, I2C, low-speed USB | Shifting, counting and FIFO access would cost 3 to 4 slots per bit; SPI at 3.75 MHz has 4 in total |
| `WAIT` with the exact cycle of an edge | UART receive, I2C clock stretching, any receiver that follows the sender's clock | A loop that polls sees an edge up to several slots late and by an unknown amount |
| Snapshot of the input lanes at each event | UART receive, SPI, I2C | An instruction reads a pin in its own slot, not in the cycle of the event |
| `CRC`, one step over the last shifted bit | USB packets, Modbus on a UART, packet error codes of SMBus, SD card commands over SPI | Four or more slots per bit. The polynomial is in a register, so any code of up to 16 bits works |

None of them knows a protocol: widths, order, lanes, polynomial and times are set by the program.
