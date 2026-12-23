# 0003: Low-speed USB loop for sending

Decided by W1. The program is in `spec/isa.md` section 8.5, its slots are in `spec/budgets.yaml`.

- **One event per bit, also for a 1.** `SET +A` without lanes keeps the time base, so every way through the loop has one step per bit, and the checker needs no loop bound.
- **`BIT` and a branch, not `OUT`.** The level depends on the level before, not on the bit alone. `OUT` cannot toggle; `SET` with `t` moves both lines at the same clock edge.
- **`r0` counts down the ones.** Every path that sends a 0 loads 6 again, a stuffed 0 included. The test for the end of the packet comes after the stuffing, so a packet that ends with six ones still gets its stuffed bit.
- **5 slots instead of 6.** The loop that was tried with the draft needed 6 and was certified from 24 cycles per bit. Here the two values of a bit take separate ways, and none has both `LDI` and `DJNZ` in one bit time.
- **One byte per word of `TX`.** Packets may have any number of bytes. The price: the host must deliver a byte every 320 cycles on average, and each one at most 316 cycles after the slot that took the one before out of `TX` (`spec/isa.md` section 8.5). At the highest rate of the host link a word within a write frame takes 256.
- **End of the packet = `TX` empty.** This saves a length word, but the host must wait between two packets.
- **Pins `uio[4]` and `uio[5]`.** Free, bidirectional and not used by the other reference programs.

**Tried:** a throwaway simulator and checker, written for W1 and not in the repository. 2,400 random packets of 2 to 12 bytes at 20, 32 and 40 cycles per bit were decoded correctly, with no late event. **Not tried:** the RTL, which does not exist,
a real receiver, electrical levels, receiving, and the shortest wait between two packets, which is only calculated. The oracle has no checker for this protocol.
