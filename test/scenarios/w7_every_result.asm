; Every operation on many pairs of words. Each result goes into a sum that keeps every difference. All four threads run it, each with other words.
         .raw
         LDW  r6, 0x8A5A          ; with bit 15 a CRC step loses nothing
         GET  r4, ID
         LD   r1, r4, 16
         LD   r2, r4, 20
         LDI  r3, 1
         LDI  r5, 32
round:
         CMP  r1, r1
         MOV  r0, r1
         MOV  r0, r2
         JMP  Z, z0
         ADDI r7, 40
z0:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         ADD  r0, r2
         JMP  Z, z1
         ADDI r7, 41
z1:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         SUB  r0, r2
         JMP  Z, z2
         ADDI r7, 42
z2:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         AND  r0, r2
         JMP  Z, z3
         ADDI r7, 43
z3:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         OR   r0, r2
         JMP  Z, z4
         ADDI r7, 44
z4:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         XOR  r0, r2
         JMP  Z, z5
         ADDI r7, 45
z5:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         SHL  r0, r2
         JMP  Z, z6
         ADDI r7, 46
z6:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         SHR  r0, r2
         JMP  Z, z7
         ADDI r7, 47
z7:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         SWAP r0, r2
         JMP  Z, z8
         ADDI r7, 48
z8:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         CRC  r0, r2
         JMP  Z, z9
         ADDI r7, 49
z9:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         ADDI r0, 90
         JMP  Z, z10
         ADDI r7, 50
z10:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         ADDI r0, -91
         JMP  Z, z11
         ADDI r7, 51
z11:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         ANDI r0, 90
         JMP  Z, z12
         ADDI r7, 52
z12:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         ANDI r0, 165
         JMP  Z, z13
         ADDI r7, 53
z13:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         LDIH r0, 90
         JMP  Z, z14
         ADDI r7, 54
z14:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         LDIH r0, 165
         JMP  Z, z15
         ADDI r7, 55
z15:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         LDI  r0, 90
         JMP  Z, z16
         ADDI r7, 56
z16:
         ADD  r7, r0
         CRC  r7, r6
         CMP  r1, r1
         MOV  r0, r1
         LDI  r0, 165
         JMP  Z, z17
         ADDI r7, 57
z17:
         ADD  r7, r0
         CRC  r7, r6
         JAL  r0, even
even:
         ADD  r7, r0
         CRC  r7, r6
         JAL  r0, odd
odd:
         ADD  r7, r0
         CRC  r7, r6
         PUT  OSR, r1
         GET  r0, OSR
         ADD  r7, r0
         CRC  r7, r6
         BIT                      ; the last bit takes part in every CRC
         PUT  D, r2
         GET  r0, D
         ADD  r7, r0
         CRC  r7, r6
         MOV  r0, r1
         XOR  r0, r3               ; r1 with one bit changed
         CMP  r0, r1
         JMP  Z, t0
         ADDI r7, 1
t0:
         CMP  r1, r1
         JMP  NZ, t1
         ADDI r7, 3
t1:
         LTU  r0, r1
         JMP  Z, t2
         ADDI r7, 5
t2:
         LTU  r1, r2
         JMP  Z, t3
         ADDI r7, 7
t3:
         LTU  r2, r1
         JMP  Z, t4
         ADDI r7, 9
t4:
         LTU  r1, r1
         JMP  Z, t5
         ADDI r7, 11
t5:
         CMPI r1, 0x5A
         JMP  Z, t6
         ADDI r7, 13
t6:
         CMPI r3, 0x40
         JMP  Z, t7
         ADDI r7, 15
t7:
         TSTI r1, 0x18
         JMP  Z, t8
         ADDI r7, 17
t8:
         TSTI r3, 0xA5
         JMP  Z, t9
         ADDI r7, 19
t9:
         AND  r0, r3
         JMP  Z, t10
         ADDI r7, 21
t10:
         ADD  r0, r7
         MOV  r0, r3
         DJNZ r0, more
         ADDI r7, 99               ; only if r3 is 1
more:
         ADD  r1, r7              ; the next pair
         CRC  r2, r6
         XOR  r2, r1
         SHL  r3, r3
         JMP  NZ, next
         LDI  r3, 1
next:
         ST   r7, r4, 24
         DJNZ r5, round
         LD   r0, r4, 16         ; into every register
         ADD  r7, r0
         ST   r7, r4, 24
         LD   r1, r4, 16         ; into every register
         ADD  r7, r1
         ST   r7, r4, 24
         LD   r2, r4, 16         ; into every register
         ADD  r7, r2
         ST   r7, r4, 24
         LD   r3, r4, 16         ; into every register
         ADD  r7, r3
         ST   r7, r4, 24
         LD   r5, r4, 16         ; into every register
         ADD  r7, r5
         ST   r7, r4, 24
         LD   r6, r4, 16         ; into every register
         ADD  r7, r6
         ST   r7, r4, 24
         LDW  r6, 0x8A5A
         CRC  r7, r6
         ST   r7, r4, 24
         LD   r7, r4, 20
         ST   r7, r4, 28
         LD   r4, r4, 16
         GET  r0, ID
         ST   r4, r0, 12
         HALT
