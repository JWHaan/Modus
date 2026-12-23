"""Helpers for the acceptance tests of W2: write the input files, start the model, read its trace.

The tests state the expected values, worked out from spec/isa.md ("ISA") and spec/architecture.md ("ARCH").
But some of the expected behaviour is in this file, and whoever reviews the tests must check it here:

- `op` and the functions after it: the encodings (read from spec/isa.yaml), selectors, conditions and pin numbers.
- `first_slot`, `started`: the slots of a thread and the first one after a start (ISA section 1, ARCH "Trace").
- `_check_form`, which `run` applies to every trace: form and order of the records, which slots a thread may use,
  that only SET, OUT and WAIT last longer than a slot, and that each word is the one in the program files
  (this last check is off in a run whose host lines have a `pwrite`).
- `Listing.add`: the next instruction starts 4 cycles after the end of the one before, at the next address, and D
  stays unless the test gives a new one. `Listing.load`: the results of LDI and LDIH (ISA section 5.2).
- `pin_records`: what the pins show when a lane drives or releases them, and at rest (ARCH sections 5.2 and "Trace").

When SET, OUT and WAIT end, when a pin changes and what is late is worked out in the tests, not here.
"""
from __future__ import annotations

import functools
import re
import subprocess
from pathlib import Path

from factory import env
from factory.testing import candidate_root, run_tool

TIMEOUT_S = 240  # the longest run has about 100,000 cycles

# --- encodings, from spec/isa.yaml ----------------------------------------------------------------


@functools.cache
def _table() -> dict[str, str]:
    data = env.load_yaml(candidate_root() / "spec" / "isa.yaml")
    return {item["name"]: item["encoding"] for item in data["instructions"]}


def op(name: str, **fields: int) -> int:
    """The word of an instruction. Fields have the letters of spec/isa.yaml; one left out is 0."""
    encoding, word = _table()[name], 0
    fields = {letter: fields.pop(letter, 0) for letter in set(encoding) - {"0", "1"}} | fields
    for letter, value in fields.items():
        assert 0 <= value < 1 << encoding.count(letter), f"bad test: {name} {letter}={value} does not fit"
    used = {letter: encoding.count(letter) for letter in fields}
    for symbol in encoding:  # highest bit first
        if symbol in "01":
            bit = int(symbol)
        else:
            used[symbol] -= 1
            bit = fields[symbol] >> used[symbol] & 1
        word = word << 1 | bit
    return word


STEP = {"": 0, "A": 1, "B": 2, "C": 3}


def SET(lanes: str = "----", step: str = "", take: bool = False) -> int:
    """`lanes` has one character for each lane 0 to 3: - keep, 0, 1, z release, t toggle."""
    codes = ["-01z".find(c) if c != "t" else 3 for c in lanes]
    return op("SET", m=int("t" in lanes), u=int(take), s=STEP[step], a=codes[0], b=codes[1], c=codes[2], d=codes[3])


def OUT(lanes: str = "----", step: str = "", take: bool = False, peek: bool = False) -> int:
    """Lanes 0 and 1: - d n o. Lanes 2 and 3: - 0 1 z."""
    a, b = ("-dno".index(c) for c in lanes[:2])
    c, d = ("-01z".index(x) for x in lanes[2:])
    return op("OUT", k=int(not peek), u=int(take), s=STEP[step], a=a, b=b, c=c, d=d)


def WAIT(lane: int, level: int, step: str = "", edge: bool = False, to: int = 0) -> int:
    return op("WAIT", e=int(edge), v=level, s=STEP[step], l=lane, t=to)


def CFG(register: str, value: int) -> int:
    names = ["OUT0", "OUT1", "OUT2", "OUT3", "IN0", "IN1", "IN2", "IN3", "OSR", "ISR", "INLANE"]
    return op("CFG", r=names.index(register), i=value)


