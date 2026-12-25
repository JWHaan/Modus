; SPI controller, modes 0 to 3, full duplex, 8 bits, MSB first: CS, MOSI, MISO, SCK on uio[0..3].
;
; The host writes one to four words into TX, all within 768 cycles. 1000 cycles after the first one they go out in
; one frame. CS is then high for 200 cycles, and the words that came in go out in a second frame. What comes in
; during the second frame is not sent. The host writes the next words after the end of the second frame.
;
; There is one entry of thread 0 for each mode, in the order 0 to 3. H is half a clock period in cycles; the host may
; change it in the LDW. The words of a frame are in M[1..4], and each received word takes the place of the one sent.
;
; r0: words in a frame, r1: place in M, r2: next word, r3: words left, or return address, r4: scratch, B: frames left
; Two instructions, of which at most one is untimed, fit between two edges at H = 8. So the work for a word is
; spread over its bits. MISO is sampled in the cycle of the second edge of a bit; the `in` after it takes the level.

        .equ H 15
        .equ GAP 200
        .lane MOSI L0
        .lane MISO L1
        .lane SCK L2
        .lane CS L3

        .thread 0                       ; mode 0
        JAL  r3, setup
        NOW  8
        SET  CS=1, SCK=0, MOSI=0
idle0:  JAL  r3, fetch
frame0: LDI  r1, 0
        MOV  r3, r0
        LD   r2, r1, 1
        PUT  OSR, r2
        OUT  MOSI=d, CS=0               ; bit 7 of the first word, together with CS
        SET  SCK=1, +A
        JMP  next0
word0:  OUT  MOSI=d, SCK=0, +A, in      ; bit 7; the received word is complete
        GET  r4, ISR
        SET  SCK=1, +A
        ST   r4, r1, 0
next0:  OUT  MOSI=d, SCK=0, +A, in      ; bit 6
        ADDI r1, 1
        SET  SCK=1, +A
        LDI  r4, 5
bits0:  OUT  MOSI=d, SCK=0, +A, in      ; bits 5 to 1
        LD   r2, r1, 1
        SET  SCK=1, +A
        DJNZ r4, bits0
        OUT  MOSI=d, SCK=0, +A, in      ; bit 0
        PUT  OSR, r2
        SET  SCK=1, +A
        DJNZ r3, word0
        SET  SCK=0, +A, in
        GET  r4, ISR
        SET  CS=1, +A
        ST   r4, r1, 0
        ADV  GAP
        DJNZ B, frame0
        JMP  idle0

        .thread 0                       ; mode 1
        JAL  r3, setup
        NOW  8
        SET  CS=1, SCK=0, MOSI=0
idle1:  JAL  r3, fetch
frame1: LDI  r1, 0
        MOV  r3, r0
        LD   r2, r1, 1
        PUT  OSR, r2
        SET  CS=0
        OUT  MOSI=d, SCK=1, +A          ; bit 7 of the first word
        SET  SCK=0, +A
        JMP  next1
word1:  OUT  MOSI=d, SCK=1, +A, in      ; bit 7; the received word is complete
        GET  r4, ISR
        SET  SCK=0, +A
        ST   r4, r1, 0
next1:  OUT  MOSI=d, SCK=1, +A, in      ; bit 6
        ADDI r1, 1
        SET  SCK=0, +A
        LDI  r4, 5
bits1:  OUT  MOSI=d, SCK=1, +A, in      ; bits 5 to 1
        LD   r2, r1, 1
        SET  SCK=0, +A
        DJNZ r4, bits1
        OUT  MOSI=d, SCK=1, +A, in      ; bit 0
        PUT  OSR, r2
        SET  SCK=0, +A
        DJNZ r3, word1
        SET  CS=1, +A, in
        GET  r4, ISR
        ST   r4, r1, 0
        ADV  GAP
        DJNZ B, frame1
        JMP  idle1

        .thread 0                       ; mode 2
        JAL  r3, setup
        NOW  8
        SET  CS=1, SCK=1, MOSI=0
idle2:  JAL  r3, fetch
frame2: LDI  r1, 0
        MOV  r3, r0
        LD   r2, r1, 1
        PUT  OSR, r2
        OUT  MOSI=d, CS=0               ; bit 7 of the first word, together with CS
        SET  SCK=0, +A
        JMP  next2
word2:  OUT  MOSI=d, SCK=1, +A, in      ; bit 7; the received word is complete
        GET  r4, ISR
        SET  SCK=0, +A
        ST   r4, r1, 0
next2:  OUT  MOSI=d, SCK=1, +A, in      ; bit 6
        ADDI r1, 1
        SET  SCK=0, +A
        LDI  r4, 5
bits2:  OUT  MOSI=d, SCK=1, +A, in      ; bits 5 to 1
        LD   r2, r1, 1
        SET  SCK=0, +A
        DJNZ r4, bits2
        OUT  MOSI=d, SCK=1, +A, in      ; bit 0
        PUT  OSR, r2
        SET  SCK=0, +A
        DJNZ r3, word2
        SET  SCK=1, +A, in
        GET  r4, ISR
        SET  CS=1, +A
        ST   r4, r1, 0
        ADV  GAP
        DJNZ B, frame2
        JMP  idle2

        .thread 0                       ; mode 3
        JAL  r3, setup
        NOW  8
        SET  CS=1, SCK=1, MOSI=0
idle3:  JAL  r3, fetch
frame3: LDI  r1, 0
        MOV  r3, r0
        LD   r2, r1, 1
        PUT  OSR, r2
        SET  CS=0
        OUT  MOSI=d, SCK=0, +A          ; bit 7 of the first word
        SET  SCK=1, +A
        JMP  next3
word3:  OUT  MOSI=d, SCK=0, +A, in      ; bit 7; the received word is complete
        GET  r4, ISR
        SET  SCK=1, +A
        ST   r4, r1, 0
next3:  OUT  MOSI=d, SCK=0, +A, in      ; bit 6
        ADDI r1, 1
        SET  SCK=1, +A
        LDI  r4, 5
bits3:  OUT  MOSI=d, SCK=0, +A, in      ; bits 5 to 1
        LD   r2, r1, 1
        SET  SCK=1, +A
        DJNZ r4, bits3
        OUT  MOSI=d, SCK=0, +A, in      ; bit 0
        PUT  OSR, r2
        SET  SCK=1, +A
        DJNZ r3, word3
        SET  CS=1, +A, in
        GET  r4, ISR
        ST   r4, r1, 0
        ADV  GAP
        DJNZ B, frame3
        JMP  idle3

setup:  CFG  OUT0, uio1
        CFG  IN1, uio2
        CFG  OUT2, uio3
        CFG  OUT3, uio0
        CFG  OSR, 8, msb
        CFG  ISR, 8, msb
        CFG  INLANE, MISO
        LDW  A, H in 8..32000
        LDI  C, 32
        JR   r3

fetch:  JMP  TXE, fetch                 ; v: the slot that finds the first word
        NOW  764                        ; one slot later: D = v + 768, from when on all words are in TX
        LDI  r0, 0
        LDI  B, 2
        LDI  r4, 4
take:   SET  +C                         ; four rounds of 32 cycles, however many words there are
        JMP  TXE, none
        PULL
        GET  r2, OSR
        ADDI r0, 1
        ST   r2, r0, 0
none:   DJNZ r4, take
        ADV  1000-768-4*32              ; CS falls in v + 1000
        JR   r3
