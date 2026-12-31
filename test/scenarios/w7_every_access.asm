; Four threads use the data memory in 80 cycles without a pause, then not for 4 cycles.
         .raw
         GET  r2, ID
         SWAP r2, r2
         SHR  r2, r2
         SHR  r2, r2
         SHR  r2, r2
         SHR  r2, r2
         ADDI r2, -128            ; 16 words for each thread, from 128 on
loop:
         ST   r3, r2, 0
         LD   r1, r2, 0
         ST   r3, r2, 1
         LD   r1, r2, 1
         ST   r3, r2, 2
         LD   r1, r2, 2
         ST   r3, r2, 3
         LD   r1, r2, 3
         ST   r3, r2, 4
         LD   r1, r2, 4
         ST   r3, r2, 5
         LD   r1, r2, 5
         ST   r3, r2, 6
         LD   r1, r2, 6
         ST   r3, r2, 7
         LD   r1, r2, 7
         ST   r3, r2, 8
         LD   r1, r2, 8
         ST   r3, r2, 9
         LD   r1, r2, 9
         JMP  loop
         HALT