def pin(name: str) -> int:
    """Pin number of ISA section 5.4: uo or ui 0 to 7, uio 8 to 15."""
    return int(name[-1]) + (8 if name.startswith("uio") else 0)


def map_out(lane: int, name: str) -> int:
    return CFG(f"OUT{lane}", 16 + pin(name))


def map_in(lane: int, name: str) -> int:
    return CFG(f"IN{lane}", pin(name))


def shifter(bits: int, msb: bool = False, auto: bool = False) -> int:
    """Value of CFG OSR and CFG ISR, ISA section 5.4."""
    return bits - 1 | msb << 4 | auto << 5


def ldw(rd: int, value: int) -> list[int]:
    return [op("LDI", d=rd, i=value % 256), op("LDIH", d=rd, i=value // 256)]


NOP = 0x6000  # ISA section 6
HALT = 0x7D00  # ISA section 3
COND = dict(zip("AL Z NZ TO NTO LB NLB TXE RXF OSN P0 P1 P2 P3 TXN MORE".split(), range(16)))  # ISA section 5.3
GETS = {"D": 0, "OSR": 1, "ISR": 2, "S": 3, "ID": 4}
LATE, ILL, UNDER, OVER, PIN = 1, 2, 4, 8, 16  # STAT[4:0], ARCH section 7


def jmp(condition: str, target: int) -> int:
    return op("JMP", c=COND[condition], a=target)


def get(rd: int, source: str) -> int:
    return op("GET", d=rd, p=GETS[source])


# --- time -----------------------------------------------------------------------------------------


def first_slot(thread: int, cycle: int) -> int:
    """First slot of a thread in or after `cycle`: slots are the cycles c with c mod 4 = thread."""
    return cycle + (thread - cycle) % 4


def started(thread: int, run_cycle: int) -> int:
    """ARCH "Trace": the first slot is the first one in or after k + 3."""
    return first_slot(thread, run_cycle + 3)


def start(entries: dict[int, int], cycle: int = 9) -> list[str]:
    """Host lines that set ENTRY of some threads and start them together in `cycle`."""
    first = cycle - 2 * len(entries)
    lines = [f"{first + 2 * i} entry {t} {address:02x}" for i, (t, address) in enumerate(entries.items())]
    return [*lines, f"{cycle} run {sum(1 << t for t in entries):x}"]


# --- one run of the model -------------------------------------------------------------------------


class Trace:
    def __init__(self, text: str, about: str):
        self.text, self.about = text, about
        self.lines = text.split("\n")[:-1]
        self.I = [line for line in self.lines if line.startswith("I")]
        self.P = [line for line in self.lines if line.startswith("P")]
        self.H = [line for line in self.lines if line.startswith("H")]

    def thread(self, thread: int) -> list[str]:
        return [line for line in self.I if line.split()[3] == str(thread)]

    def at(self, pc: int, thread: int = 0) -> list[dict]:
        """The records of the instruction at one address, as numbers."""
        found = []
        for line in self.thread(thread):
            _, sigma, eps, _, address, _, reg, d, faults = line.split()
            if int(address, 16) == pc:
                value = None if reg == "-" or "----" in reg else int(reg[3:], 16)
                found.append({"sigma": int(sigma), "eps": int(eps), "reg": value, "d": int(d, 16), "faults": int(faults, 16)})
        return found


Programs = dict[int, list[int]]
_FORMS = {
    "I": re.compile(r"I (0|[1-9]\d*) (0|[1-9]\d*) [0-3] [0-9a-f]{2} [0-9a-f]{4} (-|r[0-7]=([0-9a-f]{4}|----)) [0-9a-f]{4} [01][0-9a-f]"),
    "P": re.compile(r"P [1-9]\d* [0-9a-f]{2} [0-9a-f]{2} [0-9a-f]{2}"),
    "H": re.compile(
        r"H [1-9]\d* (rx [0-3] [0-9a-f]{4}|stat [0-3] [01][0-9a-f]{3}|[pd]read [0-9a-f]{2} ([0-9a-f]{4}|refused)"
        r"|[pd]write [0-9a-f]{2} [0-9a-f]{4} (done|refused))"
    ),
}


def launch(arguments: list[str]) -> subprocess.CompletedProcess[str]:
    """The command of ARCH "Trace": trusted code starts the model through factory/launch.py."""
    return run_tool(candidate_root(), ["factory/launch.py", "model", *arguments], timeout=TIMEOUT_S)


def write_inputs(folder: Path, programs: Programs, pins: list[str], host: list[str]) -> list[str]:
    folder.mkdir(parents=True, exist_ok=True)
    arguments = []
    for i, (base, words) in enumerate(programs.items()):
        (folder / f"prog{i}.hex").write_text("".join(f"{w:04x}\n" for w in words))
        arguments += ["--program", f"{folder / f'prog{i}.hex'}@{base}"]
    (folder / "pins.txt").write_text("".join(line + "\n" for line in pins))
    (folder / "host.txt").write_text("".join(line + "\n" for line in host))
    return [*arguments, "--pins", str(folder / "pins.txt"), "--host", str(folder / "host.txt")]


def run(folder: Path, programs: Programs | list[int], host: list[str], cycles: int, pins: list[str] = ()) -> Trace:
    """Run the model, check the form of its trace, and return it."""
    if isinstance(programs, list):
        programs = {0: programs}
    out = folder / "trace.txt"
    out.unlink(missing_ok=True)
    arguments = [*write_inputs(folder, programs, list(pins), host), "--cycles", str(cycles), "--out", str(out)]
    done = launch(arguments)
    about = f"host {host[:12]}, pins {list(pins)[:8]}, {cycles} cycles, inputs in {folder}"
    assert done.returncode == 0, f"{about}: expected exit code 0, got {done.returncode}; stderr: {done.stderr[-600:]!r}"
    assert out.is_file(), f"{about}: the model exits with 0 but wrote no --out file"
    trace = Trace(out.read_bytes().decode("ascii"), about)
    changes = any(" pwrite " in line for line in host)
    _check_form(trace, cycles, None if changes else programs)
    return trace


def _check_form(trace: Trace, cycles: int, programs: Programs | None) -> None:
    """What ARCH "Trace", "Output" and ISA section 1 demand of every trace, whatever the program does."""
    assert not trace.text or trace.text.endswith("\n"), f"{trace.about}: the last record has no line end"
    memory = [0xFFFF] * 256
    for base, words in (programs or {}).items():
        memory[base : base + len(words)] = words
    before, last_end = (0, -1), {}
    for line in trace.lines:
        kind = line[:1]
        assert kind in _FORMS and _FORMS[kind].fullmatch(line), f"{trace.about}: {line!r} does not have the form of a record"
        fields = line.split()
        cycle = int(fields[2 if kind == "I" else 1])
        assert cycle < cycles, f"{trace.about}: {line!r} is not below N = {cycles}"
        # Order: by cycle, then P, H, I, and at most one of each kind in a cycle.
        key = (cycle, "PHI".index(kind))
        assert key > before, f"{trace.about}: {line!r} is out of order after {before}"
        before = key
        if kind != "I":
            continue
        sigma, thread, pc, word = int(fields[1]), int(fields[3]), int(fields[4], 16), int(fields[5], 16)
        assert sigma % 4 == cycle % 4 == thread, f"{trace.about}: {line!r} is outside the slots of its thread"
        assert cycle == sigma or word >> 12 < 3, f"{trace.about}: {line!r}: only SET, OUT and WAIT can last longer than a slot"
        assert sigma >= last_end.get(thread, -4) + 4, f"{trace.about}: {line!r} starts before the instruction before it ended"
        last_end[thread] = cycle
        if programs is not None:
            assert word == memory[pc], f"{trace.about}: {line!r}: address {pc:02x} holds {memory[pc]:04x}"


def same(actual: list[str], expected: list[str], about: str) -> None:
    """Exact equality, with the first difference in the message."""
    for i in range(max(len(actual), len(expected))):
        a = actual[i] if i < len(actual) else "nothing"
        e = expected[i] if i < len(expected) else "nothing"
        assert a == e, f"{about}: record {i}: expected {e!r}, got {a!r}; before it: {expected[max(0, i - 3):i]}"


def names_line(message: str, places: list[tuple[str, int]]) -> bool:
    """Does a message for stderr name one of these (file, line)? The wording is free, so any whole number in it may be the line.

    The paths themselves are taken out first, with the digits in their folders. A test must therefore put its bad line at a
    number that has no other meaning in the case: not a cycle, an address, a count of words, or a limit.
    """
    files = set(re.findall(r"[\w.-]+\.(?:hex|txt)\b", message))
    numbers = re.findall(r"\d+", re.sub(r"\S*\.(?:hex|txt)\b", " ", message))
    return any(name in files and str(line) in numbers for name, line in places)


# --- writing down what is expected ----------------------------------------------------------------


class Listing:
    """A straight piece of program together with the records that the test expects of it.

    The test states every register write, new D, fault and late end; only `load` works out its two results itself.
    What a test leaves out is expected as: no register write, D as before, no fault, ε = σ. The class counts addresses
    and slots: an instruction starts 4 cycles after the end of the one before (ISA section 4.1).
    """

    def __init__(self, thread: int = 0, run_cycle: int = 9, base: int = 0):
        self.thread, self.base, self.slot, self.d = thread, base, started(thread, run_cycle), 0
        self.words: list[int] = []
        self.records: list[str] = []

    @property
    def pc(self) -> int:
        return self.base + len(self.words)

    def add(self, word: int, reg: str = "-", d: int | None = None, faults: int = 0, end: int | None = None) -> int:
        """One instruction that executes. Returns its first slot. `end` is ε if it is not σ."""
        sigma, eps = self.slot, self.slot if end is None else end
        self.d = self.d if d is None else d % 65536
        self.records.append(f"I {sigma} {eps} {self.thread} {self.pc:02x} {word:04x} {reg} {self.d:04x} {faults:02x}")
        self.words.append(word)
        self.slot = eps + 4
        return sigma

    def skip(self, word: int) -> None:
        """A word that is jumped over: it must leave no record."""
        self.words.append(word)

    def load(self, rd: int, value: int) -> None:
        """LDI and LDIH: rd := low byte, then the high byte (ISA section 5.2)."""
        low, high = ldw(rd, value)
        self.add(low, f"r{rd}={value % 256:04x}")
        self.add(high, f"r{rd}={value:04x}")

    def check(self, trace: Trace) -> None:
        same(trace.thread(self.thread), self.records, f"thread {self.thread}, {trace.about}")


def pin_records(changes: list[tuple[int, dict[str, object]]]) -> list[str]:
    """`P` records for a list of (cycle, {pin: 0, 1, "z" or "rest"}), ARCH sections 5.2 and "Trace".

    A released uio pin keeps its value and drops its enable, a released uo pin is 1. At rest uo is 1 and
    uio is released with value 0. A change to the level that is there already gives no record.
    """
    uo, out, oe = 0xFF, 0, 0
    merged: dict[int, dict[str, object]] = {}
    for cycle, pins in changes:
        merged.setdefault(cycle, {}).update(pins)
    records = []
    for cycle in sorted(merged):
        before = uo, out, oe
        for name, value in merged[cycle].items():
            bit = 1 << int(name[-1])
            if name.startswith("uio"):
                if value in (0, 1):
                    oe |= bit
                    out = out | bit if value else out & ~bit
                else:
                    oe &= ~bit
                    out = out & ~bit if value == "rest" else out
            else:
                uo = uo & ~bit if value == 0 else uo | bit
        if (uo, out, oe) != before:
            records.append(f"P {cycle} {uo:02x} {out:02x} {oe:02x}")
    return records
