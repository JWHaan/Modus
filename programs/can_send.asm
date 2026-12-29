; CAN 2.0A sender, 500 kbit/s: TX on uo[6], 0 is dominant; RX on ui[7], the level of the bus. Not a complete node:
; test/surprise/sheets/can.md says what is left out.
;
; The host writes one frame at once, the words of test/surprise/can.md: the first 16 bits of the frame; then the number of
; data bits in bits 14 to 8 and DLC2 to DLC0 in bits 2 to 0; then the data, two bytes in a word. One result for each frame:
;   1   sent, the ACK slot was 0        2   sent, the ACK slot was 1
;   3   arbitration lost; the data words of the frame are out of TX
; The program never sends a frame again by itself, and it does not receive the frame of a winner.
;
; Before each frame the bus must be recessive for QUIET, whatever was on it before. All edges of TX are whole bits after
; the SOF; nothing on RX moves them. Between two bits D stands LOOK after the begin of the bit before.
;
; uio[7] is a scratch pin: a result can reach ISR only through a pin. Connect nothing to it.
;
; r0: bits left, result, r1: CRC, r2: its polynomial, r3: the last 5 bits on the wire, r4: second word
; A: LOOK, B: the rest of the bit, C: QUIET, then return address

        .equ BITS 120
        .equ LOOK 88                    ; begin of a bit to the look at RX
        .equ QUIET 17*BITS
        .org 85
        .lane BUS L0
        .lane SCR L1

        .thread 2
        CFG  OUT0, uo6
        CFG  OUT1, uio7
        CFG  IN0, ui7
        CFG  IN1, uio7
        CFG  ISR, 16, msb
        LDW  A, LOOK
        LDW  B, BITS-LOOK
        LDW  r2, 0x4CD1

idle:   CFG  OSR, 16, msb
first:  JMP  TXE, first
        PULL
        GET  r0, OSR
second: JMP  TXE, second
        PULL
        GET  r4, OSR
        PUT  OSR, r0
        LDI  r0, 13                     ; SOF, identifier, RTR
        LDI  r1, 0
        LDI  r3, 1                      ; the SOF begins a new run
        LDW  C, QUIET
quiet:  NOW  8
        WAIT BUS=1
        WAIT BUS=0, to=C
        JMP  NTO, quiet

arb:    OUT  BUS=d, +B                  ; arbitration field: compare each bit with the bus
        CRC  r1, r2
        SHL  r3, r3
        JMP  NLB, arb0
        ADDI r3, 1
arb0:   ANDI r3, 31
        JMP  Z, look
        CMPI r3, 31
look:   SET  +A                         ; Z = 1: a stuff bit follows
        JMP  NLB, won
        JMP  P0, won
        JMP  lost
won:    JMP  NZ, plain
        SET  BUS=t, +B                  ; stuff bit, the inverse of LB
        LDI  r3, 30
        JMP  LB, look2
        LDI  r3, 1
look2:  SET  +A
        JMP  LB, plain
        JMP  P0, plain
        JMP  lost
plain:  DJNZ r0, arb

        LDI  r0, 3                      ; IDE, r0, DLC3
        JAL  C, send
        CFG  OSR, 3, msb                ; DLC2 to DLC0
        PUT  OSR, r4
        LDI  r0, 3
        JAL  C, send
        SWAP r0, r4
        CFG  OSR, 16, msb, auto
        ANDI r0, 127
        JMP  Z, check
        JAL  C, send
check:  CFG  OSR, 15                    ; the register is mirrored: bit 0 goes first
        PUT  OSR, r1
        LDI  r0, 15
        JAL  C, send
        SET  BUS=1, +B                  ; CRC delimiter; TX stays 1 from here on
        ADV  BITS
        SET  +A                         ; ACK slot
        LDI  r0, 2
        JMP  P0, give
        LDI  r0, 1
give:   CFG  OSR, 2, msb                ; r0 is the result, 2 bits
        PUT  OSR, r0
        NOW  8
level:  ADV  24
        OUT  SCR=d
        ADV  8                          ; the pin has 8 cycles to settle
        SET
        NOP
        IN   SCR
        JMP  OSN, level
        PUSH
        JMP  idle

lost:   SWAP r4, r4                     ; the bit that lost was a 1, so TX is 1 already
        ANDI r4, 127
        ADDI r4, 8
        SHR  r4, r4
        SHR  r4, r4
        SHR  r4, r4
        SHR  r4, r4                     ; data words of this frame
        LDI  r0, 3
        JMP  Z, give
drop:   JMP  TXE, drop
        PULL
        DJNZ r4, drop
        JMP  give

send:   OUT  BUS=d, +B                  ; sends r0 bits of OSR with their stuff bits
        CRC  r1, r2
        SHL  r3, r3
        JMP  NLB, send0
        ADDI r3, 1
send0:  ANDI r3, 31
        JMP  Z, stuff
        CMPI r3, 31
        JMP  NZ, sent
stuff:  ADV  LOOK
        SET  BUS=t, +B
        LDI  r3, 30
        JMP  LB, sent
        LDI  r3, 1
sent:   ADV  LOOK
        DJNZ r0, send
        JR   C
