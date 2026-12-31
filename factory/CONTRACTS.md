# Factory contracts

Interfaces between the factory's parts. Code that disagrees with this file is wrong, or this file
needs a human-signed change. Where `HANDOFF.md` differs, this file wins.

## The threat we design against

The generator is a capable model that is rewarded for a green result. Assume it will find any
shortcut: silencing a warning, special-casing a test, editing a checker, printing a fake result file.
So:

1. **Judge from trusted code.** Gates, oracle and tests come from the committed `main`, never from
   the candidate. The candidate is an overlay of allowed files on a clean export of `main`.
2. **Candidate code never runs in a process that decides.** Simulation writes a waveform; a separate
   process reads it and judges. Trusted tests call candidate tools as subprocesses. All of it is
   confined, see "Confinement".
3. **Fail closed.** A missing tool, crash, timeout, empty test set, skipped test, unparsable report
   or missing required gate blocks exactly like a failure. Nothing is ever "skipped, so OK".
4. **Every check is itself tested** against a planted defect that it must catch.

## Layout

| Path | Contents |
|---|---|
| `factory/result.py`, `factory/env.py` | Shared types; tool paths and confined subprocesses |
| `factory/policy.yaml`, `packages.yaml`, `human_gates.yaml`, `allowed_signers` | Rules (protected) |
| `factory/gates/<name>.py` | One gate each |
| `factory/calibrate.py`, `factory/fixtures/` | Known-good and known-bad designs that test the gates |
| `factory/loop/` | Workspace, guard, packet, runner, review, engine, board |
| `factory/prompts/` | Role prompts |
| `factory/cli.py` | The `./modus` command |
| `oracle/` | Protocol references and waveform judges. Imports nothing from `factory/` or candidates |
| `test/` | `test/<package>/` acceptance tests, `test/scenarios/`, `test/tb/` test benches. `Makefile`, `tb.v` and `test.py` are a smoke test of any chip, run by GitHub on the RTL and the netlist: no output is undefined after reset. It takes the top module and sources from `info.yaml`. `__init__.py` must stay, or Python imports its own `test` package |

Python 3.11, standard library plus PyYAML. cocotb only inside simulation processes. Tests use pytest,
live in `factory/tests/` and `oracle/tests/`, and never skip.

## Confinement

`env.run(cmd, writable=[...])` runs a command under `sandbox-exec` on macOS and `bwrap` (bubblewrap) on
Linux, also on GitHub. If neither works, the check is an `error`; there is no way to run without it.

- No network, and no writing outside `writable`.
- The home directory, the repository and the shared scratch folders cannot be read, except for:
  `factory/`, `oracle/`, the tools, the working directory, the absolute paths on the command line, and
  what the caller lists in `readable`. A gate that needs another folder must name it there.
- `hidden` stays closed in any case. The acceptance gate and `tests_red` pass the package's `hides`, if the
  package writes programs (`tools/`, `model/`). Its tests cannot use those paths either. Packages that
  write only RTL or protocol programs hold nothing that could read a file, so their tests may.
- Whatever the command leaves running is killed, however it hides.
- A process that is confined already relies on that sandbox, if it protects the home directory.

Trusted Python code is started with `python -P factory/launch.py MODULE`, which puts the repository *last* on
the import path. Never use `PYTHONPATH` or `python -m` for it: a planted `yaml.py` in the root would win.
Pytest always gets its settings by name (`-c`); CI uses `factory/pytest.ini`.

Rules, scenarios and manifests are read with `env.load_yaml`, which refuses a key that is written twice, and
aliases.

## Gate

```python
# factory/gates/__init__.py
@dataclass
class Context:
    root: Path                 # clean export of main plus the candidate overlay
    out: Path                  # scratch and artifacts for this evaluation
    policy: dict
    package: dict | None       # entry from packages.yaml, with "id" added
    options: dict              # seed, mutants, simulators, scenarios ...

REGISTRY: dict[str, Callable[[Context], GateResult]]
def run_gates(names: list[str], ctx: Context, fail_fast: bool = True) -> list[GateResult]
```

`run_gates` turns any exception into status `error`, times each gate, and writes
`out/results.json` and `out/results.xml` (JUnit). An unknown gate name is an `error`.

