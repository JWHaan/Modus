; Every fault that a thread can set, isa.md section 2. All four threads run it.
         .raw
         CFG  OUT0, uo5           ; PIN: the pin of the host link
         NOW  0
         SET                      ; LATE: D is 4 cycles before this slot
         PULL                     ; UNDER: TX is empty
         PUSH
         PUSH
         PUSH
         PUSH
         PUSH                     ; OVER: RX has 4 words
         .word 0xE000             ; ILL
; MSB first: the first bit of a word is the one below the threshold, and comes straight from TX. Each thread has four of the 16 thresholds.
         LDW  r6, 0x8A5A          ; thread 0
         LDI  r7, 1
         CFG  OSR, 1, msb, auto
         BIT
         CRC  r7, r6
         CFG  OSR, 5, msb, auto
         BIT
         CRC  r7, r6
         CFG  OSR, 9, msb, auto
         BIT
         CRC  r7, r6
         CFG  OSR, 13, msb, auto
         BIT
         CRC  r7, r6
         LDI  r0, 0
         ST   r7, r0, 0
         HALT
         LDW  r6, 0x8A5A          ; thread 1
         LDI  r7, 2
         CFG  OSR, 2, msb, auto
         BIT
         CRC  r7, r6
         CFG  OSR, 6, msb, auto
         BIT
         CRC  r7, r6
         CFG  OSR, 10, msb, auto
         BIT
         CRC  r7, r6
         CFG  OSR, 14, msb, auto
         BIT
         CRC  r7, r6
         LDI  r0, 1
         ST   r7, r0, 0
         HALT
         LDW  r6, 0x8A5A          ; thread 2
         LDI  r7, 3
         CFG  OSR, 3, msb, auto
         BIT
         CRC  r7, r6
         CFG  OSR, 7, msb, auto
         BIT
         CRC  r7, r6
         CFG  OSR, 11, msb, auto
         BIT
         CRC  r7, r6
         CFG  OSR, 15, msb, auto
         BIT
         CRC  r7, r6
         LDI  r0, 2
         ST   r7, r0, 0
         HALT
         LDW  r6, 0x8A5A          ; thread 3
         LDI  r7, 4
         CFG  OSR, 4, msb, auto
         BIT
         CRC  r7, r6
         CFG  OSR, 8, msb, auto
         BIT
         CRC  r7, r6
         CFG  OSR, 12, msb, auto
         BIT
         CRC  r7, r6
         CFG  OSR, 16, msb, auto
         BIT
         CRC  r7, r6
         LDI  r0, 3
         ST   r7, r0, 0
         HALT
