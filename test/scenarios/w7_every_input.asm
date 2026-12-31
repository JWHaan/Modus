; 16 times other pins on the four input lanes: lane n is on pin (k + 5n) mod 16 in round k. All four threads run all of it.
; For each lane and level v the first WAIT finds an edge, live. The second one looks at the up to 13 cycles after it, in which nothing happens, and must wait for the next
; edge, in cycle t. The next two find that one again when it is 6 to 9 and 10 to 13 cycles old, the second one after four cycles without v. SET looks at all lanes in
; t + 64, where the square waves have their next edge of this kind. The WAIT after it starts there.
         .raw
         LDW  A, 65532            ; -4; also the mask of the CRC steps that mix all results
         LDI  B, 64
         NOW  40
         CFG  IN0, ui0
         CFG  IN1, ui5
         CFG  IN2, uio2
         CFG  IN3, uio7
         JAL  r0, round
         CFG  IN0, ui1
         CFG  IN1, ui6
         CFG  IN2, uio3
         CFG  IN3, ui0
         JAL  r0, round
         CFG  IN0, ui2
         CFG  IN1, ui7
         CFG  IN2, uio4
         CFG  IN3, ui1
         JAL  r0, round
         CFG  IN0, ui3
         CFG  IN1, uio0
         CFG  IN2, uio5
         CFG  IN3, ui2
         JAL  r0, round
         CFG  IN0, ui4
         CFG  IN1, uio1
         CFG  IN2, uio6
         CFG  IN3, ui3
         JAL  r0, round
         CFG  IN0, ui5
         CFG  IN1, uio2
         CFG  IN2, uio7
         CFG  IN3, ui4
         JAL  r0, round
         CFG  IN0, ui6
         CFG  IN1, uio3
         CFG  IN2, ui0
         CFG  IN3, ui5
         JAL  r0, round
         CFG  IN0, ui7
         CFG  IN1, uio4
         CFG  IN2, ui1
         CFG  IN3, ui6
         JAL  r0, round
         CFG  IN0, uio0
         CFG  IN1, uio5
         CFG  IN2, ui2
         CFG  IN3, ui7
         JAL  r0, round
         CFG  IN0, uio1
         CFG  IN1, uio6
         CFG  IN2, ui3
         CFG  IN3, uio0
         JAL  r0, round
         CFG  IN0, uio2
         CFG  IN1, uio7
         CFG  IN2, ui4
         CFG  IN3, uio1
         JAL  r0, round
         CFG  IN0, uio3
         CFG  IN1, ui0
         CFG  IN2, ui5
         CFG  IN3, uio2
         JAL  r0, round
         CFG  IN0, uio4
         CFG  IN1, ui1
         CFG  IN2, ui6
         CFG  IN3, uio3
         JAL  r0, round
         CFG  IN0, uio5
         CFG  IN1, ui2
         CFG  IN2, ui7
         CFG  IN3, uio4
         JAL  r0, round
         CFG  IN0, uio6
         CFG  IN1, ui3
         CFG  IN2, uio0
         CFG  IN3, uio5
         JAL  r0, round
         CFG  IN0, uio7
         CFG  IN1, ui4
         CFG  IN2, uio1
         CFG  IN3, uio6
         JAL  r0, round
         GET  r0, ID
         ST   r7, r0, 0
         HALT
round:
         WAIT L0=1, edge
         ADV  8
         NOP
         NOP
         WAIT L0=1, edge
         WAIT L0=1, +A
         WAIT L0=1, edge
         GET  r1, S
         GET  r2, S
         SET  +B
         WAIT L0=1
         GET  r3, S
         JAL  r4, mix
         WAIT L1=1, edge
         ADV  8
         NOP
         NOP
         WAIT L1=1, edge
         WAIT L1=1, +A
         WAIT L1=1, edge
         GET  r1, S
         GET  r2, S
         SET  +B
         WAIT L1=1
         GET  r3, S
         JAL  r4, mix
         WAIT L2=1, edge
         ADV  8
         NOP
         NOP
         WAIT L2=1, edge
         WAIT L2=1, +A
         WAIT L2=1, edge
         GET  r1, S
         GET  r2, S
         SET  +B
         WAIT L2=1
         GET  r3, S
         JAL  r4, mix
         WAIT L3=1, edge
         ADV  8
         NOP
         NOP
         WAIT L3=1, edge
         WAIT L3=1, +A
         WAIT L3=1, edge
         GET  r1, S
         GET  r2, S
         SET  +B
         WAIT L3=1
         GET  r3, S
         JAL  r4, mix
         WAIT L0=0, edge
         ADV  8
         NOP
         NOP
         WAIT L0=0, edge
         WAIT L0=0, +A
         WAIT L0=0, edge
         GET  r1, S
         GET  r2, S
         SET  +B
         WAIT L0=0
         GET  r3, S
         JAL  r4, mix
         WAIT L1=0, edge
         ADV  8
         NOP
         NOP
         WAIT L1=0, edge
         WAIT L1=0, +A
         WAIT L1=0, edge
         GET  r1, S
         GET  r2, S
         SET  +B
         WAIT L1=0
         GET  r3, S
         JAL  r4, mix
         WAIT L2=0, edge
         ADV  8
         NOP
         NOP
         WAIT L2=0, edge
         WAIT L2=0, +A
         WAIT L2=0, edge
         GET  r1, S
         GET  r2, S
         SET  +B
         WAIT L2=0
         GET  r3, S
         JAL  r4, mix
         WAIT L3=0, edge
         ADV  8
         NOP
         NOP
         WAIT L3=0, edge
         WAIT L3=0, +A
         WAIT L3=0, edge
         GET  r1, S
         GET  r2, S
         SET  +B
         WAIT L3=0
         GET  r3, S
         JAL  r4, mix
         JR   r0
mix:
         XOR  r7, r1
         CRC  r7, A
         XOR  r7, r2
         CRC  r7, A
         XOR  r7, r3
         CRC  r7, A
         GET  r1, S
         XOR  r7, r1
         CRC  r7, A
         GET  r1, D
         XOR  r7, r1
         CRC  r7, A
         ADV  96
         JR   r4