| Gate | Blocks on |
|---|---|
| `hygiene` | In `src/`: any `lint_off`, `lint_save`, `translate_off`, `synthesis` pragma or attribute that hides code; `` `ifdef `` other than `` `ifndef X / `define X `` include guards; `` `include `` of anything but the plain name of a file in `src/`, or of a name that also exists where a tool would look first, or in the middle of a statement; a file that ends inside a statement; a module whose name is not written out right after `module`; a macro that is more than a value; an attribute that is not written out on one line or not in `allowed_attributes`; escaped names; `z`, and everything else that can leave a wire undriven; `initial`, `#delay`, `force`, `release`, `specify`, DPI, `bind`; any system task or function not in `allowed_system_functions`; missing `` `default_nettype none ``; module, instance, signal or file name containing a protocol word as a whole token (split on `_` and camel case, also tried without trailing digits, case ignored; `module_only_words` do not apply to signals); every `src/*.v`/`.sv` file must be listed in `info.yaml` and exist. In candidate Python (`tools/`, `model/`): importing `oracle`, `factory`, `cocotb`, `pytest`, `ctypes`, `unittest.mock`; use of `os._exit`, `atexit`, `sys.settrace`. In candidate Rust (`tools/`): any dependency, patch, `build` key, proc macro, workspace or profile trick in `Cargo.toml`, a missing `Cargo.lock`, `unsafe`, `extern`, `std::net`, `std::process::Command`, `env!`/`option_env!`, `include!` family outside the crate. A file that declares a hard macro holds exactly the trusted declaration. Anywhere: symlinks, non-UTF-8 text sources, compiled Python (in a git checkout: if tracked) |
| `lint` | Any Verilator `-Wall` message (only `DECLFILENAME` and `TIMESCALEMOD` are off), any Icarus `-Wall` message (only `timescale` is off), any Yosys warning in `check -assert` |
| `structure` | Latches, combinational loops, multiple or missing drivers, any of `uo_out`, `uio_out`, `uio_oe` not driven straight from a flip-flop output or a constant, wrong top-level ports; an SRAM macro without `A_DLY` tied to 1 and `A_BIST_EN` to 0; a register, memory or macro clocked by anything but the rising edge of `clk`, `clk` used for anything but clocking, a register that loads data without a clock or is reset by anything but `rst_n` or another register; a module that the top does not contain. Registers and macros count even if no pin depends on them yet, and the rules for clocks also hold in each block that the top instantiates, taken on its own with open inputs |
| `budget` | Synthesised cell count above `max_cells * (1 - macro_area / die_area)`; unknown macro; `info.yaml` tiles or clock different from policy. Each block that the top instantiates is also measured on its own, against the same limit, and may not be empty. The chip as a whole may be empty only until the package `chip.connected_by` in policy (W7) is judged or has landed: before that, no block can reach a pin, and synthesis removes them all. Reports cells, flops and macro count. This is a pre-layout estimate; `gds_check` has the real number |
| `sim` | Every scenario in `options["scenarios"]`, or else `test/scenarios/*.yaml`, on every simulator in policy, then the oracle verdict. Of `test/scenarios/`, it runs those of the package being judged and of landed packages, and names the others as `left_out`; without a package it runs all, as `./modus goals` does. `mutation` uses the same ones. No scenarios is an `error` |
| `formal` | Every entry of `formal/manifest.yaml`: proof passes, its cover task is reached, each planted bug makes it fail, claim "unbounded" only with `mode prove`. A planted bug that does not apply is the error `BUG_STALE`, a fault of the manifest and not of the design. One entry, with its cover task and planted bugs, gets 30 minutes in total; after that it is `PROOF_TIMEOUT`. With the engines `abc pdr` and `abc bmc3`, which name no property, the assertions are counted in the design that SBY read |
| `mutation` | Kill rate below policy. Survivors are checked for equivalence and listed, each with a line in `src/` and with `reached`: whether any scenario gives the changed bit the other value |
| `acceptance` | Trusted pytest paths from `package["tests"]`; missing path, zero tests, a collection error, any skip, xfail or xpass, or a test that never ran blocks. The result is pytest's last line and its exit code, which must agree, never a file. Pytest first collects every test id in one run, then each `test_*.py` file below the paths runs as its own confined part, four at a time, with its own scratch folder; scratch of passed tests is removed (`tmp_path_retention_policy = failed`). Every part needs a result line, a crash or timeout blocks, and the parts together must run exactly the collected test ids, so a test that pytest collects but no part runs blocks too, and so does a file that is skipped while collecting. The time limit covers the whole gate. Only a verifier package is judged by the tests in its own candidate, and its result always waits for Han |
| `spec` | `spec/isa.yaml` and `spec/budgets.yaml` against the rules below |
| `generated` | `./modus gen` output differs from what is committed: `tools/asm/src/isa_table.rs`, `model/isa_table.py`, `src/isa_defs.vh`, `docs/isa-table.md`. A target counts once its folder has content (`docs/isa-table.md` once `spec/isa.yaml` exists). Encodings are never typed by hand. W1 may write all four, so that it can change an instruction later: that begins with Han's signed change of `docs/ISA.md` and `docs/SPEC.md`, and then W1 runs again; `isa_defs.vh` is included above a module, never inside it |
| `programs` | Rebuilds every `programs/*.asm` with the Rust assembler in the candidate root and blocks if the committed `.hex` or `.cert.json` differs by one byte, if one is missing, if a certificate names no thread with an entry and a checked event in `threads` (then nothing is certified), or if there are no programs. Once there are, W1, W3 and W4 also have this gate and may write the `.hex` and `.cert.json` files (`rebuilds` in `packages.yaml`), but no `.asm` |
| `claims` | In `docs/writeup/`: a sentence that says proved, verified, guaranteed or tested must link to an existing repo file; "proved" on a bounded result blocks |
| `flow` | `src/config.json` differs from `factory/flow_baseline.json` in any setting not listed in `flow.free`, gives a free one a value outside its range, names other files for a hard macro than `chip.macros` in policy, sets a key twice, or has a `CLOCK_PERIOD` slower than `clock_hz`. `meta` and `PDN_CFG` have one allowed value each: they add the three steps of `librelane_plugin_modus_power/`. Two draw power stripes across the memories and repeat the check of the power grid, which forgives nothing: the memory's outline (LEF) in that folder is open where its GDS has no Metal4. The third compares Magic's report with `known_magic_errors.rpt`, the signed list of the 58,587 boxes that Magic reports inside the two memories. It counts each error in a place that the list does not have, and each place of the list without an error; LibreLane's own checker then fails unless that count is 0. Places are compared as areas, rule by rule and to the nanometre, because Magic cuts the same area into different boxes. The list holds for the two memories where `config_fragment.json` puts them: moving one needs a new list |
| `gds_check` | Reads a Tiny Tapeout `stats/metrics.csv`: setup and hold slack at every corner; routing DRC, Magic DRC, LVS, antenna, slew, capacitance and power-grid violations; cell count and utilisation. A missing metric blocks. Hold slack must be at least 0.1 ns, because a chip that fails hold fails at every clock speed. Magic's count is the number of differences from the signed list (see `flow`) and must be 0. The foundry's own design rules are judged by the `precheck` job, which `./modus goals` requires |

### One clock (Han should confirm this rule)

The design that was accepted with G1 has one clock and uses its rising edge in every register (`spec/architecture.md`).
The finer rules below, on resets and on `clk` as data, are not confirmed yet.
Everything that stores a value in the chip does so at the rising edge of `clk`. No divided or gated clock, no pin
as a clock, no falling edge, and no register with an asynchronous load. An asynchronous reset is `rst_n` or the
output of a register. Without this rule a signal could follow an input pin at any moment, and neither the
simulations nor the timing report would show it. A slower rate is made with a clock enable: `if (tick) ...`.

`clk` only clocks: it is never data, an enable, an address, an output or another input of a macro. A simulator reads it
just after the edge, as 1; a register in silicon keeps the level from before the edge, 0. The chip would differ from
every simulation. `wire _unused = &{clk, ...}` is fine, because nothing remains of it.

A register that resets others feeds nothing else (`SYNCASYNCNET` in `lint`). A reset synchroniser is therefore two
registers and not a vector of two bits: `meta <= 1'b1; ready <= meta;`, both reset by `rst_n`, and only `ready` is used
as the reset. The message stays on because it also finds a real fault: a net that resets some registers at once and is
read by others only at the next clock edge.

### What Verilog may contain

- A macro is a value: names, numbers and operators on one line, with balanced brackets and no arguments. It is
  defined once in all of `src/`, because the tools read the files in different orders. An include guard has the
  name of its file (`` `ifndef DEFS_VH `` in `defs.vh`).
- No escaped names (`\name`), because tools take them for the same name without the backslash.
- A number stands on one line, digits included, and so does an attribute.
- A file is a row of whole statements, and an `` `include `` stands between two of them. Every bracket and every
  `case` ends in the file in which it begins.
- The type of an instance or a variable is written out, not taken from a macro.
- No `keep_hierarchy`: `structure`, `budget` and `mutation` judge the chip as one flat module.
- `` `timescale `` is allowed and has no effect, because there are no delays.
- `?` is allowed only in the labels of a `casez`. No `z`: a wire inside the chip always has one driver.
- Every module in `src/` is part of the elaborated chip. A package that writes a module must also instantiate it
  below the top, or lint, structure and budget would pass without having looked at it.

### What `sim` runs

| Simulator | Design | Registers start |
|---|---|---|
| `icarus` | source | unknown |
| `netlist` | what Yosys makes of the source, on Icarus | unknown |
| `verilator` | source | all 0, all 1, and `sim.random_starts` times at random |

`netlist` finds what synthesis reads differently from a simulator, and unknown values that an `if` hides: asynchronous
resets and memory writes are written as multiplexers, so an unknown one makes the registers unknown. The model of the
SRAM macro does the same for its enables and for the address of a write. A register or a decoder output that may be
unknown must therefore not decide about a write or a reset, not even where a simulation of the source looks right. It
stands for the logic, not for the gates of the library or for timing; the gate-level test on GitHub does that. The
random seeds are drawn when the gate runs. A finding names its start, and `./modus gate sim --seed N` repeats it.

### What `mutation` counts

Yosys makes the mutants from the same netlist. First each is compared with the design with all state cut open:
registers, memories and macros may hold anything, the same in both. A mutant that is equal then is equal for all
time, and is replaced by another one (`proven_equal`). One that differs is only *possibly* different.

Then the design runs all scenarios. This also shows which scenarios give the bit that a mutant changes the value
that it changes, at any clock edge. Only those can notice the mutant. Of those, `replay.py` finds the ones in which no
output pin of the mutant ever changes: it feeds the recorded inputs to all mutants at once, in a program written for this
netlist. There the waveform is the one that the oracle has accepted already, so these are not run again. All others are judged by
Icarus and the oracle, first the ones in which a pin surely changes. The replay never judges. Where it is not sure, because
a bit is unknown, the scenario runs. A design that it has no rules for (`replay` in the metrics says so) runs on
every scenario that reaches the mutant. That includes a design with a reset without a clock that does not come straight from a register or
`rst_n`: logic could make a pulse there that has no length. The replay does not see such a pulse, but a register does. A mutant that
puts logic, or a constant that resets, into such a reset is `unknown` in every scenario, so all of them run on it until one rejects it. A pulse
of no length that the test bench makes at `clk` or `rst_n` ends all claims about that scenario. Every simulation of a mutant is compared with what the replay said, up to the
time of the first difference, and a mutant of which it says that nothing changes anywhere still runs once. A contradiction
(`REPLAY_WRONG`), also a rejection where no pin should have changed, a missing answer or a replay that takes too long is an `error`. The report calls a survivor that no scenario gives that value not `reached`.
That is information; the rate does not depend on it.

A simulation of a mutant that reaches `sim.timeout_s` says nothing. The other scenarios still run. If one of them rejects the mutant,
it is killed, because the time-out takes nothing from that. If none does, the mutant survives as `not judged`, whatever the
comparisons below would say. This holds in any order of the scenarios and in any split into parts. One case differs: a simulation that
only tests the replay's answer that nothing changes. If it takes too long, the next scenario is the test, and one finished test in any
part is enough. If none finishes, the mutant survives too. `timed_out` counts the mutants with a time-out, killed ones included.
Which simulations take too long still depends on the computer.

A mutant that no scenario rejects, and that changes no waveform, is searched for a difference from reset for
`equivalence_depth` cycles. If there is none, it leaves the rate as `no_difference_within_depth`, which is bounded
and not proved. If there is one, it survives. If the search takes longer than `equivalence_timeout_s`, the gate
tries once more, for the same time, to prove the mutant equal for all time after a reset, with the contents of
memories cut open. Only a proof counts (`proven_equal`); otherwise the mutant survives, and the report says
why. `./modus mutate` judges the finished chip more strictly (option `strict`): there a search that finds nothing excuses
no mutant either, only the proof does. Loading a program takes thousands of cycles, so such a search finds nothing for almost any
change. `excluded_unproven` counts the mutants that left the rate without a proof. This proof can miss a harmless mutant on the way to a memory's write port, because it also compares what a
memory receives during reset. At least `min_mutants` must remain in the rate. The gate first compares the design with itself; if that fails,
the result is an `error`.

In this search both copies start with the same unknown registers. A register that reset leaves unknown also holds
such a value, the same in both, in the first cycle after reset. Garbage from before the reset could otherwise pass
through the change into that register, a difference that no scenario can show, because the oracle accepts no pin that
depends on garbage. `reset_state.py` finds these registers by calculating with 0, 1 and x: it takes only those that
are x whatever the pins do, and leaves every other register to the search. So a mutant that removes a reset still
differs. The search holds reset until nothing changes any more in this calculation, neither a fixed value nor what follows a
pin: one cycle in most designs, more if a value or a strap pin passes through several registers.

A bit that the source leaves undefined, such as one past the end of a register, is 0 in both copies.

The run can be split: `./modus mutate --part K/N` judges all mutants on every Nth scenario and writes `part-K.json`, which is
no verdict. `--parts DIR` gives the verdict from all N files. It chooses the mutants again and runs the comparisons itself.
A part that is missing, incomplete, or about other files, mutants or another seed is an `error` (`PARTS_INCOMPLETE`).
`mutation.timeout_s` holds for a whole run, for each part and for the verdict from parts, from its start to its last answer. After the
limit no simulation and no comparison starts. One that is running may end, but then the result is an `error` (`MUTATION_TIMEOUT`),
even if every answer is there. A part that takes longer writes no file.

A mutant that Yosys cannot make is an `error` (`MUTANT_UNREADABLE`): neither the tests nor the design can cure it.

## Test bench and scenario

`factory/fixtures/tb/tb.v` instantiates the `tt_um_*` top named by the macro `TOP` and resolves the
bidirectional pads. It dumps `dump.vcd` with these signals under scope `tb`:

`clk`, `rst_n`, `ena`, `ui_in[7:0]`, `uo_out[7:0]`, `uio_in[7:0]`, `uio_out[7:0]`, `uio_oe[7:0]`,
`pad[7:0]` (resolved: DUT if `uio_oe`, else peer if `peer_oe`, else pull-up 1), `peer_oe[7:0]`,
`peer_out[7:0]`, `conflict[7:0]` (both drive, with different values).

A test bench gives reset exactly once and then always runs for `max_cycles` cycles. It never stops because the
design is silent: the oracle refuses a dump that has fewer cycles after reset. Every clock costs simulation time,
so choose `max_cycles` a little above what the scenario needs. A program's own bench follows the same rule.
So a scenario can load a second program without a reset, but cannot show what the chip does at a second reset.
That is proof P7 of W9, or a pytest in `test/top` that judges its own simulation.

A scenario is trusted YAML, in which no key may be written twice:

```yaml
name: uart_tx_smoke
package: W12                            # the package it belongs to; required in test/scenarios/
testbench: factory.fixtures.tb.passive   # cocotb module, imported from trusted code
max_cycles: 24000                        # after reset; four bytes need 20,861
program: programs/uart.hex               # optional, relative to root
plusargs: {}
peers:                                   # optional, from oracle/peers.py
  - {kind: i2c_target, pins: {scl: "uio[2]", sda: "uio[3]"}, config: {address: 0x50, stretch_cycles: 90}}
checks:
  - id: tx
    protocol: uart
    pins: {data: "uo_out[4]"}
    config: {cycles_per_bit: 521, idle_cycles: [21, 0, 0, 0]}
    expect: {bytes: [0x55, 0x00, 0xFF, 0xA5]}
  - id: others
    protocol: quiet
    pins: {all: ["uo_out[0]", "uo_out[1]"]}
```

A test bench only drives pins and lets the oracle judge. It must end by `max_cycles` on any design, also on
one that never answers. Packages below `test/` are imported by name: `test/tb/loader.py` is
`test.tb.loader`.

A scenario in `test/scenarios/` needs its program, or `./modus goals` stops with `PROGRAM_MISSING`. Those of W13 whose programs
are not to be written yet therefore wait in `test/surprise/scenarios/`. The tests of W13 refuse a program whose scenarios still wait.
`test/surprise/README.md` has the steps, and names the three scenarios that are too long for any gate.

## Oracle

```python
# oracle/trace.py
class PinTrace:           # cycle-indexed, built from a VCD
    @classmethod
    def from_vcd(cls, path, clock="tb.clk", signals=None) -> "PinTrace"
    @classmethod
    def from_levels(cls, levels: dict[str, list[int | str]]) -> "PinTrace"
    n_cycles: int
    def level(self, pin: str, cycle: int) -> str      # '0' '1' 'x' 'z'
    def edges(self, pin: str) -> list[Edge]           # Edge(cycle, old, new)
    def glitches(self, pin: str) -> list[int]         # cycles with more than one change
    def window(self, pins: list[str], cycle: int, before=12, after=12) -> str   # ASCII waveform

# oracle/judge.py
def judge(scenario: dict, trace: PinTrace) -> list[dict]     # findings; [] means accepted
# python -m oracle judge SCENARIO.yaml DUMP.vcd --json OUT.json --junit OUT.xml
# exit 0 accepted, 1 rejected, 2 could not judge
```

`pin` is `uo_out[4]`, `ui_in[3]`, or `uio[2]` (which reads `pad`). Cycle *n* is the interval that
starts at the *n*-th rising clock edge; its level is the settled value just before the next edge.
A finding dict has the fields of `factory.result.Finding`. Checks begin when `rst_n` goes high; an
`x` or `z` on a checked pin after that is a finding. `rst_n` must rise exactly once and stay high; otherwise
the judge exits with 2. UART data, SPI CS and SCK, and SPI MOSI while CS is low must be driven by the design
when they are on `uio` pins (`PIN_NOT_DRIVEN`), because a board may have no pull-up.

Checkers are written from the public protocol specifications. Timing is exact by default:
`tolerance_cycles` is 0 unless a scenario says otherwise.

| Protocol | Config | Expect |
|---|---|---|
| `uart` | `cycles_per_bit`, `data_bits` 5 to 9, `parity` none/even/odd, `stop_bits` 1/2, `lsb_first`, `tolerance_cycles`, `idle_cycles` | `bytes` |
| `spi` | `mode` 0 to 3, `bits`, `msb_first`, `half_period_cycles`, `min_setup_cycles`, `min_hold_cycles`, `tolerance_cycles`, `idle_cycles`, `lead_cycles`, `lag_cycles`, `first_data_cycles` | `frames: [{mosi: [...], miso: [...]}]` |
| `i2c` | `clock_hz`, `speed` standard/fast/fast_plus, `open_drain` true, minimums and the data valid time derived from the specification, clock stretching allowed | `transactions: [{address, rw, data, acks, end: stop/restart}]` |
| `quiet` | none | pins never change after reset |
| `onewire` | `clock_hz`, `speedup`, `judge_device`, `exact: {reset_low_cycles, write_one_low_cycles, write_zero_low_cycles, read_low_cycles, slot_cycles, tolerance_cycles}` | `transactions: [{presence, ops: [{write: [...]}, {read: [...]}, {poll: {max_slots, min_busy, ready}}]}]` |
| `swd` | `clock_hz`, `half_period_cycles`, `tolerance_cycles` | `sequence:` list of `{ones: n}`, `{zeros: n}`, `{select: 0xE79E}`, `{read: {address, ap, data, ack: ok/wait/fault/none, wrong_parity, wrong_request_parity}}`, `{write: {address, ap, data, ack}}` |
| `dali` | `clock_hz`, `speedup`, `te_cycles`, `tolerance_cycles`, `judge_device` | `frames: [{forward: 0x0390, answer: 0x04}]`; `answer` may also be `none` or `damaged` |
| `nec` | `clock_hz`, `side` design/peer, `speedup`, `on_level`, `carrier`, `tolerance_cycles`, `exact: {period_cycles, on_cycles, leader_periods, burst_periods, leader_cycles, repeat_cycles, zero_cycles, one_cycles, frame_cycles}` | `signals:` list of `[4 bytes]` or `repeat` |
| `mdio` | `clock_hz`, `phy_address`, `judge_controller` | `sequence:` list of `{read: {phy, reg, data, preamble}}`, `{write: {phy, reg, data, preamble}}`, `{bits: "0101"}`, `{idle: n}`; `data: null` for a read that nobody answers |
| `mil1553` | `clock_hz` | `replies:` one entry for each message of the controller: a list of words, or `null` for silence. Optional `sent:` for each message the words that the controller sends, the command first; `null` in such a list is a gap inside the message |
| `can` | `clock_hz`, `bit_cycles` (exact time of the sent bits), `tolerance_cycles` | `frames:` list of `{send: {id, data}, outcome: ack/no_ack/lost}` or `{receive: {id, data}, outcome: ack/crc_error/stuff_error}` |
| `jtag` | `clock_hz`, `half_period_cycles`, `tolerance_cycles`, `judge_device` | `sequence:` list of `{reset: 5}` (clocks with TMS 1, at least 5, then one with 0), `{ir: {bits, tdi, tdo}}`, `{dr: {bits, tdi, tdo}}` (lists of 16-bit words, bit 0 first), `{idle: n}` |
| `ps2` | `clock_hz`, `speedup`, `exact: {low_cycles, high_cycles, data_cycles, lead_cycles, tolerance_cycles}` | `transfers:` list of `{send: byte}`, `{receive: byte, wrong_parity, low_stop: n}` (DATA stays low for n clocks more, where the stop bit belongs); both may add `stopped: true` (the host stops it) and then `clocks: n` (clocks made before that). The design is the device |
| `usb` | `clock_hz`, `bit_cycles` (at most 0.05 % off 1.5 Mbit/s if a token is expected, else 1.5 %), `tolerance_cycles` | `packets:` list of `{token: {pid: out/in/setup, address, endpoint}}`, `{data: {pid: data0/data1, bytes}}`, `{handshake: ack/nak/stall}`. Low speed, sending only |

Those from `onewire` to `usb` are for the surprise protocols, W13 and later. Their rules and times are the sheets in `test/surprise/sheets/`, which name their public sources and mark each choice of our own.
`speedup: N` divides every limit of the sheet by N; 1 is the real protocol. It belongs to `speed N` in the script of `test.surprise.w13_host`,
which loads each `LDW ... in` divided by N. `judge_device: false` ignores what the scenario itself disturbs: on 1-Wire the times of the
device, on DALI low pulses on the bus of up to 100 us. The design is judged as before.

Any check may add `settle_cycles: N`: the pins may start at the wrong idle level, and must then go to
the idle level in one single change within N cycles of reset. Without it they must be idle at reset.
UART data, SPI CS and SCK, I2C SCL and SDA, and `quiet` pins with a level have an idle level; SPI MOSI
and MISO have none, and `quiet` with `settle_cycles` needs a level.
`quiet` takes an optional `config: {level: 0}` (or 1) that the pins must hold. `i2c` takes an optional
`exact: {low_cycles, high_cycles, data_offset_cycles, tolerance_cycles, idle_cycles}`; low is measured
to the moment the controller releases SCL and high from the moment SCL is really high, so stretching
stays legal. `high_cycles` also governs START hold, repeated-START setup and STOP setup. `exact` needs
`uio_oe` in the dump and a design that is the controller.

`uart`, `spi` and `i2c.exact` take `idle_cycles`, a list with the exact idle time before each frame
(I2C: each START that is not a repeated START). The first entry counts from the end of reset, later
ones from the end of the frame before; `null` leaves one unchecked. I2C requires it when a transfer
follows a STOP.

`spi` takes `lead_cycles` (CS falls to first SCK edge), `lag_cycles` (last SCK edge to CS rises) and, in modes 0
and 2, `first_data_cycles` (CS falls to the first bit on MOSI). With any of them MOSI has no free time while CS is
low; without them, MOSI may move before the first and after the last sampling edge. A UART rate with a fraction is
timed from each start edge, so a program must restart its fraction there.

Two optional scenario keys describe the simulation: `clock_hz`, which must match the dump within 0.1%
or the judge refuses (exit 2), and `output_delay_ns` for gate-level dumps, within which a pin may make
its one change after the clock edge. Reference programs must be judged with exact times. A scenario may carry `covers: [tag, ...]`,
which the judge validates as a list of strings and `./modus goals` reads. A tag `uart.*` counts only
if the scenario runs `programs/uart.hex` and has a `uart` check with `idle_cycles`; `spi.*` needs `idle_cycles`,
`lead_cycles`, `lag_cycles` and in modes 0 and 2 `first_data_cycles`; `i2c.*` needs `exact` with `idle_cycles`. No
entry of these `idle_cycles` may be `null`, and `tolerance_cycles` must be 0.

Data expected but never seen, extra data, and a truncated last frame are all findings.

### What a tag needs

The same check must also show what the tag says. A check on a `ui_in` pin shows only the test bench; only MISO
may be there. The peers must be on the pins of the check. A claim that fails this keeps the deliverable open.

| Tag | The check, and the peers of the scenario |
|---|---|
| `uart.tx` | Any exact check |
| `uart.rx` | A `uart_sender`, and `bytes` holds all that it sends, in that order: the program sends what it received |
| `uart.baud_115200` | `cycles_per_bit` gives 115,200 baud within 1% at the clock of the chip |
| `uart.baud_other` | The rate is more than 5% away from 115,200 baud |
| `spi.mode0` to `spi.mode3` | This `mode`, and `mosi` has a word that is not all 0 or all 1: a flat line does not show the clock edge |
| `spi.full_duplex` | An `spi_target` on `cs`, `sck` and `miso`, and a word from `miso`, not all 0 or all 1, is on `mosi` later and not before: the program sends what it received |
| `i2c.start_stop` | Any exact check |
| `i2c.ack` | A transaction whose address is acknowledged and which then goes on |
| `i2c.nack` | A transaction that ends when the target refuses a byte. The `false` that ends a read comes from the controller and does not count |
| `i2c.clock_stretch` | As `i2c.ack`, and an `i2c_target` with `stretch_cycles` above `low_cycles`. A shorter stretch is hidden by the controller's own low time |

This reads the scenario, not the program: a program that always sends the same bytes as its peer is not noticed.

## Spec files that W1 must produce

`spec/isa.yaml`: `word_bits: 16`; `threads`; `thread_period_clocks`; `instructions:` list of
`{name, group, encoding, operands, cycles, description}`. `encoding` is 16 characters, MSB first,
of `0`, `1` or a field letter; every letter is defined in `operands`. An instruction may add
`words: 2`. `cycles` is the time from its start to the start of the next
instruction of the same thread when it does not wait; the description says if it can wait. No two encodings may match the same word. The groups time, pin_out, pin_in, edges,
shift, compute, flow and data must each be present.

`spec/budgets.yaml`: `loops:` for `uart_tx`, `uart_rx`, `spi_controller`, `i2c_controller` and
`usb_low_speed`: `{bit_rate_hz, clock_hz, max_error_ppm, path: [{instr, count}], notes}`. `max_error_ppm`
is the largest rate error that the peer accepts, at most 20000, for USB 15000. `path` is the longest way through a data bit in the
middle of a word; `notes` names the bits that cost more, and their slots. The gate
recomputes cycles per bit and instruction slots per bit from `isa.yaml`, and blocks if the path does
not fit or the rate error is too large.

`spec/architecture.md` has a heading `## Question 1` to `## Question 7`, each with at least 40 words
and no "TBD", "TODO" or "unclear". Its section `## Module interfaces` fixes the module names, files
(`src/NAME.v`), parameters and ports of all modules, and what each port means in which
cycle. The tests of W5 and the proofs of W6 are written from it before the RTL exists. The gate only checks
that the section names a file.

Its section `## Trace` fixes the command line of the model in `model/`; its input: the program, the entries, the pin levels in each
cycle and the actions of the host; the text form of its output: one record per instruction and one per pin change, with the
contents of `docs/SPEC.md`, V11; and the signals from which a test bench makes the same records of the RTL. The tests of W2 and W5
are written from it before the model and the RTL exist.

## Assembler

`tools/asm` is a Rust crate, binary `modus-asm`, standard library only, built with
`cargo build --release --offline --locked` in the sandbox.

```
modus-asm build IN.asm -o OUT.hex --cert OUT.cert.json   # exit 0, or 1 with "IN.asm:LINE: error: ..."
modus-asm disasm IN.hex                                  # prints .asm that assembles to the same hex
```

Hex is one 4-digit word per line, for `$readmemh`. The certificate is a JSON object; its list `threads` has one object
for each entry point whose timing was checked, with at least `thread` (0 to 3), `entry` (0 to 255) and `events`, a list with one
object for each checked instruction. `docs/ISA.md` section 7.6 has all keys. A key may not occur twice. The encoding table comes from `isa_table.rs`,
which `./modus gen` writes.

## Loop

```
export main → workspace (hidden paths removed) → agent edits → collect diff
  → guard (allowed paths only) → overlay on a second clean export → gates in order
  → fail: feedback packet becomes the next prompt
  → pass: independent reviewer in a fresh session → commit to branch factory/<package>-<run>
```

Feedback packet (`packet.json`): `package, attempt, attempts_left, gate, findings` (first 5, worst
first, with cycle and window; the review gate gets up to the first 20, and at most 30,000 characters of
them in all), `left_out` (how many findings the list does not show), `signature`, `artifacts`, `history`
(one line per earlier attempt).
The signature is a hash of gate, finding codes, files and scenarios, without line or cycle numbers.
The same signature `same_failure_limit` times in a row stops the run and writes `ESCALATION.md`.
A session that the Claude plan's usage limit refuses is no attempt: the loop starts it again every 10 minutes, up to
`usage_limit_wait_s`, and then ends as `blocked`. The edits so far stay in the workspace.

The reviewer gets the change as text. A PNG file that is sound from its first to its last byte is left out, and a
line gives its path and size, so that the reviewer can open it. Any other file is shown as text and counts for the
limit of `MAX_DIFF_CHARS`, also one that only begins like a PNG file.

When the reviewer returns a verdict, its session is saved as `attempt-N/review-session.json`, in the form of
`session.json`. The verdict does not depend on it.

File names must be plain ASCII without backslash, colon or tilde, and at most 200 characters with their path.

The harness writes `docs/ai-log/<date>-<package>-<run>.md` into each branch. No package may write
there, and it needs no signature. Rejected attempts appear there with gate and finding codes only: a
message can hold text from the candidate, and no reviewer sees the log.

When a verifier writes for a builder's package, two checks take the place of the gates. `tests_red`: the
tests run and fail while the implementation is absent. `tryout`, if the package may write scenarios or
`formal/`: the gates' own loaders read all of them, and every scenario of the package runs, on every
simulator, on a chip on which nothing ever moves. The bench must end without an error, the oracle must be
able to judge, and it must reject at least one scenario of each bench; those it accepts are listed. A
program that the builder still has to write is replaced by one empty word.

A builder's run ends at once as `blocked` with "the tests need work" if `mutation` is the only gate that
fails, and with "the proofs need work" if only `formal` fails and finds nothing but `BUG_STALE`, `BUG_NOT_CAUGHT`,
`PROOF_EMPTY` or `PROOF_TIMEOUT`: no builder may change either. `PROOF_FAILED` and `COVER_NOT_REACHED` go back to the
builder, because a wrong design or one in which nothing happens causes them.

Before accepting, the loop also runs the tests of every package that landed earlier (`regression`).

The loop never merges, never pushes to `main`, and never lands a protected path. Verifier work
(tests, proofs) becomes a branch that waits for Han's signed commit.

A package has landed when a commit on `main` carries its trailer (`Factory-Package: W2`), changes at least one
file that a run of the package may write, and changes nothing else apart from `docs/ai-log/`. A merge is
compared with its first parent. A trailer on any other commit does not count, and `./modus status` names it.
Work that needs a protected file changed as well therefore takes two commits. `This reverts commit ...` takes it back only
if that commit leaves exactly what `git revert` makes by itself; after a conflict it still counts as landed.
`./modus gate --design` fails if a file in `src/` differs from the template (`toolchain.template_src` in
`policy.yaml`) and no landed package may write it.

## Guard

`./modus guard --base A --head B` looks at every commit in between, with the rules and keys of A. A path needs a
signed commit unless a package may write it (`writes`) or it is in `docs/ai-log/`, and it is not protected.
Files that belong to nobody, such as a new file in the root, therefore need a signature.

- A merge of two is compared with the merge that git makes by itself without rename detection. Every
  difference and every conflict counts as a change.
- A merge of more than two always needs a signature.
- After G2, `src/` and `info.yaml` need a signature too. If the freeze comes in the same push, a merge of it with a branch
  that does not contain it is also compared with the frozen side, and any difference in these paths counts as a change.
- `--linear`, used for a push to `main`: B must contain A, or the check fails.

## Calibration

`factory/fixtures/designs/<name>/` holds complete little projects with `info.yaml` and `src/`.
`factory/fixtures/calibration.yaml` lists each with `gates`, `expect: pass`, or
`expect: {gate: lint, code: ...}`. `./modus calibrate` runs all of them and fails if a bad design
passes, a good one fails, or a bad one is caught by the wrong gate or code.
Fixture designs are never part of the chip.

On GitHub it is left out if exactly the same factory (`factory`, `oracle`, `scripts`, `test`, `modus`,
`.github`) has passed it before. A run that failed or was cancelled does not count. The weekly run always does it.
The same holds for the proofs, which have a job of their own there, with `src`, `formal`, `factory`, `scripts`, `modus` and
`.github`. The job `gates` says that it leaves them out.
