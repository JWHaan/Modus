# Three good-looking pieces of work that the factory refused

In this project AI agents write the design, the tests and the proofs. Automatic gates judge the result, and then a second AI session, which did not
write it, reads the change. It can only say no. These are three times when every automatic gate was green and the answer was still no.

Each story has two sources. *Recorded* is what the run's own files say. *Replayed* is what happened on 29 December 2026, when we put the refused
files back into a copy of the repository at commit `a3c8ebb` to see whether the reviewer had been right. All runs, also the failed ones, are in the
[AI log](../ai-log/README.md).

| | Work | Automatic gates | Reviewer |
|---|---|---|---|
| 1 | A UART program | 5 of 5 green | It throws away its whole queue and reports no fault |
| 2 | A proof about pin ownership | 2 of 2 green, 254 planted bugs caught | It never looks at the value on the pin |
| 3 | Tests for the host link | 2 of 2 green | Two status bits can be swapped and nobody notices |

## 1. The UART that lost its queue

**Asked.** Programs for UART, SPI and I2C. What the UART receives, it sends again (package W12, run `20261225-162049-8dc3`).

**Delivered.** Three programs with timing certificates. `uart.asm` kept bytes in a small ring while the sender was faster than the echo. Its header
said: "The ring holds 7 waiting bytes; more are lost."

**The gates (recorded).** All green: 108 simulation runs on three simulators, 43 acceptance tests, 2,018 tests of earlier packages. But the
fast sender in the scenarios sent only 4 bytes, so the ring never filled.

**Refused by the reviewer (recorded).** It found two faults by reading, and said that it had not simulated them:

- Nothing checked whether the ring was full. One byte too many made a full ring look empty: "All 8 queued bytes are then dropped, with no
  fault set."
- With 7 bytes waiting at 521 cycles per bit, an echo could be more than 32,767 cycles late. Then the sign of a 16-bit difference is wrong, and an
  overdue byte looks like one for the future.

**Changed.** At most 6 bytes wait. If the queue is full, only the new byte is dropped, and the header says so, also that the host gets no sign of it.
The second attempt was approved. No test had filled the queue, so one that does was added later, with 24 for short pauses, in
[test_uart_queue.py](../../test/programs/test_uart_queue.py).

**Replayed.** 200 random bytes without pauses, from a sender 4 % too fast, at 521 cycles per bit, in the model:

| | Came back | Lost | Longest silence between two echoes |
|---|---|---|---|
| Refused version | 192 | 8 in a row | 32,566 cycles, about 62 bit times |
| Accepted version | 197 | 3 single bytes | none |

Neither version set a fault. A finite queue must lose something here; the difference is what it loses and whether the header tells the truth.

## 2. The proof that did not look at the value

**Asked.** Formal proofs of the timing and isolation rules. One rule, P6, says that no action of a thread reaches a pin that it does not own
(package W9, run `20261225-100003-9acd`).

**Delivered.** In attempt 5: 106 proof tasks and 254 planted bugs. The header of `owners.sv` claimed P6 for all time.

**The gates (recorded).** Green: all 106 tasks passed, all 254 planted bugs were caught, and 1,981 earlier tests passed.

**Refused by the reviewer (recorded).** One of three problems: the proof checked *when* a pin changes, but not *to what*: "Nothing compares the value with that action." The
reviewer named a one-line bug in `pins.v`. While an action of the owner is under way, another thread overwrites its level. The pin then changes in the
right cycle, with the value of a thread that does not own it.

**Changed.** The pin must now have exactly the level and enable that the owner's action asks for. The reviewer's example became a planted bug in
all four ownership tasks, in [manifest.yaml](../../formal/manifest.yaml). Attempt 6 was approved, with 262 planted bugs. Attempts 2 and 3 had
been refused for proofs that assumed away cases they claimed to cover, and attempt 4 for a claim that the specification forbids.

**Replayed.** We put this bug into the chip and ran the four ownership tasks:

| | On the chip with the bug |
|---|---|
| Refused version of the proof | All 4 tasks pass |
| Accepted version, [owners.sv](../../formal/owners.sv) | All 4 tasks fail, as they should |

The chip itself did not have this bug. It would also not have gone unseen: two tasks of the older pin proofs, run on the `uo` form of the
bug, reject it. What was wrong was the claim. The proof named as the evidence for P6 would have stayed green while P6 was broken.

## 3. The tests that could not tell two bits apart

**Asked.** Tests for the top level and the host link, written before the design exists (package W7, run `20261225-004944-b68a`).

**Delivered.** In attempt 2: 36 tests and 5 scenarios. One docstring promised that each status flag is "set alone and cleared alone".

**The gates (recorded).** Green. All 36 tests failed while there was no design, as they must, and no scenario accepted a chip on which nothing moves.

**Refused by the reviewer (recorded).** One of two problems: it listed every value that the tests write to the status register: "In each of these values bit 1 equals bit 2."
So a host link that swaps the two clear bits passes everything. On such a chip, clearing "illegal instruction" would clear "queue ran empty"
and leave the first flag set.

**Changed.** Each of the five flags is now set alone, survives a 1 in all other bits, and is cleared by its own bit alone, in
[test_host.py](../../test/top/test_host.py). Attempt 3 was approved, with 37 tests.

**Replayed.** We swapped the two bits in `src/host.v`:

| | On the chip with swapped bits |
|---|---|
| Refused version | All 36 tests and all 5 scenarios pass |
| Accepted version | `test_faults` fails: "stat_clear: expected 1d, got 1b" |

## What these stories do not show

- They are three of the reviewer's 25 refusals, chosen because the evidence is clear. Some of the others were about a false comment or a
  smaller gap. We did not replay those.
- The reviewer is a model too, here the same one as the writer, in a separate session. It can miss things, and we have no figure for how often.
- A refusal is not free. One run spent its whole budget of $25 on five refusals and a sixth attempt that was not judged. It was finished by hand.
- The replays used today's chip, simulators and judges with the old files, not the exact state of that day.
