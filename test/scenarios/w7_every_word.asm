; Words that differ from another instruction in one fixed bit, in any order. In between the state is mixed into the registers.
         .raw
         GET  r7, ID
         LD   r0, r7, 0
         LD   r1, r7, 4
         LD   r2, r7, 8
         MOV  r3, r0
         ADD  r3, r1
         MOV  r4, r1
         XOR  r4, r2
         MOV  r5, r3
         SUB  r5, r2
         SWAP r6, r4
         PUT  OSR, r3
         .word 0x6080             ; MOV, OR with another bit 10
         .word 0x7a00             ; BIT, PULL with another bit 9
         .word 0x6360             ; AND, LTU with another bit 11
         .word 0x3adb             ; CFG, OUT with another bit 13
         .word 0x5a00             ; ADDI, BIT with another bit 13
         .word 0x63bc             ; AND, SHR with another bit 10
         GET  r7, ISR
         ADD  r0, r7
         CRC  r3, r0
         .word 0x39a0             ; CFG, WAIT with another bit 12
         .word 0x6300             ; AND, ADD with another bit 9
         .word 0x5800             ; ADDI, PULL with another bit 13
         .word 0x5b00             ; CMPI, IN with another bit 13
         .word 0x6250             ; SUB, AND with another bit 8
         .word 0x67b4             ; SHR, AND with another bit 10
         GET  r7, OSR
         ADD  r1, r7
         CRC  r4, r1
         .word 0x6488             ; OR, XOR with another bit 8
         .word 0x7680             ; PUT, SHL with another bit 12
         .word 0xd5a3             ; TSTI, CMPI with another bit 15
         .word 0x4810             ; LDI, CRC with another bit 13
         .word 0x6728             ; SHR, SHL with another bit 8
         .word 0xbb0d             ; NOW, CFG with another bit 15
         GET  r7, D
         ADD  r2, r7
         CRC  r5, r2
         .word 0xbdc6             ; NOW, ST with another bit 12
         .word 0x4510             ; LDIH, LDI with another bit 8
         .word 0x6578             ; XOR, SHR with another bit 9
         .word 0x55b9             ; CMPI, LDIH with another bit 12
         .word 0x67d8             ; SHR, XOR with another bit 9
         .word 0x7a00             ; BIT, CMP with another bit 12
         GET  r7, ISR
         ADD  r3, r7
         CRC  r6, r3
         .word 0x61cc             ; ADD, MOV with another bit 8
         .word 0xab37             ; ST, JMP with another bit 13
         .word 0x56e4             ; ADDI, CMPI with another bit 8
         .word 0x467c             ; LDI, SHL with another bit 13
         .word 0x7204             ; GET, SUB with another bit 12
         .word 0x6410             ; OR, MOV with another bit 10
         GET  r7, OSR
         ADD  r4, r7
         CRC  r0, r4
         .word 0x68d4             ; CRC, MOV with another bit 11
         .word 0x6860             ; CRC, SWAP with another bit 8
         .word 0x4774             ; LDIH, SHR with another bit 13
         .word 0x61a0             ; ADD, XOR with another bit 10
         .word 0xb39a             ; NOW, DJNZ with another bit 13
         .word 0x4cf9             ; LDI, ADDI with another bit 12
         GET  r7, D
         ADD  r5, r7
         CRC  r1, r5
         .word 0xbca5             ; NOW, JAL with another bit 13
         .word 0x7100             ; GET, PUSH with another bit 11
         .word 0xdb85             ; TSTI, JAL with another bit 14
         .word 0x6a00             ; CMP, BIT with another bit 12
         .word 0x7200             ; GET, BIT with another bit 11
         .word 0xc3b4             ; ADV, LDIH with another bit 15
         GET  r7, ISR
         ADD  r6, r7
         CRC  r2, r6
         .word 0x3800             ; CFG, PULL with another bit 14
         .word 0x6274             ; SUB, MOV with another bit 9
         .word 0x5c40             ; ADDI, JR with another bit 13
         .word 0xd78d             ; TSTI, ADV with another bit 12
         .word 0x657c             ; XOR, ADD with another bit 10
         .word 0x6928             ; SWAP, CRC with another bit 8
         GET  r7, OSR
         ADD  r0, r7
         CRC  r3, r0
         .word 0x6184             ; ADD, GET with another bit 12
         .word 0xc9f7             ; ADV, TSTI with another bit 12
         .word 0xdc27             ; ANDI, TSTI with another bit 8
         .word 0xb3e9             ; NOW, LD with another bit 12
         .word 0x4964             ; LDIH, SWAP with another bit 13
         .word 0x6668             ; SHL, SHR with another bit 8
         GET  r7, D
         ADD  r1, r7
         CRC  r4, r1
         .word 0x4a17             ; LDI, LDIH with another bit 8
         .word 0x3a00             ; CFG, BIT with another bit 14
         .word 0x44ac             ; LDI, OR with another bit 13
         .word 0x5d00             ; CMPI, HALT with another bit 13
         .word 0xc0bf             ; ADV, ANDI with another bit 12
         .word 0x60d0             ; MOV, SUB with another bit 9
         GET  r7, ISR
         ADD  r2, r7
         CRC  r5, r2
         .word 0x5685             ; ADDI, PUT with another bit 13
         .word 0x7400             ; PUT, OR with another bit 12
         .word 0x6ad8             ; CMP, CRC with another bit 9
         .word 0x6038             ; MOV, CRC with another bit 11
         .word 0x64c4             ; OR, SHL with another bit 9
         .word 0x7500             ; PUT, HALT with another bit 11
         GET  r7, OSR
         ADD  r3, r7
         CRC  r6, r3
         .word 0xac90             ; ST, WAIT with another bit 15
         .word 0x6908             ; SWAP, ADD with another bit 11
         .word 0x4118             ; LDIH, ADD with another bit 13
         .word 0xa416             ; LD, ST with another bit 11
         .word 0x6048             ; MOV, ADD with another bit 8
         .word 0x63c4             ; AND, SUB with another bit 8
         GET  r7, D
         ADD  r4, r7
         CRC  r0, r4
         .word 0x6bc0             ; LTU, SWAP with another bit 9
         .word 0x6b40             ; LTU, IN with another bit 12
         .word 0x3786             ; CFG, PUT with another bit 14
         .word 0x6a40             ; CMP, LTU with another bit 8
         .word 0x7003             ; GET, ADDI with another bit 13
         .word 0x6134             ; ADD, SWAP with another bit 11
         GET  r7, ISR
         ADD  r5, r7
         CRC  r1, r5
         .word 0x6264             ; SUB, SHL with another bit 10
         .word 0x419f             ; LDIH, CMPI with another bit 12
         .word 0x40dc             ; LDI, MOV with another bit 13
         .word 0x45c8             ; LDIH, XOR with another bit 13
         .word 0x7580             ; PUT, XOR with another bit 12
         .word 0x4368             ; LDIH, AND with another bit 13
         GET  r7, OSR
         ADD  r6, r7
         CRC  r2, r6
         .word 0xa137             ; LD, NOW with another bit 12
         .word 0x43e2             ; LDIH, SET with another bit 14
         .word 0x4b1c             ; LDIH, LTU with another bit 13
         .word 0x6274             ; SUB, CMP with another bit 11
         .word 0x4ae4             ; LDI, CMP with another bit 13
         .word 0x7b00             ; IN, PUSH with another bit 9
         GET  r7, D
         ADD  r0, r7
         CRC  r3, r0
         .word 0x7700             ; PUT, SHR with another bit 12
         .word 0x7b00             ; IN, GET with another bit 11
         .word 0x7000             ; GET, PUT with another bit 10
         .word 0x345b             ; CFG, NOW with another bit 15
         .word 0xd78a             ; TSTI, DJNZ with another bit 14
         .word 0xdc7d             ; ANDI, ADDI with another bit 15
         GET  r7, ISR
         ADD  r1, r7
         CRC  r4, r1
         .word 0xcb24             ; ADV, JMP with another bit 14
         .word 0x6a28             ; CMP, SUB with another bit 11
         .word 0x6bc8             ; LTU, CMP with another bit 8
         .word 0x6900             ; SWAP, PUSH with another bit 12
         .word 0x7580             ; PUT, GET with another bit 10
         .word 0x7300             ; GET, IN with another bit 11
         GET  r7, OSR
         ADD  r2, r7
         CRC  r5, r2
         .word 0x7a00             ; BIT, IN with another bit 8
         .word 0x41dc             ; LDIH, ADV with another bit 15
         .word 0x7480             ; PUT, JR with another bit 11
         .word 0x615c             ; ADD, AND with another bit 9
         .word 0x7300             ; GET, AND with another bit 12
         .word 0x6b50             ; LTU, AND with another bit 11
         GET  r7, D
         ADD  r3, r7
         CRC  r6, r3
         .word 0xd50b             ; TSTI, ANDI with another bit 8
         .word 0x6560             ; XOR, OR with another bit 8
         .word 0x5795             ; CMPI, ADDI with another bit 8
         .word 0x683c             ; CRC, CMP with another bit 9
         .word 0x5515             ; CMPI, TSTI with another bit 15
         .word 0x7b00             ; IN, BIT with another bit 8
         GET  r7, ISR
         ADD  r4, r7
         CRC  r0, r4
         .word 0x66bc             ; SHL, OR with another bit 9
         .word 0x7bc0             ; IN, LTU with another bit 12
         .word 0xab6f             ; ST, LD with another bit 11
         .word 0x5900             ; CMPI, PUSH with another bit 13
         .word 0x5183             ; CMPI, GET with another bit 13
         .word 0x6800             ; CRC, PULL with another bit 12
         GET  r7, OSR
         ADD  r5, r7
         CRC  r1, r5
         .word 0x561d             ; ADDI, LDI with another bit 12
         .word 0x6b64             ; LTU, LDIH with another bit 13
         .word 0x3900             ; CFG, PUSH with another bit 14
         .word 0x7000             ; GET, PULL with another bit 11
         .word 0x6914             ; SWAP, LTU with another bit 9
         .word 0x55e8             ; CMPI, OUT with another bit 14
         GET  r7, D
         ADD  r6, r7
         CRC  r2, r6
         .word 0x6484             ; OR, PUT with another bit 12
         .word 0x7780             ; PUT, CMPI with another bit 13
         .word 0x6a18             ; CMP, LDI with another bit 13
         .word 0x7103             ; GET, CFG with another bit 14
         .word 0x4228             ; LDI, SUB with another bit 13
         .word 0x6a80             ; CMP, WAIT with another bit 14
         GET  r7, ISR
         ADD  r0, r7
         CRC  r3, r0
         .word 0xcc97             ; ADV, LDI with another bit 15
         .word 0x6640             ; SHL, SUB with another bit 10
         .word 0x54b7             ; ADDI, ANDI with another bit 15
         .word 0x7184             ; GET, ADD with another bit 12
         .word 0x7000             ; GET, MOV with another bit 12
         XOR  r1, r0
         XOR  r2, r1
         XOR  r3, r2
         XOR  r4, r3
         XOR  r5, r4
         XOR  r6, r5
         GET  r7, ID
         ST   r6, r7, 12
         HALT
clear:
         LDI  r1, 255
more:
         ST   r1, r1, 0           ; no word of the data memory stays unknown
         DJNZ r1, more
         HALT
