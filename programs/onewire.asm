; 1-Wire host at standard speed: DQ on uio[4], only ever pulled low or released.
;
; A word from the host, n = bits 7 to 0:
;   bits 10 to 8   action                                               result in RX
;   0              write the byte n, bit 0 first                        -
;   1              read n bits, 1 to 16                                 the bits, the first one in bit 0
;   2              reset pulse, then look for a presence pulse          1: there is a device, else 0
;   3              read slots until one gives 1, at most n, 1 to 255    1: one gave 1, else 0
;   4              -                                                    CRC over all bits of action 1 since the last reset
; A line that is still low when the first slot could begin is stuck and not a presence pulse: the result is 0.
;
; All bits use the same slot. In cycles after its begin: DQ is low until 360, then has the data bit (a 1 releases it),
; is looked at in 780, is released in 3600, and the next slot begins in 4200. A read sends ones.
;
; Only pin levels can be shifted into ISR. A computed result is therefore put together from the levels of two pins of the
; host link, which any thread may read: HCS_N and HSCK. One of them is always 0, and at rest or while HSCK is high one is 1.
;
; r0: bits left, r1: scratch, r2: action, r3: polynomial, r4: CRC

        .org 85
        .lane DQ L0
        .lane HCS L1
        .lane HSCK L2

        .thread 2
        CFG  OUT0, uio4
        CFG  IN0, uio4
        CFG  IN1, ui4
        CFG  IN2, ui5
        CFG  OSR, 16
        LDI  r3, 0x8C
idle:   JMP  TXE, idle
        PULL
        CFG  ISR, 16                    ; forget the levels seen while writing
        GET  r0, OSR
        SWAP r2, r0
        ANDI r2, 7
        ANDI r0, 255
        CMPI r2, 2
        JMP  Z, reset
        MOV  r1, r4
        CMPI r2, 4
        JMP  Z, put
        LDW  r1, 0xFFFF
        CMPI r2, 0
        JMP  NZ, first
        LDI  r0, 8
first:  NOW  8
        SET  DQ=0
slot:   CMPI r2, 0
        JMP  Z, data
        PUT  OSR, r1                    ; a read slot sends a 1
data:   LDW  A, 360 in 90..360
        OUT  DQ=o, +A
        LDW  A, 420 in 105..420
        SET  +A                         ; the look at the line
        LDW  A, 2820 in 705..2820
        IN   DQ
        CMPI r2, 1
        JMP  NZ, nocrc
        CRC  r4, r3
nocrc:  CMPI r2, 3
        JMP  NZ, high
        JMP  NLB, high
        LDI  r0, 1                      ; ready: this slot is the last one
high:   SET  DQ=z, +A
        LDW  A, 600 in 150..600
        DJNZ r0, more
        SET  +A                         ; end of the last slot
        CMPI r2, 0
        JMP  Z, idle
        CMPI r2, 1
        JMP  NZ, asked
        PUSH
        JMP  idle
more:   SET  DQ=0, +A
        JMP  slot
asked:  LDI  r1, 0
        JMP  NLB, put                   ; LB is still the bit of the last slot
        LDI  r1, 1
        JMP  put

reset:  LDI  r4, 0
        LDI  r1, 0
        LDW  A, 30000 in 7500..30000
        NOW  8
        SET  DQ=0
        SET  DQ=z, +A
        LDW  A, 4200 in 1050..4200
        SET  +A                         ; the look at the presence pulse
        LDW  A, 24600 in 6150..24600
        SET  +A                         ; from here on slots may begin
        JMP  P0, put                    ; this still sees the look before: nobody pulls
        JMP  P0, there                  ; and this the level now
        JMP  put
there:  LDI  r1, 1

put:    CFG  ISR, 16                    ; r1[7:0] is the result
        LDI  r0, 8
level:  NOW  8
        SET
        TSTI r1, 1
        JMP  Z, zero
        JMP  P1, cs
        JMP  P2, sck
        JMP  level                      ; both are 0: look again
zero:   JMP  P1, sck                    ; HSCK is 0 while HCS_N is 1
cs:     IN   HCS
        JMP  taken
sck:    IN   HSCK
taken:  SHR  r1, r1
        DJNZ r0, level
        PUSH
        JMP  idle
