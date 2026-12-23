"""W3: every one of the 65,536 words, in both directions.

All expected values come from spec/isa.md: section 3 (encodings), 4.2 (lane codes), 5.3 (selectors, conditions),
5.4 (configuration) and 6 (language). They are written down here a second time, by hand: neither the generated
table nor the candidate is asked. `statement` goes from a word to source, `encode` from source to a word.
"""
from __future__ import annotations

import re

import pytest

STEPS = ["", "+A", "+B", "+C"]
ALU = "MOV ADD SUB AND OR XOR SHL SHR CRC SWAP CMP LTU".split()  # 0110 0000 to 0110 1011
IMMEDIATE = {0x4: ("LDI", "LDIH"), 0x5: ("ADDI", "CMPI"), 0xD: ("ANDI", "TSTI")}  # bit 8 selects
GET = ["D", "OSR", "ISR", "S", "ID"]
CONDITIONS = "AL Z NZ TO NTO LB NLB TXE RXF OSN P0 P1 P2 P3 TXN MORE".split()
FIXED = {0x7800: "PULL", 0x7900: "PUSH", 0x7A00: "BIT", 0x7D00: "HALT"}
REGISTERS = {**{f"R{i}": i for i in range(8)}, "A": 5, "B": 6, "C": 7}
OUT_PINS = {**{f"UO{i}": 0x10 | i for i in range(8)}, **{f"UIO{i}": 0x18 | i for i in range(8)}}  # [4] maps the lane
IN_PINS = {**{f"UI{i}": i for i in range(8)}, **{f"UIO{i}": 8 | i for i in range(8)}}


def is_off(word: int) -> bool:
    """CFG OUTn with [4] = 0. Section 5.4: bits [3:0] are ignored. The text does not say what `off` writes there, so any
    of these 16 words may be the one that `off` stands for. The other 15 must be `.word`, or the round trip fails."""
    return word & 0xFCF0 == 0x3000


def statement(word: int, target: str) -> str | None:
    """The source of a word, or None if it is illegal or if no statement produces it."""
    top, low = word >> 12, word & 0xFF
    lanes = [(i, word >> (6 - 2 * i) & 3) for i in range(4)]
    step, d3, s3 = STEPS[word >> 8 & 3], word >> 9 & 7, word >> 2 & 7
    if top in (0, 1):
        flag = word >> 11 & 1
        if top == 0:
            if flag and all(code != 3 for _, code in lanes):
                return None  # section 6: m = 1 without a toggle has no statement
            names = [["", "0", "1", "t" if flag else "z"]] * 4
        else:
            names = [["", "d", "n", "o"]] * 2 + [["", "0", "1", "z"]] * 2
        items = [f"L{i}={names[i][code]}" for i, code in lanes if code]
        items += [step] if step else []
        items += ["in"] if word >> 10 & 1 else []
        items += ["peek"] if top == 1 and not flag else []
        if top == 1 and not items:
            return None  # the grammar wants at least one item after OUT
        return f"{'OUT' if top else 'SET'} {', '.join(items)}".strip()
    if top == 2:
        if word & 7:
            return None
        text = f"WAIT L{word >> 6 & 3}={word >> 10 & 1}"
        text += f", {step}" if step else ""
        text += ", edge" if word >> 11 & 1 else ""
        return text + (f", to=r{word >> 3 & 7}" if word >> 3 & 7 else "")
    if top == 3:
        reg = word >> 8 & 15
        if reg < 4:
            pin = [name for name, code in OUT_PINS.items() if code == low]
            return f"CFG OUT{reg}, {pin[0].lower()}" if pin else None
        if reg < 8:
            pin = [name for name, code in IN_PINS.items() if code == low]
            return f"CFG IN{reg - 4}, {pin[0].lower()}" if pin else None
        if reg < 10 and low < 64:
            msb, auto = ", msb" if low & 16 else "", ", auto" if low & 32 else ""
            return f"CFG {('OSR', 'ISR')[reg - 8]}, {(low & 15) + 1}{msb}{auto}"
        return f"CFG INLANE, L{low}" if reg == 10 and low < 4 else None
    if top in IMMEDIATE:
        name = IMMEDIATE[top][word >> 8 & 1]
        return f"{name} r{d3}, {low - 256 if name == 'ADDI' and low > 127 else low}"
    if top == 6:
        op = word >> 8 & 15
        return f"{ALU[op]} r{low >> 5}, r{s3}" if op < len(ALU) and not word & 3 else None
    if top == 7:
        reg, selector = word >> 7 & 7, word & 7
        if word in FIXED:
            return FIXED[word]
        if word & 0xFC78 == 0x7000 and selector < 5:
            return f"GET r{reg}, {GET[selector]}"
        if word & 0xFC78 == 0x7400 and selector < 2:
            return f"PUT {GET[selector]}, r{reg}"
        if word & 0xFF3F == 0x7B00:
            return f"IN L{low >> 6}"
        return f"JR r{low >> 5}" if word & 0xFF1F == 0x7C00 else None
    if top == 8:
        condition = CONDITIONS[word >> 8 & 15]
        return f"JMP {target}" if condition == "AL" else f"JMP {condition}, {target}"
    if top == 9:
        return f"{'JAL' if word >> 11 & 1 else 'DJNZ'} r{word >> 8 & 7}, {target}"
    if top == 10:
        return f"{'ST' if word >> 11 & 1 else 'LD'} r{word >> 8 & 7}, r{low >> 5}, {word & 31}"
    if top in (11, 12):
        return f"{'NOW' if top == 11 else 'ADV'} {word & 0xFFF}"
    return None  # 1110 and 1111 are free


