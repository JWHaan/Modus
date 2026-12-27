; DALI control device: TX on uo[6], 0 pulls the bus low; RX on ui[7], the level of the bus.
;
; A word from the host is a forward frame, bit 15 first. Each one gives one result, as soon as it is known:
;   0x100 + byte   a complete answer
;   0x000          no answer until 26.6 Te after the end of the forward frame
;   0x200          something came, but it was no legal backward frame
; After an answer, legal or not, the bus must be high for 144,000 cycles before the result is given. The next forward frame
; begins at the earliest 844,000 cycles after the last edge of an answer, or 840,000 after the end of a frame without one.
;
; TE is half a bit. A 1 is low and then high. A level of an answer below SHORT is refused, below DOUBLE it is one half,
; below LONG two halves, else it is refused. While the program waits for an answer, a low below SHORT is only a pulse.
; Each search for an edge begins BLIND cycles after the last one, which gives the instructions between them their time.
;
; Only pin levels can be shifted into ISR. The 0 for the results 0x000 and 0x200 comes from two pins of the host link, which
; any thread may read: HCS_N and HSCK. One of them is always 0. The 1 comes from the bus at rest.
;
; r0: rounds or bits left, r1: last edge, r2: length of a level, r3, r4: limits, A: TE
; B: end of this step of the window, then SHORT, or 0 after a refusal, C: return address

        .equ TE 25000
        .equ SHORT 13000
        .equ DOUBLE 35000
        .equ LONG 64000
        .equ BLIND 120
        .org 85
        .lane BUS L0
        .lane HCS L1
        .lane HSCK L2

        .thread 2
        CFG  OUT0, uo6
        CFG  IN0, ui7
        CFG  IN1, ui4
        CFG  IN2, ui5
        CFG  OSR, 16, msb
        LDW  A, TE in TE/50..TE
idle:   JMP  TXE, idle
        PULL
        NOW  8
        SET  BUS=0                      ; start bit
        SET  BUS=1, +A
bit:    OUT  BUS=n, +A, peek
        OUT  BUS=d, +A
        JMP  OSN, bit
        SET  BUS=1, +A                  ; end of the frame

        LDW  C, 15000 in 300..15000
        LDI  r0, 12
        SET  +C
early:  SET  +A
        DJNZ r0, early                  ; 12.6 TE: the window begins at 13.2
        GET  B, D
        ADD  B, A
        LDI  r0, 14                     ; the window is searched in steps of TE
look:   ADV  80
        MOV  r4, B
        GET  r2, D
        SUB  r4, r2                     ; cycles left in this step
        SWAP r2, r4
        TSTI r2, 128
        JMP  Z, search
        LDI  r4, 0                      ; none, a pulse lasted longer
search: WAIT BUS=0, to=r4
        JMP  NTO, fell
        ADD  B, A
        DJNZ r0, look
        CFG  ISR, 16, msb               ; no answer
        JMP  P1, none                   ; HSCK is 0 while HCS_N is 1
        IN   HCS
        JMP  report
none:   IN   HSCK
report: PUSH
        LDI  r0, 7
        JMP  pause

fell:   JAL  C, change
        JMP  TO, refuse
        LDW  r4, SHORT in SHORT/50..SHORT
        LTU  r2, r4
        JMP  Z, look                    ; only a pulse
        LTU  r2, r3
        JMP  NZ, refuse
        MOV  B, r4
        CFG  ISR, 9, msb
        IN   BUS                        ; middle of the start bit: the 1 of 0x100
        LDI  r0, 8
next:   JAL  C, change
        JMP  TO, refuse
        JMP  NZ, middle                 ; two halves: the bit differs from the one before
        LTU  r2, B
        JMP  Z, refuse
        JAL  C, change                  ; one half: another one must follow
        JMP  TO, refuse
        JMP  NZ, refuse
        LTU  r2, B
        JMP  Z, refuse
middle: IN   BUS                        ; the level after the middle is the bit
        DJNZ r0, next
        JMP  LB, stop
        JAL  C, change                  ; the second half of a 0 is low
        JMP  TO, refuse
        JMP  NZ, refuse
        LTU  r2, B
        JMP  Z, refuse
stop:   JAL  C, change                  ; high for LONG, then for 2 x 40,000 more
        JMP  P0, rest
refuse: LDI  B, 0
        JMP  NTO, again
        JMP  P0, rest                   ; it has been high for LONG
again:  JAL  C, change
        JMP  refuse
rest:   LDI  r0, 2
quiet:  LDW  r4, 40000 in 800..40000
        ADV  88
        ADDI r4, -88
        WAIT BUS=0, to=r4
        NOP
        JMP  P0, still
        JMP  refuse
still:  DJNZ r0, quiet
        CMPI B, 0
        JMP  NZ, give
        CFG  ISR, 16, msb               ; 0x200: a 1 and nine 0
        IN   BUS
        LDI  r0, 9
        ADV  28
zeros:  ADV  28
        SET
        NOP                             ; the test and the `IN` see the same snapshot
        JMP  P1, clock
        IN   HCS
        JMP  taken
clock:  IN   HSCK
taken:  DJNZ r0, zeros
give:   PUSH
        LDI  r0, 28
pause:  SET  +A
        DJNZ r0, pause
        JMP  idle

change: GET  r1, D                      ; waits for the other level, at most LONG after the last edge
        ADV  BLIND
        LDW  r4, LONG in LONG/50..LONG
        ADDI r4, -BLIND
        JMP  P0, fall
        WAIT BUS=1, to=r4
        JMP  edge
fall:   WAIT BUS=0, to=r4
edge:   GET  r2, D
        SUB  r2, r1
        LDW  r3, DOUBLE in DOUBLE/50..DOUBLE
        LTU  r2, r3                     ; Z = 1: one half
        JR   C
