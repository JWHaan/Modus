# 0005: Old hex files and `uo5` in the assembler

After W3 and before the tests of W4. The result is in `spec/isa.md` section 6, and in the same words in `docs/ISA.md`. W4 builds both rules.

**Decided by Han on 23 December 2026:**

| Rule | Why |
|---|---|
| 1. If a program fails to assemble, the hex file of the last successful build is deleted | The assembler of W3 leaves it in place. Whoever overlooks the error message then loads the old program |
| 2. A timed program (a file with `.thread`) that uses `uo5` is refused | The pin belongs to the host link. The chip ignores the claim and sets `PIN`, so such a program could be certified but never work |

**Details added when the rules were written down:**

| Detail | Why |
|---|---|
| Rule 1 never deletes the source file | The two paths may be the same by mistake |
| Rule 1 leaves an older certificate alone | It names the hash of a file that is gone, so it cannot certify another one |
| Rule 1 does not cover a source that cannot be read or an output that cannot be written | Then no program was judged. A mistyped source name need not cost a good hex file |
| Rule 2 covers `.word` and words that no entry reaches | `.word 0x3015` is the same instruction as `CFG OUT0, uo5`. A rule for the whole file needs no analysis of paths |
| Rule 2 does not cover `.raw` files | They certify nothing. The disassembler and the tests of W3 need every legal word |
