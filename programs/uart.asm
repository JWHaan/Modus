; UART echo, 8N1: receives on ui[3] and sends every byte again on uo[4].
;
; The start bit of an echo falls exactly 12 bit times after the start edge of the received frame, or directly at
; the end of the stop bit of the echo before, if that is later. A pulse that is over before the middle of the
; start bit and a byte whose stop bit is 0 are dropped.
;
; Thread 1 receives and thread 0 sends. Start both with the same write to RUN. They share a ring of 8 places in M:
;   M[0..7]   cycle in which the echo is due        M[8..15]  the byte
;   M[16]     place that thread 1 fills next; the ring is empty when thread 0 has reached it
;   M[17]     place that thread 0 takes next
; A sender that is faster than BIT makes the echo fall behind. At most 6 bytes wait, not counting the one that is
; being sent. If 6 wait when the last data bit of another byte has been read, that byte is dropped, without a sign
; to the host; the 6 are still sent. So an echo starts at most about 57.5 bit times after it was due: 30,000 cycles
; at BIT = 521. With 7 it could be more than 32,767, and the sign of a 16-bit difference would be wrong.
;
; BIT is the number of cycles per bit. For another rate the host changes every LDW: BIT, BIT/2, 10*BIT, 12*BIT.

        .equ BIT 521
        .equ DATA 8
        .equ FILL 16
        .equ TAKE 17
        .equ MOST 6                     ; bytes that may wait
        .equ AHEAD 40                   ; cycles that `due` needs from its time base to the start bit
        .lane TX L0
        .lane RX L1

        .thread 0                       ; r0 = 0, r1: place of the byte to send
        CFG  OUT0, uo4
        CFG  OSR, 8
        LDW  A, BIT in 60..521
        LDW  B, 10*BIT in 600..5210
        NOW  8
        SET  TX=1
idle:   LD   r2, r0, FILL
        CMP  r2, r1
        JMP  Z, idle
        LD   r2, r1, 0                  ; r2: cycle of the start bit
poll:   NOW  AHEAD
due:    GET  r3, D
        MOV  C, r2
        SUB  C, r3                      ; cycles from D to the start bit
        SWAP r4, C
        TSTI r4, 255
        JMP  NZ, poll                   ; 256 or more: look again later
        ANDI C, 255                     ; changes nothing, but gives the assembler the range
        SET  TX=0, +C
        LD   r4, r1, DATA
        PUT  OSR, r4
        ADDI r1, 1
        ANDI r1, 7
        ST   r1, r0, TAKE               ; the place is free
        GET  r3, D
        ADD  r3, B                      ; r3: end of the stop bit
send:   OUT  TX=d, +A
        JMP  OSN, send
        LD   r2, r0, FILL               ; during the last data bit: which byte is next?
        CMP  r2, r1
        JMP  Z, last                    ; one that comes later is due after the stop bit in any case
        LD   r2, r1, 0
        MOV  r4, r2
        SUB  r4, r3
        SWAP r4, r4
        TSTI r4, 128
        JMP  Z, stop
        MOV  r2, r3                     ; due before the end of the stop bit: send it directly after
stop:   SET  TX=1, +A
        ADV  AHEAD
        JMP  due
last:   SET  TX=1, +A
        JMP  idle

        .thread 1                       ; r0 = 0, r3: place to fill
        ST   r0, r0, FILL               ; before the first look of thread 0
        ST   r0, r0, TAKE
        CFG  IN1, ui3
        CFG  ISR, 8
        LDW  A, BIT in 60..521
        LDW  B, BIT/2 in 30..260
        LDW  r2, 12*BIT in 720..6252
sync:   NOW  8
        WAIT RX=1                       ; line idle
        WAIT RX=0                       ; start edge: D is its cycle
start:  GET  r1, D
        ADD  r1, r2
        SET  +B                         ; middle of the start bit
        LD   r3, r0, FILL
        JMP  P1, sync                   ; only a short pulse
        ST   r1, r3, 0
        LDI  r4, 8
bit:    SET  +A                         ; middle of a data bit
        NOP                             ; its level is visible from the next instruction on
        IN   RX
        DJNZ r4, bit
        GET  r4, ISR
        ST   r4, r3, DATA               ; this place is free even if the ring is full
        LD   r4, r0, TAKE
        SUB  r4, r3
        ANDI r4, 7                      ; 8 minus the number of waiting bytes, or 0 if none waits
        CMPI r4, 8-MOST
        JMP  Z, full                    ; r3 stays, so that `good` hands nothing over
        ADDI r3, 1
full:   SET  +A                         ; middle of the stop bit
        ANDI r3, 7
        JMP  P1, good
        JMP  sync                       ; stop bit 0: the place stays free
good:   ST   r3, r0, FILL               ; hand the byte over
        ADV  8
        WAIT RX=0                       ; the search begins 8 cycles after the middle of the stop bit
        JMP  start
