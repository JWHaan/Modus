# Writing a program for Modus

This guide is for engineers who know serial protocols and are new to this chip. It takes you to a first program of your own, checked in the model. Keep
[isa-table.md](../isa-table.md) open for the instructions. [spec/isa.md](../../spec/isa.md) decides if anything here is unclear; each part links to its section.

## 1. The idea

- The chip runs four **threads**. Each may execute one instruction every 4 cycles, its **slot**. The clock is 60 MHz, so one cycle is 16.7 ns. No thread can
  delay another ([section 1](../../spec/isa.md#1-the-execution-model-in-one-page)).
- Each thread has a **deadline** `D`, a cycle number. `SET`, `OUT` and `WAIT` are the **timed instructions**. `SET LINE=0, +A` means: add register `A` to `D`,
  then change the pin in exactly cycle `D`. The code around it does not move the edge.
- `WAIT` looks for a level, or with `edge` for a change, from `D` on. It sets `D` to the cycle in which that happened. The next step therefore counts from the
  event itself, not from when the program noticed it.
- The assembler checks all paths. If a timed instruction could start too late, you get an error and no program.

A thread has registers `r0` to `r7`, all 0 at the start. `r5`, `r6`, `r7` are also called `A`, `B`, `C`, and only these three can be steps. It has four output
and four input **lanes**, `L0` to `L3`, which `CFG` connects to pins. The host puts words into its queue `TX` and reads its queue `RX`, 4 words each. All
threads share 256 words of data memory `M`. Programs may drive `uo0` to `uo4`, `uo6`, `uo7` and `uio0` to `uio7`, and read `ui0` to `ui3`, `ui7` and all `uio`.
The other pins are the host link.

## 2. A complete example

**The idea.** We invent a device with four wires. We put a choice on `SEL` and pull `ASK` low for 120 cycles. When it is ready, the device raises `ANS`. We look
at `VAL` 40 and 80 cycles after that edge. Then the device lowers `ANS`. The host wants the two levels, and the time from the start of the request to the
answer. A device that does not answer must not block us.

Make a folder `scratch` in the root of the repository and save this as `scratch/knock.asm`:

```asm
; knock.asm
        .equ LIMIT 2000
        .lane SEL L0
        .lane ANS L1
        .lane ASK L2
        .lane VAL L3
        .thread 0
        CFG  OUT0, uo0
        CFG  OUT2, uo1
        CFG  IN1, ui0
        CFG  IN3, ui1
        CFG  OSR, 1, auto           ; each host word gives one bit
        CFG  ISR, 2, auto           ; two samples make one word for the host
        LDW  A, 120 in 40..1000     ; width of the low pulse on ASK
        LDW  B, 40 in 32..1000      ; from the answer to the first look, and on to the second
        LDW  r4, LIMIT
idle:   JMP  RXF, idle              ; no room for a result
        JMP  TXE, idle              ; no request
        NOW  8                      ; the loop took an unknown time: new time base
        OUT  SEL=d, ASK=0           ; both pins change in the same cycle
        GET  r1, D                  ; r1: that cycle
        SET  ASK=1, +A
        WAIT ANS=1, to=r4
        JMP  TO, none
        GET  r2, D                  ; the cycle in which ANS rose
        SUB  r2, r1
        ST   r2, r0, 0              ; M[0]: time from request to answer (r0 is still 0)
        SET  +B                     ; first look
        NOP                         ; its snapshot is not visible yet
        IN   VAL
        SET  +B                     ; second look
        WAIT ANS=0, to=r4
        IN   VAL                    ; still the snapshot of the second look; auto-push
        JMP  idle
none:   ST   r0, r0, 0              ; M[0] = 0: no answer
        PUSH                        ; a word without meaning: it tells the host to look at M[0]
        JMP  idle
```

`OUT` can put data only on lanes 0 and 1, and constants only on lanes 2 and 3. That is why `SEL` is `L0` and `ASK` is `L2`. `SET` can put a constant on any
lane.

**Assemble.** All commands run in the root of the repository, after `scripts/setup.sh`:

```bash
cargo run --release --manifest-path tools/asm/Cargo.toml -- build scratch/knock.asm -o scratch/knock.hex --cert scratch/knock.cert.json
```

**Host.** Save this as `scratch/knock.host`. It sends two requests and reads the results. Numbers of cycles and threads are decimal, all others are hexadecimal:

```text
; knock.host
4 run 1            ; start thread 0
100 tx 0 0001      ; request with SEL = 1
900 rx 0           ; the two levels
902 dread 00       ; M[0], the time
1000 tx 0 0000     ; request with SEL = 0: our device will not answer
4000 rx 0
4002 dread 00
4050 stat 0        ; faults and state
```

**Device.** The model reads the input pins from a file, so it does not react by itself. But a run with too few answers is right up to the first missing one. So
we run, let a small script answer what it sees in the output, and run again until nothing changes. Save this as `scratch/knock.py`:

```python
# knock.py
import subprocess, sys
from pathlib import Path
NAME, CYCLES = "scratch/knock", 4100
MODEL = (f"-m model --program {NAME}.hex --pins {NAME}.pins --host {NAME}.host "
         f"--cycles {CYCLES} --out {NAME}.trace").split()

def device(records):
    """The lines of the pins file. ui0 is ANS and ui1 is VAL; both rest at 0."""
    lines, old = ["0 fc ff"], 0xFF
    for kind, cycle, uo, *_ in map(str.split, records):
        if kind == "P":
            cycle, uo = int(cycle), int(uo, 16)
            if uo & 2 and not old & 2 and uo & 1:       # ASK rises while SEL is 1
                lines += [f"{cycle + 300} ff ff",       # ANS = 1, VAL = 1
                          f"{cycle + 360} fd ff",       # VAL = 0
                          f"{cycle + 400} fe ff"]       # ANS = 0, VAL = 1
            old = uo
    return [line for line in lines if int(line.split()[0]) < CYCLES]

pins, answer = None, device([])
while pins != answer:
    pins = answer
    Path(NAME + ".pins").write_text("\n".join(pins) + "\n")
    subprocess.run([sys.executable, *MODEL], check=True)
    records = Path(NAME + ".trace").read_text().splitlines()
    answer = device(records)
print("\n".join(r for r in records if r[0] in "PH"))
```

Your own device needs only another `device` function. It must answer later than what it answers to, and the cycles in its lines must rise. It also sees
early runs in which the chip still lacks answers, so check results only after the last run. `.venv/bin/python
scratch/knock.py` prints the pin changes (`P`) and the host's reads (`H`):

```text
P 112 fd 00 00
P 232 ff 00 00
H 900 rx 0 0001
H 902 dread 00 01a4
P 1016 fc 00 00
P 1136 fe 00 00
H 4000 rx 0 0001
H 4002 dread 00 0000
H 4050 stat 0 0040
```

**Check the waveform.** A `P` record has the cycle, `uo_out`, `uio_out` and the output enables of `uio`. Compare it with what you wanted, not only with what
looks plausible:

- `ASK` (`uo1`) falls in cycle 112 and rises in 232: 120 cycles, as asked. In the second request `SEL` (`uo0`) falls in the same cycle as `ASK`.
- The device answers in 532. `01a4` is 420 = 532 - 112.
- The looks are in 572 and 612. `VAL` is 1 from 532, 0 from 592 and 1 from 632. So the bits are 1, then 0: `0001`, LSB first.
- The second request gives `M[0]` = 0, no answer. Its `rx` word is only the old `ISR`. `STAT` is `0040`: the thread runs, no fault.

## 3. Rules that cost beginners time

**Every timed instruction replaces the snapshot, also a `WAIT`.** A timed instruction records the levels of all four input lanes in cycle `D`. `IN`, `JMP P0` to
`P3`, `GET rd, S` and the `in` flag of `SET` and `OUT` read this **snapshot**, not the pin. The instruction directly after a timed one still sees the older
snapshot ([section 4.3](../../spec/isa.md#43-snapshot)). This gives two safe forms:

| Code | What `IN` takes |
|---|---|
| `SET +B` / `NOP` / `IN VAL` | The level at the `SET`. Any untimed instruction can stand in place of `NOP` |
| `SET +B` / `WAIT ANS=0` / `IN VAL` | The level at the `SET`, but only directly after the `WAIT`. One slot later it is the level at the `WAIT` |

In `knock.asm`, a `NOP` between the last `WAIT` and `IN` changes the first result from `0001` to `0003`. In a loop, `SET +A, in` does both jobs at once: it
takes the level of the event before and looks again. `CFG INLANE` chooses its lane.

**A register cannot go to `RX`.** `PUSH` and auto-push send `ISR`, and only `IN` and the `in` flag fill `ISR`, with sampled levels. For a computed value, `ST`
it in the data memory and let the host read it there, as `knock.asm` does with `M[0]`. For a single flag, `IN` can also take a lane whose level is known at
that moment, such as directly after `WAIT LINE=1`. Store it before the push, so that the word in `RX` tells the host that
the value is ready. `PUT` writes only `D` and `OSR` ([section 5.3](../../spec/isa.md#53-data-and-flow)).

**A deadline can be at most about 32,767 cycles ahead** (0.55 ms). For longer times use several steps without a pin. With 30000 in `A` and 3 in `r1`, `SET L0=0`
/ `more: SET +A` / `DJNZ r1, more` / `SET L0=1, +A` keeps the pin at 0 for exactly 120,000 cycles. The limit of a `WAIT` is a different number: 0 to 65,535
cycles. A `WAIT` without a limit may last for ever.

**A program can test that `RX` is full (`JMP RXF`), but not that it is empty.** So it cannot know whether the host has read a result. If it must know, let the
host write a word to `TX` afterwards and wait for that word. A host that reads an empty `RX` gets `0000`, so do not use `0000` as a result, or let the host
look at the count in `STAT` first. For `TX` there are both conditions: empty (`TXE`) and not empty (`TXN`).

## 4. Usual patterns

| Pattern | Code | Why |
|---|---|---|
| Idle loop | `idle: JMP TXE, idle` | No queue instruction ever waits. `PULL` from an empty `TX` sets a fault |
| New time base | `NOW 8`, then `SET` | A loop without a timed instruction leaves `D` in the past. Add 4 to the 8 for each instruction between the two. After a `WAIT` no `NOW` is needed: `D` is the event |
| Wait with a limit | `WAIT ANS=1, to=r4` / `JMP TO, none` | A dead device must not block the thread. `r0` cannot hold the limit |
| Autopull | `CFG OSR, 8, msb, auto` | `OUT` fetches the next word by itself. `JMP OSN` tests for bits left in this word, `JMP MORE` for bits or words |
| Autopush | `CFG ISR, 8, msb, auto` | The 8th bit sends the word. Without `auto`, use `PUSH`. A full `RX` loses the word and sets a fault |
| Open drain | `SET LINE=0`, `SET LINE=z`, `OUT LINE=o` | `z` releases a `uio` pin; `o` pulls low for a 0 and releases for a 1. The board needs a pull-up. A `uo` pin cannot be released: it drives 1 |

The next file shows two threads and an open-drain line. Thread 0 pulls `LINE` low for each host word. Thread 1 toggles `LAMP` 20 cycles after every falling edge
on `LINE`, whoever caused it, and counts the edges in `M[1]`:

```asm
; share.asm
        .lane LINE L0
        .lane LAMP L1
        .thread 0
        CFG  OUT0, uio0
        LDW  A, 50
idle:   JMP  TXE, idle
        PULL                        ; the word is only a request
        NOW  8
        SET  LINE=0
        SET  LINE=z, +A             ; release: the pull-up makes it 1
        SET  +A                     ; keep it released for at least A cycles
        JMP  idle

        .thread 1
        CFG  IN0, uio0
        CFG  OUT1, uo2
        LDW  B, 20
        NOW  8
next:   WAIT LINE=0, edge           ; no limit: may last for ever
        SET  LAMP=t, +B
        ADDI r1, 1
        ST   r1, r0, 1              ; M[1]: number of falling edges
        ADV  8                      ; the next search begins 8 cycles later
        JMP  next
```

- Registers, lanes, `CFG`, queues and faults belong to one thread; lane names hold for the whole file. `M` is shared, so give each thread its own addresses.
- An output pin belongs to one thread; the assembler refuses a second one. Any number of threads may read a pin.
- Each thread starts at its own `entry` from the certificate. Two files in one chip need separate addresses (`.org`) and separate pins. They also need separate
  words of `M`, because all threads share it and the assembler does not check this. For example, `uart.asm` uses `M[0]` to `M[17]` and `spi.asm` `M[1]` to
  `M[4]`, so one of them must be changed before both run together.

The programs in [programs/](../../programs) go further: `uart.asm` passes bytes between threads through a ring in `M`, `spi.asm` uses `in` in tight loops,
`i2c.asm` uses open drain with limited waits. `onewire.asm`, `swd.asm` and `dali.asm` show how to build a result word without the data memory, at the price of a [limit](index.md#limits).

## 5. Certificate and errors

If a program is accepted, no timed instruction in it should ever be late, as long as it is loaded unchanged, except that the host may change `LDW` values inside their ranges before the thread starts. It must be started at its entry. The method behind this has a machine-checked proof, the assembler's code does not ([what is not checked](index.md#what-is-not-checked)). The certificate shows how close it is ([section 7.6](../../spec/isa.md#76-certificate)). From
`knock.cert.json`:

```json
{"line": 28, "address": 23, "instruction": "SET", "start_lag_max": -7, "spare_cycles": 5}
{"register": "B", "address": 8, "value": 40, "low": 32, "high": 1000, "least": 27}
```

- An **event** is one timed instruction. In the worst case the `SET` in line 28 starts 7 cycles before its deadline; 5 cycles are spare. Another ordinary
  instruction before it costs 4.
- A **patch** is an `LDW` that loads a step or has a range. `LDW B, 40 in 32..1000` loads 40, and the assembler checks the program for every value from 32 to 1000. The host
  may change only an `LDW` with `in`, only inside its range, and only before the thread starts: the low byte of the value goes into the low byte of the word at
  `address`, the high byte into the next word.
- `least` is the smallest value that would still be accepted, with all other ranges as they are. Try one `low` at a time. A step needs a known range: use `LDW`,
  or limit a measured value as in [section 7.3](../../spec/isa.md#73-the-lag-of-a-program).

An error names the line, the missing cycles and the path. Without the `ADV 8`, `share.asm` gives:

```text
share.asm:20: error: WAIT can start 1 cycles too late (lag 14, at most 13 is allowed); path over the lines 21 > 22 > 23 > 24 > 20
```

From the `SET` in line 21 to the `WAIT` in line 20 there is one instruction too many. Take an instruction out of the path, make the step larger, or put `ADV` or
`NOW` where the exact distance does not matter. `its lag has no upper bound` usually means that `NOW` is missing after the start or an idle loop. It also comes from a loop whose
only timed instructions are `WAIT`: there the steps and `ADV` of one round must add up to at least 4 cycles per instruction. `with B from 20 to 1000` means that the low end of a range is too small, `too early` that a step is too long.

With *n* ordinary instructions in between, a `SET` or `OUT` can come 4(*n* + 1) cycles after the last `SET` or `OUT`, and 4(*n* + 1) + 7 cycles after a `WAIT`
that itself started at most 5 cycles after the `D` it searches from. After such a `WAIT` the next `WAIT` may follow with at most one ordinary instruction
in between; with more, put 4(*n* + 1) - 8 cycles of `ADV` before it ([section 7.4](../../spec/isa.md#74-what-this-gives)). The fastest reaction is 11 cycles.

## 6. The model

The pins file has lines `CYCLE UI UIO`: the levels from this cycle on, `ui` and `uio` as two hexadecimal digits each. For `share.asm` put `0 ff ff` (pull-ups: a
released line is 1), `600 ff fe` (another device pulls `uio0` low) and `650 ff ff` in `scratch/share.pins`. Put `4 entry 1 0a` (thread 1 starts at address 10),
`10 run 3` (both threads), `100 tx 0 0000` and `900 dread 01` in `scratch/share.host`, each on its own line. Then `M[1]` is 0002: one edge comes from thread 0 and
one from the other device.

```bash
.venv/bin/python -m model --program scratch/share.hex --pins scratch/share.pins --host scratch/share.host --cycles 1000 --out scratch/share.trace
```

- A pin that the chip drives has the chip's level, whatever `UIO` says. Outputs on `uo` do not reach `ui` by themselves; a second thread can play a device on
  `uio` pins.
- Host actions are at least 2 cycles apart, and 40 after an access to a memory. The value of `--cycles` must be at least 40 larger than the cycle of such an access.
- An `I` record is one finished instruction: first and last slot, thread, address, word, register written, `D`, faults. Look there if a result is wrong. An
  instruction that still waits at the end has none.
- Late instructions and faults are results, not errors: the model still exits with 0. Read `STAT` at the end; bits 0 to 4 are late, illegal, `TX` was empty,
  `RX` was full, pin refused.
- All formats: [Trace](../../spec/architecture.md#trace). How a real host loads a program: [info.md](../info.md).

Before you trust a program, try answers that are early, late and missing, a full `RX`, two requests at once, and both ends of each `LDW` range. Real inputs are
not synchronous to the clock, so an edge may be seen one cycle later than it happened.

## Does another program change the UART echo?

Run these commands after setup.

```sh
./modus capabilities uart onewire
./modus campaign concurrency --seed 17
```

The [UART certificate](../../programs/uart.cert.json) assigns words 0–84 to threads 0 and 1.
The [1-Wire certificate](../../programs/onewire.cert.json) assigns words 85–179 to thread 2.
They fit without relocation. Their smallest timing margins are zero and two cycles respectively.
Zero means the instruction meets its deadline with no extra cycles to spare.

The [experiment](../../factory/capabilities.py) takes the eight input bytes and timing from the
[temperature exchange](../../test/scenarios/w13_onewire_beside_uart.yaml). It gives the same
stimulus to the [UART-only bench](../../test/scenarios/w12_uart_115200.yaml), then compares
every transition on the UART input and output after reset. The independent waveform checks
must accept both runs. In Icarus on the design at `ef97f1c`, all 42 input transitions and all
42 output transitions matched at the same cycles. This covers one stimulus on RTL. Physical
pad delays and other possible input sequences are outside this experiment.

To see a failure, run `./modus campaign calibration`. The
[planted timing fault](../../factory/fixtures/calibration.yaml) shifts an edge from cycle
1593 to 1594. The check reports the pin and the surrounding waveform. Calibration succeeds
only if the clean example passes and the altered one fails as expected.
