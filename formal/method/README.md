# Machine-checked proof of the assembler's timing method

The method is section 7 of [spec/isa.md](../../spec/isa.md): the assembler accepts a program only if no `SET`, `OUT` or `WAIT` in it can ever be late.
Here z3 and cvc5 check lemmas 1, 2 and 3 of that section for all programs, all inputs and runs of any length, under the assumptions below. A separate checker then
tests, for one program at a time, the single property of the assembler's result that the proof needs.

## How to run

In the root of the repository, after `scripts/setup.sh`:

    .venv/bin/python -m pytest -q test/timing/test_method.py     # the quick part, about 20 seconds
    .venv/bin/python formal/method/run_all.py                    # the full run, about 5 minutes
    .venv/bin/python formal/method/run_all.py --long             # far more programs, states and runs, 15 minutes or more
    .venv/bin/python formal/method/review.py                     # the attacks of an independent review, about 3 minutes

The quick part belongs to the tests of W4, so `./modus gate acceptance --package W4` and `./modus gate --design` run it, and GitHub at every commit. **The other three are not
in any gate.** Run them after a change of `spec/isa.md` section 7, of `tools/asm/src/timing.rs` or of this folder. Each ends with exit code 0 only if every part gives
what it must. Results, solver inputs and builds are in `.factory/method/`, which is never committed.

## What is proved, and how

1. **For all programs, by solvers** (`lemmas.py`, `step_proof.py`). Program memory and annotation (the bounds that the analysis gives for each address) are arbitrary
   functions of the address. Assumed is only that the annotation is *closed*: it covers the entry; at each annotated address "must hold" is true, every successor has a word
   and an annotation, the result of the rule of section 7.3 is inside it, and the second word of an `LDW` is reached only from its first. Then there is one query for the start and
   one for each kind of instruction: if the state is inside the annotation, the instruction is not late, the pins change in the cycle that the program means, D moves by exactly
   the step or `ADV`, and the next state is inside the annotation of its address.
2. **For one program, by calculation** (`checker.py`). It tests whether one annotation is closed, with the same functions of `rules.py` that part 1 turns into formulas. The
   annotation comes from the assembler, but the checker does not trust it. If it passes, part 1 holds for this program.

Rounds, joining and widening of section 7.3 only search for an annotation. Safety does not depend on them, so nothing is claimed about them.

## What is argued in words

- The induction over the number of executed instructions. Its start and its step are solver results; that they give lemma 3 for a run of any length is the usual argument.
- The choice of instances in `step_proof.py`. A missing one can only make a query fail, not pass wrongly.
- That `rules.py` says what `spec/isa.md` says. It was written from the text and read against it by a second agent. Its encodings are compared with `spec/isa.yaml`.

## What is assumed

- **The premises of section 7.1**: the program memory holds the certified words and they do not change during the run, an `LDW ... in` holds a value of its range, written before the
  start, the thread starts at its entry, the host does not stop it, and the thread got its pins (`PIN` = 0).
- **The hardware does what sections 4 and 5 say.** `rules.py` describes one thread; it is tested, not proved, against `model/`. For the Verilog this is the job of the other proofs
  in `formal/`, properties P1 to P5, P7 and P8 of `spec/architecture.md`. Lemma 2 is proved for the description of the input window in section 5.3 there.
- **The words, entries and `LDW` ranges** that the assembler hands to the checker belong to the source. `review.py` compares them with a second reader, for the sources that it tries.
- z3, cvc5, bitwuzla and Python work correctly. Each query over integers goes to z3 and cvc5, each one over bits to bitwuzla and z3.

Input levels, FIFO contents, flags and loaded data are free in the proof, and so are the results of `OR`, `XOR`, `CRC`, `LD` and `GET` other than of D. So it covers more than the chip can do.

## What is not covered

- **A program that nobody put through the checker.** For it, closure rests on the assembler. The tests check all programs in `programs/` and random ones, not every program that a user writes.
- The search in the assembler: that it ends, and that it does not refuse a good program.
- The comparison of the assembler's functions `apply` and `successors` with `rules.py` covers all 65,536 words, but only sampled states. It is a test.
- The other fields of the certificate (`spare_cycles`, `least`, `pins`, line numbers) and the check that two threads do not share a pin.
- Pads, wires, and the synchroniser for signals that are not synchronous to `clk`.

## One sentence of section 7.3 is not exact

The proof of lemma 3 there claims that after each instruction "every register is in its range". Between the two words of an `LDW` this is false if the host wrote another value:

    .thread 0
    LDW r1, 5 in 5..6      ; the host writes 6
    HALT

After the first word r1 is 6, and the table says [5, 5]. It does no harm: only the second word can follow, and it sets the range to [5, 6]. The proof here claims for this register, at this
address, only that its low byte is that of the new value. An exact text would be: "every register, except the one of an `LDW` between its two words, is in its range".

## The checks can fail

- 51 wrong rules or lemmas each make a query fail (`run_all.py`), and so do 24 more and 12 wrong descriptions of the chip (`review.py`).
- 21 assemblers with one planted bug, and 13 more in `review.py`, make annotations that the checker refuses.
- The premises of each query can be met together with a good step, so they do not contradict each other. `review.py` adds 41 corner cases.
- The quick part plants 5 of the wrong rules and 3 of the wrong assemblers.

## If timing.rs changes

The assembler cannot print its annotation, and it stays that way. `rust_side.py` copies `tools/asm` to a scratch folder at run time, appends `dump_timing.rs` and `dump_main.rs`, which only print, and builds
the copy. Nothing in `tools/asm` is written. The quick part also compares verdict, words and `start_lag_max` of the copy with those of the unchanged assembler.

The printer needs some lines of `timing.rs` and `main.rs` as they are now. If one is missing, or if the copy does not build, the tests fail with a message that names it; they never skip.
Then adapt `FITS`, `MUTANTS` and `dump_timing.rs` to the new code, and run the full run again. This folder is protected, so that change needs a signed commit.

## Files

| File | Contents |
|---|---|
| `rules.py` | Encodings, semantics of one thread, rules of the analysis, closure and claim. One source for numbers and formulas |
| `terms.py`, `solve.py` | Formula text over unbounded integers; starts the solvers |
| `lemmas.py` | Lemmas 1 and 2 with the 16-bit wrap, facts about bits, the table of section 7.4 |
| `step_proof.py` | Start and step of the induction for lemma 3 |
| `checker.py` | The closure checker |
| `rust_side.py`, `dump_timing.rs`, `dump_main.rs` | The copy of the assembler with the printer, and with planted bugs |
| `effects.py`, `replay.py` | The assembler's functions, and runs of `model/`, against `rules.py` |
| `corpus.py` | Collects the sources of `test/timing` and `test/asm` by running these tests |
| `fast.py` | The quick part, called by `test/timing/test_method.py` |
| `run_all.py`, `review.py` | The full run and the attacks of the review |
