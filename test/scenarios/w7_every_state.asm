; All kinds of instructions in a random order, in a loop, in all four threads. r7 collects what they compute, and the host reads it.
; Stub k claims uio(2k) and uio(2k+1). A thread sees its own pins, one of its neighbour and HMOSI. It looks at S first: 0 after a stop.
         .raw
stub0:   GET  r1, S
         ADD  r7, r1
         CFG  OUT0, uio0
         CFG  OUT1, uio1
         CFG  OUT2, uio1
         CFG  OUT3, uio0
         CFG  IN0, uio0
         CFG  IN1, uio1
         CFG  IN2, uio2
         CFG  IN3, ui6
         CFG  ISR, 16, auto
         CFG  OSR, 16, msb, auto
         JAL  r4, loop
stub1:   GET  r1, S
         ADD  r7, r1
         CFG  OUT0, uio2
         CFG  OUT1, uio3
         CFG  OUT2, uio3
         CFG  OUT3, uio2
         CFG  IN0, uio2
         CFG  IN1, uio3
         CFG  IN2, uio4
         CFG  IN3, ui6
         CFG  ISR, 16, msb, auto
         CFG  OSR, 16, auto
         JAL  r4, loop
stub2:   GET  r1, S
         ADD  r7, r1
         CFG  OUT0, uio4
         CFG  OUT1, uio5
         CFG  OUT2, uio5
         CFG  OUT3, uio4
         CFG  IN0, uio4
         CFG  IN1, uio5
         CFG  IN2, uio6
         CFG  IN3, ui6
         CFG  ISR, 7, auto
         CFG  OSR, 9, auto
         JAL  r4, loop
stub3:   GET  r1, S
         ADD  r7, r1
         CFG  OUT0, uio6
         CFG  OUT1, uio7
         CFG  OUT2, uio7
         CFG  OUT3, uio6
         CFG  IN0, uio6
         CFG  IN1, uio7
         CFG  IN2, uio0
         CFG  IN3, ui6
         CFG  ISR, 12, msb, auto
         CFG  OSR, 14, msb, auto
         JAL  r4, loop
loop:
         TSTI r7, 56
         JMP  NZ, s20
         PUT  OSR, r1
s20:
         TSTI r7, 224
         JMP  NZ, s19
         PULL
s19:
         JAL  r6, sub
         ADD  r7, r6
         AND  r5, r4
         ADD  r7, r5
         LD   r4, r2, 30
         ADD  r7, r4
         GET  r4, D
         ADD  r7, r4
         LDI  A, 23
         LDI  B, 10
         NOW  7
         WAIT L0=1, edge, to=B
         LDI  A, 19
         LDI  B, 11
         NOW  14
         SET L0=t, L3=0, +B
         GET  r3, ISR
         ADD  r7, r3
         GET  r1, OSR
         ADD  r7, r1
         LDI  A, 17
         LDI  B, 16
         NOW  14
         SET L1=1, L2=t, +A
         BIT
         TSTI r7, 224
         JMP  NZ, s18
         PUSH
s18:
         TSTI r7, 4
         MOV  r1, r3
         SWAP r2, r1
         CRC  r3, r2
         GET  r0, ID
         LDI  r0, 0
         JMP  Z, s0
         ADDI r7, 66
s0:
         LTU  r5, r6
         ST   r4, r2, 19
         ANDI r4, 90
         NOW  12
         OUT L0=d, in
         NOW  18
         SET
         JMP  P0, s10
         ADDI r7, 123
s10:
         CRC  r6, r5
         ADD  r7, r6
         IN   L1
         CFG  INLANE, L2
         LTU  r0, r5
         JMP  P3, s13
         ADDI r7, 92
s13:
         MOV  r4, r7
         ANDI r4, 3
         DJNZ r4, s21
         ADDI r7, 63
s21:
         ADDI r3, -44
         JMP  RXF, s7
         ADDI r7, 126
