# 0001: Module interfaces

Decided by W1. The result is `spec/architecture.md`, "Module interfaces". The ports of `modus_pins` were fixed by the accepted design and are unchanged.

| Choice | Why |
|---|---|
| The 8 FIFOs, the SRAM output registers and all multiplexers between host and threads are in `modus_core` | `src/project.v` may hold only the reset synchroniser and the macros. The core alone knows in which cycle a thread uses a memory or a FIFO. So the rule "a thread is never delayed by the host" is a property of one module |
| One output register per SRAM, used by threads and host | The design wants the SRAM output registered before any logic. A second register for the host would cost 32 flip-flops. The host takes its word two cycles after the access |
| The host asks (`_req`) and the core says in the same cycle that the access happens (`_done`) | "The first free cycle from *n* + 4 on" then needs no other agreement. The refusals stay in the host link, which owns `HERR`, the pointers and the count of 32 cycles |
| Writes to `TX` and to the faults are strobes in *n* + 3, reads are in *n* + 4 | This gives exactly the table in section 7: a new value from *n* + 4 on, a read in *n* + 4 |
| `run` is a level; the core makes the one-cycle `stop` from it | Two inputs could contradict each other. A pulse is needed because the FIFOs must be emptied by a stop, but `TX` of a stopped thread must keep what the host puts there |
| `stat` is one 13-bit port for the selected thread, not 52 bits | The multiplexer must be somewhere, and the core has the bits |
| `modus_fifo` has no `full` and `empty` outputs | `count` says both, and `STAT` needs `count` anyway |
| An instruction that waits is fetched again for each slot | The pipeline of section 4.1 then has no special case, and no thread needs a register for its instruction word (64 flip-flops). It leaves open what happens if the host changes the word meanwhile. The accepted design does not say it, so it is reported as a gap (`spec/architecture.md` section 15, point 11) and tests and proofs must assume that it does not happen |
| No parameters | Nothing in this chip has two sizes. A parameter would be a second case that no test covers |
| Trace ports `tr_` on `modus_core` | Tests are written before the RTL, so they need fixed names. Ports survive renaming inside the core, and synthesis removes what only the `_unused` wire of the top reads |
| Constants in the top for blocks that do not exist yet | W5, W6 and W7 land one after the other, and each time the whole chip is judged. The constants are the values of a chip at rest |

## Check of the exact times

A pin has a new level in *n*. The two synchroniser registers give it to the host link in *n* + 2. One register there finds the edge and shifts, so strobes and the complete word are ready in *n* + 3, and registers change for *n* + 4.

- **Start.** `run` is 1 from *n* + 4 on. The earliest fetch is in *n* + 4 and executes in *n* + 7, which is the first slot that section 7 allows.
- **Stop.** `run` is 0 from *n* + 4 on, so nothing executes there. `stop` in *n* + 4 clears at its end: rest from *n* + 5 on. The last possible slot is *n* + 3. Its earliest pin change would come at the end of *n* + 4, the same edge, and the stop wins.
- **Halt.** `halted` is 1 from *x* + 1 on, and *x* + 1 is the next fetch cycle of the same thread, so it is free at once.
- **`LD`.** Address in *x*, macro output in *x* + 1, output register in *x* + 2, register of the thread from *x* + 3 on, where the next instruction reads its operands.
- **`HMISO`.** An access to the data memory ends at the latest in *n* + 35 and its word is there in *n* + 37. The first data bit goes out after the eighth falling edge of the dummy bits, at least 120 cycles after *n*.