# --- from source to a word, for the text that the disassembler writes --------------------------------


class NotInLanguage(Exception):
    pass


def need(condition: object) -> None:
    if not condition:
        raise NotInLanguage


def number(text: str, low: int, high: int) -> int:
    match = re.fullmatch(r"(-?)\s*(?:0X([0-9A-F]+)|([0-9]+))", text)
    need(match)
    value = int(match[2], 16) if match[2] else int(match[3])
    value = -value if match[1] else value
    need(low <= value <= high)
    return value


def pick(table, name: str) -> int:
    table = table if isinstance(table, dict) else {n: i for i, n in enumerate(table)}
    need(name in table)
    return table[name]


def encode(text: str, labels: dict[str, int]) -> list[int]:
    """The words of one statement as the grammar of section 6 has it. Raises NotInLanguage for anything else."""
    need(text.isascii())  # upper() turns some other letters into ASCII ones
    op, _, rest = text.strip().partition(" ")
    op, exact = op.upper(), [a.strip() for a in rest.split(",")] if rest.strip() else []
    args = [a.upper() for a in exact]
    lane = ["L0", "L1", "L2", "L3"]

    def count(n: int) -> None:
        need(len(args) == n)

    if op == ".WORD":
        count(1)
        need(not args[0].startswith("-"))  # `num`, not `expr`: no sign, not even -0
        return [number(args[0], 0, 0xFFFF)]
    if op in ("SET", "OUT"):
        need(args or op == "SET")
        need(len(set(args)) == len(args))
        codes, step, flags = {}, 0, set()
        for item in args:
            if item in ("IN", "PEEK"):
                flags.add(item)
            elif item in STEPS[1:]:
                need(step == 0)
                step = STEPS.index(item)
            else:
                name, _, value = item.partition("=")
                i = pick(lane, name.strip())
                need(i not in codes)
                codes[i] = value.strip()
        if op == "SET":
            need("PEEK" not in flags and not {"Z", "T"} <= set(codes.values()))
            tables, flag = [{"0": 1, "1": 2, "Z": 3, "T": 3}] * 4, "T" in codes.values()
        else:
            tables, flag = [{"D": 1, "N": 2, "O": 3}] * 2 + [{"0": 1, "1": 2, "Z": 3}] * 2, "PEEK" not in flags
        word = (0x1000 if op == "OUT" else 0) | flag << 11 | ("IN" in flags) << 10 | step << 8
        return [word | sum(pick(tables[i], v) << (6 - 2 * i) for i, v in codes.items())]
    if op == "WAIT":
        need(args)
        name, _, level = args[0].partition("=")
        word, seen = 0x2000 | pick(["0", "1"], level.strip()) << 10 | pick(lane, name.strip()) << 6, set()
        for item in args[1:]:
            kind = "TO" if item.startswith("TO=") else "STEP" if item in STEPS[1:] else item
            need(kind in ("TO", "STEP", "EDGE") and kind not in seen)
            seen.add(kind)
            if kind == "TO":
                register = pick(REGISTERS, item[3:].strip())
                need(register)
                word |= register << 3
            else:
                word |= 0x800 if kind == "EDGE" else STEPS.index(item) << 8
        return [word]
    if op == "CFG":
        need(len(args) >= 2)
        reg = pick("OUT0 OUT1 OUT2 OUT3 IN0 IN1 IN2 IN3 OSR ISR INLANE".split(), args[0])
        if reg in (8, 9):
            need(len(args) <= 4 and set(args[2:]) <= {"MSB", "AUTO"} and len(set(args[2:])) == len(args) - 2)
            value = number(args[1], 1, 16) - 1 | ("MSB" in args) << 4 | ("AUTO" in args) << 5
        else:
            count(2)
            value = pick({**OUT_PINS, "OFF": 0} if reg < 4 else IN_PINS if reg < 8 else lane, args[1])
        return [0x3000 | reg << 8 | value]
    if op == "LDW":
        count(2)
        register, value = pick(REGISTERS, args[0]), number(args[1], 0, 0xFFFF)
        return [0x4000 | register << 9 | value & 255, 0x4100 | register << 9 | value >> 8]
    for top, names in IMMEDIATE.items():
        if op in names:
            count(2)
            value = number(args[1], -128, 127) if op == "ADDI" else number(args[1], 0, 255)
            return [top << 12 | pick(REGISTERS, args[0]) << 9 | names.index(op) << 8 | value & 255]
    if op == "NOP":
        count(0)
        return [0x6000]
    if op in ALU:
        count(2)
        return [0x6000 | ALU.index(op) << 8 | pick(REGISTERS, args[0]) << 5 | pick(REGISTERS, args[1]) << 2]
    if op == "GET":
        count(2)
        return [0x7000 | pick(REGISTERS, args[0]) << 7 | pick(GET, args[1])]
    if op == "PUT":
        count(2)
        return [0x7400 | pick(REGISTERS, args[1]) << 7 | pick(GET[:2], args[0])]
    if op in FIXED.values():
        count(0)
        return [word for word, name in FIXED.items() if name == op]
    if op == "IN":
        count(1)
        return [0x7B00 | pick(lane, args[0]) << 6]
    if op == "JR":
        count(1)
        return [0x7C00 | pick(REGISTERS, args[0]) << 5]
    if op == "JMP":
        need(len(args) in (1, 2))
        condition = pick(CONDITIONS, args[0]) if len(args) == 2 else 0
        return [0x8000 | condition << 8 | pick(labels, exact[-1])]  # labels are case-sensitive
    if op in ("DJNZ", "JAL"):
        count(2)
        return [(0x9800 if op == "JAL" else 0x9000) | pick(REGISTERS, args[0]) << 8 | pick(labels, exact[1])]
    if op in ("LD", "ST"):
        count(3)
        base = pick(REGISTERS, args[1]) << 5 | number(args[2], 0, 31)
        return [(0xA800 if op == "ST" else 0xA000) | pick(REGISTERS, args[0]) << 8 | base]
    if op in ("NOW", "ADV"):
        count(1)
        return [(0xB000 if op == "NOW" else 0xC000) | number(args[0], 0, 4095)]
    raise NotInLanguage


