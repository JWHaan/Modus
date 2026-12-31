# Smoke test of the chip

`make` simulates the chip named in [info.yaml](../info.yaml) with [cocotb](https://docs.cocotb.org/en/stable/)
and requires that every output is 0 or 1 after reset. It knows nothing about what the chip does, so it
does not change when the chip does. The top module and the source files come from `info.yaml`.

What the chip does is judged by the factory's `sim` gate, with the scenarios in `test/scenarios/` and the
test benches in `test/tb/`. See [the contracts](../factory/CONTRACTS.md). Scenarios of W13 for programs
that are not to be written yet wait in `test/surprise/scenarios/`: see [there](surprise/README.md).

## Scenarios that use every copy

The chip has many parts several times: 15 output pins, 16 input pins, four lanes, four threads. A bug in one copy only shows if this copy is used.
Fourteen scenarios do that. All are made by `test/top/w7_coverage.py`, which says for each how.

| Scenario | What it uses |
|---|---|
| `w7_every_output` | Every output lane of every thread on every pin: levels, toggle, release, priority, moves, refused claims, stops |
| `w7_every_input` | Every input lane of every thread on every pin: both levels and edges, at every age from 2 to 13 cycles |
| `w7_every_state` | Registers, flags, shift registers, FIFOs and PC of every thread, with every kind of instruction and condition |
| `w7_every_stop` | A stop of each thread in every cycle of a loop, while the actions of the others are under way |
| `w7_every_start` | The start value of all state of every thread after a stop, seen by the first instructions of the next run |
| `w7_every_result` | The result and the flag of every operation, with 128 pairs of words |
| `w7_every_joint` | Four lanes on four pins changed by one instruction, on every pin; actions that are too late |
| `w7_every_illegal` | 120 or so words that are no instruction: each must halt its thread |
| `w7_every_word` | Words that would be another instruction if one bit were read wrongly |
| `w7_every_time` | `WAIT` with every pair of ages from 2 to 13 cycles, the exact limits of `LATE`, deadlines far ahead and far behind |
| `w7_every_map` | Four threads with other pins on their input lanes at the same time; toggles after an odd and an even number of slots |
| `w7_every_register` | Every register of the host, addresses that are not listed, each bit of `HERR`, frames that end early |
| `w7_every_access` | Pointers of both memories over many carries, and accesses that wait 0 to 31 cycles or are refused |
| `w7_every_fault` | Every sticky fault, set in every thread and cleared alone; every count in `STAT` |

What they expect is worked out from the specification without the RTL, and must agree with the golden model. After a change to that file, make them again:

```sh
.venv/bin/python test/top/w7_coverage.py PATH/TO/modus-asm
```

`test/top/test_coverage.py` fails if a file differs from what this gives.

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
