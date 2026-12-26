# Modus instruction set

Made by W1 from the design that Han accepted on 23 December 2026 (draft 4). Gate G1 was accepted on 23 December 2026.
`spec/` decides; where it differs from `docs/ISA.md` or `docs/SPEC.md`, stop and ask.
[architecture.md](architecture.md) describes the chip around the instruction set. [isa.yaml](isa.yaml) is the source of all encodings; the table in section 3 repeats them for readers.

"Must" states a requirement. Every number is decimal unless it starts with `0x`. `x[7:0]` are the bits 7 to 0 of `x`.

## 1. The execution model in one page

- Four **threads**, numbered θ = 0 to 3, share one processor. Every instruction is one 16-bit word.
- **Cycle** *c* is the time from the *c*-th rising edge of `clk` after reset to the next one. Thread θ may only execute in cycles
  with *c* mod 4 = θ. These cycles are its **slots**. No thread can take or delay another thread's slot.
- Every instruction takes **exactly one slot** (4 cycles), taken branches included. There are no stalls and no branch penalty.
- Only three instructions can take longer: `SET`, `OUT` and `WAIT`. They wait for a point in time that the program itself names.
  They are called **timed instructions**.
- Each thread has a deadline register **D**. A program says "one bit later" by adding to D. The pin then changes in
  exactly cycle D, whatever the thread did before, provided that the instruction started in time.
- Before a program is loaded, the assembler proves that every timed instruction on every path starts in time (section 7).

```asm
bit:    OUT  TX=d, +A        ; D := D + A, then put the next data bit on the pin in exactly cycle D
        JMP  OSN, bit        ; loop while the shift register has bits left
```

The bit period is A cycles exactly. It does not depend on the number of instructions in the loop.

## 2. State of a thread

| Name | Bits | Meaning | Value when the thread starts |
|---|---|---|---|
| `PC` | 8 | Address of the instruction, counts modulo 256 | `ENTRY` of the thread (architecture.md section 7) |
| `r0` to `r7` | 8 x 16 | General registers. `r5`, `r6`, `r7` are also called `A`, `B`, `C`: the **step registers** | 0 |
| `D` | 16 | Deadline: the cycle number, modulo 65,536, of the last timed event | 0 |
| `OSR`, `ocnt` | 16 + 5 | Output shift register; number of bits already used, 0 to `othr` | 0; `othr` (empty) |
| `ISR`, `icnt` | 16 + 4 | Input shift register; number of bits collected, 0 to `ithr` - 1 | 0; 0 |
| `S` | 4 | **Snapshot**: the level of the four input lanes at an earlier event, see 4.3 | 0 |
| `LB` | 1 | Last bit that was shifted, in or out | 0 |
| `Z` | 1 | Result of the last test | 0 |
| `TO` | 1 | The last `WAIT` ended by its time limit | 0 |
| `LS0` to `LS3` | 4 x 2 | Last value given to each output lane: 0, 1 or z | 1 on `uo` pins, z on `uio` pins, set by `CFG OUTn` |
| Configuration | 50 | Section 5.4 | Lanes unmapped; input lanes on `ui[0]`; both thresholds 16, LSB first, no auto; `INLANE` 0 |
| Faults | 5 | `LATE`, `ILL`, `UNDER`, `OVER`, `PIN`. Sticky: only the host clears them, or a stop | 0 |

`TX` and `RX` are the two FIFOs of the thread, 4 words of 16 bits each. The host writes `TX` and reads `RX`.
All threads share the 256-word data memory `M`. `T` is the free-running cycle counter: `T = c mod 65536`.

## 3. Encodings

Bits are written from 15 to 0. A letter is a bit of an operand, highest first. Every word that matches no row is **illegal**.

| Instruction | Group | Encoding | Slots | Fields | Section |
|---|---|---|---|---|---|
| `SET` | pin_out | `0000 muss aabb ccdd` | 1 or more | m: toggle codes; u: `in`; ss: step; aa, bb, cc, dd: lanes 0 to 3 | 4.2 |
| `OUT` | pin_out | `0001 kuss aabb ccdd` | 1 or more | k: use the bit up; u: `in`; ss: step; aa, bb, cc, dd: lanes 0 to 3 | 4.2 |
| `WAIT` | edges | `0010 evss lltt t000` | 1 or more | e: edge; v: level; ss: step; ll: lane; ttt: limit register | 4.5 |
| `CFG` | data | `0011 rrrr iiii iiii` | 1 | rrrr: register; i: immediate | 5.4 |
| `LDI` | compute | `0100 ddd0 iiii iiii` | 1 | ddd: rd; i: immediate | 5.2 |
| `LDIH` | compute | `0100 ddd1 iiii iiii` | 1 | ddd: rd; i: immediate | 5.2 |
| `ADDI` | compute | `0101 ddd0 iiii iiii` | 1 | ddd: rd; i: immediate | 5.2 |
| `CMPI` | compute | `0101 ddd1 iiii iiii` | 1 | ddd: rd; i: immediate | 5.2 |
| `MOV` | compute | `0110 0000 ddds ss00` | 1 | ddd: rd; sss: rs | 5.2 |
| `ADD` | compute | `0110 0001 ddds ss00` | 1 | ddd: rd; sss: rs | 5.2 |
| `SUB` | compute | `0110 0010 ddds ss00` | 1 | ddd: rd; sss: rs | 5.2 |
| `AND` | compute | `0110 0011 ddds ss00` | 1 | ddd: rd; sss: rs | 5.2 |
| `OR` | compute | `0110 0100 ddds ss00` | 1 | ddd: rd; sss: rs | 5.2 |
| `XOR` | compute | `0110 0101 ddds ss00` | 1 | ddd: rd; sss: rs | 5.2 |
| `SHL` | compute | `0110 0110 ddds ss00` | 1 | ddd: rd; sss: rs | 5.2 |
| `SHR` | compute | `0110 0111 ddds ss00` | 1 | ddd: rd; sss: rs | 5.2 |
| `CRC` | compute | `0110 1000 ddds ss00` | 1 | ddd: rd; sss: rs | 5.2 |
| `SWAP` | compute | `0110 1001 ddds ss00` | 1 | ddd: rd; sss: rs | 5.2 |
| `CMP` | compute | `0110 1010 ddds ss00` | 1 | ddd: rd; sss: rs | 5.2 |
| `LTU` | compute | `0110 1011 ddds ss00` | 1 | ddd: rd; sss: rs | 5.2 |
| `GET` | data | `0111 00dd d000 0ppp` | 1 | ddd: rd; ppp: selector | 5.3 |
| `PUT` | data | `0111 01ss s000 0ppp` | 1 | sss: rs; ppp: selector | 5.3 |
| `PULL` | data | `0111 1000 0000 0000` | 1 | - | 5.3 |
| `PUSH` | data | `0111 1001 0000 0000` | 1 | - | 5.3 |
| `BIT` | shift | `0111 1010 0000 0000` | 1 | - | 5.3 |
| `IN` | pin_in | `0111 1011 ll00 0000` | 1 | ll: lane | 5.3 |
| `JR` | flow | `0111 1100 sss0 0000` | 1 | sss: rs | 5.3 |
| `HALT` | flow | `0111 1101 0000 0000` | 1 | - | 5.3 |
| `JMP` | flow | `1000 cccc aaaa aaaa` | 1 | cccc: condition; a: address | 5.3 |
| `DJNZ` | flow | `1001 0rrr aaaa aaaa` | 1 | rrr: register; a: address | 5.3 |
| `JAL` | flow | `1001 1rrr aaaa aaaa` | 1 | rrr: register; a: address | 5.3 |
| `LD` | data | `1010 0ddd ssso oooo` | 1 | ddd: rd; sss: rs; ooooo: offset | 5.3 |
| `ST` | data | `1010 1ddd ssso oooo` | 1 | ddd: rd; sss: rs; ooooo: offset | 5.3 |
| `NOW` | time | `1011 nnnn nnnn nnnn` | 1 | n: cycles | 5.1 |
| `ADV` | time | `1100 nnnn nnnn nnnn` | 1 | n: cycles | 5.1 |
| `ANDI` | compute | `1101 ddd0 iiii iiii` | 1 | ddd: rd; i: immediate | 5.2 |
| `TSTI` | compute | `1101 ddd1 iiii iiii` | 1 | ddd: rd; i: immediate | 5.2 |

