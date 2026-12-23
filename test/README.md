# Smoke test of the chip

`make` simulates the chip named in [info.yaml](../info.yaml) with [cocotb](https://docs.cocotb.org/en/stable/)
and requires that every output is 0 or 1 after reset. It knows nothing about what the chip does, so it
does not change when the chip does. The top module and the source files come from `info.yaml`.

What the chip does is judged by the factory's `sim` gate, with the scenarios in `test/scenarios/` and the
test benches in `test/tb/`. See [the contracts](../factory/CONTRACTS.md).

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

The simulation then needs a model of it. The Makefile takes ours from `factory/fixtures/macros/model/`. Two
things have not been tried, because no such build exists yet: a real netlist with the macro in it, which may
name power pins that our model lacks, and a gate-level run with the PDK's own model. The Makefile has a note
at the place to change.
