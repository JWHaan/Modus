; CAN 2.0A receiver, 500 kbit/s: RX on ui[7], the level of the bus, 0 is dominant; TX on uo[6], only for the ACK.
; Not a complete node: test/surprise/sheets/can.md says what is left out.
;
; Words for the host, for each frame: identifier; DLC; the data, two bytes in a word, the first one in bits 15 to 8, an odd
; last byte alone in bits 7 to 0; then the status:
;   1   CRC good, ACK given        2   CRC wrong, no ACK        3   stuff error, at once
; A word goes to RX before the bit after its last one is looked at. RTR, IDE and r0 are not checked.
;
; Each edge to dominant sets the time base again. Between two bits D stands LATE after the begin of the coming bit: an
; edge is searched until then, so that a slow sender is followed too. After a dominant bit there can be no such edge.
; At the start and after a bad frame the bus must be recessive for IDLE before the next SOF is accepted. After a good
; frame the next low level is a SOF. A low that is over at the look is only a pulse.
;
; uio[7] is a scratch pin: a status can reach ISR only through a pin. Connect nothing to it.
;
; r0: bits left, r1: CRC, 0 after a good one, r2: its polynomial, r3: the last 5 bits on the wire, r4: limit of the search
; A: LATE to the look, B: bytes left, status, C: IDLE, return address

        .equ BITS 120
        .equ LOOK 92                    ; begin of a bit to the look at RX
        .equ LATE 8
        .equ BLIND 16                   ; look to the begin of the search for an edge
        .equ IDLE 9*BITS                 ; 8 bits of a slow sender are less. It begins up to 150 cycles late, after a status
        .org 85
        .lane BUS L0
        .lane SCR L1

        .thread 2
        CFG  OUT0, uo6
        CFG  OUT1, uio7
        CFG  IN0, ui7
        CFG  IN1, uio7
        CFG  OSR, 2, msb
        LDW  A, LOOK-LATE
        LDW  r2, 0x4CD1
        LDI  r4, BITS-LOOK-BLIND+LATE

idle:   LDW  C, IDLE
quiet:  NOW  8
        WAIT BUS=1
        WAIT BUS=0, to=C
        JMP  NTO, quiet
        ADV  8                          ; gives the next WAIT its time; no SOF can come so soon
hunt:   WAIT BUS=0
        ADV  LATE
        SET  +A
        CFG  ISR, 16, msb
        JMP  P0, hunt                   ; only a pulse
        IN   BUS                        ; SOF, the bit above the identifier
        ADV  BITS-LOOK+LATE
        LDI  r1, 0
        LDI  r3, 2                      ; a run of one 0
        LDI  r0, 11
        JAL  C, bits
        PUSH                            ; identifier
        LDI  r0, 3
        JAL  C, bits                    ; RTR, IDE, r0
        CFG  ISR, 16, msb
        LDI  r0, 4
        JAL  C, bits
        PUSH                            ; DLC
        GET  B, ISR
        CMPI B, 0
        JMP  Z, check
upper:  LDI  r0, 8
        JAL  C, bits
        DJNZ B, lower
        PUSH                            ; an odd last byte
        JMP  check
lower:  LDI  r0, 8
        JAL  C, bits
        PUSH
        DJNZ B, upper
check:  LDI  r0, 15
        JAL  C, bits
        CMPI r3, 0                      ; a stuff bit may follow the CRC
        JMP  Z, last
        CMPI r3, 31
        JMP  NZ, delim
last:   SET  +A
        NOP
        JMP  P0, last1
        JMP  NLB, wrong
        JMP  last2
last1:  JMP  LB, wrong
last2:  ADV  BITS-LOOK+LATE
delim:  LDI  B, 2
        CMPI r1, 0
        JMP  Z, good
        ADV  2*BITS-LATE
        SET                             ; end of the ACK slot
        JMP  status
good:   LDI  B, 1
        ADV  BITS-LATE
        SET  BUS=0                      ; ACK slot
        ADV  BITS
        SET  BUS=1
        JMP  status
wrong:  LDI  B, 3
status: CFG  ISR, 16, msb               ; B is the status, 2 bits
        PUT  OSR, B
        NOW  8
level:  ADV  24
        OUT  SCR=d
        ADV  8                          ; the pin has 8 cycles to settle
        SET
        NOP
        IN   SCR
        JMP  OSN, level
        PUSH
        CMPI B, 1
        JMP  NZ, idle
        NOW  8
        WAIT BUS=1
        JMP  hunt

bits:   CMPI r3, 0                      ; receives r0 bits into ISR and removes the stuff bits before them
        JMP  Z, stuff
        CMPI r3, 31
        JMP  Z, stuff
look:   SET  +A
        NOP
        IN   BUS
        JMP  NLB, low
        ADV  BLIND
        WAIT BUS=0, to=r4
        JMP  TO, take
        ADV  LATE
take:   CRC  r1, r2
        SHL  r3, r3
        JMP  NLB, take0
        ADDI r3, 1
take0:  ANDI r3, 31
        DJNZ r0, bits
        JR   C
low:    ADV  BITS-LOOK+LATE
        JMP  take
stuff:  SET  +A                         ; must be the inverse of LB
        NOP
        JMP  P0, high
        JMP  NLB, wrong
        LDI  r3, 30
        ADV  BITS-LOOK+LATE
        JMP  look
high:   JMP  LB, wrong
        ADV  BLIND
        WAIT BUS=0, to=r4
        LDI  r3, 1
        JMP  TO, look
        ADV  LATE
        JMP  look
