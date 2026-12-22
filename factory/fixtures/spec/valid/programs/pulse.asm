; Fixture: drives a pin for three periods, then waits for an answer.
ADDD 3
OUTAT 1 0 0
DJNZ 2 1        ; round again
WAITE 5 1 900
SHOUT 0 3 7 521
JMP 511