def read_disassembly(text: str) -> list[tuple[str, list[int]]]:
    """Each statement after `.raw` with its words."""
    found, labels = [], {}
    for line in text.splitlines():
        code = line.partition(";")[0].strip()
        names = []
        while match := re.match(r"([A-Za-z_][A-Za-z_0-9]*)\s*:\s*", code):
            names.append(match[1])
            code = code[match.end() :]
        found.append((names, " ".join(code.split())))
    found = [(names, code) for names, code in found if names or code]
    assert found and found[0][1].lower() == ".raw", f"expected .raw first, got {text[:200]!r}"
    address = 0
    for names, code in found[1:]:
        for name in names:
            assert name not in labels, f"the disassembly defines label {name} twice"
            labels[name] = address
        address += 2 if code.upper().startswith("LDW ") else 1 if code else 0
    result = []
    for _, code in found[1:]:
        if code:
            try:
                result.append((code, encode(code, labels)))
            except NotInLanguage:
                pytest.fail(f"the disassembly has a line that section 6 does not allow: {code!r}")
    return result


def differences(expected: list[int], actual: list[int], source: list[str]) -> str:
    wrong = [f"{s!r}: expected {e:04x}, got {a:04x}" for e, a, s in zip(expected, actual, source) if e != a]
    return f"expected {len(expected)} words, got {len(actual)}; {len(wrong)} differ: " + "; ".join(wrong[:8])


def blocks(digit: int) -> list[list[int]]:
    """All 4,096 words with this first digit, as 16 files of 256 words, so that every jump stays in its file."""
    return [list(range(start, start + 256)) for start in range(digit << 12, digit + 1 << 12, 256)]


@pytest.mark.parametrize("digit", range(16), ids="{:x}xxx".format)
def test_assembler_encodes_every_statement(asm, digit):
    """Bug: any wrong bit of any encoding, also one that the disassembler undoes again; .word with a wrong value."""
    for words in blocks(digit):
        lines = [f"a{w & 255}: {statement(w, f'a{w & 255}') or f'.word {w}'}" for w in words]
        actual = asm.build([".raw", *lines]).words
        assert actual == words, differences(words, actual, lines)


