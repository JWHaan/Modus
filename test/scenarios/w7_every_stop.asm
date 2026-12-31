; All threads run one loop of 52 cycles, in step. The host stops one of them in a chosen cycle of the loop and starts it again, so that it is in step again.
; Each start looks at all that a stop must clear, then goes on with the sum in the data memory. At that time ui0, the pin of all input lanes after a stop, is 1,
; and ui1, ui2, ui3, ui4 and uio0 are 0, so a lane on another pin is noticed.
         .raw
stub0:   ADD  r7, r4
         JAL  r4, fresh
         CFG  OUT0, uio1
         CFG  IN0, uio3
         CFG  IN1, uio7
         JMP  loop
stub1:   ADD  r7, r4
         JAL  r4, fresh
         CFG  OUT0, uio3
         CFG  IN0, uio5
         CFG  IN1, uio1
         JMP  loop
stub2:   ADD  r7, r4
         JAL  r4, fresh
         CFG  OUT0, uio5
         CFG  IN0, uio7
         CFG  IN1, uio3
         JMP  loop
stub3:   ADD  r7, r4
         JAL  r4, fresh
         CFG  OUT0, uio7
         CFG  IN0, uio1
         CFG  IN1, uio5
         JMP  loop
fresh:
         ADD  r7, r0
         ADD  r7, r1
         ADD  r7, r2
         ADD  r7, r3
         ADD  r7, r5
         ADD  r7, r6
         LDW  r2, 0x8A5A          ; with bit 15 a CRC step loses nothing
         GET  r0, S
         ADD  r7, r0
         CRC  r7, r2
         GET  r0, OSR
         ADD  r7, r0
         CRC  r7, r2
         GET  r0, ISR
         ADD  r7, r0
         CRC  r7, r2
         GET  r0, D
         ADD  r7, r0
         CRC  r7, r2
         JMP  NTO, f0
         ADDI r7, 1
f0:
         JMP  NLB, f1
         ADDI r7, 2
f1:
         JMP  OSN, f2
         ADDI r7, 3
f2:
         JMP  MORE, f3
         ADDI r7, 4
f3:
         LDW  r1, 0xB5C2          ; thresholds are 16, LSB first and without auto, INLANE is 0, and all input lanes are on ui0
         PUT  OSR, r1
         NOW  8
         SET
         NOP
         NOP
         GET  r0, S
         ADD  r7, r0
         BIT
         CRC  r7, r2
         IN   L0
         BIT
         CRC  r7, r2
         IN   L0
         BIT
         CRC  r7, r2
         IN   L0
         BIT
         IN   L0
         BIT
         IN   L0
         BIT
         IN   L0
         BIT
         IN   L0
         BIT
         IN   L0
         BIT
         IN   L0
         BIT
         IN   L0
         BIT
         IN   L0
         BIT
         IN   L0
         BIT
         IN   L0
         BIT
         IN   L0
         BIT
         IN   L0
         JMP  OSN, f8             ; one bit is left
         ADDI r7, 9
f8:      BIT
         JMP  OSN, f9             ; none
         ADDI r7, 10
f9:      CRC  r7, r2
         IN   L0
         CFG  IN1, ui3
         CFG  IN2, ui3
         CFG  IN3, ui3
         NOW  8
         SET
         NOP
         NOW  8
         SET  in                  ; the first bit of the second word, a 1 from lane 0
         IN   L1                  ; 0
         GET  r0, ISR
         ADD  r7, r0
         CRC  r7, r2
         GET  r0, ID
         LD   r1, r0, 16
         ADD  r7, r1
         LDI  A, 40
         LDI  B, 12
         LDI  r1, 0
         CFG  IN3, ui3
         JR   r4
loop:    NOW  8
round:   CFG  IN2, ui7
         SET  L0=t, +A            ; the snapshot still sees ui7, a 1
         CFG  IN2, ui3            ; so S changes with each snapshot, and a lost one is noticed
         LD   r1, r0, 20
         GET  r3, S
         ADD  r7, r3
         WAIT L3=0, +B            ; nothing to wait for: ui3 is 0
         ADD  r7, r1
         GET  r3, S
         ADD  r7, r3
         CRC  r7, r2
         ST   r7, r0, 16
         JMP  round
