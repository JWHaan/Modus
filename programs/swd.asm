; Serial Wire Debug host: SWCLK on uio[5], always driven, SWDIO on uio[6].
;
; A word from the host, n = bits 7 to 0:
;   bits 10 to 8   action                                               result in RX
;   0              n clocks with SWDIO = 1, 1 to 255                    -
;   1              n clocks with SWDIO = 0, 1 to 255                    -
;   2              send the 16 bits of the next word, bit 0 first       -
;   3              send the request n and read                          status; after OK also data 15 to 0, data 31 to 16
;   4              take data 15 to 0 and 31 to 16 from the next two     status
;                  words, send the request n and write
; Status: bits 2 to 0 are the ACK, its first bit in bit 0; bit 3 is 1 if the data of a read had wrong parity.
; After WAIT and FAULT there is one turnaround clock. After any other answer but OK SWDIO stays undriven for 34 clocks.
;
; H is half a clock period. SWCLK rests at 1. SWDIO changes with the falling edge and is looked at in the cycle of the
; rising edge; the `in` of the falling edge after it takes that level. At H = 15 only two instructions fit between edges.
; `CRC r3, r4` with r4 = 1 is r3 := r3 xor LB, the parity of the bits so far.
;
; Only pin levels can be shifted into ISR. The status of a read is known after its data, so all three results are put
; together from the levels of two pins of the host link, which any thread may read: HCS_N and HSCK. One of them is
; always 0, and at rest or while HSCK is high one is 1.
;
; r0: clocks left, ACK, r1, r2: data 15 to 0, 31 to 16, r3: parity, value for `put`, r4 = 1

        .equ H 30
        .org 85
        .lane DIO L0
        .lane HCS L1
        .lane CLK L2
        .lane HSCK L3

        .thread 2
        CFG  OUT2, uio5
        NOW  8
        SET  CLK=1
        CFG  OUT0, uio6
        CFG  IN0, uio6
        CFG  IN1, ui4
        CFG  IN3, ui5
        CFG  OSR, 16
        LDW  A, H in 15..30
        LDI  r4, 1
idle:   JMP  TXE, idle
        PULL
        GET  r0, OSR
        SWAP r2, r0
        ANDI r2, 7
        ANDI r0, 255
        CMPI r2, 2
        JMP  Z, word
        CMPI r2, 3
        JMP  Z, read
        CMPI r2, 4
        JMP  Z, write
        ADDI r2, -1                     ; action 0: all ones, 1: all zeros
        PUT  OSR, r2
        NOW  8
same:   OUT  DIO=d, CLK=0, +A, peek
        SET  CLK=1, +A
        DJNZ r0, same
        JMP  idle

word:   JMP  TXE, word
        PULL
        NOW  8
shift:  OUT  DIO=d, CLK=0, +A
        SET  CLK=1, +A
        JMP  OSN, shift
        JMP  idle

write:  JMP  TXE, write
        PULL
        GET  r1, OSR
upper:  JMP  TXE, upper
        PULL
        GET  r2, OSR
        TSTI r4, 1                      ; Z = 0 for a write
        JMP  start
read:   LDI  r2, 16                     ; Z = 1 for a read; r2 and B count its bits
        LDI  B, 16
start:  PUT  OSR, r0
        LDI  r0, 8
        LDI  r3, 0
        CFG  ISR, 16
        NOW  8
req:    OUT  DIO=d, CLK=0, +A
        SET  CLK=1, +A
        DJNZ r0, req
        SET  DIO=z, CLK=0, +A           ; turnaround
        CFG  OSR, 16                    ; empty: OSN will tell a write from a read
        SET  CLK=1, +A
        JMP  Z, ack
        PUT  OSR, r1
ack:    SET  CLK=0, +A
        SET  CLK=1, +A                  ; ACK bit 0
        NOP
        SET  CLK=0, +A, in
        SET  CLK=1, +A                  ; ACK bit 1
        NOP
        SET  CLK=0, +A, in
        GET  r0, ISR                    ; bits 0 and 1: 1 if the answer can be OK
        SET  CLK=1, +A                  ; ACK bit 2
        NOP
        SET  CLK=0, +A, in              ; turnaround, or the first data bit of a read
        CFG  ISR, 16                    ; the next bit begins a new word; ISR keeps the ACK until then
        JMP  LB, bit2
        SET  CLK=1, +A
        DJNZ r0, not_ok
        JMP  OSN, send

low:    SET  CLK=0, +A, in              ; data bits 0 to 15
        CRC  r3, r4
        SET  CLK=1, +A
        DJNZ r2, low
        GET  r1, ISR
high:   SET  CLK=0, +A, in              ; data bits 16 to 31
        CRC  r3, r4
        SET  CLK=1, +A
        DJNZ B, high
        GET  r2, ISR
        SET  CLK=0, +A, in              ; turnaround; takes the parity bit
        CRC  r3, r4                     ; 1 if the parity is wrong
        SET  CLK=1, +A
        SHL  r3, r3
        SHL  r3, r3
        SHL  r3, r3
        ADDI r3, 1
        JAL  C, put
        MOV  r3, r1
        JAL  C, put
        MOV  r3, r2
        JAL  C, put
        JMP  idle

send:   OUT  DIO=d, CLK=0, +A           ; data bits 0 to 15
        CRC  r3, r4
        SET  CLK=1, +A
        JMP  OSN, send
        PUT  OSR, r2
send2:  OUT  DIO=d, CLK=0, +A           ; data bits 16 to 31
        CRC  r3, r4
        SET  CLK=1, +A
        JMP  OSN, send2
        PUT  OSR, r3
        OUT  DIO=d, CLK=0, +A           ; parity
        SET  CLK=1, +A
status: PUSH                            ; ISR still holds the ACK
        JMP  idle

bit2:   SET  CLK=1, +A                  ; ACK bit 2 is 1: FAULT if the others are 0
        CMPI r0, 0
        JMP  NZ, nobody
        JMP  status
not_ok: DJNZ r0, nobody                 ; ACK bit 2 is 0: WAIT if the others were 2
        JMP  status
nobody: SET  CLK=0, +A                  ; one of the 34 clocks is over
        LDI  r0, 33
free:   SET  CLK=1, +A
        DJNZ r0, fall
        JMP  status
fall:   SET  CLK=0, +A
        JMP  free

put:    CFG  ISR, 16                    ; r3 is the result; the parity bit is still in ISR
        LDI  r0, 16
level:  NOW  8
        SET
        TSTI r3, 1
        JMP  Z, zero
        JMP  P1, cs
        JMP  P3, sck
        JMP  level                      ; both are 0: look again
zero:   JMP  P1, sck                    ; HSCK is 0 while HCS_N is 1
cs:     IN   HCS
        JMP  taken
sck:    IN   HSCK
taken:  SHR  r3, r3
        DJNZ r0, level
        PUSH
        JR   C
