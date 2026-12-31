; The instruction after NOW 0 begins 4 cycles after D. With +B, D' is then 4 - B cycles old.
; WAIT: D' is 13 cycles old to 2 cycles ahead and the limit is 1 to 13 cycles after it, in all pairs, while ui2 changes every 9 cycles.
         .raw
         LDW  r3, 0x8A5A
         CFG  IN1, ui1
         NOW  8
         SET                      ; S[0] is 1 and S[1] is 0
         LDW  r2, 0xFFFF
         PUT  OSR, r3
         LDI  r5, 16
bit0:
         BIT
         JMP  LB, one0
         IN   L1
         JMP  next0
one0:
         IN   L0
next0:
         DJNZ r5, bit0
         PUSH
         XOR  r3, r2
         PUT  OSR, r3
         LDI  r5, 16
bit1:
         BIT
         JMP  LB, one1
         IN   L1
         JMP  next1
one1:
         IN   L0
next1:
         DJNZ r5, bit1
         PUSH
         XOR  r3, r2
         CFG  ISR, 16, auto
         PUT  OSR, r3
         LDI  r5, 16
bit2:
         BIT
         JMP  LB, one2
         IN   L1
         JMP  next2
one2:
         IN   L0
next2:
         DJNZ r5, bit2
         XOR  r3, r2
         PUT  OSR, r3
         LDI  r5, 16
bit3:
         BIT
         JMP  LB, one3
         IN   L1
         JMP  next3
one3:
         IN   L0
next3:
         DJNZ r5, bit3
         XOR  r3, r2
         CFG  ISR, 16
         GET  r4, ID
         CFG  IN0, ui2
         CFG  IN1, ui4            ; the pins of the host
         CFG  IN2, ui5
         CFG  IN3, ui6
         LDW  r6, 0xFFF7
         LDI  r7, 1
         LDI  r1, 208
grid:
         PUT  OSR, r4             ; so that other state is different each time
         NOW  0
         WAIT L0=1, edge, +B, to=C
         JMP  NTO, nt0
         ADDI r4, 16
nt0:
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         BIT
         IN   L0
         JMP  TO, to0
         ADDI r4, 1
to0:
         NOW  0
         WAIT L0=0, edge, +B
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         BIT
         IN   L0
         NOW  0
         WAIT L0=0, +B, to=C
         JMP  NTO, nt2
         ADDI r4, 16
nt2:
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         BIT
         IN   L0
         JMP  TO, to2
         ADDI r4, 3
to2:
         NOW  0
         WAIT L0=1, edge, +B, to=C
         JMP  NTO, nt3
         ADDI r4, 16
nt3:
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         BIT
         IN   L0
         JMP  TO, to3
         ADDI r4, 4
to3:
         NOW  0
         WAIT L0=1, +B
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         BIT
         IN   L0
         NOW  5
         SET  +C
         NOP
         NOP
         GET  r0, S               ; the levels 2 to 14 cycles after the begin of SET
         ADD  r4, r0
         CRC  r4, r3
         ADDI r6, 1
         CMPI r6, 7
         JMP  NZ, b
         LDW  r6, 0xFFF7
b:
         ADDI r7, 1
         CMPI r7, 14
         JMP  NZ, c
         LDI  r7, 1
c:
         DJNZ r1, grid
; SET 2 to 5 cycles before its deadline: just in time.
         NOW  6
         SET
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         NOW  7
         SET
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         NOW  8
         SET
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         NOW  9
         SET
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
; Limits of 65,536 - (2 to the power of 0 to 15) have not been reached. D' is 8 cycles old. The sum -8 + limit differs in one bit from that of a limit
; that ends in the oldest cycle that is looked at, or it is 1, 2 or 4 cycles older than that one.
         LDI  r2, 1
limit:
         XOR  r7, r7
         SUB  r7, r2
         NOW  0
         NOP
         WAIT L0=1, to=C
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         JMP  NTO, nt
         ADDI r4, 6
nt:
         SHL  r2, r2
         JMP  NZ, limit
; A limit in each register. The long ones pass through a 0 and a 1 of the bits 0 to 13.
         PUT  OSR, r4
         LDI  r5, 40
         LDI  r6, 50
         LDI  r7, 60
         LDI  r1, 70
         LDW  r2, 3413
         LDW  r3, 4778
         LDW  r4, 10240
         NOW  0
         WAIT L1=1, edge, to=r1
         WAIT L1=1, edge, to=r2
         WAIT L1=1, edge, to=r3
         WAIT L1=1, edge, to=r4
         WAIT L1=1, edge, to=r5
         WAIT L1=1, edge, to=r6
         WAIT L1=1, edge, to=r7
         GET  r0, D
         GET  r4, OSR
         LDW  r3, 0x8A5A
         ADD  r4, r0
         CRC  r4, r3
         PUSH                     ; the host sees a word in RX, looks at LATE, and sends a word
p0:
         JMP  TXE, p0
         PULL
; A deadline that is far ahead.
         GET  r2, OSR
         NOW  0
         GET  r0, D
         ADD  r0, r2
         PUT  D, r0
         GET  r5, ID
         CMPI r5, 2
         JMP  Z, wait
         SET
         JMP  far
wait:
         WAIT L0=1
far:
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         NOW  0                   ; when did it end?
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         PUSH                     ; the host sees a word in RX, looks at LATE, and sends a word
p1:
         JMP  TXE, p1
         PULL
; Too late by 1 to 4 cycles: SET, then WAIT.
         GET  r6, OSR
         NOW  0
         SET  +B
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         PUSH                     ; the host sees a word in RX, looks at LATE, and sends a word
p2:
         JMP  TXE, p2
         PULL
         GET  r6, OSR
         NOW  0
         WAIT L0=1, +B
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         PUSH                     ; the host sees a word in RX, looks at LATE, and sends a word
p3:
         JMP  TXE, p3
         PULL
; Far too late: 2 to the power of 4 to 14, and up to 3 cycles more.
         LDI  r2, 16
         CFG  IN1, ui0
         LDI  r7, 5
power:
         LDI  r1, 4
         XOR  r6, r6
         SUB  r6, r2
         ADDI r6, 3
more:
         NOW  0
         WAIT L1=1, +B            ; ui0 is 1 all the time, so D is 13 cycles before the WAIT began
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         NOW  0
         WAIT L1=0, +B, to=C      ; and here the limit counts from there
         GET  r0, D
         ADD  r4, r0
         CRC  r4, r3
         ADDI r6, -1
         DJNZ r1, more
         SHL  r2, r2
         LDW  r0, 0x8000
         CMP  r2, r0
         JMP  NZ, power
         GET  r0, ID
         ST   r4, r0, 16
         PUSH
         HALT