37 instructions. The first digits `1110` and `1111` are free for later versions. One slot is 4 cycles, 66.7 ns at 60 MHz. Memory that was never written may hold anything. Some words that match a row are illegal as well: selectors of `GET` and `PUT` and `CFG` registers that section 5 does not name.

## 4. Timed instructions

### 4.1 Notation

An instruction **starts** in slot σ and **ends** in slot ε. The next instruction of the thread starts in slot ε + 4. For every
instruction except `SET`, `OUT` and `WAIT`, ε = σ. `d(D', c)` compares a deadline with a cycle *c*: it is the number from -32,768 to 32,767 that
equals D' - *c* modulo 65,536. Below, D' also stands for the cycle that is d(D', σ) after σ. Section 7 guarantees that this is the cycle that the program means.

The field `ss` selects the step: 0 none, 1 `+A`, 2 `+B`, 3 `+C`. All three timed instructions begin by computing

> D' = D + step (modulo 65,536)

### 4.2 `SET` and `OUT`: change pins in exactly cycle D

1. If the `in` flag is set: in slot σ, shift bit `S[INLANE]` into `ISR` (section 4.4).
2. ε is the first slot *c* ≥ σ with d(D', *c*) ≤ 5.
3. In slot ε: `OUT` takes its data bit (section 4.4). The new lane values are computed and stored in `LSn`.
4. If d(D', ε) ≥ 2, the pins of all lanes that the instruction names change together, and take their new value at the
   beginning of cycle D'. Otherwise the instruction is **late**: the pins change in cycle ε + 2 and `LATE` is set at the end of ε.
5. D := D', also when it was late. The rhythm of the program is not lost.

A pin changes in cycle *n* when its register takes the new value at the clock edge that begins cycle *n*. Lanes with the code
"keep" are not touched. The two-bit codes for each lane:

| Code | `SET`, m = 0 | `SET`, m = 1 | `OUT`, lanes 0 and 1 | `OUT`, lanes 2 and 3 |
|---|---|---|---|---|
| 00 | keep | keep | keep | keep |
| 01 | drive 0 | drive 0 | `d`: drive the data bit | drive 0 |
| 10 | drive 1 | drive 1 | `n`: drive the inverted data bit | drive 1 |
| 11 | `z`: release | `t`: toggle | `o`: data 0 drives 0, data 1 releases | `z`: release |

- Release means output enable off. On a `uo` pin, which has no output enable, release drives 1. In both cases `LSn` becomes z.
- Toggle turns `LSn` from 0 into 1 and from 1 into 0. A released lane stays released.
- With `k` = 1, `OUT` uses the bit up. With `k` = 0 (`peek`) the next instruction sees the same bit again.

### 4.3 Snapshot

Every timed instruction also takes a snapshot of all four input lanes. It holds the levels of the input pins in cycle D' (for
`WAIT`: in its result cycle; for a late `SET` or `OUT`: in cycle ε + 2). The level "in cycle *n*" is the one that the first
synchroniser register samples at the clock edge that ends cycle *n*.

The instruction that directly follows a timed instruction still sees the older snapshot. All later ones see the new one. Exactly:

> An instruction that starts in slot σ sees the snapshot of the last timed instruction of its thread with ε + 8 ≤ σ. If there is
> none, `S` = 0.

The lanes are the pins that were configured in slot ε. A `CFG INn` that follows does not change a snapshot already taken.

`S` is read by `IN`, by the `in` flag, by `GET rd, S` and by `JMP P0` to `JMP P3`, always in slot σ.

### 4.4 Shift registers

*Take a bit* (`OUT`, `BIT`), in slot ε:

1. If `ocnt = othr`, auto-pull is on and `TX` is not empty: `OSR` := first word of `TX`, which is removed; `ocnt` := 0.
2. If still `ocnt = othr`: the bit is 1 and `UNDER` is set.
3. Otherwise the bit is `OSR[ocnt]` (LSB first) or `OSR[othr - 1 - ocnt]` (MSB first). Unless it is a `peek`, `ocnt` := `ocnt` + 1.
4. `LB` := the bit.

*Shift a bit b in* (`IN`, `in` flag), in slot σ:

1. If `icnt` = 0: `ISR` := 0.
2. LSB first: `ISR[icnt]` := b. MSB first: `ISR` := {`ISR[14:0]`, b}. Then `icnt` := `icnt` + 1 and `LB` := b.
3. If `icnt = ithr`: `icnt` := 0, and with auto-push on, `ISR` is written to `RX`. If `RX` is full, the word is lost and `OVER` is set.

Words are therefore always right-aligned in both directions. If `OUT` has the `in` flag, `LB` ends as the bit that went out.

### 4.5 `WAIT`: find the cycle in which something happened

`WAIT lane=v` looks for the first cycle, from D' on, in which the input lane has level *v*. With `edge`, the lane must also have had the
other level in the cycle before. Let *lim* be the register `ttt`; `ttt` = 0 means no limit.

1. *t\** is the smaller of the two that exist: the first *t* ≥ D' that matches; and D' + *lim*. If they are equal, the limit wins.
2. ε is the first slot *c* ≥ σ with *c* ≥ *t\** + 2.
3. D := *t\**. `TO` := 1 if the limit decided, else 0.

If σ - D' > 13, the `WAIT` is **late**: `LATE` is set at the end of σ, and σ - 13 takes the place of D' in steps 1 to 3, also for the limit. The hardware
remembers no older cycles. The wait itself may last for ever. The limit is unsigned, 0 to 65,535 cycles.

The search includes cycle D' itself. To find the *next* edge of the same kind, start one cycle later (`ADV 1`) or wait for the other level in between.

D is now the cycle of the event itself, not the time at which the program noticed it. What follows is timed from the event.

## 5. All other instructions

All take one slot. `rd`, `rs` are registers; results are modulo 65,536. `Z` changes only where this section says so.

### 5.1 Time

| Instruction | Effect |
|---|---|
| `NOW n` | D := T + *n*, with T taken in slot σ. Starts a new time base after an open-ended wait |
| `ADV n` | D := D + *n*, without an event |

### 5.2 Compute

| Instruction | Effect | Z |
|---|---|---|
| `LDI rd, i` / `LDIH rd, i` | rd := i / rd[15:8] := i, the low half stays | - |
| `ADDI rd, i` | rd := rd + i, with i signed, -128 to 127 | result = 0 |
| `ANDI rd, i` | rd := rd and i; this clears rd[15:8] | result = 0 |
| `CMPI rd, i` / `TSTI rd, i` | No register changes | rd = i / (rd and i) = 0 |
| `MOV`, `SWAP rd, rs` | rd := rs / rd := {rs[7:0], rs[15:8]} | - |
| `ADD`, `SUB`, `AND`, `OR`, `XOR rd, rs` | rd := rd *op* rs | result = 0 |
| `SHL`, `SHR rd, rs` | rd := rs shifted by one bit, filled with 0 | result = 0 |
| `CMP`, `LTU rd, rs` | No register changes | rd = rs / rd < rs, unsigned |
| `CRC rd, rs` | rd := (rd >> 1) xor (rs if rd[0] xor LB = 1, else 0) | - |

`CRC` is one step of a cyclic code over the last shifted bit. `rs` holds the polynomial, bit-reversed. A code that is defined MSB
first uses the mirrored register. It serves any code of up to 16 bits.

### 5.3 Data and flow

| Instruction | Effect |
|---|---|
| `GET rd, x` | rd := x, zero-extended. x: 0 `D`, 1 `OSR`, 2 `ISR`, 3 `S`, 4 θ. Other x are illegal |
| `PUT x, rs` | x = 0: D := rs. x = 1: `OSR` := rs and `ocnt` := 0. Other x are illegal |
| `PULL` | `TX` not empty: `OSR` := its first word, `ocnt` := 0. Empty: `ocnt` := `othr`, `UNDER` is set |
| `PUSH` | `RX` not full: `ISR` is written to `RX`. Full: `OVER` is set. In both cases `icnt` := 0 |
| `LD rd, rs, o` / `ST rd, rs, o` | rd := M[(rs + o) mod 256] / M[(rs + o) mod 256] := rd. The next instruction sees the result |
| `BIT` | Takes a bit into `LB`, without a pin |
| `IN lane` | Shifts `S[lane]` in |
| `JMP cond, a` | PC := a if the condition holds |
| `DJNZ r, a` | r := r - 1; PC := a if r is not 0 now. `Z` stays |
| `JAL r, a` / `JR r` | r := (PC + 1) mod 256, PC := a / PC := r[7:0] |
| `HALT` | The thread stops. Its pins keep their state |

An illegal word sets `ILL` and halts the thread. Faults never change what other threads do.

| Code | Condition | True if | Code | Condition | True if |
|---|---|---|---|---|---|
| 0 | `AL` or left out | always | 8 | `RXF` | `RX` is full |
| 1, 2 | `Z`, `NZ` | Z = 1, Z = 0 | 9 | `OSN` | `ocnt` < `othr`: `OSR` has bits left |
| 3, 4 | `TO`, `NTO` | TO = 1, TO = 0 | 10 to 13 | `P0` to `P3` | `S[0]` to `S[3]` is 1 |
| 5, 6 | `LB`, `NLB` | LB = 1, LB = 0 | 14 | `TXN` | `TX` is not empty |
| 7 | `TXE` | `TX` is empty | 15 | `MORE` | `OSN` or `TXN` |

No FIFO instruction ever waits. A program waits for data with a loop: `idle: JMP TXE, idle`. Missing data can therefore cause a data
fault, `UNDER` or `OVER`, but never a timing fault.

### 5.4 Configuration

| Register | Name | Immediate |
|---|---|---|
| 0 to 3 | `OUT0` to `OUT3` | `[4]` map the lane; `[3:0]` pin: 0 to 7 are `uo[0..7]`, 8 to 15 are `uio[0..7]` |
| 4 to 7 | `IN0` to `IN3` | `[3:0]` pin: 0 to 7 are `ui[0..7]`, 8 to 15 are `uio[0..7]` |
| 8 | `OSR` | `[3:0]` threshold - 1; `[4]` MSB first; `[5]` auto-pull. Also empties: `ocnt` := `othr` |
| 9 | `ISR` | `[3:0]` threshold - 1; `[4]` MSB first; `[5]` auto-push. Also `icnt` := 0 |
| 10 | `INLANE` | `[1:0]` lane that the `in` flag uses |
| 11 to 15 | - | Illegal |

Unnamed bits must be written as 0 and are ignored. Mapping an output lane **claims** the pin for the thread. It does not change the
pin, and sets `LSn` to 1 (`uo`) or z (`uio`). If another thread owns the pin, or it is `uo[5]` (host link), nothing changes and `PIN` is set. A claim ends only when the
host stops the thread. With `[4]` = 0 the lane is unmapped: `LSn` and all claims stay, `[3:0]` is ignored and `PIN` is never set. If two lanes of a thread name the same pin in one instruction, the lower lane wins.

## 6. Assembly language

One statement per line; `;` starts a comment. All words of the language may be written in either case, and so may lane names. Labels and constants are case-sensitive.
A constant or lane name must be defined on an earlier line than its first use. A label may be used before it.
Labels, constants and lane names are three separate name spaces. A lane name holds for the whole file.

```ebnf
line      = { label ":" } , [ directive | instr ] , [ ";" , { any character } ] ;
directive = ".thread" num                    (* the next word is an entry of this thread *)
          | ".raw" | ".org" num                       (* address of the first word; at most once, before it *)
          | ".equ" name expr | ".lane" name lane | ".word" num ;
instr     = "SET" [ item { "," item } ] | "OUT" item { "," item }
          | "WAIT" lane "=" ( "0" | "1" ) { "," ( step | "edge" | "to=" reg ) }
          | "LDW" reg "," expr [ "in" expr ".." expr ]
          | "CFG" cfgreg "," cfgarg { "," cfgarg }
          | "JMP" [ cond "," ] label | ( "DJNZ" | "JAL" ) reg "," label
          | mnemonic [ operand { "," operand } ] ;
item      = lane "=" ( "0" | "1" | "z" | "t" | "d" | "n" | "o" ) | step | "in" | "peek" ;
step      = "+A" | "+B" | "+C" ;
operand   = reg | expr | lane | "D" | "OSR" | "ISR" | "S" | "ID" ;
cfgreg    = "OUT0" .. "OUT3" | "IN0" .. "IN3" | "OSR" | "ISR" | "INLANE" ;
cfgarg    = "ui0" .. "ui7" | "uo0" .. "uo7" | "uio0" .. "uio7" | "off" | expr | "msb" | "auto" | lane ;
lane      = "L0" .. "L3" | name ;            reg = "r0" .. "r7" | "A" | "B" | "C" ;
name, label = letter or "_" , { letter | digit | "_" } ;
num       = digits | "0x" hex digits ;       expr = integer expression of num, names, + - * / % ( ) ;  (* / rounds down *)
```

- `.org n` places the file at address n; without it, n = 0. Two files with different addresses can be in the chip together. The first address plus the number of words must be at most 256.
- `.thread n` may occur several times. Each one is a possible entry of thread n and is analysed on its own; the host chooses one with `ENTRY`. A file with neither `.thread` nor `.raw` is refused.
- `.raw` turns the analysis off: the words are encoded, and `threads` in the certificate is empty, which certifies nothing. `.thread` and `.org` are not allowed with it. It serves the disassembler and tests that need bad programs. A loader for real use must refuse it.
- `NOP` is `MOV r0, r0` (`0x6000`). `SET +A` without lanes is a timed event that only takes a snapshot.
- `LDW r, x` is `LDI r, x % 256` and `LDIH r, x / 256`, two words. With `in lo..hi` the host may later write another value from this range into the two words. The
  assembler proves the program for the whole range. x itself must be in it.
- `CFG OUT0, uo4`, `CFG OUT0, off`, `CFG IN1, ui3`, `CFG OSR, 8, msb, auto` and `CFG INLANE, name` write the registers of section 5.4. The number is the threshold.
- **The assembler must refuse**, with the line number: any value out of range; an unknown or repeated name; more than 256 words; `z` and `t` in one `SET`; an item that the
  lane cannot do (`d`, `n`, `o` in `SET` or on lanes 2 and 3, `t` or a constant on lanes 0 and 1 of `OUT`); `peek` in `SET`; two steps; a lane that is given twice; `to=r0`;
  two different threads that claim the same pin; and everything that section 7 refuses.
- **In a file with `.thread`, no word may map an output lane to `uo5`**, the pin of the host link. The assembler must refuse the file and name the line of that word. This holds for every `CFG OUTn, uo5` and for a `.word` with
  the same meaning (a `CFG` of register 0 to 3 with `[4]` = 1 and `[3:0]` = 5, whatever its unnamed bits are), also if no entry can reach the word. In a `.raw` file both are allowed.
- The output is a text file with one word of four hex digits per line, for `$readmemh`, and the certificate of section 7.6.
- **If a program is refused**, for a reason of this section or of section 7, the assembler must write no hex file, and must delete the file that is at the path of the hex file from an earlier build. Otherwise somebody could load the old
  program by mistake. It must never delete the source file, even if both paths are the same. An older certificate may stay: its `hex_sha256` belongs to the deleted file.
  A source that cannot be read and an output file that cannot be written are errors, but outside this rule: what then happens to an older hex file is not specified.
- The disassembler writes `.raw` first, because a hex file has no entries, and a jump that leaves the file as `.word`. Assembling the disassembly must give the same words. A legal word that no statement produces, such as `SET` with m = 1 and no toggle, is written as `.word`.

## 7. Timing analysis: how the assembler proves a program

### 7.1 What a certificate promises

> **Guarantee.** If the assembler accepts a program, no `SET`, `OUT` or `WAIT` of it is ever late, and every pin change happens in exactly the
> cycle that its deadline names. This holds for all input levels, all data, all host traffic on the FIFOs and any programs in the other threads.

It has four premises, which the loader must ensure: the program memory holds the certified words and they do not change while the thread runs, apart from `LDW` ranges set before the start; the
thread starts at its certified entry; the host does not stop it; and the thread got its pins (`PIN` = 0).

The guarantee rests on lemmas 1 and 2 about the hardware, which are properties P1 to P4 in architecture.md section 10, and on lemma 3 about the program. It covers
the pin registers. Delay in pads and wires comes on top, and so does the synchroniser's uncertainty for inputs that are not
synchronous to `clk`: an outside edge may be seen one cycle later.

### 7.2 Two lemmas about the hardware

**Lemma 1 (outputs).** A `SET` or `OUT` that starts in slot σ is on time if and only if σ ≤ D' - 2. If it is on time, then
D' - 5 ≤ ε ≤ D' - 2 and the pins change in cycle D'.

*Proof.* The four cycles D' - 5 to D' - 2 are consecutive, so exactly one of them, *s*, is a slot of the thread. If σ ≤ D' - 2, then σ ≤ *s*,
because the next slot after *s* is at least D' - 1. The instruction ends in the first slot that is ≥ σ and ≥ D' - 5, which is *s*. So 2 ≤ D' - ε ≤ 5, and
step 4 of section 4.2 changes the pins in cycle D'. If σ > D' - 2, then ε = σ and D' - ε < 2, which is late by definition. ∎

**Lemma 2 (inputs).** A `WAIT` that starts in slot σ ≤ D' + 13 finds the exact *t\** of section 4.5. If it ends, then
2 ≤ ε - *t\** ≤ max(σ - D', 5).

*Proof.* In slot *c* the hardware sees the levels of cycles *c* - 13 to *c* - 2, and one more for `edge`. The first look covers all cycles from D' to
σ - 2, since D' ≥ σ - 13. Each later look covers the four cycles since the look before. So no cycle from D' on is missed, and ε is the
first slot that is ≥ σ and ≥ *t\** + 2. If σ ≥ *t\** + 2, then ε = σ and ε - *t\** ≤ σ - D', because *t\** ≥ D'. Otherwise ε is the first slot from
*t\** + 2 on, so ε - *t\** ≤ 5. ∎

### 7.3 The lag of a program

The **lag** after an instruction is λ = ε - D: how far the thread is behind its deadline. Negative values are time in hand. For each
instruction the assembler computes an upper bound H and a lower bound L of the lag over all paths that reach it. Let `h` and `l` be the
bounds after the instruction before. Let [*a*, *b*] be the range of the step register that is used, or [0, 0] without a step.

| Instruction | Must hold | H after | L after |
|---|---|---|---|
| `SET`, `OUT` | h + 4 - *a* ≤ -2 and l + 4 - *b* ≥ -32,767 | -2 | -5 |
| `WAIT` | h + 4 - *a* ≤ 13 and l + 4 - *b* ≥ -32,767 | max(h + 4 - *a*, 5) | 2 |
| `NOW n` | - | -*n* | -*n* |
| `ADV n` | - | h + 4 - *n* | l + 4 - *n* |
| `PUT D, rs` | - | +∞ | -∞ |
| Every other | - | h + 4 | l + 4 |

At the entry of the thread, H = +∞ and L = -∞: a program must use `NOW` before its first timed instruction.

**Where execution can go.** The successors of an instruction are:

| Instruction | Successors |
|---|---|
| `JMP` without a condition, `JAL` | The target |
| `JMP` with a condition, `DJNZ` | The target and the next address, always both |
| `JR r` | Exactly the return addresses that r can hold there. If any path brings another value, the program is refused |
| `HALT`, illegal words | None |
| Every other | The next address |

The next address after 255 is 0. Every successor of an instruction that the analysis reaches must be the address of a word of the same file, otherwise the program is refused: the memory behind it may still hold an older program.
To know what r can hold at a `JR`, the assembler keeps for each register the set of `JAL` instructions that may have written it last. Every other write makes the register unknown to `JR`.

**Known register values.** The step ranges come from a range [lo, hi] that the assembler keeps for each register. It is [0, 0] at the start, because registers start at 0.

| Instruction | New range of rd |
|---|---|
| `LDI rd, i` | [i, i] |
| `LDIH rd, i` | 256i + the low byte: [lo mod 256, hi mod 256] if lo and hi have the same high byte, else [0, 255] |
| `LDW rd, x in lo..hi` | [lo, hi] after its second word. Without `in`: [x, x] |
| `ANDI rd, i` | [0, min(i, hi)] |
| `ADDI rd, i` | [lo + i, hi + i] if this stays within 0 to 65,535, else unknown |
| `MOV rd, rs`, `SHR rd, rs` | The range of rs; its half, rounded down |
| Every other instruction that writes rd | Unknown: [0, 65,535] |

`MOV r, r`, and so `NOP`, changes neither the range nor the return addresses of r.

The second word of an `LDW` may be reached only from its first word. If any other instruction that the analysis reaches has it as a successor, the program is refused, because the low byte would then be an old one.

An unknown step fails the conditions. A program can still use a measured time as a step if it limits it first. With the time of the first edge in r1, by `GET r1, D` and then `ADV 8` so that the next `WAIT` starts in time, these instructions after the second edge give the exact distance if it is 40 to 295 cycles:
`GET A, D` / `SUB A, r1` / `ADDI A, -40` / `ANDI A, 255` / `ADDI A, 40`. The range of A is then [40, 295] in every case. For other distances the bit time is wrong, but no event is late.

**Where paths meet**, H takes the maximum, L the minimum, a range the smallest range that holds both, and a set of return addresses the union. The rules are repeated until
nothing changes. This happens in **rounds**, so that every assembler gets the same result: round *k* + 1 computes the output of every visited instruction from the input values after round *k*, and
then joins all outputs into the inputs of the successors at once. In a program of N words, the rounds are counted, and the count starts again at 0 after every round that
reaches an instruction for the first time or changes a set of return addresses. From a count of 3N + 21 on, each single value that still changes is widened: H becomes +∞, L becomes -∞, the range of that one register becomes
unknown. All values that no longer change stay as they are. The first values that reach an instruction are not a change. The count can start again
only finitely often and each value can be widened only once, so this always ends. An infinite bound fails every "must hold".

**Lemma 3.** If every "must hold" is true, no timed instruction is ever late.

*Proof.* By induction over the instructions that a thread executes, with this claim after each one: L ≤ λ ≤ H, every register is in its range, a `JR` goes to one of its successors, and the next
instruction is one that the analysis has visited. At the entry it is trivial. The rows for ranges and return addresses follow from the definitions in section 5. An instruction starts
at σ = ε + 4 of the one before, so σ - D ≤ h + 4 and σ - D' ≤ h + 4 - *a*. For `SET` and `OUT` the condition gives σ ≤ D' - 2; lemma 1 then gives on time and -5 ≤ λ ≤ -2.
For `WAIT` the condition gives σ ≤ D' + 13, and lemma 2 gives 2 ≤ λ ≤ max(h + 4 - *a*, 5). The other rows follow from their definitions. The conditions keep D' at
most 32,767 cycles ahead of σ and at most 13 behind it, so d(D', c) is the true difference in σ and in every later slot in which it is used: a `WAIT` stops using it once D' has passed (architecture.md section 5.3). Taking the maximum and minimum where paths meet keeps the claim on every path. ∎

**No loop with a `SET` or `OUT` in it needs a bound on its number of rounds.** Each on-time `SET` or `OUT` brings the lag back to at most -2, so one round proves all rounds.
A `WAIT` alone does not bring the lag back, because the event may already lie in the past. A loop whose only events are `WAIT` and that contains no `NOW` is accepted only if the steps and `ADV` of one
round add up to at least 4 cycles per instruction, and each `WAIT` in it must still meet its own condition. That sum is also the fastest signal that the loop can follow. A loop without any event needs `NOW` after it, unless its `ADV` add up to at least 4 cycles per instruction.

### 7.4 What this gives

**Theorem (exact spacing).** Between two on-time `SET` or `OUT` on a path without `WAIT`, `NOW` and `PUT D`, the pin changes are exactly
the sum of the steps and `ADV` values apart. The period of a loop is the sum of the steps in one round. *Proof.* Only these terms change D, and by lemma 1 each change happens in cycle D. ∎

**Rule of thumb.** With *n* ordinary instructions between two events:

| From | To | Least number of cycles between the events |
|---|---|---|
| `SET` or `OUT` | `SET` or `OUT` | 4(*n* + 1) |
| `WAIT` | `SET` or `OUT` | 4(*n* + 1) + 7, so 11 cycles or 183 ns for the fastest reaction |
| `SET` or `OUT` | `WAIT` | 0 if *n* ≤ 2, else 4(*n* + 1) - 15 |
| `WAIT` | `WAIT` | 0 if *n* ≤ 1, else 4(*n* + 1) - 8 |

Both rows that begin with `WAIT` apply if that `WAIT` itself started at most 5 cycles after its D'. Otherwise its lag at the start, minus 5, comes on top.

**Least steps.** H never grows when a step gets larger. So each `LDW` into A, B or C has a least value: the smallest *v* such that the program is accepted for every single value from *v* up to
the assembled one in this `LDW`, while all other `LDW` keep their whole ranges. The assembler prints it as information. **It holds for one `LDW` at a time.** Lowering two together to their least values can fail. What a host may
change is only the range of an `LDW ... in`, because all these ranges are proved together.

*Example.* The bit loop of the SPI program is `OUT +A` / `SET +A` / `JMP`. After `SET`, H = -2. After `JMP`, H = 2. The `OUT` needs 2 + 4 - A ≤ -2, so
A ≥ 8. The bit time is 2A ≥ 16 cycles: 3.75 MHz at most with this loop.

### 7.5 Limits of the analysis

It is safe, but not complete: it may refuse a program that would never be late. In the trials of architecture.md section 11 most refused programs were really late; the others were not examined one by one. Three cases matter in practice. `PUT D` always ends the time base, so an output cannot be
timed from a computed absolute deadline; use a step register instead. And the two sides of a `JMP` are always both possible, even if the condition can never hold. And a register that counts up slowly inside a loop and is limited by `ANDI` may be widened to unknown before the limit is
reached. Loading it with its highest value before the loop avoids this.

### 7.6 Certificate

If a condition fails, the assembler must write no hex file, and must name the line, the path and the number of missing cycles. Otherwise it writes JSON with exactly these keys. Numbers are integers; every address is an address in the program memory, `base` included.

```json
{
  "format": 1,
  "source_sha256": "64 hex digits", "hex_sha256": "64 hex digits",
  "clock_hz": 60000000, "base": 0, "words": 40,
  "threads": [
    {
      "thread": 0, "entry": 0,
      "pins": ["uo4"],
      "events": [{"line": 9, "address": 5, "instruction": "SET", "start_lag_max": -4, "spare_cycles": 2}],
      "patches": [{"register": "A", "address": 2, "value": 521, "low": 8, "high": 32000, "least": 8}]
    }
  ]
}
```

`start_lag_max` is h + 4 - *a*, and `spare_cycles` is -2 (for `WAIT`: 13) minus this number. `threads` has one object for each `.thread` line, in the order of the file. `patches` has one entry for each `LDW` that
this entry can reach and that has `in` or loads A, B or C; `address` is the first of its two words, and without `in`, `low` and `high` equal `value`. For registers other than A, B and C, `least` is `null`; for these three it is computed for
this entry alone. `register` is `r0` to `r4`, `A`, `B` or `C`, however the source names it. `pins` lists the output pins that a reachable `CFG OUTn` claims, each once, in the order `uo0` to `uo7`, `uio0` to `uio7`. Input pins are not listed. The example shows one entry and one event; the real file lists all. A loader
that puts several files into the chip must check that their addresses and pins do not overlap. Jump targets are absolute, so a file is certified for the addresses that it was assembled for.

## 8. Reference programs

They show that the instruction set is sufficient. The packages W11 to W13 write and judge the real ones. Lanes are named in each program.

The first two columns are the address and the word. The least steps come from the rules of section 7. How these programs were tried: architecture.md section 11.

### 8.1 UART, 8N1, both directions (40 words)

115,200 baud: BIT = 521 cycles, 0.03 % off. Thread 0 sends, thread 1 receives. Certified from BIT = 8 for sending and BIT = 40 for receiving (1.5 Mbaud).
A byte whose stop bit is 0 is dropped, and so is a pulse on the idle line that is over before the middle of the start bit. The host gets no sign of either.
A frame that begins less than one bit time after the beginning of such a pulse may be received wrongly. After a stop bit of 0 the next frame is right only if the line
is high for at least 3 cycles before it. In a stream without gaps, wrong bytes follow until the line is idle.

```text
         .equ BIT 521
         .lane TX L0
         .lane RX L1
         .thread 0                        ; sends what the host puts into TX
00 3014          CFG  OUT0, uo4
01 3827          CFG  OSR, 8, auto
02 4a09          LDW  A, BIT in 8..32000
03 4b02
04 b008          NOW  8
05 0080          SET  TX=1                ; idle level
06 8706  idle:   JMP  TXE, idle
07 b008          NOW  8
08 0040          SET  TX=0                ; start bit
09 1940  send:   OUT  TX=d, +A
0a 8909          JMP  OSN, send
0b 0180          SET  TX=1, +A            ; stop bit
0c 870f          JMP  TXE, last
0d 0140          SET  TX=0, +A            ; next start bit, exactly one stop bit later
0e 8009          JMP  send
0f 0100  last:   SET  +A                  ; end of the stop bit
10 8006          JMP  idle
         .thread 1                        ; receives, the host reads RX
11 3503          CFG  IN1, ui3
12 3907          CFG  ISR, 8
13 3a01          CFG  INLANE, RX
14 4a09          LDW  A, BIT in 40..32000
15 4b02
16 4c04          LDW  B, BIT/2 in 20..16000
17 4d01
18 b008  sync:   NOW  8
19 2440          WAIT RX=1                ; line idle
1a 2040          WAIT RX=0                ; start edge: D is its cycle
1b 0200  start:  SET  +B                  ; middle of the start bit
1c 4008          LDI  r0, 8
1d 8b18          JMP  P1, sync            ; no start bit, only a short pulse
1e 0100          SET  +A                  ; middle of data bit 0
1f 6000          NOP                      ; its snapshot is visible from the next instruction on
20 0500  bit:    SET  +A, in              ; take the bit before, look at the next
21 9020          DJNZ r0, bit
22 8b24          JMP  P1, next            ; the stop bit is 1
23 8018          JMP  sync                ; framing error: wait for a high level
24 7900  next:   PUSH
25 c008          ADV  8
26 2040          WAIT RX=0                ; the search begins 8 cycles after the middle of the stop bit
27 801b          JMP  start
```

### 8.2 SPI controller, modes 0 and 2, full duplex (23 words)

Shown for mode 0. For mode 2, exchange 0 and 1 in every `SCK=`. H is half a clock period, certified from H = 8 (3.75 MHz). Unrolled code without the
`NOP` and the `JMP`, and with each `in` one event later, reaches H = 4 (7.5 MHz). Words follow each other without a gap as long as `TX` has data. One file can hold all four modes (92 words) with four `.thread 0` lines; the host picks one with `ENTRY`.

```text
         .equ H 15
         .lane MOSI L0
         .lane MISO L1
         .lane SCK L2
         .lane CS L3
         .thread 0
00 3019          CFG  OUT0, uio1
01 350a          CFG  IN1, uio2
02 321b          CFG  OUT2, uio3
03 3318          CFG  OUT3, uio0
04 3837          CFG  OSR, 8, msb, auto
05 3937          CFG  ISR, 8, msb, auto
06 3a01          CFG  INLANE, MISO
07 4a0f          LDW  A, H in 8..32000
08 4b00
09 b008          NOW  8
0a 0046          SET  CS=1, SCK=0, MOSI=0
0b 870b  idle:   JMP  TXE, idle
0c b008          NOW  8
0d 1841          OUT  MOSI=d, CS=0        ; first bit together with CS
0e 0108          SET  SCK=1, +A
0f 6000          NOP
10 1d44  bit:    OUT  MOSI=d, SCK=0, +A, in
11 0108          SET  SCK=1, +A           ; the target's bit is sampled here
12 8f10          JMP  MORE, bit
13 0504          SET  SCK=0, +A, in
14 0102          SET  CS=1, +A
15 0100          SET  +A
16 800b          JMP  idle
```

### 8.3 SPI controller, modes 1 and 3, full duplex (23 words)

Shown for mode 1. For mode 3, exchange 0 and 1 in every `SCK=`. H is half a clock period, certified from H = 8 (3.75 MHz). Unrolled code without the
`NOP` and the `JMP`, and with each `in` one event later, reaches H = 4 (7.5 MHz). Words follow each other without a gap as long as `TX` has data. One file can hold all four modes (92 words) with four `.thread 0` lines; the host picks one with `ENTRY`.

```text
         .equ H 15
         .lane MOSI L0
         .lane MISO L1
         .lane SCK L2
         .lane CS L3
         .thread 0
00 3019          CFG  OUT0, uio1
01 350a          CFG  IN1, uio2
02 321b          CFG  OUT2, uio3
03 3318          CFG  OUT3, uio0
04 3837          CFG  OSR, 8, msb, auto
05 3937          CFG  ISR, 8, msb, auto
06 3a01          CFG  INLANE, MISO
07 4a0f          LDW  A, H in 8..32000
08 4b00
09 b008          NOW  8
0a 0046          SET  CS=1, SCK=0, MOSI=0
0b 870b  idle:   JMP  TXE, idle
0c b008          NOW  8
0d 0001          SET  CS=0
0e 1948          OUT  MOSI=d, SCK=1, +A
0f 0104          SET  SCK=0, +A           ; the target's bit is sampled here
10 6000          NOP
11 1d48  bit:    OUT  MOSI=d, SCK=1, +A, in
12 0104          SET  SCK=0, +A
13 8f11          JMP  MORE, bit
14 0502          SET  CS=1, +A, in
15 0100          SET  +A
16 800b          JMP  idle
```

### 8.4 I2C controller with ACK, NACK and clock stretching (72 words)

400 kHz: SCL low for 90 cycles, high for 60, SDA changes 50 cycles after SCL falls. Certified from OFS = 48, LOW - OFS = 16 and HIGH = 30. The time limit for
stretching is 30,000 cycles (0.5 ms). Pins are only ever pulled low or released.
If the host is late with the next word, SCL stays low until it comes.

```text
         ; Controller. A word from the host: [8:0] nine bits on SDA, bit 8 first (a 1 releases the line);
         ; [9] a repeated START follows; [10] a STOP follows; [11] the target must acknowledge.
         ; The nine bits seen on SDA go back to the host.
         ; After a refused word with [11] the program sends STOP. If that word does not have [10] itself, all
         ; following words up to and including the next one with [10] are dropped. The host must still send
         ; them. Nothing comes back for them.
         .equ OFS 50
         .equ LOW 90
         .equ HIGH 60
         .equ LIMIT 30000
         .lane SDA L0
         .lane SCL L2
         .thread 0
00 301b          CFG  OUT0, uio3
01 340b          CFG  IN0, uio3
02 321a          CFG  OUT2, uio2
03 360a          CFG  IN2, uio2
04 3838          CFG  OSR, 9, msb, auto
05 3938          CFG  ISR, 9, msb, auto
06 4a28          LDW  A, LOW-OFS in 16..32000
07 4b00
08 4c1e          LDW  B, HIGH/2 in 15..32000
09 4d00
0a 4e32          LDW  C, OFS in 48..32000
0b 4f00
0c 4830          LDW  r4, LIMIT
0d 4975
0e 870e  idle:   JMP  TXE, idle
0f b008          NOW  8
10 0040          SET  SDA=0               ; START
11 0200  held:   SET  +B
12 0204          SET  SCL=0, +B
13 1bc0  bit:    OUT  SDA=o, +C           ; 0 pulls low, 1 releases
14 7101          GET  r2, OSR
15 6948          SWAP r2, r2
16 d506          TSTI r2, 6               ; Z = nothing special follows
17 010c          SET  SCL=z, +A
18 24a0          WAIT SCL=1, to=r4        ; a target may stretch: D is the cycle in which SCL rose
19 8347          JMP  TO, stuck
1a 0200          SET  +B                  ; middle of the high time: SDA is looked at here
1b 0204          SET  SCL=0, +B
1c 7b00          IN   SDA
1d 8913          JMP  OSN, bit
1e 8525          JMP  LB, nack
1f 8229  acked:  JMP  NZ, ends
20 8e13          JMP  TXN, bit
21 8721  hold:   JMP  TXE, hold           ; SCL stays low until the host sends more
22 b008          NOW  8
23 0000          SET
24 8013          JMP  bit
25 d508  nack:   TSTI r2, 8
26 8236          JMP  NZ, stop            ; refused: STOP, then drop the rest of the transfer
27 d506          TSTI r2, 6
28 801f          JMP  acked
29 d504  ends:   TSTI r2, 4
2a 8236          JMP  NZ, stop
2b 8e2f          JMP  TXN, again
2c 872c  wait:   JMP  TXE, wait           ; SCL stays low until the host sends the next address
2d b008          NOW  8
2e 0000          SET
2f 03c0  again:  SET  SDA=z, +C
30 010c          SET  SCL=z, +A
31 24a0          WAIT SCL=1, to=r4
32 8347          JMP  TO, stuck
33 0200          SET  +B
34 0240          SET  SDA=0, +B           ; repeated START
35 8011          JMP  held
36 0340  stop:   SET  SDA=0, +C
37 010c          SET  SCL=z, +A
38 24a0          WAIT SCL=1, to=r4
39 8347          JMP  TO, stuck
3a 0200          SET  +B
3b 02c0          SET  SDA=z, +B           ; STOP
3c 0100          SET  +A
3d 0300          SET  +C                  ; bus free time
3e d504  flush:  TSTI r2, 4
3f 8245          JMP  NZ, clear
40 8740  drop:   JMP  TXE, drop
41 7800          PULL
42 7101          GET  r2, OSR
43 6948          SWAP r2, r2
44 803e          JMP  flush
45 3838  clear:  CFG  OSR, 9, msb, auto   ; forget the word that was dropped last
46 800e          JMP  idle
47 7d00  stuck:  HALT
```

### 8.5 Low-speed USB, sending (25 words)

1.5 Mbit/s: BIT = 40 cycles, exact. Certified from BIT = 20. D+ is on `uio[4]` and D- on `uio[5]`; the choice belongs to the program. A bit with the value 0 exchanges the levels of the two lines, a 1 keeps them, and after six ones a 0 is
stuffed in, also directly before the end of the packet. Every pin change is a multiple of BIT cycles after the first one.

The host computes the identifier and the check bytes. The packet ends when `TX` is empty at the end of a byte, so the host has two limits:

- **The next byte in time.** Let *p* be the slot of the `BIT` that takes a byte out of `TX`. The byte after it must be in `TX` from cycle *p* + 8 BIT - 4 on at the latest, which is *p* + 316 at BIT = 40. Proof: let *e* be the slot ε of the last event
  before this byte. In all three ways through the loop (`LDI` or `DJNZ`, `JMP MORE`, `BIT`) *p* = *e* + 12. Without stuffed bits the eighth event after *e* has its ε in *e* + 8 BIT, because its deadline is 8 BIT later and 8 BIT is a multiple of 4. The `JMP MORE` that decides is 8 cycles after
  that, in *e* + 8 BIT + 8 = *p* + 8 BIT - 4. Each stuffed bit in the byte only adds time. The first byte of a packet has 8 cycles more: it is taken 4 cycles after the ε of the `SET` at address 08, whose deadline is 4 cycles after its ε, so the decision is in *p* + 8 BIT + 4.
  A byte that comes later sets no fault: the packet ends early, and the byte begins a new packet. `TX` holds 4 words, so the host can write ahead; on average it must deliver a byte every 8 bit times (320 cycles).
- **The next packet not too early.** Its first byte must not be written before the last bit of this packet is out: at least 11 bit times (440 cycles) after `STAT` shows an empty `TX`. (The last byte can take 10 bit times, two of them stuffed, and the program looks at `TX` up to 2 slots after its last event.)

This program only sends. It does not look at the bus before it drives the lines, and it cannot receive.

```text
         ; Sends packets on two data lines. The host puts the bytes of a packet into TX, one byte per
         ; word: first 0x80 (the sync pattern), then the identifier, data and check bytes. The program
         ; adds the stuffed bits and the end of the packet.
         .equ BIT 40
         .lane DP L0
         .lane DM L1
         .thread 0
00 301c          CFG  OUT0, uio4
01 311d          CFG  OUT1, uio5
02 3827          CFG  OSR, 8, auto
03 4a28          LDW  A, BIT in 20..32000
04 4b00
05 8705  idle:   JMP  TXE, idle
06 4006          LDI  r0, 6                ; ones that may still follow before a 0 must be stuffed
07 b008          NOW  8
08 0060          SET  DP=0, DM=1           ; drive the idle level J, which the resistors held until now
09 7a00  bit:    BIT                       ; the next data bit goes to LB
0a 850f          JMP  LB, one
0b 09f0          SET  DP=t, DM=t, +A       ; a 0 exchanges the levels of the two lines
0c 4006          LDI  r0, 6
0d 8f09          JMP  MORE, bit
0e 8014          JMP  eop
0f 0100  one:    SET  +A                   ; a 1 keeps them: an event without a pin change
10 9013          DJNZ r0, more
11 09f0          SET  DP=t, DM=t, +A       ; the stuffed 0 after six ones, also at the end of the packet
12 4006          LDI  r0, 6
13 8f09  more:   JMP  MORE, bit
14 0150  eop:    SET  DP=0, DM=0, +A       ; end of packet: both lines 0 for two bits
15 0100          SET  +A
16 0160          SET  DP=0, DM=1, +A       ; J for one bit
17 01f0          SET  DP=z, DM=z, +A       ; release both lines together
18 8005          JMP  idle
```

Slots for each data bit: a 0 takes `BIT`, `JMP`, `SET`, `LDI`, `JMP`; a 1 takes `BIT`, `JMP`, `SET`, `DJNZ`, `JMP`; both are 5. A stuffed bit has a bit time of its own and takes `SET`, `LDI`. The longest way from one event to the next has 4 ordinary instructions, hence the 20 cycles.
