; MDIO target, clause 22, one PHY: MDC on ui[2], MDIO on uio[6], driven only in the answer to a read.
;
; The first word from the host is the PHY address, 0 to 31. Each later one is the value for the next read of this address.
; A read that finds no value in TX is reported, but not answered.
; Results: the 12 bits after ST of each frame for this address, bit 11 first: 0x800 (read) or 0x400 (write) + 32 x address
; + register. After a write also its data.
;
; Everything is timed from the rising edges of MDC. MDIO is taken in the cycle of the edge and changes DELAY cycles after
; it. The search for the next edge begins STEP cycles after the last one. At 2.5 MHz the next one comes after 24, so the
; chip may also see it a little earlier.
; The instruction after a `WAIT` still sees the older snapshot, hence the `NOP`.
; A frame needs 32 ones in a row before it. Ones at the end of the frame before count too.
;
; r0: bits left, r1: OP and PHYAD of this frame, r2, r3: the same for a read and a write of this address

        .equ STEP 20
        .equ DELAY 11
        .org 85
        .lane DIO L0
        .lane MDC L1

        .thread 2
        CFG  OUT0, uio6
        CFG  IN0, uio6
        CFG  IN1, ui2
        LDW  A, STEP
        LDW  B, DELAY
        LDW  C, STEP-DELAY
addr:   JMP  TXE, addr
        PULL
        GET  r2, OSR
        MOV  r3, r2
        ADDI r2, 64
        ADDI r3, 32
        CFG  OSR, 16, msb, auto         ; empty: the first `OUT` of an answer takes the value

skip:   NOW  0                          ; clocks may be lost here, but the count begins again
pre:    LDI  r0, 32
one:    WAIT MDC=1, edge, +A
        NOP
see:    JMP  P0, count
        JMP  pre
count:  DJNZ r0, one
more:   WAIT MDC=1, edge, +A
        NOP
        JMP  P0, more
        CFG  ISR, 16, msb, auto         ; first bit of ST
        WAIT MDC=1, edge, +A
        LDI  r0, 7
        JMP  P0, op
        JMP  skip
op:     WAIT MDC=1, edge, +A            ; OP and PHYAD
        NOP
        IN   DIO
        DJNZ r0, op
        GET  r1, ISR
        WAIT MDC=1, edge, +A            ; first bit of REGAD
        CMP  r1, r2
        IN   DIO
        JMP  Z, read
        CMP  r1, r3
        WAIT MDC=1, edge, +A
        JMP  NZ, skip
        IN   DIO
        LDI  r0, 3
wreg:   WAIT MDC=1, edge, +A
        NOP
        IN   DIO
        DJNZ r0, wreg
        PUSH
        WAIT MDC=1, edge, +A            ; turnaround
        LDI  r0, 16
        WAIT MDC=1, edge, +A
write:  WAIT MDC=1, edge, +A
        NOP
        IN   DIO                        ; the last one pushes the data
        DJNZ r0, write
        JMP  pre

read:   LDI  r0, 4
rreg:   WAIT MDC=1, edge, +A
        NOP
        IN   DIO
        DJNZ r0, rreg
        JMP  TXE, none
        WAIT MDC=1, edge, +A            ; first turnaround bit
        SET  DIO=0, +B
        PUSH
data:   WAIT MDC=1, edge, +C
        OUT  DIO=d, +B
        JMP  OSN, data
        WAIT MDC=1, edge, +C            ; the controller takes the last bit
        SET  DIO=z, +B
        LDI  r0, 32
        WAIT MDC=1, edge, +C            ; first bit of the next preamble
        JMP  see
none:   PUSH
        JMP  skip
