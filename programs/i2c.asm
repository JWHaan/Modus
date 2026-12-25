; I2C controller with ACK, NACK, repeated START and clock stretching: SCL on uio[2], SDA on uio[3]. Both pins are only
; ever pulled low or released. This is the program of spec/isa.md section 8.4, with a bus free time that also fits 100 kHz.
;
; A word from the host: [8:0] nine bits on SDA, bit 8 first (a 1 releases the line);
; [9] a repeated START follows; [10] a STOP follows; [11] the target must acknowledge.
; The nine bits seen on SDA go back to the host.
; After a refused word with [11] the program sends STOP. If that word does not have [10] itself, all following words up to
; and including the next one with [10] are dropped. The host must still send them. Nothing comes back for them.
; If the host is late with the next word, SCL stays low until it comes. If SCL is still low LIMIT cycles after its
; release, the thread halts with SCL released.
;
; In cycles: SCL is low for LOW and high for HIGH, and SDA changes OFS after SCL falls. As assembled 400 kHz. For 100 kHz
; the host loads LOW-OFS = 250, HIGH/2 = 150 and OFS = 50.

        .equ OFS 50
        .equ LOW 90
        .equ HIGH 60
        .equ LIMIT 30000
        .lane SDA L0
        .lane SCL L2
        .thread 0
        CFG  OUT0, uio3
        CFG  IN0, uio3
        CFG  OUT2, uio2
        CFG  IN2, uio2
        CFG  OSR, 9, msb, auto
        CFG  ISR, 9, msb, auto
        LDW  A, LOW-OFS in 16..32000
        LDW  B, HIGH/2 in 15..32000
        LDW  C, OFS in 48..32000
        LDW  r4, LIMIT
idle:   JMP  TXE, idle
        NOW  8
        SET  SDA=0               ; START
held:   SET  +B
        SET  SCL=0, +B
bit:    OUT  SDA=o, +C           ; 0 pulls low, 1 releases
        GET  r2, OSR
        SWAP r2, r2
        TSTI r2, 6               ; Z = nothing special follows
        SET  SCL=z, +A
        WAIT SCL=1, to=r4        ; a target may stretch: D is the cycle in which SCL rose
        JMP  TO, stuck
        SET  +B                  ; middle of the high time: SDA is looked at here
        SET  SCL=0, +B
        IN   SDA
        JMP  OSN, bit
        JMP  LB, nack
acked:  JMP  NZ, ends
        JMP  TXN, bit
hold:   JMP  TXE, hold           ; SCL stays low until the host sends more
        NOW  8
        SET
        JMP  bit
nack:   TSTI r2, 8
        JMP  NZ, stop            ; refused: STOP, then drop the rest of the transfer
        TSTI r2, 6
        JMP  acked
ends:   TSTI r2, 4
        JMP  NZ, stop
        JMP  TXN, again
wait:   JMP  TXE, wait           ; SCL stays low until the host sends the next address
        NOW  8
        SET
again:  SET  SDA=z, +C
        SET  SCL=z, +A
        WAIT SCL=1, to=r4
        JMP  TO, stuck
        SET  +B
        SET  SDA=0, +B           ; repeated START
        JMP  held
stop:   SET  SDA=0, +C
        SET  SCL=z, +A
        WAIT SCL=1, to=r4
        JMP  TO, stuck
        SET  +B
        SET  SDA=z, +B           ; STOP
        ADV  12
        SET  +A                  ; bus free time: START comes at the earliest 12 + LOW-OFS + about 30 cycles after STOP
flush:  TSTI r2, 4
        JMP  NZ, clear
drop:   JMP  TXE, drop
        PULL
        GET  r2, OSR
        SWAP r2, r2
        JMP  flush
clear:  CFG  OSR, 9, msb, auto   ; forget the word that was dropped last
        JMP  idle
stuck:  HALT
