; Each run of a thread takes the next illegal word. It must halt there. If it does not, it leaves a word in the data memory.
         .raw
         GET  r1, ID
         LD   r3, r1, 0
         ADDI r3, 8
         ST   r3, r1, 0
         LDI  r0, 6               ; wrong: for a word that is taken for JR r0
         JR   r3
wrong:   ST   r0, r1, 4
         HALT
         .word 0x2004
         JAL  r2, wrong
         .word 0x2002
         JAL  r2, wrong
         .word 0x2001
         JAL  r2, wrong
         .word 0x6d00
         JAL  r2, wrong
         .word 0x7f00
         JAL  r2, wrong
         .word 0xfd00
         JAL  r2, wrong
         .word 0x3d00
         JAL  r2, wrong
         .word 0x7d80
         JAL  r2, wrong
         .word 0x7d40
         JAL  r2, wrong
         .word 0x7d20
         JAL  r2, wrong
         .word 0x7d10
         JAL  r2, wrong
         .word 0x7d08
         JAL  r2, wrong
         .word 0x7d04
         JAL  r2, wrong
         .word 0x7d02
         JAL  r2, wrong
         .word 0x7d01
         JAL  r2, wrong
         .word 0xe800
         JAL  r2, wrong
         .word 0xe000
         JAL  r2, wrong
         .word 0x6002
         JAL  r2, wrong
         .word 0x6001
         JAL  r2, wrong
         .word 0xe100
         JAL  r2, wrong
         .word 0x6102
         JAL  r2, wrong
         .word 0x6101
         JAL  r2, wrong
         .word 0xe200
         JAL  r2, wrong
         .word 0x6202
         JAL  r2, wrong
         .word 0x6201
         JAL  r2, wrong
         .word 0xe300
         JAL  r2, wrong
         .word 0x6302
         JAL  r2, wrong
         .word 0x6301
         JAL  r2, wrong
         .word 0xe400
         JAL  r2, wrong
         .word 0x6c00
         JAL  r2, wrong
         .word 0x6402
         JAL  r2, wrong
         .word 0x6401
         JAL  r2, wrong
         .word 0xe500
         JAL  r2, wrong
         .word 0x6502
         JAL  r2, wrong
         .word 0x6501
         JAL  r2, wrong
         .word 0xe600
         JAL  r2, wrong
         .word 0x6e00
         JAL  r2, wrong
         .word 0x6602
         JAL  r2, wrong
         .word 0x6601
         JAL  r2, wrong
         .word 0xe700
         JAL  r2, wrong
         .word 0x6f00
         JAL  r2, wrong
         .word 0x6702
         JAL  r2, wrong
         .word 0x6701
         JAL  r2, wrong
         .word 0xe800
         JAL  r2, wrong
         .word 0x6802
         JAL  r2, wrong
         .word 0x6801
         JAL  r2, wrong
         .word 0xe900
         JAL  r2, wrong
         .word 0x6902
         JAL  r2, wrong
         .word 0x6901
         JAL  r2, wrong
         .word 0xea00
         JAL  r2, wrong
         .word 0x6a02
         JAL  r2, wrong
         .word 0x6a01
         JAL  r2, wrong
         .word 0xeb00
         JAL  r2, wrong
         .word 0x6b02
         JAL  r2, wrong
         .word 0x6b01
         JAL  r2, wrong
         .word 0xf000
         JAL  r2, wrong
         .word 0x7040
         JAL  r2, wrong
         .word 0x7020
         JAL  r2, wrong
         .word 0x7010
         JAL  r2, wrong
         .word 0x7008
         JAL  r2, wrong
         .word 0xf400
         JAL  r2, wrong
         .word 0x7440
         JAL  r2, wrong
         .word 0x7420
         JAL  r2, wrong
         .word 0x7410
         JAL  r2, wrong
         .word 0x7408
         JAL  r2, wrong
         .word 0xf800
         JAL  r2, wrong
         .word 0x7880
         JAL  r2, wrong
         .word 0x7840
         JAL  r2, wrong
         .word 0x7820
         JAL  r2, wrong
         .word 0x7810
         JAL  r2, wrong
         .word 0x7808
         JAL  r2, wrong
         .word 0x7804
         JAL  r2, wrong
         .word 0x7802
         JAL  r2, wrong
         .word 0x7801
         JAL  r2, wrong
         .word 0xf900
         JAL  r2, wrong
         .word 0x7980
         JAL  r2, wrong
         .word 0x7940
         JAL  r2, wrong
         .word 0x7920
         JAL  r2, wrong
         .word 0x7910
         JAL  r2, wrong
         .word 0x7908
         JAL  r2, wrong
         .word 0x7904
         JAL  r2, wrong
         .word 0x7902
         JAL  r2, wrong
         .word 0x7901
         JAL  r2, wrong
         .word 0xfa00
         JAL  r2, wrong
         .word 0x7e00
         JAL  r2, wrong
         .word 0x7a80
         JAL  r2, wrong
         .word 0x7a40
         JAL  r2, wrong
         .word 0x7a20
         JAL  r2, wrong
         .word 0x7a10
         JAL  r2, wrong
         .word 0x7a08
         JAL  r2, wrong
         .word 0x7a04
         JAL  r2, wrong
         .word 0x7a02
         JAL  r2, wrong
         .word 0x7a01
         JAL  r2, wrong
         .word 0xfb00
         JAL  r2, wrong
         .word 0x3b00
         JAL  r2, wrong
         .word 0x7b20
         JAL  r2, wrong
         .word 0x7b10
         JAL  r2, wrong
         .word 0x7b08
         JAL  r2, wrong
         .word 0x7b04
         JAL  r2, wrong
         .word 0x7b02
         JAL  r2, wrong
         .word 0x7b01
         JAL  r2, wrong
         .word 0xfc00
         JAL  r2, wrong
         .word 0x3c00
         JAL  r2, wrong
         .word 0x7c10
         JAL  r2, wrong
         .word 0x7c08
         JAL  r2, wrong
         .word 0x7c04
         JAL  r2, wrong
         .word 0x7c02
         JAL  r2, wrong
         .word 0x7c01
         JAL  r2, wrong
         .word 0xf100
         JAL  r2, wrong
         .word 0x3e00
         JAL  r2, wrong
         .word 0x3f00
         JAL  r2, wrong
         .word 0x7005
         JAL  r2, wrong
         .word 0x7006
         JAL  r2, wrong
         .word 0x7007
         JAL  r2, wrong
         .word 0x7402
         JAL  r2, wrong
         .word 0x7403
         JAL  r2, wrong
         .word 0x7404
         JAL  r2, wrong
         .word 0x7405
         JAL  r2, wrong
         .word 0x7406
         JAL  r2, wrong
         .word 0x7407
         JAL  r2, wrong
