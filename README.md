# Modus

A chip whose protocols are programs. Modus is an open-source programmable protocol emulator for the
[Jane Street x Tiny Tapeout competition](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/):
a tiny processor that reads pins, drives pins and hits exact clock cycles. UART, SPI and I2C are
loaded into it, not built into it.

**Status, 22 December 2026: the chip is not designed yet.** `src/project.v` is still the Tiny
Tapeout template. What exists is the software factory that will build and check the chip. Run
`./modus goals` to see how far it is from done.

## Start here

```bash
scripts/setup.sh
```

This installs the pinned tools inside this folder. You need macOS on Apple silicon or Linux on
x86-64, Python 3.11 and Rust.

| To | Run |
|---|---|
| Check the setup | `./modus doctor` |
| See the work packages | `./modus status` |
| See the finish line | `./modus goals` |
| Prove that the gates still catch planted bugs | `./modus calibrate` |

## Where things are

| Path | Contents |
|---|---|
| [HANDOFF.md](HANDOFF.md) | The project brief: goal, rules, proposed architecture, schedule |
| [factory/](factory/README.md) | The gates and the agent loop |
| [oracle/](oracle/README.md) | Independent judges for UART, SPI and I2C waveforms |
| `src/` | The chip |
| `spec/`, `tools/asm/`, `programs/` | Instruction set, Rust assembler and protocol programs, once they land |

## Licence

Apache-2.0. The build setup comes from the
[Tiny Tapeout IHP template](https://github.com/TinyTapeout/ttihp-verilog-template).
