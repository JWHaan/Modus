# 0002: Trace format and command line of the model

Decided by W1. The result is `spec/architecture.md`, "Trace".

| Choice | Why |
|---|---|
| Host actions name the cycle of their effect, *n* + 4, and not of the edge at the pin | The model needs no serial port, and the same file drives the model and a bench around `modus_core` and `modus_pins`. Not every file can be played through the pins of the whole chip: there an action needs a frame of the host link. `spec/architecture.md`, "Trace", says which files can |
| Third record `H` for what the host reads, and for accesses to the memories | Beyond the two kinds in `factory/CONTRACTS.md`. Without it a wrong word in `RX`, a wrong `STAT` and the cycle of a memory access would never be compared. A run without such actions has only `I` and `P` |
| `I` is written when an instruction ends | V11 asks for it. An instruction that never ends leaves no record; a late `WAIT` that is still waiting shows in `STAT` |
| FAULTS are those that the instruction sets, not the sticky flags | The host may clear a flag in the same cycle. So the record depends on the thread alone |
| No record for `ST` | V11 lists register writes only. What was stored shows in a later `LD` or `dread` |
| `uo[5]` is written as 1 always | It belongs to the host link, which the model leaves out |
| Program words that no file gives are `ffff`, data words `0000` | The chip leaves them unknown, but refused programs may run into them and both sides must then do the same. `ffff` is illegal and halts the thread |
| A `pwrite` that changes the word of a waiting instruction is an input error, found during the simulation | The accepted design does not define the result (`spec/architecture.md` section 15, point 11). If the model chose one, it would fill the gap by a guess, and V11 would force it on the RTL. Only the simulation knows which instruction waits when. Other writes to a running program are defined and stay allowed |
| Entries are set by the host action `entry`, not by an option | V8 changes them during a run, so the action is needed anyway |
| At least 40 cycles between a memory access and the next action | An access is done or refused in *k* + 31 at the latest, and its word is there 2 cycles later. The host link itself is much slower |
