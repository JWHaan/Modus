; Four blocks, one for each group of four pins. The four lanes of a thread come to a pin one after the other, and leave it in the same order for the next pin.
; After each move every lane drives 0 and 1. When all four are on one pin, they take a long turn. At last each lane tries to claim a pin of another thread, which
; changes nothing, so the last turn is on the fourth pin again. The same holds for uo5. Then the lanes leave that pin for none. In four phases each thread runs each block.
         .raw
group0:  LDI  C, 64
         JAL  r2, begin
         CFG  OUT0, uo0
         JAL  r2, touch
         CFG  OUT1, uo0
         JAL  r2, touch
         CFG  OUT2, uo0
         JAL  r2, touch
         CFG  OUT3, uo0
         JAL  r2, turn
         CFG  OUT0, uo1
         JAL  r2, touch
         CFG  OUT1, uo1
         JAL  r2, touch
         CFG  OUT2, uo1
         JAL  r2, touch
         CFG  OUT3, uo1
         JAL  r2, turn
         CFG  OUT0, uo2
         JAL  r2, touch
         CFG  OUT1, uo2
         JAL  r2, touch
         CFG  OUT2, uo2
         JAL  r2, touch
         CFG  OUT3, uo2
         JAL  r2, turn
         CFG  OUT0, uo3
         JAL  r2, touch
         CFG  OUT1, uo3
         JAL  r2, touch
         CFG  OUT2, uo3
         JAL  r2, touch
         CFG  OUT3, uo3
         JAL  r2, turn
         CFG  OUT0, uo4
         CFG  OUT1, uio1
         CFG  OUT2, uio6
         CFG  OUT3, uo7
         JAL  r2, turn
         CFG  OUT0, off
         JAL  r2, touch
         CFG  OUT1, off
         JAL  r2, touch
         CFG  OUT2, off
         JAL  r2, touch
         SET  L3=0, +A            ; low until the host stops the thread
         HALT
group1:  LDI  C, 104
         JAL  r2, begin
         CFG  OUT0, uo4
         JAL  r2, touch
         CFG  OUT1, uo4
         JAL  r2, touch
         CFG  OUT2, uo4
         JAL  r2, touch
         CFG  OUT3, uo4
         JAL  r2, turn
         CFG  OUT0, uo5
         JAL  r2, touch
         CFG  OUT1, uo5
         JAL  r2, touch
         CFG  OUT2, uo5
         JAL  r2, touch
         CFG  OUT3, uo5
         JAL  r2, turn
         CFG  OUT0, uo6
         JAL  r2, touch
         CFG  OUT1, uo6
         JAL  r2, touch
         CFG  OUT2, uo6
         JAL  r2, touch
         CFG  OUT3, uo6
         JAL  r2, turn
         CFG  OUT0, uo7
         JAL  r2, touch
         CFG  OUT1, uo7
         JAL  r2, touch
         CFG  OUT2, uo7
         JAL  r2, touch
         CFG  OUT3, uo7
         JAL  r2, turn
         CFG  OUT0, uio0
         CFG  OUT1, uio5
         CFG  OUT2, uo2
         CFG  OUT3, uio3
         JAL  r2, turn
         CFG  OUT0, off
         JAL  r2, touch
         CFG  OUT1, off
         JAL  r2, touch
         CFG  OUT2, off
         JAL  r2, touch
         SET  L3=0, +A            ; low until the host stops the thread
         HALT
group2:  LDI  C, 152
         JAL  r2, begin
         CFG  OUT0, uio0
         JAL  r2, touch
         CFG  OUT1, uio0
         JAL  r2, touch
         CFG  OUT2, uio0
         JAL  r2, touch
         CFG  OUT3, uio0
         JAL  r2, turn
         CFG  OUT0, uio1
         JAL  r2, touch
         CFG  OUT1, uio1
         JAL  r2, touch
         CFG  OUT2, uio1
         JAL  r2, touch
         CFG  OUT3, uio1
         JAL  r2, turn
         CFG  OUT0, uio2
         JAL  r2, touch
         CFG  OUT1, uio2
         JAL  r2, touch
         CFG  OUT2, uio2
         JAL  r2, touch
         CFG  OUT3, uio2
         JAL  r2, turn
         CFG  OUT0, uio3
         JAL  r2, touch
         CFG  OUT1, uio3
         JAL  r2, touch
         CFG  OUT2, uio3
         JAL  r2, touch
         CFG  OUT3, uio3
         JAL  r2, turn
         CFG  OUT0, uio4
         CFG  OUT1, uo1
         CFG  OUT2, uo6
         CFG  OUT3, uio7
         JAL  r2, turn
         CFG  OUT0, off
         JAL  r2, touch
         CFG  OUT1, off
         JAL  r2, touch
         CFG  OUT2, off
         JAL  r2, touch
         SET  L3=0, +A            ; low until the host stops the thread
         HALT
