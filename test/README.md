# Smoke test of the chip

`make` simulates the chip named in [info.yaml](../info.yaml) with [cocotb](https://docs.cocotb.org/en/stable/)
and requires that every output is 0 or 1 after reset. It knows nothing about what the chip does, so it
does not change when the chip does. The top module and the source files come from `info.yaml`.

What the chip does is judged by the factory's `sim` gate, with the scenarios in `test/scenarios/` and the
test benches in `test/tb/`. See [the contracts](../factory/CONTRACTS.md). Scenarios of W13 for programs
that are not to be written yet wait in `test/surprise/scenarios/`: see [there](surprise/README.md).

## How to run

```sh
make -B
```

For the netlist, copy it from a finished chip build to `gate_level_netlist.v`, set `PDK_ROOT`, and run:

```sh
make -B GATES=yes
```

GitHub does this in the `gl_test` job after every chip build.

Both write the waveform `tb.fst`. Open it with `gtkwave tb.fst tb.gtkw` or `surfer tb.fst`.

## If the chip uses the SRAM macro

The simulation then needs a model of it. The Makefile takes ours from `factory/fixtures/macros/model/`. Trial
layout 5 (26 December 2026, on a trial branch) had a real netlist with the macros in it. It names no power
pins, and Tiny Tapeout's `gl_test` job passed with our model of the macro. Still not tried: a run with the
PDK's own model of the macro. The Makefile has a note at the place to change.
