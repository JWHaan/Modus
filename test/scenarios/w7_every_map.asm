; Each thread drives one pin with its four output lanes, in steps with an odd and an even number of slots between them, and looks at it.
; Then it goes round a ring of 16 maps of the input lanes, from another place than the others: at any time each thread has other pins on its lanes.
         .raw
thread0:
         CFG  OUT0, uio4
         CFG  OUT1, uio4
         CFG  OUT2, uio4
         CFG  OUT3, uio4
         CFG  IN0, uio4
         JAL  r1, begin
         JMP  map0
thread1:
         CFG  OUT0, uio5
         CFG  OUT1, uio5
         CFG  OUT2, uio5
         CFG  OUT3, uio5
         CFG  IN0, uio5
         JAL  r1, begin
         JMP  map5
thread2:
         CFG  OUT0, uio6
         CFG  OUT1, uio6
         CFG  OUT2, uio6
         CFG  OUT3, uio6
         CFG  IN0, uio6
         JAL  r1, begin
         JMP  map10
thread3:
         CFG  OUT0, uio7
         CFG  OUT1, uio7
         CFG  OUT2, uio7
         CFG  OUT3, uio7
         CFG  IN0, uio7
         JAL  r1, begin
         JMP  map15
map0:
         CFG  IN0, ui0
         CFG  IN1, ui5
         CFG  IN2, uio2
         CFG  IN3, uio7
         JAL  r1, see
map1:
         CFG  IN0, ui1
         CFG  IN1, ui6
         CFG  IN2, uio3
         CFG  IN3, ui0
         JAL  r1, see
map2:
         CFG  IN0, ui2
         CFG  IN1, ui7
         CFG  IN2, uio4
         CFG  IN3, ui1
         JAL  r1, see
map3:
         CFG  IN0, ui3
         CFG  IN1, uio0
         CFG  IN2, uio5
         CFG  IN3, ui2
         JAL  r1, see
map4:
         CFG  IN0, ui4
         CFG  IN1, uio1
         CFG  IN2, uio6
         CFG  IN3, ui3
         JAL  r1, see
map5:
         CFG  IN0, ui5
         CFG  IN1, uio2
         CFG  IN2, uio7
         CFG  IN3, ui4
         JAL  r1, see
map6:
         CFG  IN0, ui6
         CFG  IN1, uio3
         CFG  IN2, ui0
         CFG  IN3, ui5
         JAL  r1, see
map7:
         CFG  IN0, ui7
         CFG  IN1, uio4
         CFG  IN2, ui1
         CFG  IN3, ui6
         JAL  r1, see
map8:
         CFG  IN0, uio0
         CFG  IN1, uio5
         CFG  IN2, ui2
         CFG  IN3, ui7
         JAL  r1, see
map9:
         CFG  IN0, uio1
         CFG  IN1, uio6
         CFG  IN2, ui3
         CFG  IN3, uio0
         JAL  r1, see
map10:
         CFG  IN0, uio2
         CFG  IN1, uio7
         CFG  IN2, ui4
         CFG  IN3, uio1
         JAL  r1, see
map11:
         CFG  IN0, uio3
         CFG  IN1, ui0
         CFG  IN2, ui5
         CFG  IN3, uio2
         JAL  r1, see
map12:
         CFG  IN0, uio4
         CFG  IN1, ui1
         CFG  IN2, ui6
         CFG  IN3, uio3
         JAL  r1, see
map13:
         CFG  IN0, uio5
         CFG  IN1, ui2
         CFG  IN2, ui7
         CFG  IN3, uio4
         JAL  r1, see
map14:
         CFG  IN0, uio6
         CFG  IN1, ui3
         CFG  IN2, uio0
         CFG  IN3, uio5
         JAL  r1, see
map15:
         CFG  IN0, uio7
         CFG  IN1, ui4
         CFG  IN2, uio1
         CFG  IN3, uio6
         JAL  r1, see
         JMP  map0
begin:
         LDW  r6, 0x8A5A
         LDI  A, 20
         LDI  r3, 16
         NOW  8
         SET  L0=0
         CFG  OSR, 6, msb         ; no claim, although the bits are the same
         NOW  8
         SET  L0=t               ; 3 slots later
         NOP
         JAL  r2, look
         NOW  8
         SET  L0=t
         NOP
         JAL  r2, look
         NOW  8
         SET  L1=0
         CFG  ISR, 6, msb
         NOW  8
         SET  L1=t               ; 3 slots later
         NOP
         JAL  r2, look
         NOW  8
         SET  L1=t
         NOP
         JAL  r2, look
         NOW  8
         SET  L2=0
         NOP
         NOW  8
         SET  L2=t               ; 3 slots later
         NOP
         JAL  r2, look
         NOW  8
         SET  L2=t
         NOP
         JAL  r2, look
         NOW  8
         SET  L3=0
         NOP
         NOW  8
         SET  L3=t               ; 3 slots later
         NOP
         JAL  r2, look
         NOW  8
         SET  L3=t
         NOP
         JAL  r2, look
         JR   r1
look:
         NOW  8
         SET
         NOP
         NOP
         GET  r0, S
         ADD  r7, r0
         CRC  r7, r6
         JR   r2
see:
         JAL  r2, look
         NOW  0
         WAIT L0=1, to=A
         GET  r0, D
         ADD  r7, r0
         CRC  r7, r6
         NOW  0
         WAIT L0=0, edge, to=A
         GET  r0, D
         ADD  r7, r0
         CRC  r7, r6
         NOW  0
         WAIT L1=1, to=A
         GET  r0, D
         ADD  r7, r0
         CRC  r7, r6
         NOW  0
         WAIT L1=0, edge, to=A
         GET  r0, D
         ADD  r7, r0
         CRC  r7, r6
         NOW  0
         WAIT L2=1, to=A
         GET  r0, D
         ADD  r7, r0
         CRC  r7, r6
         NOW  0
         WAIT L2=0, edge, to=A
         GET  r0, D
         ADD  r7, r0
         CRC  r7, r6
         NOW  0
         WAIT L3=1, to=A
         GET  r0, D
         ADD  r7, r0
         CRC  r7, r6
         NOW  0
         WAIT L3=0, edge, to=A
         GET  r0, D
         ADD  r7, r0
         CRC  r7, r6
         DJNZ r3, back
         GET  r0, ID
         ST   r7, r0, 16
         HALT
back:
         JR   r1
