# What was checked, on which version

**31 December 2026.** The [whole-chip run](https://github.com/JWHaan/Modus/actions/runs/52786944884) passed all 738 RTL and synthesized-netlist simulations. The archived [wire-delay results](wire-delays.csv) cover a smaller set of scenarios. Of 327 runs, 324 passed. The same bidirectional pin test failed at all three timing corners.

These are simulations, proofs and tool reports. There is no FPGA run and no silicon.

## 1. The version

| Item | Value |
|---|---|
| W22 baseline | `93418d66e28f8b45c1a6d57a1a1887e30ef93ac3` (W22), 30 December 2026 |
| Chip source, git tree of `src/` | `07ff95aa8f226df3e8cf41a2e18b4ec19829e1b4` |
| Chip source, SHA-256 of its six own Verilog files | `06611d3ce2c144f14b6d08cff504952fa37132f9f586c1d6a2bca46212daa1d7` ([command](#7-how-to-repeat-it)) |
| Verification candidate `b77ef9c` | 14 whole-chip scenarios, a stricter mutation test and the browser pin display fix. `src/` is unchanged |
| Layout build described in section 2 | Commit `ef97f1c`, 29 December. `src/` and `info.yaml` are identical to `93418d6` |
| Layout used for the simulations in section 3 | Build of 26 December, commit `312e222`. `src/` and `info.yaml` are identical too |

| GitHub run | Commit | Result |
|---|---|---|
| [Published simulator and readiness baseline](https://github.com/JWHaan/Modus/actions/runs/52875605536) | `1856b59` | 109 scenarios. Its RTL matches the W22 baseline. |
| [Additional scenarios, proofs and mutation run](https://github.com/JWHaan/Modus/actions/runs/52786944884) | `b77ef9c` | 123 scenarios, 109 proof tasks and the three-part mutation check at seed 40 passed on the candidate branch. |
| [Layout, precheck, layout checks, gate-level job](https://github.com/JWHaan/Modus/actions/runs/52463752528) | `ef97f1c` | All jobs passed |
| [Gates and factory tests](https://github.com/JWHaan/Modus/actions/runs/52649429788) | `93418d6` | Passed. The proofs and calibration reused earlier results from `7854420` |
| [Gates with all proofs and the calibration](https://github.com/JWHaan/Modus/actions/runs/52649313402) | `7854420` | Passed. `src/` and `formal/` are identical to `93418d6` |
| [Layout of 26 December](https://github.com/JWHaan/Modus/actions/runs/51959255714) | `312e222` | The layout job passed. GitHub marked the three downstream checks failed before any of their steps ran |

**Tools.** Layout: LibreLane 3.1.0, Yosys 0.72, PDK `ihp-sg13cmos5l` at `e73adb40`, Tiny Tapeout action `ttihp27a`. Gates: OSS CAD Suite of
21 December 2026 (Yosys 0.72+34, Icarus 14.0 development version, Verilator 5.055 development version, SBY 0.71), cocotb 2.1.0, Python 3.11, Rust 1.100.

**Artifacts** of the layout run, with the SHA-256 that GitHub shows for each zip file. These archive digests come from GitHub. The file hashes below were calculated locally.

| Artifact | Bytes | SHA-256 |
|---|---|---|
| `tt_submission` | 11,975,904 | `caf0edd68e36355c9cf001f8fbbf1258aa0a07df80439530e2b892b010aa8b75` |
| `GDS_logs` | 225,102,566 | `1266ec84c64439fe32b33a411792d4145ab05008f65d23a71861315a89671a54` |
| `precheck_reports` | 7,067 | `59671b6089a7ff6481a123db5228f3e049d73edad761fa3ec20f6cafd986cd22` |
| `gatelevel_test_results` | 661,449 | `480540ae3586ca9671f73331397adf92a473dd578bb8405082342cc1bbbf2bb8` |

GitHub lists 29 March 2027 as the expiry date for the build artifacts. The [GDS](https://jwhaan.github.io/Modus/tinytapeout.gds) and [OAS](https://jwhaan.github.io/Modus/tinytapeout.oas) links track the latest published layout. Use the hashes to identify this particular build.

| File from `ef97f1c` | SHA-256 |
|---|---|
| GDS | `0a34e1f20c5616c75da080a4f07bce43cd92bc0e5b35702d58b78d5cd05e1090` |
| OAS | `98414fc19fa29cf280d8c303e0237e146044a30459067367df2b6c83f3f67dda` |
| Netlist | `380a648b6c75efe9d288eeb3c69d6b2408485faf747eb4374031de6735b7a9e0` |
| SDF nom_fast_1p32V_m40C | `ed3771030580b2bb30d6b33a3e7fdfb632374a516a88174d33684876342f42eb` |
| SDF nom_slow_1p08V_125C | `bb24910cad9b3b62639e60b9b7c4ec3c1dda48f4e6c31dbeaf2c2c4c4a4cfb42` |
| SDF nom_typ_1p20V_25C | `f06b555451a8d70663e26570b5a039ee204682e18cf3a6971402ea5684d73a70` |

The netlist used for the 26 December simulations and the 29 December submission netlist match byte for byte. The fast, typical and slow SDF files differ only in their `DATE` headers. We compared these inputs directly. The archived simulations below used the 26 December files.

## 2. The layout: numbers of the build of `ef97f1c`

The clock period is 16.6 ns, 60.2 MHz. Slack is the time to spare.

| Corner | Setup slack | Hold slack |
|---|---|---|
| Slow: 1.08 V, 125 C | +2.84 ns (72.7 MHz) | 0.91 ns |
| Typical: 1.20 V, 25 C | +7.81 ns | 0.51 ns |
| Fast: 1.32 V, -40 C | +10.75 ns | 0.27 ns |

| Item | Result |
|---|---|
| Area | 8x4 tiles, 33.1 % used, 19,770 logic cells without fillers, two memory macros |
| Routing rule check | 0 errors |
| KLayout rule check, full, in Tiny Tapeout's precheck | Passed |
| Magic rule check | 58,587 boxes, all on our fixed list of errors inside the foundry's memory macros; no other |
| Layout against netlist (LVS) | Match, with the memories as black boxes |
| Antenna, slew, capacitance | No violation |
| Voltage drop, typical corner only | At most 0.18 mV |
| Tiny Tapeout's gate-level job | Passed. One smoke test: outputs are defined after reset |

Only one RC corner was used. This is not the final layout.

## 3. Protocols and levels

Each cell gives scenarios passed / scenarios run. The judge of a scenario sees only the pins.

| Program | Golden model (a) | RTL (b) | Synthesised netlist | Layout netlist, no delays | Wire delays, slow | Wire delays, fast | Wire delays, typical |
|---|---|---|---|---|---|---|---|
| UART | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 |
| SPI | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 |
| I2C | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 | 4/4 |
| UART with SPI or I2C | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| Host link, threads, all pins (c) | 5/5 | 5/5 | 5/5 | 5/5 | **4/5** | **4/5** | **4/5** |
| Every pin, lane, thread and fault (f) | 14/14 | 14/14 | 14/14 | Not run | Not run | Not run | Not run |
| 1-Wire | 10/10 | 10/10 | 10/10 | 10/10 | 10/10 | 10/10 | 10/10 |
| SWD | 11/11 | 11/11 | 11/11 | 11/11 | 11/11 | 11/11 | 11/11 |
| DALI | 8/8 | 8/8 | 8/8 | 8/8 | 8/8 | 8/8 | 8/8 |
| NEC | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 |
| MDIO | 11/11 | 11/11 | 11/11 | 11/11 | 11/11 | 11/11 | 11/11 |
| MIL-STD-1553 | 15/15 | 15/15 | 15/15 | 15/15 | 15/15 | 15/15 | 15/15 |
| CAN, sender | 7/7 | 7/7 | 7/7 | 7/7 | 7/7 | 7/7 | 7/7 |
| CAN, receiver | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| Recorder (d) | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 |

FPGA: none. Silicon: none. No real device was connected at any level.

- (a) Run on 30 December 2026 by `site/tests/run.py`: the model and its port for the browser page gave the same pins in every cycle of all 123 scenarios, and
  the judges accepted those pins in all 402 checks. No gate runs this. The gates compare model and RTL on random programs instead.
- (b) Once in Icarus and four times in Verilator, with different register contents at the start. With the netlist of synthesis that is 6 runs
  for each scenario. The 14 new scenarios add 84 runs to the 654 in the W22 baseline.
- (c) `w7_all_uio` fails in all three corners: the value and the enable of a `uio` pin arrive up to 39 ps apart, so a pulse of up to 39 ps is
  possible ([limit](index.md#limits)). We left the check as it is. So 69 of the 72 runs with the first 24 scenarios passed.
- (d) A tool, not a protocol. Its scenarios judge the other pins only. The recorded words are judged on the RTL in Icarus and in the model, **not on a layout netlist**.
- (f) The scenarios `w7_every_*`, written because the mutation test of section 5 showed what no other scenario used. [What each one covers](../../test/README.md).

### What the wire-delay runs show

The first 24 scenarios contributed 69 passes in 72 runs. The later 85 scenarios passed in each corner, adding 255 passes. The [per-scenario CSV](wire-delays.csv) contains the verdict, timing violation count, SDF errors and output delay range from each archived run. The two recorder scenarios moved from package W13 to W22. Their inputs and checks are unchanged. All 12 program images match the archived copies.

| Corner | Passed | Short pulses in `w7_all_uio` | Width |
|---|---:|---:|---:|
| Fast | 108/109 | 10 | 4–18 ps |
| Typical | 108/109 | 8 | 5–26 ps |
| Slow | 108/109 | 9 | 8–39 ps |

An output value and its enable can arrive at different times. When a pulled-up pin switches between release and driving high, it can briefly go low. The traces passed a separate diagnostic after filtering pulses shorter than 200 ps. All three original failures still count. A receiver could respond to a short edge depending on its input circuit and the board. These simulations cannot determine that response.


- **No setup, hold or other timing violation in any run of this table.** Outputs change 1.53 to 2.57 ns after the clock edge in the slow corner and
  0.67 to 1.07 ns in the fast corner; typical: 0.98 to 1.62 ns.
- Tiny Tapeout's multiplexer and the pads are left out. The simulation has no clock uncertainty and no derating.
- The project wrote the cell models, from the cells' names. They are not the foundry's.
- The CSV summarizes the logs. The raw waveforms, external simulation scripts and cell models are outside this repository.
- All scenarios of NEC and DALI divide the protocol's times by 50, 9 of 10 for 1-Wire by 4, and 8 of 11 for SWD by 2. NEC and DALI have
  [scenarios at full speed](../../test/surprise/README.md); no gate runs them.
- 30 more scenarios, for JTAG, PS/2 and USB sending, wait for programs that do not exist. No gate counts them as passed.

**Netlist against source.** Yosys compared trial layout 5 with the RTL in 2,502 points: 2,298 registers and 204 bits to pins or
memories. All are equal, by induction, after a reset of at least 4 cycles. The 512 bits of FIFO data start equal on both sides, by assumption, and the
memories are black boxes. This run and its cell models are outside the repository too.

## 4. Proofs

The formal gate runs 109 tasks from [formal/manifest.yaml](../../formal/manifest.yaml): 97 have no depth limit, **12 are bounded**. Each has a check that the
interesting case can be reached.

| File | About | Method | Tasks | Planted faults, all noticed |
|---|---|---|---|---|
| [pins.sby](../../formal/pins.sby) | A pin moves in the named cycle and at no other time; inputs | PDR, no depth limit | 80 | 110 |
| [core.sby](../../formal/core.sby) | Each instruction does what the specification says | Induction (7), no depth limit | 4 | 39 |
| [owners.sby](../../formal/owners.sby) | No pin has two owners | Induction (14), no depth limit | 4 | 13 |
| [twins.sby](../../formal/twins.sby) | Threads do not disturb each other; nothing old is seen after a reset | Induction (7), no depth limit | 5 | 28 |
| [host.sby](../../formal/host.sby) | The host link alone | Induction (40), no depth limit | 3 | 36 |
| [fifo.sby](../../formal/fifo.sby) | The FIFO | Induction (8), no depth limit | 1 | 5 |
| [core_pins.sby](../../formal/core_pins.sby) | Core and pin layer together | **Bounded** to depth 22 or 26 | 12 | 68 |

**Assumptions.** The word of a waiting instruction does not change. The pin layer alone assumes the core's side of the interface, which `twins.sby`
covers for the core. The thread proof is for a thread that does not load from data memory, reads no pin that others influence and claims
no pin that another claims. The host proof is for a host that keeps to its timing.

**The assembler.** Its [timing method](../../formal/method/README.md) has a machine-checked proof with SMT solvers. One step, the induction over the
length of a run, is argued in words. Its code has no proof.

## 5. Planted faults

The proof checks deliberately introduce errors. The separate mutation test changes the chip design and asks whether a scenario detects the change. The [seed 40 run](https://github.com/JWHaan/Modus/actions/runs/52786944884) detected all 40 selected changes. The other seeds below show where coverage is incomplete.

| Check | Planted | Noticed | Not noticed |
|---|---|---|---|
| Proofs | 299 faults, in each full gate run | 299 | 0 |
| [Calibration of the gates](../../factory/fixtures/calibration.yaml), good and bad designs | Every entry | As expected | - |
| Random programs, RTL against model (e) | 615 single changes | 593 | 22; the AI session read them one by one and judged them harmless |
| Tests of the host link (e) | 259 single changes | 240 | 19; another test noticed one, the others had no visible effect |
| UART with SPI, UART with I2C (e) | 12 and 11 faults between threads | All | 0 |
| Netlist comparison (e) | One wrong gate in each of 13 netlists | 13 | 0 |
| Up to six scenarios for each of 8 of these netlists (e) | 8 | 4 | **4** |
| Timing checks in the slow corner (e) | Clock at 120 MHz; a flip-flop that needs 3 ns of hold; one wire made too slow, by two amounts | 3 | **1** |

(e) One experiment each. It is not kept in the repository; commit messages or the write-up report the counts.

- A netlist can pass its scenarios and still be wrong. That is why the comparison exists.
- The wire that the timing checks missed was so slow that its change left the window around the clock edge. The UART judge noticed it, because a byte
  came at the wrong time. In another place no scenario might notice. The static timing analysis of section 2 covers all paths.
- Every gate and the reviewing agent missed a [fault in the NEC receiver](../ai-log/2026-12-29-W19.md). A later attack found it, and it is repaired.

**Mutation test of the whole chip** (`./modus mutate --design --seed N`). It plants 40 changes in the chip, chosen by the seed, and runs the whole-chip scenarios on each. These runs are from
30 December, on one Mac.

| Seed | Before the 14 new scenarios: not noticed | After: noticed | After: not noticed | After: no effect, by the equivalence check of the [gate](../../factory/gates/mutation.py) |
|---|---|---|---|---|
| 1 | 6 | 40 | 0 | 0 |
| 39 | 9 | 39 | 1 | 0 |
| 2 | Not run | 36 | 2 | 2 |
| 40 | Not run | 40 | 0 | 0 |
| 123 | Not run | 40 | 0 | 0 |
| **202** | Not run | 39 | 0 | 1 |
| **771923** | Not run | 38 | 1 | 1 |

- The scenarios were written with seeds 1, 39, 2, 40 and 123 in view, so those rows do not say how well they catch other changes. **Seeds 202 and 771923 were not used before their run.**
- The gate fails when one change stays unnoticed without a proof, so seeds 2, 39 and 771923 fail. A separate proof accounts for one of those four changes. The other three have only informal arguments and remain gaps in the automated evidence.
- While the scenarios were written, larger samples of about 640 changes each mostly still showed real gaps, up to about 1 %. Each one found was closed.
- A last sample of 697 changes came after that, with a quicker method that sees whether an output pin moves, but not whether the judge objects. A pin moved for 644 changes. For 38 none did: 31 have no
  effect by an equivalence check, 3 only give the words of a memory other places, and 4 are undecided. For the other 15 this method cannot say. **So a few real gaps may remain.**

## 6. Not checked

- FPGA, silicon, real devices, a board.
- Host link and core together in a proof, and the wiring in `src/project.v`. Simulation covers them.
- The memories: the foundry's own model was not used, and LVS and netlist comparison do not look inside. Reset during a memory access.
- The recorder's words on a layout netlist, and `spi.asm` beside the recorder.
- Voltage drop outside the typical corner, and other RC corners.
- The scenarios `w7_every_*` on a layout netlist.
- Combinations of programs that no scenario names. Three protocols at once were never run.
- A remaining [gap in the NEC receiver](index.md#limits), when a host holds both lines low for more than about 1.6 ms.
- A separate simulation using the 29 December files. Section 1 compares them with the inputs to the 26 December runs.

## 7. How to repeat it

Start with `scripts/setup.sh` and `./modus doctor`.

| Result | Command |
|---|---|
| Checksum of the source | `git archive 93418d6 src/core.v src/fifo.v src/host.v src/isa_defs.vh src/pins.v src/project.v \| tar xO \| shasum -a 256` |
| Git tree of the source | `git rev-parse 93418d6:src` |
| RTL and synthesised netlist, all programs | `./modus gate --design --without formal` |
| All proofs and their planted faults | `./modus gate --design --only formal` (40 minutes on GitHub) |
| The scenarios on the golden model | `.venv/bin/python site/tests/run.py` (needs Node.js) |
| Mutation test of the whole chip | `./modus mutate --design --seed 202` (15 to 25 minutes) |
| Calibration of the gates | `./modus calibrate` |
| Proof of the timing method | `.venv/bin/python formal/method/run_all.py` |
| Tests of the factory and the judges | `.venv/bin/python -m pytest -q factory/tests oracle/tests` |
| DALI and NEC at full speed | `.venv/bin/python test/surprise/run_slow.py` |
| Layout numbers | GitHub's `gds` workflow. `./modus gds-check` judges the `metrics.csv` of a build |

**Not repeatable from this repository:** every run on a layout netlist, with or without delays, the comparison of the netlist with the source, their planted
faults, and the experiments marked (e).
