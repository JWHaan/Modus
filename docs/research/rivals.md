# What two other public entries taught us

Read from their public repositories on 22 December 2026, then checked by a second agent. Nothing of theirs was run or copied, and both have
certainly moved on since. This page is a list of lessons, not a judgement of either project. Both are worth reading.

| | [PRISM](https://github.com/kdp1965/ihp-um-janestreet-prism) | [2AMLogic](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator) |
|---|---|---|
| Idea | Loadable 32-state machine, up to two at once, plus a RISC-V CPU | Four small 8-bit CPUs with fixed instruction costs |
| Known for | Wide reach, shown on an FPGA: USB device, 10BASE-T with a working IP stack, VGA | Deep verification, with many proofs on instruction cost and pins |

Modus takes another way to the same goal: four threads that cannot delay each other, and an assembler that refuses a program unless it can show that
every timed instruction starts in time.

## Engineering facts to use

| Fact | Affects |
|---|---|
| Synchronize every input from the start, and include the delay in the spec, model and assembler | W1, W6 |
| Hold open-drain data at 0 and switch only the output enable | W1, W6 |
| Any queue needs full and overrun flags; "empty" does not mean "the last bit has left" | W1, W6, W9 |
| The 256x16 SRAM takes about 5 ns to read at the slow corner: register its output before decode | W1, W5 |
| Each SRAM output drives at most 64 fF and inputs have a 0.6 ns slew limit; both builds needed care, so buffer the pins | W7, W8 |
| SRAM power pins are Metal4 stripes at 11.24 um pitch, and the default power grid misses them. A 44.96 um strap pitch lines up; the offset depends on macro size | W8 |
| LVS and DRC can both pass with a shorted or unpowered macro: check power separately | W8 |
| OpenROAD 26Q4 may report a false short on the SRAM's Metal4 blockage | W8 |
| Timing exceptions are silently ignored when synthesis renames a net | W8 |
| An 8x4 build at high utilisation can reach the 6-hour CI limit; one at 35% fits | W8 |
| I2C at 400 kHz needs a longer low time (about 70/55 rather than 62/63 at 50 MHz) once pull-ups are real | W12 |
| Gate-level runs can take more than 100 minutes: keep that suite small | W8, W12 |
| USB hosts send packets back to back, which a first version easily misses | W14 |
| On-chip halt, single step and trace help to find real bugs, as PRISM shows | W1, to consider |
