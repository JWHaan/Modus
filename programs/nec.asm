; NEC infrared receiver: the output of the receiver module on ui[2], 0 in a burst.
;
; It takes no words from the host. What it reports:
;   1, then two words   a frame: byte 0 + 256 x byte 1, byte 2 + 256 x byte 3; bytes 2 and 3 are each other's inverse
;   2                   a repeat code
;   3, then two words   the same as 1, but bytes 2 and 3 are not each other's inverse
;   4                   a leader burst and then a wrong length, once for each leader
;
; Limits in cycles:
;   leader burst   at least 8 UNIT = 432,000; a shorter burst is ignored
;   leader space   2 to 4 UNIT = 108,000 to 216,000: repeat code; 4 to 6 UNIT, up to 324,000: frame
;   burst          SHORT to SHORT + BURST = 20,250 to 52,500
;   space          SHORT to SHORT + UNIT = 74,250: 0; up to SHORT + 2 UNIT = 128,250: 1
; A burst that is too long may be the leader of the next frame: SHORT + BURST count as its first UNIT.
; A search for an edge begins BLIND cycles late, which gives the instructions before it their time. Its limit is shorter by
; the same number, so the limits above are exact.
;
; Only pin levels can be shifted into ISR. The snapshot at the end of a space limit is the data bit itself. For the results
; `put` takes the 0 and 1 from this pin and from two pins of the host link, which any thread may read: HCS_N and HSCK. HSCK
; is 0 while HCS_N is 1, so there is always a 0, and a 1 at the latest when HSCK rises.
;
; r0: units, bursts or bits left, r1, r2, r3: limits, r4: first word, A: result, B: second word, C: return address

        .equ UNIT 54000
        .equ SHORT 20250
        .equ BURST 32250
        .equ BLIND 60
        .org 85
        .lane IR L0
        .lane HCS L1
        .lane HSCK L2

        .thread 2
        CFG  IN0, ui2
        CFG  IN1, ui4
        CFG  IN2, ui5
        LDW  r1, SHORT in SHORT/50..SHORT
        ADDI r1, -BLIND
        LDW  r2, BURST in BURST/50..BURST
        LDW  r3, UNIT in UNIT/50..UNIT
        ADDI r3, -BLIND

find:   NOW  8
        WAIT IR=0
        LDI  r0, 8
lead:   ADV  BLIND
        WAIT IR=1, to=r3
        JMP  NTO, find                  ; no leader
        DJNZ r0, lead
        ADV  BLIND
        WAIT IR=1
        CFG  ISR, 16
        LDI  r0, 6
space:  ADV  BLIND
        WAIT IR=0, to=r3
        JMP  NTO, fell
        DJNZ r0, space
        JMP  bad
fell:   ADDI r0, -1                     ; 5, 4: too short, 3, 2: repeat code, 1, 0: frame
        TSTI r0, 4
        JMP  NZ, bad
        TSTI r0, 2
        LDI  A, 2
        LDI  r0, 1                      ; bursts that follow
        JMP  NZ, burst
        LDI  A, 1
        LDI  r0, 33

burst:  ADV  BLIND
        WAIT IR=1, to=r1
        JMP  NTO, bad
        WAIT IR=1, to=r2
        JMP  TO, long
        DJNZ r0, gap
        JMP  done
gap:    ADV  BLIND
        WAIT IR=0, to=r1
        JMP  NTO, bad
        ADV  BLIND
        WAIT IR=0, to=r3
        NOP
        IN   IR                         ; 0: the space is over, 1: it is a long one
        JMP  NLB, got
        ADV  BLIND
        WAIT IR=0, to=r3
        JMP  TO, bad
got:    CMPI r0, 17
        JMP  NZ, burst
        GET  r4, ISR                    ; 16 bits are complete
        JMP  burst

done:   TSTI A, 2
        JMP  NZ, give
        GET  B, ISR
        SWAP C, B
        XOR  C, B
        ADDI C, 1                       ; Z = 1: all bits differ
        JMP  Z, frame
        LDI  A, 3
frame:  LDI  r0, 3
        JAL  C, put
        MOV  A, r4
        LDI  r0, 16
        JAL  C, put
        MOV  A, B
        LDI  r0, 16
        JAL  C, put
        JMP  find

bad:    LDI  A, 4
give:   LDI  r0, 3
        JAL  C, put
        JMP  find
long:   LDI  A, 4
        LDI  r0, 3
        JAL  C, put
        LDI  r0, 7
        NOW  8
        JMP  lead

put:    CFG  ISR, 16                    ; pushes the lowest r0 bits of A
level:  NOW  8
        SET
        TSTI A, 1
        JMP  Z, zero
        JMP  P0, ir
        JMP  P1, cs
        JMP  P2, sck
        ; All low. Sampling every 32 cycles can miss every high of a 16- or 32-cycle host clock.
        ; Watch each cycle instead. If the transfer ends or pauses, retry all pins after r1 cycles.
        NOW  8
        WAIT HSCK=1, to=r1
        JMP  TO, level
        JMP  sck
zero:   JMP  P0, zero1
ir:     IN   IR
        JMP  taken
zero1:  JMP  P1, zero2
cs:     IN   HCS
        JMP  taken
zero2:  JMP  P2, level
sck:    IN   HSCK
taken:  SHR  A, A
        DJNZ r0, level
        PUSH
        JR   C
