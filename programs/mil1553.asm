; MIL-STD-1553B remote terminal: RXP on ui[2], RXN on ui[7], TXP on uo[6], TXN on uo[7]. uio[7] is a scratch pin, nothing may be connected to it.
;
; The first word from the host is the status word without flags: the address in bits 15 to 11. Every later one is a data word to
; transmit. A valid command for this address or for 31 gives as results the command, each valid data word up to the first fault,
; and a code: bit 0 is a message error, bit 1 a broadcast. The status word on the bus never needs a flag: with a message error
; or a broadcast there is no answer, and the next command clears both.
;
; Every word has its own time base, the crossing in the middle of its sync. Counted from there, the first bit begins at 90, the
; parity bit has its middle at 1,080, and the sync of a word that follows directly has its middle at 1,200. Each half of a bit is
; looked at in its middle. The answer has its first crossing 360 cycles after the last parity middle, or 405 after a transmit command.
;
; The scratch pin holds the broadcast bit from the command on, so that it is in every snapshot. An error puts a 1 there after it was read.
; The 0 for "no error" is the level of RXP that has just been found quiet, in the same snapshot.
;
; r0: status word, r1: parity, r2: the constant 1, r3: bits left, r4: 0 while a command is received, 1 for data, bit 2 is set if we
; must transmit, A: half a bit, B: the command, its bits 4 to 0 count down the words left (0 is 32), C: return address

        .equ HALF 30
        .equ EARLY 75                   ; a level of 90 +-9 is still there, one of 60 +-9 is over
        .equ PULSE 45                   ; a glitch is over, the message behind it has not begun
        .equ LAST 1095                  ; second look at the parity bit
        .equ MARK 1159                  ; the broadcast bit goes to the scratch pin
        .equ NEXT 1185                  ; 15 before the middle of the next sync
        .equ OVER 1140                  ; a word too many would have begun at 1,110
        .org 85
        .lane P L0                      ; RXP and TXP
        .lane N L1                      ; RXN and TXN
        .lane SCR L2

        .thread 2
        CFG  OUT0, uo6
        CFG  OUT1, uo7
        CFG  OUT2, uio7
        CFG  IN0, ui2
        CFG  IN1, ui7
        CFG  IN2, uio7
        NOW  8
        SET  P=0, N=0, SCR=0
        LDW  A, HALF
        LDI  r2, 1
        CFG  OSR, 16, msb
own:    JMP  TXE, own
        PULL
        GET  r0, OSR
        JMP  quiet

wbad:   CMPI r4, 0                      ; a word is not valid
        JMP  Z, quiet                   ; it was the command
bad:    CFG  ISR, 16, msb               ; forgets the bits of a broken word
        IN   SCR                        ; broadcast
        NOW  8
        SET  SCR=1
        SET  +A
        NOP                             ; the snapshot is not visible sooner
        IN   SCR                        ; error
        PUSH

quiet:  NOW  8                          ; inside a message one line is always 1
        SET
        ADV  1
        JMP  P0, quiet
        JMP  P1, quiet
rise:   WAIT P=1
        ADV  PULSE
        SET  SCR=0
        ADV  1
        JMP  P0, long
        JMP  rise                       ; only a glitch
long:   ADV  EARLY-PULSE-1
        SET
        NOP
        JMP  P0, first
        JMP  quiet                      ; the first half of the sync is too short
first:  WAIT P=0, to=A
        JMP  TO, quiet                  ; too long
        LDI  r4, 0
        ADV  EARLY
        SET
        NOP
        JMP  P1, second
        JMP  quiet                      ; the second half is too short: this was no command sync
second: JAL  C, word
        GET  B, ISR
        MOV  r4, B
        XOR  r4, r0
        SWAP r4, r4
        TSTI r4, 0xF8
        JMP  Z, mine
        SWAP r4, B
        ANDI r4, 0xF8
        CMPI r4, 0xF8
        JMP  NZ, quiet                  ; for another terminal
        ADV  MARK-LAST
        SET  SCR=1
take:   PUSH
        SWAP r4, B
        TSTI r4, 4                      ; T/R
        ADV  NEXT-MARK
        JMP  NZ, over

data:   SET                             ; the sync of a data word must be in its first half
        NOP
        JMP  P1, middle
        JMP  bad
middle: WAIT P=1, to=A
        JMP  TO, bad
        LDI  r4, 1
        ADV  EARLY
        SET
        NOP
        JMP  P0, body
        JMP  bad
body:   JAL  C, word
        PUSH
        ADDI B, -1
        TSTI B, 31
        JMP  Z, end
        ADV  NEXT-LAST
        JMP  data
mine:   ADV  MARK-LAST
        JMP  take

end:    ADV  OVER-LAST
over:   SET                             ; the bus must be quiet now
        NOP
        JMP  P0, bad                    ; too many words
        JMP  P1, bad
        IN   SCR                        ; broadcast
        IN   P                          ; no error: the 0 of the quiet bus
        PUSH
        JMP  P2, quiet                  ; no answer to a broadcast

        PUT  OSR, r0
        ADV  360-3*HALF-(OVER-1080)
        SET  P=1, N=0                   ; status word
        ADV  3*HALF
        SET  P=0, N=1
        JAL  C, send
        TSTI r4, 4
        JMP  Z, rest
reply:  SET  P=0, N=1, +A               ; data word
        CFG  OSR, 16, msb
        PULL
        ADV  3*HALF
        SET  P=1, N=0
        JAL  C, send
        ADDI B, -1
        TSTI B, 31
        JMP  NZ, reply
rest:   SET  P=0, N=0, +A
        CFG  OSR, 16, msb
        JMP  quiet

send:   LDI  r1, 1                      ; sends OSR and the parity bit, from the middle of the sync on
        ADV  2*HALF
sbit:   OUT  P=d, N=n, +A, peek
        OUT  P=n, N=d, +A
        CRC  r1, r2                     ; r1: 1 if the number of ones so far is even
        JMP  OSN, sbit
        CFG  OSR, 1, msb
        PUT  OSR, r1
        OUT  P=d, N=n, +A, peek
        OUT  P=n, N=d, +A
        JR   C

word:   CFG  ISR, 16, msb               ; receives 16 bits into ISR and checks the parity bit; D is EARLY after the middle of the sync
        LDI  r1, 0
        LDI  r3, 16
bit:    SET  +A                         ; first half
        NOP
        IN   P
        SET  +A                         ; second half: the other line must be 1
        CRC  r1, r2                     ; r1: 1 if the number of ones so far is odd
        JMP  LB, one
        JMP  P0, next
        JMP  wbad
one:    JMP  P1, next
        JMP  wbad
next:   DJNZ r3, bit
        SET  +A                         ; parity bit; another IN would clear ISR
        NOP
        JMP  P0, odd
        SET  +A
        CMPI r1, 1
        JMP  NZ, wbad
        JMP  P0, valid
        JMP  wbad
odd:    SET  +A
        CMPI r1, 0
        JMP  NZ, wbad
        JMP  P1, valid
        JMP  wbad
valid:  JR   C
