; What a stop must leave behind, seen by the first instructions of the next run. All four threads run each part.
         .raw
dirty:
         LDW  r0, 0xFFFF
         LDW  r1, 0x8111
         LDW  r2, 0x8221
         LDW  r3, 0x8431
         LDW  r4, 0x8841
         LDW  r5, 0x9051
         LDW  r6, 0xa061
         LDW  r7, 0xc071
         CFG  OSR, 7, msb, auto  ; threshold 7, MSB first, auto-pull
         CFG  ISR, 5, msb, auto  ; threshold 5, MSB first, auto-push
         CFG  INLANE, L3
         PUSH
         PUSH
         PUT  OSR, r1
         NOW  8
         SET
         LDI  A, 3
         WAIT L0=0, to=A          ; TO, S
         IN   L0                  ; LB
         CMP  r0, r0              ; Z
         CFG  IN0, uio0
         CFG  IN1, uio0
         CFG  IN2, uio0
         CFG  IN3, uio0
         NOW  8
         WAIT L3=1                ; for ever: uio0 is 0
fresh:
         JMP  NZ, z0              ; every flag, before anything can change it
         ADDI r7, 1
z0:
         JMP  NLB, lb0
         ADDI r7, 2
lb0:
         JMP  NTO, to0
         ADDI r7, 4
to0:
         JMP  OSN, osn1
         JMP  empty
osn1:
         ADDI r7, 8
empty:
         ADD  r7, r6
         LDW  r6, 0x8A5A          ; with bit 15 a CRC step loses nothing
         CRC  r7, r6
         ADD  r7, r0
         CRC  r7, r6
         ADD  r7, r1
         CRC  r7, r6
         ADD  r7, r2
         CRC  r7, r6
         ADD  r7, r3
         CRC  r7, r6
         ADD  r7, r4
         CRC  r7, r6
         ADD  r7, r5
         CRC  r7, r6
         GET  r0, D
         ADD  r7, r0
         CRC  r7, r6
         GET  r0, OSR
         ADD  r7, r0
         CRC  r7, r6
         GET  r0, ISR
         ADD  r7, r0
         CRC  r7, r6
         GET  r0, S
         ADD  r7, r0
         CRC  r7, r6
         BIT                      ; TX has two words, but without auto-pull this finds nothing: a 1 and UNDER
         CRC  r7, r6
         GET  r0, OSR
         ADD  r7, r0
         CRC  r7, r6
         PULL                     ; so this is the first word
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         BIT
         CRC  r7, r6
         JMP  OSN, one            ; the threshold is 16: one bit is left
         ADDI r7, 16
one:
         BIT
         CRC  r7, r6
         JMP  OSN, two            ; none
         ADDI r7, 32
two:
         PULL                     ; the second word
         GET  r0, OSR
         ADD  r7, r0
         CRC  r7, r6
         CFG  IN1, ui1
         CFG  IN2, ui1
         CFG  IN3, ui1            ; lane 0 is still on ui0, a 1; these are 0
         NOW  12
         SET
         IN   L0
         IN   L0
         IN   L0
         IN   L0
         IN   L0
         IN   L0
         IN   L0
         IN   L0
         GET  r0, ISR
         ADD  r7, r0
         CRC  r7, r6
         IN   L0
         IN   L0
         IN   L0
         IN   L0
         IN   L0
         IN   L0
         IN   L0
         IN   L1
         GET  r0, ISR             ; 16 bits, LSB first
         ADD  r7, r0
         CRC  r7, r6
         NOW  8
         SET  in                  ; a 1 from lane 0, the first bit again
         GET  r0, ISR
         ADD  r7, r0
         CRC  r7, r6
         GET  r0, ID
         ST   r7, r0, 16
         HALT
timed:
         SET  in                  ; D is 0, which has passed: LATE. It shifts one bit in, a 0, as nothing has been seen
         NOW  8
         SET
         IN   L0                  ; so this 1 is the second bit
         GET  r7, ISR
         GET  r0, ID
         ST   r7, r0, 20
         HALT
waits:
         WAIT L0=1                ; D is 0, the next cycle with T = 0: the 1 that is there now does not count
         HALT
