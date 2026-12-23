"""W4: random programs from a fixed seed. Whether they are good is for w4_rules.py to say, not for this file.

The mixture is made so that about a quarter are good, many of them with only a few spare cycles.
"""
from __future__ import annotations

import random
from collections.abc import Iterator

from w4_rules import CONDITIONS, Program, assemble, is_clear

TIMED = ["SET", "OUT L0=d", "SET L2=1", "OUT L1=n, peek", "SET in", "WAIT L0=1", "WAIT L1=0, edge", "WAIT L3=1, to=r4"]
OTHERS = [
    "NOP", "BIT", "PULL", "PUSH", "IN L1", "GET r2, S", "PUT OSR, r2", "CMPI r1, 3", "TSTI r3, 1", "LTU A, B", "CMP r1, C", "ST r1, r2, 3",
    "LD r2, r3, 0", "ADD r2, r3", "CRC r2, r3", "XOR r3, r3", "MOV r1, r1", "MOV A, A", "CFG INLANE, L2", "CFG IN1, ui3", "CFG OUT1, off",
]  # fmt: skip
ON_STEPS = ["MOV {a}, {b}", "SHR {a}, {a}", "ADDI {a}, 5", "ADDI {a}, -3", "ANDI {a}, 63", "LDI {a}, 30", "LDIH {a}, 0", "SWAP {a}, {b}", "DJNZ {a}, {t}"]


def _block(rng: random.Random, name: str, thread: int, difficulty: float) -> list[str]:
    pins = [f"uio{thread * 2}", f"uio{thread * 2 + 1}", f"uo{thread}"]  # so that threads rarely meet on a pin
    lines = [f"CFG OUT{rng.randrange(4)}, {rng.choice(pins)}" for _ in range(rng.randrange(3))]
    size = rng.randint(3, 12)
    for register in "ABC":
        value = rng.randint(6, 14) * rng.choice([1, 2, 4, 8]) + rng.randrange(4)
        kind = rng.random()
        if kind < 0.45:
            lines.append(f"LDW {register}, {value}")
        elif kind < 0.9:
            lines.append(f"LDW {register}, {value} in {max(0, value - rng.randrange(9))}..{value + rng.choice([0, 1, 7, 300, 32766 - value + rng.randrange(-6, 9)])}")
        elif kind < 0.95:
            lines.append(f"LDI {register}, {value}")
    if rng.random() < 0.2:
        lines.append(f"LDW r{rng.randrange(1, 5)}, {rng.randrange(300)}" + rng.choice(["", " in 0..999"]))
    if rng.random() < 0.3:  # a step that is worked out
        a = rng.choice("ABC")
        source = rng.choice([f"LDW r1, {rng.randint(44, 90)} in 44..{rng.choice([90, 255, 256, 700])}", f"LDW r1, {rng.randint(16, 200)}"])
        rules = [f"SHR {a}, r1", f"MOV {a}, r1", "ADDI {0}, 9", "ADDI {0}, -9", "ANDI {0}, 60", "LDIH {0}, 0", "LDIH {0}, 1", "MOV {0}, {0}", "SHR {0}, {0}"]
        rules += ["ADDI {0}, 30", "CMPI {0}, 1", "SWAP {0}, {0}", "DJNZ r2, {1}"]
        lines += [source, rng.choice(rules[:2]), *(rule.format(a, f"{name}0") for rule in rng.choices(rules[2:], k=rng.randint(1, 4)))]
    if rng.random() < 0.97:
        lines.append(f"NOW {rng.choice([6, 7, 8, 12, 16, 20, 40])}")
    body: list[str] = []
    here = [f"{name}{i}" for i in range(size)]
    for i in range(size):
        roll, text = rng.random(), "NOP"
        if roll < 0.50:
            text = rng.choice(TIMED)
            if rng.random() < 0.96:
                step = rng.choice(["+A", "+A", "+B", "+C"])
                text += f"{',' if ' ' in text else ''} {step}"
        elif roll < 0.62:
            text = rng.choice(OTHERS)
        elif roll < 0.74:
            target = rng.choice(here[: i + 1] if rng.random() < 0.7 else here)
            text = f"JMP {rng.choice(CONDITIONS)}, {target}" if rng.random() < 0.8 else f"DJNZ r{rng.randrange(5)}, {target}"
        elif roll < 0.82:
            text = f"ADV {rng.choice([1, 4, 8, 9, 20])}"
        elif roll < 0.88:
            text = f"NOW {rng.choice([6, 8, 9, 14, 30])}"
        elif roll < 0.94:
            text = f"JAL r{rng.choice([1, 1, 2])}, {name}sub"
        elif roll < 0.94 + 0.04 * difficulty:
            a, b = rng.choice("ABC"), rng.choice("ABC")
            text = rng.choice(ON_STEPS).format(a=a, b=b, t=rng.choice(here))
        elif roll < 0.94 + 0.05 * difficulty:
            text = rng.choice(["PUT D, r1", "JR r1", "JR r2", "HALT", ".word 0xE000", f".word 0x{0x8000 | rng.randrange(48):04x}"])
        body.append(f"{here[i]}: {text}")
    lines += body + [rng.choice([f"JMP {rng.choice(here)}", "HALT", "HALT", f"JMP {here[0]}"])]
    if rng.random() < 0.02:
        lines.pop()  # runs into the next block, or out of the file
    lines += [f"{name}sub: {rng.choice(['NOP', 'SET +A', 'ADV 8', 'ADV 12', 'WAIT L2=0, +B'])}", rng.choice(["NOP", "ADV 4", "SET +C"])]
    return lines + [f"JR {'r1' if rng.random() < 0.9 else 'r2'}"]


def program(rng: random.Random) -> list[str]:
    lines = [f".org {rng.choice([1, 16, 100])}"] if rng.random() < 0.3 else []
    difficulty = rng.choice([0, 0, 0, 1, 3])
    for i in range(rng.choice([1, 1, 1, 1, 2, 3])):
        thread = rng.randrange(4)
        block = _block(rng, f"b{i}_", thread, difficulty)
        lines += [""] * rng.randrange(2) + [f".thread {thread}", *block]
    # A word written as a number means the same as the statement (section 7.3 speaks of instructions, not of text).
    if rng.random() < 0.3:
        whole = assemble(lines)
        for word, n in zip(whole.words, whole.lines):
            label, colon, text = lines[n - 1].rpartition(": ")
            if whole.lines.count(n) == 1 and not text.startswith(".") and rng.random() < 0.3:
                lines[n - 1] = f"{label}{colon}.word 0x{word:04x}"
    return lines


def programs(seed: int, count: int) -> Iterator[tuple[list[str], Program]]:
    """`count` programs whose verdict does not depend on what the text leaves open."""
    rng = random.Random(seed)
    while count:
        source = program(rng)
        parsed = assemble(source)
        if is_clear(parsed):
            count -= 1
            yield source, parsed
