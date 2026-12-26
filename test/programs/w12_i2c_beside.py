"""programs/i2c.asm placed beside programs/uart.asm: the same instructions, in thread 2 and in the words behind uart.asm.

i2c.asm uses no word of M, so nothing else has to move (w12_beside.py says what spi.asm needs). Together they have 85 + 72 = 157 of 256 words.

`python test/programs/w12_i2c_beside.py MODUS_ASM` writes the files that the scenarios load; test_concurrent_uart_i2c.py compares them.
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from w12_beside import THREAD, build  # noqa: E402

NAME = "w12_i2c_beside_uart"  # in test/scenarios/
AT = r"^bit:\s+OUT\s+SDA=o, \+C.*\n"  # SCL is low and SDA has the first bit of a byte

# What thread 2 does instead of going on, in the first bit of a transfer. All are certified: they are legal programs that stall. M[18] is free, uart.asm has M[0..17].
STALLS = {
    "pause": "        ADV  600\n",  # SCL stays low for 600 more cycles in each bit
    "spin": "stall:  JMP  stall\n",
    "halt": "        HALT\n",
    "memory": "stall:  LD   r3, r1, 18\n        ST   r3, r1, 18\n        JMP  stall\n",  # the data memory in two of three slots
}
# Not legal beside uart.asm: it writes into the words in which uart.asm keeps its bytes and times.
WRONG = "        LDI  r3, 0\nstall:  ADDI r3, 1\n" + "".join(f"        ST   r3, r1, {i}\n" for i in range(18)) + "        JMP  stall\n"


def placed(source: str, base: int, stall: str = "") -> str:
    """i2c.asm for thread 2 beside an uart.asm of `base` words. `stall`: instructions for the place AT."""
    text, n = re.subn(r"^\s*\.equ OFS ", rf"        .org {base}\n\g<0>", source, count=1, flags=re.M)
    text, threads = re.subn(r"^(\s*)\.thread 0\b", rf"\g<1>.thread {THREAD}", text, flags=re.M)
    if (n, threads) != (1, 1) or re.search(r"^[^;]*\b(LD|ST)\b", source, flags=re.M) or len(re.findall(AT, text, flags=re.M)) != 1:
        raise ValueError("programs/i2c.asm no longer looks as this file expects")
    return re.sub(AT, lambda m: m[0] + stall, text, flags=re.M)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    base = json.loads((root / "programs/uart.cert.json").read_text())["words"]
    with tempfile.TemporaryDirectory() as work:
        made = build(Path(sys.argv[1]).resolve(), placed((root / "programs/i2c.asm").read_text(), base), Path(work), NAME)
    for suffix, content in zip((".hex", ".cert.json"), made):
        (root / "test/scenarios" / (NAME + suffix)).write_text(content)
