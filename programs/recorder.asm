; Recorder: writes down the cycle of every level change on two pins, uio[2] in thread 2 and uio[3] in thread 3.
;
; It only listens and claims no pin, so it can watch any input or uio pin, also one that another thread of this chip drives.
; Both threads read the same cycle counter T, so the times of the two pins can be compared directly. Data memory:
;   22 to 138 (thread 2), 139 to 255 (thread 3): the cycle in which the recording began, then one word for each change
; Words 0 to 21 stay free, because uart.asm keeps its bytes there. The host clears the memory before the start.
; Each word is T, 16 bits. The host reads the words and finds the difference between a word and the one before (modulo 65,536).
; The searches go for 1, 0, 1, 0, ... The difference says what happened:
;   STEP          the level was there already at the first look, so the change was STEP cycles after the last word or earlier
;   STEP + LIMIT  no change so far. This word is no change, and the next search is for the level that the pin has
;   else          the change came in exactly this cycle
; tools/recorder/decode.py turns the words into changes. Changes must be at least 17 cycles (283 ns) apart. Faster ones can be
; lost WITHOUT a warning. Why 17: the look after a word is STEP = 16 cycles later. If a pulse of 16 cycles begins in the very cycle
; in which a search runs out, its word is the same as without the pulse, and the pulse is over at the next look.
; A thread stops (HALT) when its half is full.
; A half is full after about 115 changes, or after about 60 ms in which its pin does not move, because each search that runs out
; takes a word as well and so does the one after it. test/more/test_recorder.py checks program and decoder together.
;
; r0: address, r1: time, r2: pairs left, A: STEP, B: LIMIT

        .equ STEP 16
        .equ LIMIT 65024
        .org 235
        .lane PIN L0

        .thread 2
        CFG  IN0, uio2
        LDI  r0, 22
        JMP  begin
        .thread 3
        CFG  IN0, uio3
        LDI  r0, 139
begin:  LDI  A, STEP
        LDW  B, LIMIT
        LDI  r2, 58
        NOW  8
        GET  r1, D
        ST   r1, r0, 0
look:   WAIT PIN=1, +A, to=B
        GET  r1, D
        ST   r1, r0, 1
        ADDI r0, 2
        WAIT PIN=0, +A, to=B
        GET  r1, D
        ST   r1, r0, 0
        DJNZ r2, look
        HALT
