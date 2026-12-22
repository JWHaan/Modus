# What the two public rivals teach us

Read from their source and CI records on 22 Dec 2026, then fact-checked by a second agent. Nothing of
theirs was run or copied. This updates section 3 of [HANDOFF.md](../../HANDOFF.md).

| | [PRISM](https://github.com/kdp1965/ihp-um-janestreet-prism) | [2AMLogic](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator) |
|---|---|---|
| Idea | Loadable 32-state machine, up to two at once, plus a RISC-V CPU | Four tiny 8-bit CPUs with fixed instruction costs |
| Slow-corner timing | Fails: -6.4 ns against a 14.5 ns target; about 48 MHz | Passes: +6.7 ns at 50 MHz |
| Area use | 73.5% | 34.8% |
| Real hardware (their statements) | FPGA: USB device on a Mac; 10BASE-T with a working IP stack; VGA | FPGA bitstream; no board capture found |
| Waiting for a pin edge | Yes, configurable per half | No; polls every 3 cycles at best |
| Input synchronizer | Yes, optional | None; found after their freeze |
| SPI and I2C controllers | SPI mode 0 only; no I2C clock stretching | All SPI modes; three I2C images miss timing once pull-up rise time counts |
| Proofs | CPU parts only; not run in CI | Extensive, on instruction cost and pins; not run on every commit |
| Whole-program timing certificate | None found | None; the assembler totals marked sections |
| Layout built from source in CI | No; the author's local build is republished | Yes |

## Where Modus can stand apart

1. **A timing certificate for every program.** Neither has one. 2AMLogic comes closest, so claim the
   whole-program guarantee, not "the first assembler that counts cycles".
2. **Surprise protocols with no RTL change.** PRISM added hardware for Ethernet, CAN, SpaceWire and VGA.
3. **All SPI modes and I2C clock stretching with exact checks,** on real open-drain pins.
4. **Clean slow-corner timing at 60 MHz,** built from source in CI.
5. **Gates that agents cannot loosen.** 2AMLogic's approvals can be comments from an account that its
   agents also use. PRISM's CI reads no timing slack.

We will not win on breadth or live demos. Expect PRISM to show a board on video.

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
| PRISM's 8x4 build hit the 6-hour CI limit at high utilisation; 2AMLogic's fits at 35% | W8 |
| I2C at 400 kHz needs a longer low time (about 70/55 rather than 62/63 at 50 MHz) once pull-ups are real | W12 |
| Gate-level runs took PRISM 101 minutes: keep that suite small | W8, W12 |
| USB hosts send packets back to back; PRISM's first two tries on a Mac failed on this | W14 |
| On-chip halt, single step and trace helped PRISM find real bugs | W1, to consider |