s7:
         NOW  13
         SET L0=1, L1=z, L3=0, in
         LD   r3, r5, 14
         ADD  r7, r3
         OR   r2, r3
         ADD  r7, r2
         NOW  12
         OUT L1=d, in
         NOW  18
         SET
         JMP  P1, s11
         ADDI r7, 97
s11:
         ST   r5, r5, 10
         BIT
         PUT  D, r7
         ADV  3776
         GET  r0, D
         ADD  r7, r0
         SHL  r4, r2
         ADD  r7, r4
         NOW  13
         OUT L1=n, L2=0, in
         LDI  A, 4
         LDI  B, 12
         NOW  6
         WAIT L3=0, edge, to=B, +A
         CMPI r1, 118
         JMP  TXN, s14
         ADDI r7, 95
s14:
         ST   r4, r5, 13
         TSTI r7, 48
         JMP  NZ, s8
         CFG  OSR, 16, msb, auto
s8:
         JMP  OSN, s9
         ADDI r7, 21
s9:
         LDI  A, 7
         LDI  B, 11
         NOW  19
         OUT L0=o, L1=d, peek, +B
         LD   r6, r5, 26
         ADD  r7, r6
         GET  r2, S
         ADD  r7, r2
         GET  r1, OSR
         ADD  r7, r1
         JMP  P2, s12
         ADDI r7, 52
s12:
         LDI  B, 19
         NOW  12
         OUT L0=d
         NOW  18
         WAIT L0=1, to=B
         JMP  TO, s2
         ADDI r7, 102
s2:
         SUB  r0, r1
         ADD  r7, r0
         TSTI r7, 48
         JMP  NZ, s15
         CFG  OSR, 11, auto
s15:
         JMP  MORE, s16
         ADDI r7, 84
s16:
         BIT
         JMP  LB, s4
         ADDI r7, 76
s4:
         TSTI r7, 32
         JMP  NZ, s1
         ADDI r7, 47
s1:
         SHR  r3, r6
         ADD  r7, r3
         CFG  INLANE, L3
         LDI  A, 12
         LDI  B, 31
         NOW  11
         WAIT L1=0, edge, to=B, +A
         TSTI r7, 112
         JMP  NZ, s17
         CFG  ISR, 13
s17:
         GET  r2, S
         ADD  r7, r2
         BIT
         JMP  NLB, s5
         ADDI r7, 46
s5:
         NOW  9
         SET L1=t, L3=t
         LDI  A, 7
         LDI  B, 14
         NOW  7
         SET L0=0, L1=t, L2=1, in, +A
         CMP  r7, r4
         TSTI r0, 90
         IN   L3
         LDI  A, 8
         LDI  B, 9
         NOW  8
         WAIT L2=1, edge, to=B
         GET  r3, ISR
         ADD  r7, r3
         IN   L2
         ADD  r6, r0
         ADD  r7, r6
         JMP  TXE, s6
         ADDI r7, 47
s6:
         LDI  B, 34
         NOW  12
         OUT L1=d
         NOW  18
         WAIT L1=1, to=B
         JMP  NTO, s3
         ADDI r7, 102
s3:
         LDIH r2, 88
         GET  r4, D
         ADD  r7, r4
         IN   L0
         SUB  r2, r2
         ADD  r7, r2
         XOR  r4, r0
         ADD  r7, r4
         GET  r0, ID
         LD   r1, r0, 16          ; what the loop left before, also from another life of this thread
         ADD  r7, r1
         LDW  r1, 0x8A5A          ; with bit 15 a CRC step loses nothing
         CRC  r7, r1
         ST   r7, r0, 16
         JMP  loop
sub:     ADDI r7, 99
         JR   r6
clear:   LDI  r1, 255             ; at first the host lets one thread clear the data memory, of which nobody knows what is in it
word:    ST   r0, r1, 0
         DJNZ r1, word
         ST   r0, r0, 0
         HALT
