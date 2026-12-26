"""programs/spi.asm placed beside programs/uart.asm: the same instructions, moved to where uart.asm leaves room.

uart.asm has the words 0 to 84, the threads 0 and 1 and M[0..17]. So spi.asm goes to the words behind it, to thread 2, and its four words M[1..4] go to M[18..21].
It also reads the word behind those, here M[22], and does not use the value.
Nothing else changes: no instruction is added or left out, so no time changes. The pins are different anyway (spec/architecture.md section 6).
As they are, the two programs cannot run together: all threads share M (spec/isa.md section 2), and both use M[1..4].

`python test/programs/w12_beside.py MODUS_ASM` writes the files that the scenarios load; test_concurrent_uart_spi.py compares them.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

THREAD, MOVE = 2, 17
AT = r"^\s+OUT\s+MOSI=d, SCK=0, \+A(?!, in).*\n"  # mode 3: the first edge of SCK in a frame. With a first bit of 0, CS, MOSI and SCK have then moved to 0, each of them once

# What thread 2 does instead of going on, from the first edge of SCK in a frame on. All are certified: they are legal programs that stall.
STALLS = {
    "pause": "        ADV  600\n",  # SCK stands still for 600 more cycles in each frame
    "wait": "        WAIT MISO=0\n        ADV  40\n",  # for ever, while MISO stays 1
    "spin": "stuck:  JMP  stuck\n",
    "halt": "        HALT\n",
    "memory": "stuck:  LD   r4, r1, 18\n        ST   r4, r1, 18\n        JMP  stuck\n",  # the data memory in two of three slots
}
FILES = {"w12_spi_beside_uart": None, "w12_spi_stuck": "wait"}  # in test/scenarios/


def placed(source: str, base: int, stall: str | None = None, move: int = MOVE) -> str:
    """spi.asm for thread 2 beside an uart.asm of `base` words. `move=0` leaves its data where it is, which is wrong on purpose."""
    text, n = re.subn(r"^\s*\.equ H ", rf"        .org {base}\n\g<0>", source, count=1, flags=re.M)
    text, threads = re.subn(r"^(\s*)\.thread 0\b", rf"\g<1>.thread {THREAD}", text, flags=re.M)
    text, words = re.subn(r"\b((?:LD|ST)\s+r\d, r\d, )(\d+)", lambda m: f"{m[1]}{int(m[2]) + move}", text)
    if (n, threads) != (1, 4) or not words or len(re.findall(AT, text, flags=re.M)) != 1:
        raise ValueError("programs/spi.asm no longer looks as this file expects")
    return re.sub(AT, lambda m: m[0] + STALLS[stall], text, flags=re.M) if stall else text


def build(assembler: str | Path, text: str, folder: Path, name: str) -> tuple[str, str]:
    """(hex file, certificate) of `text`. The certificate names no path, so it is the same everywhere."""
    (folder / f"{name}.asm").write_text(text)
    subprocess.run([str(assembler), "build", f"{name}.asm", "-o", f"{name}.hex", "--cert", f"{name}.cert.json"], cwd=folder, check=True, timeout=60)
    return (folder / f"{name}.hex").read_text(), (folder / f"{name}.cert.json").read_text()


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    base = json.loads((root / "programs/uart.cert.json").read_text())["words"]
    with tempfile.TemporaryDirectory() as work:
        for file, how in FILES.items():
            made = build(Path(sys.argv[1]).resolve(), placed((root / "programs/spi.asm").read_text(), base, how), Path(work), file)
            for suffix, content in zip((".hex", ".cert.json"), made):
                (root / "test/scenarios" / (file + suffix)).write_text(content)
