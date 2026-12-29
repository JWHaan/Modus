# A stand-in for the chip, to try the scenarios of W13

`standin.py` plays the chip with its programs in Python, as `spec/architecture.md` section 7 and `test/surprise/README.md` ask. It was written before any program for these protocols existed, without a look at `src/`, `model/`,
`formal/` or the source of any program. **It proves nothing about the chip.** It shows that the scenarios, the devices and the judges fit together:

| Test in `test_standin.py` | What it shows |
|---|---|
| `test_the_scenario_can_be_passed` | each of the 118 scenarios can be passed |
| `test_a_slow_but_legal_program_passes` | JTAG, PS/2 and USB: a program that takes about the longest times that its contract allows passes each scenario |
| `test_a_dead_chip_passes_no_check_that_matters` | a chip that does nothing fails in each |
| `test_a_mistake_is_noticed` | 175 planted mistakes of a program are noticed by exactly the scenarios in the table `BUGS`; 2 of them by none (`NONE`). The slow scenarios of more than 1 million cycles are left out here |
| `test_the_same_in_a_simulator` | 22 scenarios with the real bench and peers in Icarus and Verilator give the same edges as in Python |

`test_contract.py` tries the tests of `test/surprise/test_programs.py` on planted mistakes.

**No gate and no job on GitHub runs this folder**: it takes about 25 minutes, and it can change its answer only if the scenarios, the devices, the judges or the bench change. Run it after such a change:

    MODUS_ROOT=$PWD nice .venv/bin/python factory/launch.py pytest -c factory/pytest.ini --rootdir=. --import-mode=importlib -q test/standin

The tests of the judges and devices themselves are in `oracle/tests/`, and GitHub runs them at every commit.

## What is not shown

- JTAG, PS/2 and USB: what their contracts list under "Not checked". The sheets of these three were compared with public documents after they were written, but the stand-in, the devices and the judges share what the sheets say: an error that is left in a sheet passes here.
- Nothing here ran with a real program, because there was none when it was written. The scenarios of JTAG, PS/2 and USB were tried with throwaway programs on the model and on the RTL as well (jtag.md, ps2.md, usb.md). The programs of MDIO, MIL-STD-1553 and CAN change a pin at least 12 cycles after the edge that causes it, and their events are at least 24 cycles apart; the number of instructions they would need is not modelled. Whether each contract fits in 171 words, and whether the assembler can certify it with one range for the real and the divided time, is not known.
- The devices change their pins only at clock edges. Rise times, reflections and bus currents are not modelled, apart from a late rise in 1-Wire.
- The devices do not punish a program that is wrong in time, for example a frame that comes too early. Only the judge does.
- Not covered: 1-Wire overdrive speed, parasite power and search of ROM codes; SWD overrun detection, multi-drop and the dormant state, and whether a real target refuses an access port before power-up; DALI collisions, 24-bit
  frames and commands sent twice; a drifting carrier in NEC.
- Numbers without a firm public source: all tolerances of NEC, the 10 % for a sender and the 13.5 ms between frames in DALI, the 960 us for the longest reset pulse in 1-Wire. The sheets say so at each.
