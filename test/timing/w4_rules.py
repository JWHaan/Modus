"""W4: the rules of spec/isa.md section 7, written down a second time, from the text alone.

`assemble` turns the small part of the language that these tests use into words. `judge` applies sections 7.3 and 7.6 to
the words and gives the certificate, or what is wrong with the program. No candidate code is used. The literal numbers in
test_one_cycle.py and test_certificate.py are derived by hand and hold this file and the candidate to the same text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

INF = float("inf")
UNKNOWN = (0, 65535)
STEPS = {"+A": 1, "+B": 2, "+C": 3}
ALU = "MOV ADD SUB AND OR XOR SHL SHR CRC SWAP CMP LTU".split()
IMMEDIATE = {"LDI": 0x4000, "LDIH": 0x4100, "ADDI": 0x5000, "CMPI": 0x5100, "ANDI": 0xD000, "TSTI": 0xD100}
FIXED = {"PULL": 0x7800, "PUSH": 0x7900, "BIT": 0x7A00, "HALT": 0x7D00, "NOP": 0x6000}
CONDITIONS = "AL Z NZ TO NTO LB NLB TXE RXF OSN P0 P1 P2 P3 TXN MORE".split()
SELECTORS = ["D", "OSR", "ISR", "S", "ID"]
CONFIG = ["OUT0", "OUT1", "OUT2", "OUT3", "IN0", "IN1", "IN2", "IN3", "OSR", "ISR", "INLANE"]
REGISTERS = {**{f"r{i}": i for i in range(8)}, "A": 5, "B": 6, "C": 7}
NAMES = ["r0", "r1", "r2", "r3", "r4", "A", "B", "C"]  # section 7.6: however the source names it
PINS = [f"uo{i}" for i in range(8)] + [f"uio{i}" for i in range(8)]


# --- source to words: sections 3 and 6 --------------------------------------------------------------


@dataclass
class Program:
    base: int = 0
    raw: bool = False
    words: list[int] = field(default_factory=list)
    lines: list[int] = field(default_factory=list)  # of each word, from 1
    entries: list[tuple[int, int]] = field(default_factory=list)  # (thread, address), one for each .thread line
    loads: dict[int, tuple[int, int, int, int, bool]] = field(default_factory=dict)
    # LDW: address of the first word -> register, value, low, high, has `in`

    def word(self, address: int) -> int | None:
        return self.words[address - self.base] if 0 <= address - self.base < len(self.words) else None

    def line(self, address: int) -> int:
        return self.lines[address - self.base]


def assemble(source: list[str]) -> Program:
    program, constants, lanes, labels = Program(), {}, {f"L{i}": i for i in range(4)}, {}
    pending: list[tuple[int, str]] = []  # jumps whose label may come later

    def number(text: str) -> int:
        return int(eval(text.replace("/", "//"), {"__builtins__": {}}, constants))  # our own test sources only

    def put(word: int) -> None:
        program.words.append(word)
        program.lines.append(n)

    for n, text in enumerate(source, 1):
        text = text.split(";")[0].strip()
        while match := re.match(r"(\w+):\s*", text):
            labels[match[1]] = program.base + len(program.words)
            text = text[match.end() :]
        if not text:
            continue
        name, _, rest = text.partition(" ")
        args = [a.strip() for a in rest.split(",")] if rest.strip() else []
        if name == ".thread":
            program.entries.append((int(args[0]), program.base + len(program.words)))
        elif name == ".org":
            program.base = number(args[0])
        elif name == ".raw":
            program.raw = True
        elif name == ".equ":
            key, _, value = rest.strip().partition(" ")
            constants[key] = number(value)
        elif name == ".lane":
            key, value = rest.split()
            lanes[key] = lanes[value]
        elif name == ".word":
            put(int(args[0], 0))
        elif name in ("SET", "OUT"):
            word, toggles = (0x1800 if name == "OUT" else 0), False
            for item in args:
                if item in STEPS:
                    word |= STEPS[item] << 8
                elif item == "in":
                    word |= 0x400
                elif item == "peek":
                    word &= ~0x800
                else:
                    lane, _, code = item.partition("=")
                    lane, toggles = lanes[lane.strip()], toggles or code == "t"
                    codes = "_dno" if name == "OUT" and lane < 2 else "_01z"
                    word |= (3 if code == "t" else codes.index(code)) << (6 - 2 * lane)
            put(word | (0x800 if toggles else 0))
        elif name == "WAIT":
            lane, _, level = args[0].partition("=")
            word = 0x2000 | int(level) << 10 | lanes[lane] << 6
            for item in args[1:]:
                word |= STEPS[item] << 8 if item in STEPS else 0x800 if item == "edge" else REGISTERS[item[3:]] << 3
            put(word)
        elif name == "LDW":
            value, _, limits = args[1].partition(" in ")
            value = number(value)
            low, high = (number(t) for t in limits.split("..")) if limits else (value, value)
            reg = REGISTERS[args[0]]
            program.loads[program.base + len(program.words)] = (reg, value, low, high, bool(limits))
            put(0x4000 | reg << 9 | value & 255)
            put(0x4100 | reg << 9 | value >> 8)
        elif name == "CFG":
            index = CONFIG.index(args[0])
            if index < 8:
                pin = re.fullmatch(r"(u[oi]|uio)([0-7])", args[1])
                value = 0 if args[1] == "off" else int(pin[2]) | (8 if pin[1] == "uio" else 0) | (16 if index < 4 else 0)
            elif index == 10:
                value = lanes[args[1]]
            else:
                value = number(args[1]) - 1 | (16 if "msb" in args else 0) | (32 if "auto" in args else 0)
            put(0x3000 | index << 8 | value)
        elif name in ("JMP", "DJNZ", "JAL"):
            pending.append((len(program.words), args[-1]))
            if name == "JMP":
                put(0x8000 | (CONDITIONS.index(args[0]) << 8 if len(args) == 2 else 0))
            else:
                put((0x9000 if name == "DJNZ" else 0x9800) | REGISTERS[args[0]] << 8)
        elif name in FIXED:
            put(FIXED[name])
        elif name in IMMEDIATE:
            put(IMMEDIATE[name] | REGISTERS[args[0]] << 9 | number(args[1]) & 255)
        elif name in ALU:
            put(0x6000 | ALU.index(name) << 8 | REGISTERS[args[0]] << 5 | REGISTERS[args[1]] << 2)
        elif name in ("LD", "ST"):
            put((0xA000 if name == "LD" else 0xA800) | REGISTERS[args[0]] << 8 | REGISTERS[args[1]] << 5 | number(args[2]))
        elif name in ("NOW", "ADV"):
            put((0xB000 if name == "NOW" else 0xC000) | number(args[0]))
        elif name == "GET":
            put(0x7000 | REGISTERS[args[0]] << 7 | SELECTORS.index(args[1]))
        elif name == "PUT":
            put(0x7400 | REGISTERS[args[1]] << 7 | SELECTORS.index(args[0]))
        elif name == "JR":
            put(0x7C00 | REGISTERS[args[0]] << 5)
        elif name == "IN":
            put(0x7B00 | lanes[args[0]] << 6)
        else:
            raise ValueError(f"line {n}: {text!r} is not in the part of the language that these tests use")
    for index, label in pending:
        program.words[index] |= labels[label]
    return program


# --- words to meaning: sections 3 and 5 -------------------------------------------------------------


def decode(word: int) -> tuple:
    """(name, operands ...); ("ILLEGAL",) for a word without a meaning."""
    top, low, rd = word >> 12, word & 255, word >> 9 & 7
    if top in (0, 1):
        return ("OUT" if top else "SET", word >> 8 & 3)
    if top == 2:
        return ("WAIT", word >> 8 & 3) if word & 7 == 0 else ("ILLEGAL",)
    if top == 3:
        return ("CFG", word >> 8 & 15, low) if word >> 8 & 15 <= 10 else ("ILLEGAL",)
    if top in (4, 5, 13):
        return ({4: ("LDI", "LDIH"), 5: ("ADDI", "CMPI"), 13: ("ANDI", "TSTI")}[top][word >> 8 & 1], rd, low)
    if top == 6:
        index = word >> 8 & 15
        return (ALU[index], word >> 5 & 7, word >> 2 & 7) if index < 12 and word & 3 == 0 else ("ILLEGAL",)
    if top == 7:
        if word >> 10 & 3 == 0:
            return ("GET", word >> 7 & 7) if word & 0x78 == 0 and word & 7 <= 4 else ("ILLEGAL",)
        if word >> 10 & 3 == 1:
            return ("PUT", word & 7) if word & 0x78 == 0 and word & 7 <= 1 else ("ILLEGAL",)
        if word in (0x7800, 0x7900, 0x7A00, 0x7D00):
            return ({0x78: "PULL", 0x79: "PUSH", 0x7A: "BIT", 0x7D: "HALT"}[word >> 8],)
        if word & 0xFF3F == 0x7B00:
            return ("IN",)
        return ("JR", word >> 5 & 7) if word & 0xFF1F == 0x7C00 else ("ILLEGAL",)
    if top == 8:
        return ("JMP", word >> 8 & 15, low)
    if top == 9:
        return ("JAL" if word >> 11 & 1 else "DJNZ", word >> 8 & 7, low)
    if top == 10:
        return ("ST",) if word >> 11 & 1 else ("LD", word >> 8 & 7)
    if top in (11, 12):
        return ("NOW" if top == 11 else "ADV", word & 0xFFF)
    return ("ILLEGAL",)


# --- section 7.3 ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Problem:
    what: str
    lines: tuple[int, ...]  # any of them may be named
    missing: float | None = None  # cycles, for a condition on h; INF if there is no bound


@dataclass
class Result:
    problems: list[Problem]
    reached: dict[int, list]
    events: list[dict]


def follow(program: Program, at: int, state: list, loads: dict) -> tuple[list, list[int]]:
    """The two tables of section 7.3: the state after the word at `at`, and its successors, inside the file or not."""
    h, l, ranges, returns = state
    name, *args = decode(program.word(at))
    after, ranges, returns = [(at + 1) % 256], list(ranges), list(returns)

    def write(rd: int, new: tuple[int, int]) -> None:
        ranges[rd], returns[rd] = new, None

    out = (h + 4, l + 4)
    if name in ("SET", "OUT"):
        out = (-2, -5)
    elif name == "WAIT":
        out = (max(h + 4 - (ranges[args[0] + 4][0] if args[0] else 0), 5), 2)
    elif name == "NOW":
        out = (-args[0], -args[0])
    elif name == "ADV":
        out = (h + 4 - args[0], l + 4 - args[0])
    elif name == "PUT" and args[0] == 0:
        out = (INF, -INF)
    elif name == "LDI":
        write(args[0], (args[1], args[1]))
    elif name == "LDIH":
        lo, hi = ranges[args[0]]
        lo, hi = (lo & 255, hi & 255) if lo >> 8 == hi >> 8 else (0, 255)
        write(args[0], (256 * args[1] + lo, 256 * args[1] + hi))
    elif name == "ANDI":
        write(args[0], (0, min(args[1], ranges[args[0]][1])))
    elif name == "ADDI":
        lo, hi = (r + args[1] - (256 if args[1] > 127 else 0) for r in ranges[args[0]])
        write(args[0], (lo, hi) if lo >= 0 and hi <= 65535 else UNKNOWN)
    elif name == "MOV":
        if args[0] != args[1]:
            write(args[0], ranges[args[1]])
    elif name == "SHR":
        lo, hi = ranges[args[1]]
        write(args[0], (lo // 2, hi // 2))
    elif name in ("ADD", "SUB", "AND", "OR", "XOR", "SHL", "CRC", "SWAP", "GET", "LD"):
        write(args[0], UNKNOWN)
    elif name == "DJNZ":
        write(args[0], UNKNOWN)
        after.append(args[1])
    elif name == "JAL":
        write(args[0], UNKNOWN)
        returns[args[0]] = frozenset(after)
        after = [args[1]]
    elif name == "JMP":
        after = [args[1]] if args[0] == 0 else [*after, args[1]]
    elif name == "JR":
        after = sorted(returns[args[0]] or ())
    elif name in ("HALT", "ILLEGAL"):
        after = []
    if at - 1 in loads:  # the second word of an LDW
        reg, low, high = loads[at - 1]
        write(reg, (low, high))
    return [*out, ranges, returns], after


def analyse(
    program: Program, entry: int, single: dict[int, int] | None = None, *, limit: int | None = None, reset_round_widens: bool = True
) -> Result:
    """All values at the inputs, after the rounds of section 7.3. `single` gives one LDW a single value.

    `returns` has a set of return addresses for each register, or None if another value may be there. `limit` is the count from
    which values are widened.
    """
    limit = 3 * len(program.words) + 21 if limit is None else limit
    loads = {a: (reg, *((single[a],) * 2 if single and a in single else (low, high))) for a, (reg, _, low, high, _) in program.loads.items()}
    inputs = {entry: [INF, -INF, [(0, 0)] * 8, [None] * 8]}
    changed, count = {entry}, 0
    while changed:
        # Joins only ever add, so an instruction whose input did not change has nothing new to say.
        outputs = [(to, state) for at in sorted(changed) for state, after in [follow(program, at, inputs[at], loads)] for to in after]
        count, changed, reset, fresh, moved = count + 1, set(), False, set(), set()
        for to, (h, l, ranges, returns) in outputs:
            if program.word(to) is None:
                continue
            if to not in inputs:
                inputs[to] = [h, l, list(ranges), list(returns)]
                fresh.add(to)
                continue
            old = inputs[to]
            if h > old[0]:
                old[0] = h
                moved.add((to, 0, 0))
            if l < old[1]:
                old[1] = l
                moved.add((to, 1, 0))
            for r in range(8):
                joined = (min(old[2][r][0], ranges[r][0]), max(old[2][r][1], ranges[r][1]))
                if joined != old[2][r]:
                    old[2][r] = joined
                    moved.add((to, 2, r))
                known = None if old[3][r] is None or returns[r] is None else old[3][r] | returns[r]
                if known != old[3][r]:
                    old[3][r] = known
                    changed.add(to)
                    reset = True
        # "The first values that reach an instruction are not a change", also if they come from two sides at once.
        reset = reset or bool(fresh)
        changed |= fresh | {to for to, _, _ in moved}
        if count >= limit and (reset_round_widens or not reset):
            for to, kind, r in moved:
                if to in fresh:
                    continue
                if kind == 2:
                    inputs[to][2][r] = UNKNOWN
                else:
                    inputs[to][kind] = (INF, -INF)[kind]
        count = 0 if reset else count
    return conditions(program, inputs, loads)


def conditions(program: Program, inputs: dict[int, list], loads: dict) -> Result:
    """The "must hold" column, the rules for successors, and one event for each timed instruction."""
    problems, events = [], []
    for at, state in sorted(inputs.items()):
        line = program.line(at)
        name, *args = decode(program.word(at))
        after = follow(program, at, state, loads)[1]
        if name in ("SET", "OUT", "WAIT"):
            low, high = state[2][args[0] + 4] if args[0] else (0, 0)
            start, most = state[0] + 4 - low, 13 if name == "WAIT" else -2
            if start > most:
                problems.append(Problem("late", (line,), start - most))
            if state[1] + 4 - high < -32767:
                problems.append(Problem("too far ahead", (line,)))
            events.append({"line": line, "address": at, "instruction": name, "start_lag_max": start, "spare_cycles": most - start})
        sources = (line,)
        if name == "JR":
            if state[3][args[0]] is None:
                problems.append(Problem("JR to an unknown address", (line,)))
            sources = (line, *(program.line((a - 1) % 256) for a in after))  # the text does not say which of the two is named
        for to in after:
            if program.word(to) is None:
                problems.append(Problem("the path leaves the file", sources))
            elif to - 1 in program.loads and at != to - 1:
                problems.append(Problem("a jump into an LDW", (*sources, program.line(to))))
    return Result(problems, inputs, events)


# --- a whole file: sections 6 and 7.6 ---------------------------------------------------------------


@dataclass
class Verdict:
    problems: list[Problem]
    threads: list[dict]  # `threads` of the certificate; without meaning if there are problems


def least(program: Program, entry: int, at: int, value: int) -> int:
    """7.4: the smallest v such that every single value from v to the assembled one is accepted, one after the other."""
    assert not analyse(program, entry, {at: value}).problems
    while value > 0 and not analyse(program, entry, {at: value - 1}).problems:
        value -= 1
    return value


def judge(program: Program, with_least: bool = True, **variant) -> Verdict:
    if program.raw:
        return Verdict([], [])
    # Section 6: no word of a file with .thread may map an output lane to uo5, reached or not.
    problems = [Problem("uo5", (line,)) for word, line in zip(program.words, program.lines) if word & 0xFC1F == 0x3015]
    owners: dict[int, dict[int, set[int]]] = {}  # pin -> thread -> lines
    threads, results = [], []
    for thread, entry in program.entries:
        result = analyse(program, entry, **variant)
        problems += result.problems
        pins = set()
        for at in result.reached:
            name, *args = decode(program.word(at))
            if name == "CFG" and args[0] < 4 and args[1] & 16:
                pins.add(args[1] & 15)
                owners.setdefault(args[1] & 15, {}).setdefault(thread, set()).add(program.line(at))
        results.append(result)
        threads.append({"thread": thread, "entry": entry, "pins": [PINS[p] for p in sorted(pins)], "events": result.events, "patches": []})
    for pin, users in owners.items():
        if len(users) > 1:
            problems.append(Problem(f"two threads claim {PINS[pin]}", tuple(sorted(set().union(*users.values())))))
    if problems or not with_least:
        return Verdict(problems, threads)
    for certificate, result in zip(threads, results):
        for at, (reg, value, low, high, has_in) in sorted(program.loads.items()):
            if at in result.reached and (has_in or reg >= 5):
                lowest = least(program, certificate["entry"], at, value) if reg >= 5 else None
                patch = {"register": NAMES[reg], "address": at, "value": value, "low": low, "high": high, "least": lowest}
                certificate["patches"].append(patch)
    return Verdict([], threads)


def is_clear(program: Program) -> bool:
    """Whether the verdict is the same for every way to read the sentence on widening in section 7.3.

    The text leaves open whether the round that reaches the count of 3N + 21 widens already, whether a round after which the
    count starts again may widen, and whether N has the words that no path reaches. Programs that depend on it are not used.
    """
    def key(verdict: Verdict):
        return verdict.problems, verdict.threads

    most = 3 * len(program.words) + 21
    fewest = 3 * min((len(analyse(program, entry).reached) for _, entry in program.entries), default=0) + 21
    normal = key(judge(program, False))
    return all(key(judge(program, False, limit=limit, reset_round_widens=w)) == normal for limit in {fewest - 1, most - 1, most, most + 2} for w in (True, False))
