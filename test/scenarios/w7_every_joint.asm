; Four lanes on four pins, changed by the same instruction. The host starts one thread at a time, each time with the lanes one pin further on.
         .raw
         CFG  OUT0, uio0
         CFG  OUT1, uio1
         CFG  OUT2, uio2
         CFG  OUT3, uio3
         JAL  r4, begin
         CFG  OUT3, uio3
         CFG  OUT2, uio2
         CFG  OUT1, uio1
         CFG  OUT0, uio0
         JMP  again
         CFG  OUT0, uio1
         CFG  OUT1, uio2
         CFG  OUT2, uio3
         CFG  OUT3, uio4
         JAL  r4, begin
         CFG  OUT3, uio4
         CFG  OUT2, uio3
         CFG  OUT1, uio2
         CFG  OUT0, uio1
         JMP  again
         CFG  OUT0, uio2
         CFG  OUT1, uio3
         CFG  OUT2, uio4
         CFG  OUT3, uio5
         JAL  r4, begin
         CFG  OUT3, uio5
         CFG  OUT2, uio4
         CFG  OUT1, uio3
         CFG  OUT0, uio2
         JMP  again
         CFG  OUT0, uio3
         CFG  OUT1, uio4
         CFG  OUT2, uio5
         CFG  OUT3, uio6
         JAL  r4, begin
         CFG  OUT3, uio6
         CFG  OUT2, uio5
         CFG  OUT1, uio4
         CFG  OUT0, uio3
         JMP  again
         CFG  OUT0, uio4
         CFG  OUT1, uio5
         CFG  OUT2, uio6
         CFG  OUT3, uio7
         JAL  r4, begin
         CFG  OUT3, uio7
         CFG  OUT2, uio6
         CFG  OUT1, uio5
         CFG  OUT0, uio4
         JMP  again
         CFG  OUT0, uio5
         CFG  OUT1, uio6
         CFG  OUT2, uio7
         CFG  OUT3, uo0
         JAL  r4, begin
         CFG  OUT3, uo0
         CFG  OUT2, uio7
         CFG  OUT1, uio6
         CFG  OUT0, uio5
         JMP  again
         CFG  OUT0, uio6
         CFG  OUT1, uio7
         CFG  OUT2, uo0
         CFG  OUT3, uo1
         JAL  r4, begin
         CFG  OUT3, uo1
         CFG  OUT2, uo0
         CFG  OUT1, uio7
         CFG  OUT0, uio6
         JMP  again
         CFG  OUT0, uio7
         CFG  OUT1, uo0
         CFG  OUT2, uo1
         CFG  OUT3, uo2
         JAL  r4, begin
         CFG  OUT3, uo2
         CFG  OUT2, uo1
         CFG  OUT1, uo0
         CFG  OUT0, uio7
         JMP  again
         CFG  OUT0, uo0
         CFG  OUT1, uo1
         CFG  OUT2, uo2
         CFG  OUT3, uo3
         JAL  r4, begin
         CFG  OUT3, uo3
         CFG  OUT2, uo2
         CFG  OUT1, uo1
         CFG  OUT0, uo0
         JMP  again
         CFG  OUT0, uo1
         CFG  OUT1, uo2
         CFG  OUT2, uo3
         CFG  OUT3, uo4
         JAL  r4, begin
         CFG  OUT3, uo4
         CFG  OUT2, uo3
         CFG  OUT1, uo2
         CFG  OUT0, uo1
         JMP  again
         CFG  OUT0, uo2
         CFG  OUT1, uo3
         CFG  OUT2, uo4
         CFG  OUT3, uo6
         JAL  r4, begin
         CFG  OUT3, uo6
         CFG  OUT2, uo4
         CFG  OUT1, uo3
         CFG  OUT0, uo2
         JMP  again
         CFG  OUT0, uo3
         CFG  OUT1, uo4
         CFG  OUT2, uo6
         CFG  OUT3, uo7
         JAL  r4, begin
         CFG  OUT3, uo7
         CFG  OUT2, uo6
         CFG  OUT1, uo4
         CFG  OUT0, uo3
         JMP  again
         CFG  OUT0, uo4
         CFG  OUT1, uo6
         CFG  OUT2, uo7
         CFG  OUT3, uio0
         JAL  r4, begin
         CFG  OUT3, uio0
         CFG  OUT2, uo7
         CFG  OUT1, uo6
         CFG  OUT0, uo4
         JMP  again
         CFG  OUT0, uo6
         CFG  OUT1, uo7
         CFG  OUT2, uio0
         CFG  OUT3, uio1
         JAL  r4, begin
         CFG  OUT3, uio1
         CFG  OUT2, uio0
         CFG  OUT1, uo7
         CFG  OUT0, uo6
         JMP  again
         CFG  OUT0, uo7
         CFG  OUT1, uio0
         CFG  OUT2, uio1
         CFG  OUT3, uio2
         JAL  r4, begin
         CFG  OUT3, uio2
         CFG  OUT2, uio1
         CFG  OUT1, uio0
         CFG  OUT0, uo7
         JMP  again
