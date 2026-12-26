# W12: what the scenarios expect of `programs/uart.asm`, `spi.asm` and `i2c.asm`

The requirement "What uart.asm and spi.asm receive, they send again" is the last sentence of `done_when` of W12 in `factory/packages.yaml`. `factory/CONTRACTS.md` has two narrower conditions for it, those of the tags `uart.rx`
and `spi.full_duplex` ("What a tag needs"), and it wants every idle time exactly. No document says when the programs send what they received. The points marked **(W12)** are therefore choices of this package, not of the
specification; Han signs them with the tests. The other points name their source. Times are cycles of `clk`, and an edge is in cycle *n* as in `spec/architecture.md` section 3.

## All three

- Built by `modus-asm build programs/X.asm -o programs/X.hex --cert programs/X.cert.json`, all three files committed (CONTRACTS.md, gate `programs`).
- The host changes a rate only through an `LDW ... in lo..hi` (`spec/isa.md` section 7.4), which it finds in `patches` of the certificate (section 7.6). It loads new values before the start (section 7.1).
- **(W12)** At most 96 words for `uart.asm` and `i2c.asm` and 192 for `spi.asm`, because the host starts at a fixed cycle.

## `uart.asm`

- 8N1. Receives on `ui[3]`, sends on `uo[4]` (architecture.md section 6). **(W12)** Assembled for 521 cycles per bit; the host may set any whole number from 60 to 521. Both ends are settings of V12 (architecture.md section 10.2).
- **(W12)** One entry per thread that it uses. Every `LDW ... in` holds k * BIT / 2, rounded down, with k from 1 to 24.
- **(W12)** The echo of a byte: its start bit falls exactly 12 bit times after the start edge of the received frame, or directly at the end of the stop bit of the echo before, if that is later.
- A pulse that is over before the middle of the start bit and a byte whose stop bit is 0 are dropped (isa.md section 8.1).
- **(W12)** At most 6 bytes wait for their echo, not counting the one that is being sent. If 6 wait in the middle of the last data bit of another byte, that byte is dropped without a sign to the host, and the 6 are still sent.
  The tests leave 40 cycles before and 80 after that point free of the start of an echo, because there the answer depends on the program.
- **(W12)** What the program does with the FIFOs is its own choice. The host writes no `TX` and reads no `RX`.

## `spi.asm`

- CS, MOSI, MISO, SCK on `uio[0..3]` (architecture.md section 6), 8 bits, MSB first. One file holds all modes with four `.thread 0` lines, and the host picks one with `ENTRY`, as isa.md section 8.2 proposes. **(W12)** This is required, and the lines are in the order of the modes 0 to 3.
- **(W12)** Assembled for H = 15 cycles in half a clock period; the host may set any whole number from 8 to 15. Both ends are settings of V12. Every `LDW ... in` holds k * H / 2, rounded down, with k from 1 to 24.
- **(W12)** Inside a frame, as in the listings of isa.md sections 8.2 and 8.3: H from CS to the first edge of SCK and from the last edge to CS; in modes 0 and 2 the first bit comes with CS.
- **(W12)** The host writes one to four words into `TX` while the program waits: three are the frame of V12 (architecture.md section 10.2), four are all that `TX` holds. If *v* is the first cycle in which
  the first word is in `TX` (always a slot of thread 0), the last one is there in *v* + 768 at the latest, CS falls in *v* + 1000 and all words go out in one frame, without a gap between them.
  CS stays high for exactly 200 cycles; then the words that came in during this frame go out in a second one, in the same order. What comes in during the second frame is not sent.
  The host writes nothing from *v* + 769 to the end of the second frame. The program then waits again.

## `i2c.asm`

- **(W12)** The program behaves as the one of isa.md section 8.4, seen from the host and from the pins: SCL `uio[2]`, SDA `uio[3]`, its words in `TX` and `RX`, dropping the rest of a refused transfer.
- When START comes follows from the addresses 0e to 10 of that listing. Let *s* be the first slot of thread 0 in which the waiting program finds the first word in `TX`. SDA falls in *s* + 12: `NOW 8` in slot *s* + 4 makes D = *s* + 12.
  The program looks only in its slots, every 4 cycles, and the host link can deliver a word in any cycle. If *v* is the first cycle in which the word is in `TX`, *s* is the first slot in or after *v*,
  so START comes 12 to 15 cycles after *v*: 12 only if *v* is itself a slot of thread 0. In all scenarios and tests of W12 it is one.
- **(W12)** Assembled for low 90, high 60, data offset 50. Every `LDW ... in` holds one of LOW - OFS = 40, HIGH / 2 = 30, OFS = 50, LOW = 90 or HIGH = 60. For the 100 kHz of V12 the host sets 250, 150, 50, 300 and 300 in this order.
- **(W12)** If the words of the next transfer are already in `TX`, START comes 78 to 300 cycles after STOP: at least the 1.3 us of fast mode, and the rest is the program's choice.
- If SCL stays low for 30,000 cycles after the program released it, the thread halts and leaves SCL released (isa.md section 8.4, `LIMIT`).

## `uart.asm` and `spi.asm` at the same time

- As they are, the two cannot run together: `uart.asm` uses the threads 0 and 1 and M[0..17], `spi.asm` thread 0 and M[1..4], and all threads share M. `w12_beside.py` moves `spi.asm` to thread 2, the words behind `uart.asm` and M[18..21] (it also reads M[22], without using it),
  without a change to its instructions or their spare cycles. Together they have 246 of 256 words.
- On the RTL and its netlist: `w12_uart_and_spi`, `w12_uart_while_spi_hangs`, `w12_spi_while_uart_gets_garbage`. In the model, for more rates, modes and kinds of stall: `test_concurrent_uart_spi.py`.
- The certificates say how many cycles each instruction has to spare, not when an edge comes. The expected cycles are those of the sections above, with tolerance 0.
- To write the files of the scenarios again after a change of `spi.asm`: `python test/programs/w12_beside.py MODUS_ASM`, with the path of the built assembler.
- The scenarios are tied to the two programs as they are on `main`: `uart.asm` with 85 words and the entries 0 and 45. If its length or an entry changes, change `@85` and the numbers behind `write 0x14`, `0x15` and `0x16` too.
- On the RTL, MOSI is judged only while CS is low. Between frames only the tests in the model look at it.

## What these tests do not cover

- `uart.asm`, a full queue at other rates than 521 cycles per bit, and in the RTL: `test_full_queue` runs in the model only.
- `uart.asm`, echoes that are less than 2 bit times apart: `test_short_pauses` runs them in the model at 8 rates, not at every rate, and not in the RTL. There, only
  `w12_uart_slow_sender.yaml` has such pauses, at 521 cycles per bit.
- Two programs at once: these are runs with chosen inputs. That a thread cannot disturb another is what P5 in `formal/twins.sv` is for. It leaves out threads that load from the data memory, as both programs do here.