group3:  LDI  C, 208
         JAL  r2, begin
         CFG  OUT0, uio4
         JAL  r2, touch
         CFG  OUT1, uio4
         JAL  r2, touch
         CFG  OUT2, uio4
         JAL  r2, touch
         CFG  OUT3, uio4
         JAL  r2, turn
         CFG  OUT0, uio5
         JAL  r2, touch
         CFG  OUT1, uio5
         JAL  r2, touch
         CFG  OUT2, uio5
         JAL  r2, touch
         CFG  OUT3, uio5
         JAL  r2, turn
         CFG  OUT0, uio6
         JAL  r2, touch
         CFG  OUT1, uio6
         JAL  r2, touch
         CFG  OUT2, uio6
         JAL  r2, touch
         CFG  OUT3, uio6
         JAL  r2, turn
         CFG  OUT0, uio7
         JAL  r2, touch
         CFG  OUT1, uio7
         JAL  r2, touch
         CFG  OUT2, uio7
         JAL  r2, touch
         CFG  OUT3, uio7
         JAL  r2, turn
         CFG  OUT0, uo0
         CFG  OUT1, uo5
         CFG  OUT2, uio2
         CFG  OUT3, uo3
         JAL  r2, turn
         CFG  OUT0, off
         JAL  r2, touch
         CFG  OUT1, off
         JAL  r2, touch
         CFG  OUT2, off
         JAL  r2, touch
         SET  L3=0, +A            ; low until the host stops the thread
         HALT
begin:   CFG  IN0, ui4            ; HCS_N
         LDI  A, 8
         LDI  B, 16
         LDI  r3, 0x88
         NOW  8
         WAIT L0=0, edge          ; D = the cycle in which a frame of the host begins, the same for all threads
         GET  r0, ID
         LD   r0, r0, 0           ; the host says how many cycles later this thread is
         ADD  C, r0
         SET  +C
         JR   r2
touch:   ADV  48
         SET L0=1, +A
         SET L0=0, +A
         SET L1=1, +A
         SET L1=0, +A
         SET L2=1, +A
         SET L2=0, +A
         SET L3=1, +A
         SET L3=0, +A
         JR   r2
turn:    ADV  48
         PUT  OSR, r3
         CFG  OUT0, uo5
         CFG  OUT1, uo5
         CFG  OUT2, uo5
         CFG  OUT3, uo5
         SET L0=0, +A
         SET L1=1, +A
         SET L2=0, +B
         SET L3=1, +A
         SET L1=0, +A
         SET L0=1, +B
         SET L3=0, +A
         SET L2=1, +A
         SET L0=0, L1=1, +B
         SET L1=1, L2=0, +A
         SET L2=0, L3=1, +A
         SET L0=1, L2=0, +B
         SET L1=0, L3=1, +A
         SET L0=1, L3=0, +A
         SET L0=0, L1=1, L2=1, L3=1, +A
         SET L0=1, L1=0, L2=0, L3=0, +B
         SET L0=t, +A
         SET L1=t, +B
         SET L1=t, +A
         SET L2=t, +A
         SET L2=t, +B
         SET L3=t, +B
         SET L3=t, +A
         SET L0=t, +A
         SET L3=0, +B
         SET L1=z, +A
         SET L2=0, +A
         SET L0=z, +A
         SET L0=0, +B
         SET L2=z, +A
         SET L1=0, +B
         SET L3=z, +A
         OUT L0=d, +A
         OUT L1=n, +B
         OUT L0=o, +A
         OUT L1=o, +A
         OUT L1=d, +B
         OUT L0=n, +A
         OUT L1=o, +A
         OUT L0=o, +B
         JR   r2