begin:   LDW  r1, 0xa3c5
         PUT  OSR, r1             ; the data bits of OUT
         NOW  8
         SET  L0=1, L1=t
         NOW  8
         OUT  L0=n, L1=o, L2=z, L3=z
         NOW  8
         SET  L0=z, L1=1, L2=1
         NOW  8
         SET  L0=t, L2=t
         NOW  8
         SET  L0=0, L1=0, L2=0, L3=0
         NOW  8
         SET  L0=0, L1=0, L2=1, L3=z
         NOW  8
         OUT  L0=n, L1=o, L2=1, L3=z
         NOW  8
         SET  L0=z, L3=1
         NOW  8
         SET  L0=0, L2=0, L3=0
         NOW  8
         SET  L0=1, L1=1, L2=t
         NOW  8
         SET  L0=t, L1=1, L2=1, L3=0
         NOW  8
         OUT  L0=o, L1=d, L2=0, L3=1
         NOW  8
         SET  L1=z, L3=z
         NOW  8
         SET  L0=0, L1=z, L3=1
         JR   r4
again:
         NOW  8
         SET  L1=t, L2=1, L3=0
         NOW  8
         SET  L0=1, L1=1, L2=t, L3=1
         NOW  8
         OUT  L0=n, L1=n, L3=z
         NOW  8
         SET  L0=z, L1=0, L2=1, L3=z
         NOW  8
         SET  L0=t, L1=0, L2=0
         NOW  8
         SET  L0=z, L1=1, L2=z, L3=0
         NOW  8
         SET  L0=1, L1=z, L2=0, L3=0
         NOW  8
         OUT  L0=o, L1=o, L3=z
         NOW  8
         SET  L0=0, L1=1, L2=z, L3=1
         NOW  8
         SET  L0=t, L1=t, L2=t, L3=t
         NOW  8
         SET  L1=z, L2=z, L3=1
         NOW  8
         SET  L0=t, L1=0, L2=t, L3=t
         NOW  8
         OUT  L0=o, L1=n, L2=1, L3=1
         NOW  8
         SET  L0=t, L1=1, L3=t
         NOW  8
         SET  L0=0, L1=0, L2=1, L3=t
         NOW  8
         SET  L0=0, L1=1
         NOW  8
         SET  L0=0, L1=0, L2=0, L3=t
         NOW  8
         OUT  L0=o, L3=0
         NOW  8
         SET  L0=z, L3=1
         NOW  8
         SET  L0=t, L1=t, L2=t, L3=1
         NOW  8
         SET  L3=1
         NOW  8
         SET  L0=z, L1=1, L2=0, L3=1
         NOW  8
         OUT  L1=n, L2=0, L3=0
         NOW  8
         SET  L0=1, L1=0, L2=z, L3=0
         NOW  8
         SET  L0=t, L2=t, L3=0
         NOW  8
         SET  L0=0, L2=1, L3=z
         NOW  8
         SET  L0=1, L1=1, L2=t, L3=t
         NOW  8
         OUT  L0=o, L1=d, L2=1, L3=0
         NOW  8
         SET  L0=t, L1=1, L2=t, L3=1
         NOW  8
         SET  L0=z, L1=z
         NOW  8
         SET  L0=0, L1=0, L2=0, L3=t
         NOW  5                    ; from here on the deadline is too near or has passed: the action leaves as early as it can
         SET  L0=0, L1=0, L2=0, L3=0
         NOW  4
         SET  L0=1, L1=1, L2=1, L3=1
         NOW  3
         SET  L0=t, L1=t, L2=t, L3=t
         NOW  2
         SET  L0=1, L1=0, L2=1, L3=0
         NOW  1
         SET  L0=t, L1=t, L2=t, L3=t
         HALT
