# Modus

An open-source programmable protocol emulator chip for the Jane Street x Tiny Tapeout competition,
and the software factory that builds it. `HANDOFF.md` is the brief. `factory/CONTRACTS.md` defines
the factory's interfaces. `factory/README.md` explains how to run it. `HANDOFF.md` was written before the
factory: where the two differ, for example in names, files, order of work or limits, `CONTRACTS.md` and
`factory/packages.yaml` win. `docs/SPEC.md` and `docs/ISA.md` are the design that Han accepted on 2026-12-23 as the basis for
W1; gate G1 was accepted on 2026-12-23. They win over `HANDOFF.md` too. `spec/` was made from them
and decides; they stay as a record.

## Rules for every agent

- Protected files are listed in `factory/policy.yaml`: the oracle, tests, proofs, gates and CI. Do
  not change one to make something pass. Changes there need Han's signed commit.
- No chip RTL in `src/` until gate G1 is accepted in `factory/human_gates.yaml`. Only Han flips gates.
- No block, instance or file in `src/` may be named after, or only useful for, one protocol.
- When the RTL and the model disagree, `spec/` decides. If the spec is unclear, say so and stop.
- Report results as they are: "bounded to depth 40" is not "proved".
- Do not copy code, tests or text from 2AMLogic or PRISM.
- Never make the repository public, submit the entry or contact the organisers.

## Commands

`./modus doctor` checks the setup. `./modus status` shows the work. `./modus calibrate` proves the
gates still catch planted bugs. `./modus run W1` starts the loop and spends money or plan usage.
Tests: `.venv/bin/python -m pytest -q factory/tests oracle/tests`.