@pytest.mark.parametrize("digit", range(16), ids="{:x}xxx".format)
def test_every_word_survives_disassembly(asm, digit):
    """Bugs: a field lost or changed on the way back; `.word` for an instruction that has a statement; a statement
    for an illegal word or one with a bit that the statement cannot set; text outside the language, which only a
    too tolerant assembler takes."""
    for words in blocks(digit):
        text = asm.disasm(words)
        address = 0
        for code, encoded in read_disassembly(text):
            expected = words[address : address + len(encoded)]
            if code.upper().startswith("CFG ") and code.upper().endswith("OFF"):
                # [3:0] of `off` are free here; the assembly at the end of this test demands the same word again.
                encoded = [encoded[0] | expected[0] & 15] if expected else encoded
            assert encoded == expected, (
                f"address {address}: {code!r} means {[f'{w:04x}' for w in encoded]}, the file has {[f'{w:04x}' for w in expected]}"
            )
            for word in expected:
                as_data = code.upper().startswith(".WORD")
                assert is_off(word) or as_data == (statement(word, "x") is None), (
                    f"{word:04x}: expected {statement(word, 'LABEL') or '.word'!r}, got {code!r}"
                )
            address += len(encoded)
        assert address == 256, f"{words[0]:04x} to {words[-1]:04x}: expected 256 words in the disassembly, got {address}"
        actual = asm.build(text).words
        assert actual == words, differences(words, actual, [f"{w:04x}" for w in words])


@pytest.mark.parametrize("lane", range(4))
def test_cfg_off(asm, lane):
    """Section 5.4: [4] = 0 unmaps and the unnamed bits [7:5] are 0. Bits [3:0] are ignored, and no
    test judges their value; only the way back must give the same word.
    Bugs: `off` maps uo0 or another lane; the disassembler does not know `off`, or writes it for another word."""
    (word,) = asm.build([".raw", f"CFG OUT{lane}, off"]).words
    assert word & 0xFFF0 == 0x3000 | lane << 8, f"CFG OUT{lane}, off: expected 3{lane}0x, got {word:04x}"
    text = asm.disasm([word])
    codes = [code for code, _ in read_disassembly(text)]
    # Without the blanks: section 6 does not say how many stand around a comma.
    assert ["".join(code.upper().split()) for code in codes] == [f"CFGOUT{lane},OFF"], (
        f"{word:04x}: expected 'CFG OUT{lane}, off', got {codes}"
    )
    actual = asm.build(text).words
    assert actual == [word], f"{text!r}: expected {word:04x}, got {[f'{w:04x}' for w in actual]}"


@pytest.mark.parametrize("first", [0x8000, 0x8900, 0x9000, 0x9F00], ids=["JMP", "JMP-OSN", "DJNZ", "JAL"])
def test_jump_that_leaves_the_file_is_data(asm, first):
    """Section 6. Bugs: a label without a line; the limit is off by one, or 256 instead of the length of the file."""
    words = [first, first | 2, first | 3]
    for words, inside in ((words, [True, True, False]), ([first | 1, first], [True, True]), ([first | 255], [False])):
        text = asm.disasm(words)
        found = read_disassembly(text)
        assert [w for _, encoded in found for w in encoded] == words, f"{words}: got {text!r}"
        actual = [not code.upper().startswith(".WORD") for code, _ in found]
        assert actual == inside, f"{[f'{w:04x}' for w in words]}: expected an instruction where {inside}, got {text!r}"
        assert asm.build(text).words == words


@pytest.mark.parametrize(
    "text, line",
    [
        ("6000\nzzzz\n6000\n", 2),
        ("6000\n6000\n12345\n", 3),
        ("6000\n6000\n6000\n123\n", 4),
        ("6000\n" * 257, 257),  # its .asm could not be assembled: at most 256 words
    ],
    ids=["no-hex", "five-digits", "three-digits", "257-words"],
)
def test_disassembler_names_the_bad_line(asm, text, line):
    """"Bad input gives a line number", in the only form that the contract has. Bugs: a word cut or guessed; a panic."""
    done = asm.run_disasm(text)
    output = done.stdout + done.stderr
    assert done.returncode == 1, f"expected exit code 1, got {done.returncode}: {output[-400:]!r}"
    found = re.findall(r"^in\.hex:(\d+): error: *\S", output, re.M)
    assert found[:1] == [str(line)], f"expected in.hex:{line}: error: ..., got {output[-400:]!r}"
