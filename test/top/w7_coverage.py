"""Makes the scenarios `w7_every_*`: each part of the pin layer and of the thread state that exists several times is used in every copy.

    python test/top/w7_coverage.py ASSEMBLER [--check]        from the root; ASSEMBLER is the built modus-asm

For each scenario it writes NAME.asm, NAME.hex and NAME.yaml into test/scenarios/. With --check it writes nothing and says what differs.

What a scenario expects never comes from the RTL. It is worked out twice: here, from the rules of spec/isa.md ("ISA") and spec/architecture.md ("ARCH"),
without looking at slots, or for `w7_every_state`, `w7_every_stop`, `w7_every_start`, `w7_every_result`, `w7_every_joint`, `w7_every_illegal`, `w7_every_word`, `w7_every_time`, `w7_every_map` and `w7_every_access` by test/random/w10_spec.py, which was written from the specification alone;
and by the golden model, which runs the same words. If the two differ, there is no scenario. test_coverage.py repeats all this.
"""
from __future__ import annotations

import random
import subprocess
import sys
import tempfile
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from itertools import zip_longest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "test/random")]
from test.tb.loader import REST, Host  # noqa: E402

from w10_spec import DECODED, ENCODING, ILLEGAL, Reference  # noqa: E402

FOLDER = "test/scenarios"
PINS = [f"uo_out[{i}]" for i in range(8)] + [f"uio[{i}]" for i in range(8)]  # as CFG OUTn counts them
NAMES = [f"uo{i}" for i in range(8)] + [f"uio{i}" for i in range(8)]
INPUTS = [f"ui{i}" for i in range(8)] + [f"uio{i}" for i in range(8)]  # as CFG INn counts them
HOST_PIN = 5


class Wrong(Exception):
    """The rules and the model do not agree, or a scenario does not do what it is for."""


# --- levels that the test bench gives ---------------------------------------------------------------------------------------------


@dataclass
class Sender:
    """A `uart_sender` of oracle/peers.py as a source of plain levels: byte 0x55 is a square wave that never pauses, byte 0x00 is low for 9 bits and high for 1."""

    pin: str     # ui_in[n] or uio[n]
    begin: int   # cycle of ARCH section 3 in which the first start bit begins
    bit: int
    byte: int
    count: int

    def changes(self) -> list[tuple[int, int]]:
        bits = [0, *(self.byte >> i & 1 for i in range(8)), 1]
        return [(self.begin + self.bit * (10 * k + i), level) for k in range(self.count) for i, level in enumerate(bits)]

    def yaml(self) -> str:  # the peer counts from the cycle after the one in which rst_n rises, which is cycle -1
        data = f"[{', '.join([f'0x{self.byte:02X}'] * self.count)}]"
        return f'  - {{kind: uart_sender, pins: {{data: "{self.pin}"}}, config: {{cycles_per_bit: {self.bit}, delay_cycles: {self.begin + 1}, bytes: {data}}}}}'


def outside(host: Host, senders: list[Sender], cycles: int) -> tuple[list[int], list[int]]:
    """ui_in and the levels that the bench gives to uio, in every cycle."""
    changes: dict[int, list[tuple[int, int]]] = {}
    for cycle, bits in host.levels.items():
        changes.setdefault(cycle, []).extend(bits.items())
    for s in senders:
        place = int(s.pin[-2]) + (8 if s.pin.startswith("uio") else 0)
        for cycle, level in s.changes():
            changes.setdefault(cycle, []).append((place, level))
    now, found = 0xFF00 | REST, []
    for cycle in range(cycles):
        for bit, level in changes.get(cycle, []):
            now = now & ~(1 << bit) | level << bit
        found.append(now)
    return [n & 255 for n in found], [n >> 8 for n in found]


# --- the golden model -------------------------------------------------------------------------------------------------------------


READABLE = {0, 1, 2, 4, 5, 6, 7, *range(0x10, 0x18), *range(0x1C, 0x20)}
WRITABLE = {1, 2, 4, 5, 6, 7, *range(0x10, 0x1C)}


class Known:
    """What the host knows without looking: the registers that only it writes. The pointers of the memories move with every access that is not refused, and HERR[0] tells of a
    refusal, so these two are lists of accesses, by number, until the trace says which were refused (ARCH section 7)."""

    def __init__(self) -> None:
        self.registers = {1: 0, 4: 0, 6: 0} | {0x14 + t: 0 for t in range(4)}
        self.moved: dict[int, list[int]] = {4: [], 6: []}
        self.tried: list[int] = []
        self.flags = 0           # HERR[3:1]
        self.words = [0] * 4     # in each TX, as long as no thread has run
        self.ran = False
        self.accesses = 0

    def access(self, register: int) -> int:
        """The address of an access through PDATA or DDATA, if no access since the last write of the pointer is refused."""
        pointer = register - 1
        self.moved[pointer].append(self.accesses)
        self.tried.append(self.accesses)
        self.accesses += 1
        return (self.registers[pointer] + len(self.moved[pointer]) - 1) % 256

    def value(self, register: int, refused: list[bool]) -> int:
        if register == 0 or register not in READABLE:
            return 0x4D01 if register == 0 else 0
        if register == 2:
            return int(any(refused[i] for i in self.tried)) | self.flags
        base = self.registers[register]
        return (base + sum(not refused[i] for i in self.moved[register])) % 256 if register in self.moved else base


def actions(script: str, host: Host) -> tuple[list[str], list[tuple[Known, int] | None]]:
    """The script of test/tb/loader.py as lines of ARCH "Trace", "Host", and for each word that the host reads None, if a trace gives it, or what is known then and the register.
    An edge in n acts in n + 4 (ARCH section 7)."""
    lines, frames, known, reads = [], iter(host.edges), Known(), []
    for name, *rest in filter(None, (part.split() for part in script.split(";"))):
        if name in ("wait", "at", "low", "rest"):
            continue
        if name == "cut":  # ends in the middle of its first word: "An incomplete word has no effect"
            next(frames)
            continue
        if name == "load":
            for register, words in ((4, [int(rest[1][1:], 0)]), (5, [int(w, 16) for w in (host.root / rest[0]).read_text().split()])):
                _frame(lines, known, register, words, next(frames))
            continue
        numbers = [int(a, 0) for a in rest]
        edges = next(frames)
        if name == "read":
            for edge in edges:
                k, register = edge - 23 * 16 + 4, numbers[0]  # the first of 24 rising edges
                traced = register in (5, 7) or register >> 2 in (4, 7)
                known.flags |= 8 * (register not in READABLE) | 4 * (register >> 2 == 7 and not known.ran)
                if register in (5, 7):
                    lines.append(f"{k} {'pread' if register == 5 else 'dread'} {known.access(register):02x}")
                elif traced:
                    lines.append(f"{k} {'stat' if register >> 2 == 4 else 'rx'} {register & 3}")
                reads.append(None if traced else (deepcopy(known), register))
        else:
            _frame(lines, known, numbers[0] + (0x18 if name == "tx" else 0), numbers[1:], edges)
    return lines, reads


def _frame(lines: list[str], known: Known, register: int, words: list[int], edges: list[int]) -> None:
    for word, edge in zip(words, edges, strict=True):
        k = edge + 4
        if register not in WRITABLE:
            known.flags |= 8
        elif register in (4, 6):
            known.registers[register], known.moved[register] = word & 255, []
        elif register in (5, 7):
            lines.append(f"{k} {'pwrite' if register == 5 else 'dwrite'} {known.access(register):02x} {word:04x}")
        elif register == 1:
            lines.append(f"{k} run {word & 15:x}")
            known.registers[1] = word & 15
            known.ran |= known.registers[1] > 0
        elif register == 2:
            known.tried = [] if word & 1 else known.tried
            known.flags &= ~word
        elif register >> 2 == 4:
            lines.append(f"{k} clear {register & 3} {word & 31:02x}")
        elif register >> 2 == 5:
            lines.append(f"{k} entry {register & 3} {word & 255:x}")
            known.registers[register] = word & 255
        else:
            lines.append(f"{k} tx {register & 3} {word:04x}")
            known.flags |= 2 * (known.words[register & 3] == 4 and not known.ran)
            known.words[register & 3] = min(4, known.words[register & 3] + 1)


@dataclass
class Run:
    """What the model says. Pins as CFG OUTn counts them; a released uio pin has the level from outside, else the pull-up."""

    levels: list[int]           # of the 16 output pins in each cycle, uo[5] as 1
    enables: list[int]          # uio_oe
    answers: list[int]          # the words that the host reads, by the model and by ARCH section 7
    records: list[str]          # the whole trace
    host: list[str]             # what the model got
    pins: list[str]


def model(root: Path, host: Host, script: str, uio: list[int], ui: list[int], cycles: int) -> Run:
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        (folder / "none.hex").write_text("ffff\n")  # the host loads every program through the pins
        lines, answers = actions(script, host)
        (folder / "host").write_text("\n".join(lines) + "\n")
        both = list(zip(ui, uio))
        pins = [f"{c} {a:02x} {b:02x}" for c, (a, b) in enumerate(both) if c == 0 or both[c - 1] != (a, b)]
        (folder / "pins").write_text("\n".join(pins) + "\n")
        done = subprocess.run([sys.executable, "-P", root / "factory/launch.py", "model", "--program", folder / "none.hex", "--pins", folder / "pins", "--host", folder / "host",
                               "--cycles", str(cycles), "--out", folder / "out"], cwd=root, capture_output=True, text=True)
        if done.returncode:
            raise Wrong(f"the model exits with {done.returncode}: {done.stderr[-600:]}")
        records = [line.split() for line in (folder / "out").read_text().splitlines()]
    changes = {int(r[1]): [int(x, 16) for x in r[2:]] for r in records if r[0] == "P"}
    now, levels, enables = [0xFF, 0, 0], [], []
    for cycle in range(cycles):
        now = changes.get(cycle, now)
        levels.append(now[0] | (now[1] & now[2] | uio[cycle] & ~now[2]) << 8)
        enables.append(now[2])
    memory = [r for r in records if r[0] == "H" and r[2] in ("dread", "dwrite", "pread", "pwrite")]
    refused = [r[-1] == "refused" for r in memory]
    asked = [line.split()[1:3] for line in lines if line.split()[1] in ("dread", "dwrite", "pread", "pwrite")]
    if asked != [r[2:4] for r in memory]:
        raise Wrong("the model did not do all accesses in order")
    given = iter([0 if r[-1] == "refused" else int(r[-1], 16) for r in records if r[0] == "H" and r[2] in ("dread", "pread", "stat", "rx")])  # ARCH section 7: a refused read gives 0
    return Run(levels, enables, [next(given) if a is None else a[0].value(a[1], refused) for a in answers], [" ".join(r) for r in records], lines, pins)


# --- scenarios --------------------------------------------------------------------------------------------------------------------


SELECT = "ui_in[7]"


@dataclass
class Frame:
    """A check of plain levels in cells of 8 cycles. `clock` falls when a cell begins and rises in its middle, where the judge of SPI in mode 3 samples. With a setup of
    4 cycles, the whole half period, it allows a pin to change only on the falling edge, so every change must be in its exact cycle."""

    clock: str
    begin: int
    cells: int
    setup: int

    def sender(self) -> Sender:
        return Sender(self.clock, self.begin, 4, 0x55, self.cells // 5)


def select(frames: list[Frame]) -> Sender:
    """It is low from before the first cell to after the last one."""
    begin = frames[0].begin - 8
    return Sender(SELECT, begin, (frames[-1].begin + 8 * frames[-1].cells + 8 - begin) // 9 + 1, 0x00, 1)


@dataclass
class Scenario:
    name: str
    about: list[str]
    asm: str
    script: str
    cycles: int
    senders: list[Sender] = field(default_factory=list)
    reads: list[tuple[list[int | None], str]] = field(default_factory=list)  # the words of each read frame, by the rules, and what they are; None: from the trace
    waves: dict[int, list[int]] = field(default_factory=dict)  # level of an output pin in each cycle
    frames: list[Frame] = field(default_factory=list)           # how these are checked
    more: dict[str, str] = field(default_factory=dict)          # other sources, by name
    loops: tuple[int, ...] = ()  # output pins that only the program itself looks at
    traced: bool = False         # what the host reads comes from w10_spec.py and the model, which must agree in the whole trace

    def yaml(self) -> str:
        out = [f"# {line}" for line in self.about]
        out += [f"# Made by test/top/w7_coverage.py, which also says how. The program is {self.name}.asm.", f"name: {self.name}", "package: W7", "testbench: test.tb.loader",
                f"max_cycles: {self.cycles}", "plusargs:", "  tap: 1", f'  host: "{self.script}"']
        if self.senders:
            out += ["peers:", *(s.yaml() for s in self.senders)]
        out += ["checks:", "  - id: host_reads  # each word: 8 dummy bits, then 16 bits. HMISO moves 4 cycles after the falling edge (architecture.md section 7)", "    protocol: spi",
                '    pins: {cs: "ui_in[0]", sck: "ui_in[1]", miso: "uo_out[5]"}', "    config: {mode: 0, half_period_cycles: 8, min_setup_cycles: 4, min_hold_cycles: 8}",
                "    expect:", "      frames:"]
        for words, what in self.reads:
            data = ", ".join(["0xFF", *(f"0xFF, 0x{w >> 8:02X}, 0x{w & 255:02X}" for w in words)])
            out.append(f"        - {{miso: [{data}]}}  # {what}")
        for pin, wave in sorted(self.waves.items()):
            for number, f in enumerate(self.frames):
                samples = [wave[f.begin + 8 * i + 4] for i in range(f.cells)]
                words = [int("".join(map(str, samples[i : i + 40])), 2) for i in range(0, f.cells, 40)]
                out += [f"  - id: {NAMES[pin]}_{number}", "    protocol: spi", f'    pins: {{cs: "{SELECT}", sck: "{f.clock}", miso: "{PINS[pin]}"}}',
                        f"    config: {{mode: 3, bits: 40, half_period_cycles: 4, min_setup_cycles: {f.setup}, min_hold_cycles: 4}}",
                        f"    expect: {{frames: [{{miso: [{', '.join(f'0x{w:010X}' for w in words)}]}}]}}"]
        still = [p for p in range(16) if p != HOST_PIN and p not in self.waves and p not in self.loops and f"uio[{p - 8}]" not in [s.pin for s in self.senders]]
        if still:
            out += ["  - id: others  # architecture.md section 5.2: uo rests at 1; a released uio pin shows the pull-up", "    protocol: quiet",
                    "    pins: {all: [" + ", ".join(f'"{PINS[p]}"' for p in still) + "]}", "    config: {level: 1}"]
        return "\n".join(out) + "\n"



# --- every output ----------------------------------------------------------------------------------------------------------------

# One turn of a pin that all four lanes of its owner are mapped to: steps of 8 cycles before the change, and the instruction. ISA 4.2: the lower lane wins, a released lane does
# not toggle, a release drives 1 on uo and lets go of uio, where the pull-up gives 1. OUT takes the bits 0, 0, 0, 1, 0, 0, 0, 1 of OSR.
TURN = [
    (1, "SET L0=0"), (1, "SET L1=1"), (2, "SET L2=0"), (1, "SET L3=1"), (1, "SET L1=0"), (2, "SET L0=1"), (1, "SET L3=0"), (1, "SET L2=1"),
    (2, "SET L0=0, L1=1"), (1, "SET L1=1, L2=0"), (1, "SET L2=0, L3=1"), (2, "SET L0=1, L2=0"), (1, "SET L1=0, L3=1"), (1, "SET L0=1, L3=0"),
    (1, "SET L0=0, L1=1, L2=1, L3=1"), (2, "SET L0=1, L1=0, L2=0, L3=0"),
    (1, "SET L0=t"), (2, "SET L1=t"), (1, "SET L1=t"), (1, "SET L2=t"), (2, "SET L2=t"), (2, "SET L3=t"), (1, "SET L3=t"), (1, "SET L0=t"),
    (2, "SET L3=0"), (1, "SET L1=z"), (1, "SET L2=0"), (1, "SET L0=z"), (2, "SET L0=0"), (1, "SET L2=z"), (2, "SET L1=0"), (1, "SET L3=z"),
    (1, "OUT L0=d"), (2, "OUT L1=n"), (1, "OUT L0=o"), (1, "OUT L1=o"), (2, "OUT L1=d"), (1, "OUT L0=n"), (1, "OUT L1=o"), (2, "OUT L0=o"),
    ]  # fmt: skip
TOUCH = [(1, f"SET L{lane}={level}") for lane in range(4) for level in (1, 0)]
FIRST = {name: [(1, f"SET L{lane}=t") for lane in lanes for _ in range(2)] for name, lanes in (("touch3", (3,)), ("down", (2, 1, 0)))}  # from the level that the claim gives a lane, 1 or z
JOINT = [(1, "SET L0=z, L1=1, L2=1, L3=1"), (1, "SET L0=1, L1=z, L2=z, L3=z"), (1, "SET L0=0, L1=1, L2=1, L3=1"), (1, "SET L0=1, L1=0, L2=0, L3=0")]
JOINT += [(1, "SET L1=0, L2=1, L3=1"), (1, "SET L1=1, L2=0, L3=0"), (1, "SET L2=0, L3=1"), (1, "SET L2=1, L3=0")]  # the winner's level, never that of another lane
DOWN = FIRST["down"] + JOINT + TURN + [(1, f"SET L{lane}=z") for lane in range(4)] + [(1, f"SET L{lane}=t") for lane in (0, 0, 1, 1, 2, 2, 3, 3)] + [(1, "SET L0=0")]  # a released lane stays released; and every pin is low when its thread stops
ALONE = [(1, f"SET L{lane}=t") for lane in range(4)] + [(1, "SET L0=0, L1=0, L2=0, L3=0")]  # after a claim of one lane only this lane starts from the level at rest
STEPS = {1: "+A", 2: "+B"}
GAP = 6                       # cells that ADV puts between two turns
OFFSETS = (0, 5, 11, 18)      # cells by which the threads of the four groups start later, so that no two pins do the same at the same time
LEAD = 8                      # cells from the falling edge that starts a phase to the first possible change
ACTIVE = 5040                 # cycles from the edge that starts a phase to the stop that ends it


def refused_claims(group: int) -> list[int]:
    """For each lane a pin that another thread owns by then."""
    return [4 * ((group + 1 + lane % 3) % 4) + lane for lane in range(4)]


def act(text: str, state: list[str], bit: int) -> dict[int, str]:
    """ISA 4.2: what one SET or OUT makes each lane drive, as 0, 1 or z. `state` has what each lane drove last."""
    found = {}
    for item in text.split(" ", 1)[1].split(", "):
        lane, code = int(item[1]), item[3]
        found[lane] = {"t": {"0": "1", "1": "0", "z": "z"}[state[lane]], "d": str(bit), "n": str(1 - bit), "o": "z" if bit else "0"}.get(code, code)
        state[lane] = found[lane]
    return found


ROUTINES = {"touch": TOUCH, "turn": TURN, "down": DOWN, "touch3": FIRST["touch3"] + TOUCH, "alone": ALONE, "end": [(1, "SET L3=0")]}
Block = list[tuple[str, dict[int, int | None]]]  # routines, and what is claimed before each


def output_blocks(up: bool) -> list[Block]:
    """For each group of four pins what its thread does. Up: lanes come to a pin and leave it from 0 to 3, one by one. Down: lane 3 comes and leaves first, then the others."""
    found = []
    for group in range(4):
        pins = range(4 * group, 4 * group + 4)
        if up:
            block: Block = [("touch" if lane < 3 else "turn", {lane: pin}) for pin in pins for lane in range(4)]
            block += [("turn", dict(enumerate(refused_claims(group))))] + [("touch", {lane: None}) for lane in range(3)]
        else:
            block = [step for pin in pins for step in (("touch3", {3: pin}), ("down", {2: pin, 1: pin, 0: pin}))]
            block += [("alone", {lane: pins[3]}) for lane in (0, 1, 2, 3, 0)]
        found.append([*block, ("end", {})])
    return found


def output_program(blocks: list[Block], what: list[str]) -> tuple[str, list[int], int]:
    """The source, the address of each block and the number of words."""
    lines, entries, at = [*(f"; {line}" for line in what), "         .raw"], [], 0
    for group, block in enumerate(blocks):
        entries.append(at)
        lines += [f"group{group}:  LDI  C, {8 * (LEAD + OFFSETS[group])}", "         JAL  r2, begin"]
        for routine, claims in block[:-1]:
            lines += [f"         CFG  OUT{lane}, {'off' if pin is None else NAMES[pin]}" for lane, pin in claims.items()] + [f"         JAL  r2, {routine}"]
        lines += ["         SET  L3=0, +A            ; low until the host stops the thread", "         HALT"]
        at += 4 + sum(len(claims) + 1 for _, claims in block[:-1])
    lines += ["begin:   CFG  IN0, ui4            ; HCS_N", "         LDI  A, 8", "         LDI  B, 16", "         LDI  r3, 0x88", "         NOW  8",
              "         WAIT L0=0, edge          ; D = the cycle in which a frame of the host begins, the same for all threads", "         GET  r0, ID",
              "         LD   r0, r0, 0           ; the host says how many cycles later this thread is", "         ADD  C, r0", "         SET  +C", "         JR   r2"]
    turn = "down" if blocks[0][1][0] == "down" else "turn"
    names = (blocks[0][0][0], turn, *(["alone"] if turn == "down" else []))
    for name in names:
        lines += [f"{name}:".ljust(9) + f"ADV  {8 * GAP}"] + (["         PUT  OSR, r3", *(f"         CFG  OUT{lane}, uo5" for lane in range(4))] if name == turn else [])
        lines += [f"         {text}, {STEPS[step]}" for step, text in ROUTINES[name]] + ["         JR   r2"]
    return "\n".join(lines) + "\n", entries, at + 11 + sum(len(ROUTINES[name]) + 2 for name in names) + 5


def every_output() -> Scenario:
    blocks = [output_blocks(True), output_blocks(False)]
    up = output_program(blocks[0], [
        "Four blocks, one for each group of four pins. The four lanes of a thread come to a pin one after the other, and leave it in the same order for the next pin.",
        "After each move every lane drives 0 and 1. When all four are on one pin, they take a long turn. At last each lane tries to claim a pin of another thread, which",
        "changes nothing, so the last turn is on the fourth pin again. The same holds for uo5. Then the lanes leave that pin for none. In four phases each thread runs each block."])
    down = output_program(blocks[1], ["As w7_every_output.asm, but lane 3 is the first on each pin and alone there for a while."])
    later = _Later(up[2], {"w7_every_output_down.hex": down[2]})

    def entries(phase: int) -> str:
        starts = (up if phase < 4 else down)[1]
        return "; ".join(f"write {0x14 + t:#x} {starts[(t + phase) % 4]:#x}" for t in range(4))

    # In the first four phases all is on the grid of the clock, so the cycle of each change is checked, and all threads stop together. In the other four each thread is another
    # number of cycles late, 0 to 3, which the check cannot tell, and they stop one after the other, each time in another slot. So nobody can use the time or the stop of another.
    script = f"load {FOLDER}/w7_every_output.hex @0; {entries(0)}; write 6 0; write 7 0 0 0 0; wait 200"
    at = Host(script, later, None, True).at
    frames, base = [], at + 720 + -(at + 720) % 8
    go, stop = [], []  # the edges that the threads wait for, and the cycles from which the pins of each thread are at rest
    script += f"; at {base - 720}; write 1 0 15"
    for phase in range(8):
        if phase % 4 == 0:
            frames.append(Frame(("ui_in[2]", "ui_in[3]")[phase // 4], base - 64, 0, 4 if phase < 4 else 1))
        go.append(base)
        end = base + ACTIVE
        script += f"; at {base}; {entries(phase + (phase != 3))}"
        if phase == 7:
            script += f"; at {end}; read 0x10 1; read 0x11 1; read 0x12 1; read 0x13 1"
            end += 2600
        if phase < 4:
            stop.append([end] * 4)
            script += f"; at {end - 381}; write 1 0" + (" 15" if phase < 3 else "")
        else:
            order = [(phase + i) % 4 for i in range(4)]
            stop.append([end + 408 * order.index(t) + (3, 1, 2, 0)[(order.index(t) + phase // 2) % 4] for t in range(4)])
            mask = 15
            for t in order:
                mask &= ~(1 << t)
                script += f"; at {stop[-1][t] - 381}; write 1 {mask}"
            end += 3 * 408
            script += " 15" if phase < 7 else ""
        base = end + 320
        if phase % 4 == 3:
            frames[-1].cells = 40 * ((end + 32 - frames[-1].begin) // 320 + 1)
        if phase == 3:
            script += f"; load {FOLDER}/w7_every_output_down.hex @0; {entries(4)}; write 6 0; write 7 0 1 2 3; wait 200"
            at = Host(script, later, None, True).at
            base = at + 720 + -(at + 720) % 8
            script += f"; at {base - 720}; write 1 0 15"
    host = Host(script, later, None, True)
    runs = [(int(k), int(r[0], 16)) for k, name, *r in map(str.split, actions(script, host)[0]) if name == "run"]
    if sorted({c for s in stop for c in s}) != [k + 1 for (k, mask), (_, before) in zip(runs[1:], runs) if before & ~mask]:
        raise Wrong("the threads stop in other cycles than planned")  # ARCH section 7: at rest from the cycle after the write of RUN
    end = select(frames)
    cycles = max(end.begin + 9 * end.bit, host.at) + 40
    waves = {pin: [1] * cycles for pin in range(16) if pin != HOST_PIN}
    for phase in range(8):
        for g in range(4):
            t = (g - phase) % 4  # the thread that runs this block
            at, lanes, state = go[phase] + 8 * (LEAD + OFFSETS[g]) + (t if phase > 3 else 0), [None] * 4, ["1"] * 4
            for routine, claims in blocks[phase // 4][g]:
                for lane, pin in claims.items():
                    if pin is None:
                        lanes[lane] = None  # ISA 5.4: the claim and the last level stay
                    elif pin // 4 == g and pin != HOST_PIN:
                        lanes[lane], state[lane] = pin, "1" if pin < 8 else "z"
                at, bits = at + (8 * GAP if claims else 0), iter([0, 0, 0, 1] * 2)
                for step, text in ROUTINES[routine]:
                    at += 8 * step
                    drives = act(text, state, next(bits) if text.startswith("OUT") else 0)
                    for lane in sorted(drives, reverse=True):  # the lower lane wins
                        if lanes[lane] is not None:
                            waves[lanes[lane]][at:] = [int(drives[lane] != "0")] * (cycles - at)
            if at >= stop[phase][t]:
                raise Wrong(f"phase {phase} is too short for group {g}: {at - go[phase]} cycles")
            for p in range(4 * g, 4 * g + 4):
                if p != HOST_PIN:
                    if phase > 3 and waves[p][stop[phase][t] - 1]:
                        raise Wrong(f"{NAMES[p]} is not low when thread {t} stops")
                    waves[p][stop[phase][t] :] = [1] * (cycles - stop[phase][t])
    return Scenario(
        "w7_every_output",
        ["Every output lane of every thread on every pin: levels, toggle, release, data bits, which of two lanes wins, lanes that move on while the pin stays, lanes without a pin,",
         "and claims that are refused. A thread works on four pins, one after the other. The host stops the threads, and then each thread gets the next four pins, eight times in all.",
         "Two checks for each pin compare its level all the time, in cells of 8 cycles. In the first half every change must be in its exact cycle. In the second half lane 3 comes first, each thread is",
         "0 to 3 cycles late, which the check does not tell, and the threads stop one after the other. ui_in[2] and ui_in[3] are the clocks of the checks."],
        up[0], script, cycles, [select(frames), *(f.sender() for f in frames)],
        [([0x70], f"STAT{t}: PIN is the only fault, by claims of uo5") for t in range(4)], waves, frames, more={"w7_every_output_down": down[0]})


# --- every input -----------------------------------------------------------------------------------------------------------------

HALF = 32  # the square waves change every 32 cycles, HSCK every 8


def lanes_in(k: int) -> list[int]:
    return [(k + 5 * lane) % 16 for lane in range(4)]


def every_input() -> Scenario:
    lines = ["; 16 times other pins on the four input lanes: lane n is on pin (k + 5n) mod 16 in round k. All four threads run all of it.",
             "; For each lane and level v the first WAIT finds an edge, live. The second one looks at the up to 13 cycles after it, in which nothing happens, and must wait for the next",
             "; edge, in cycle t. The next two find that one again when it is 6 to 9 and 10 to 13 cycles old, the second one after four cycles without v. SET looks at all lanes in",
             "; t + 64, where the square waves have their next edge of this kind. The WAIT after it starts there.",
             "         .raw", "         LDW  A, 65532            ; -4; also the mask of the CRC steps that mix all results", f"         LDI  B, {2 * HALF}", "         NOW  40"]
    for k in range(16):
        lines += [f"         CFG  IN{lane}, {INPUTS[pin]}" for lane, pin in enumerate(lanes_in(k))] + ["         JAL  r0, round"]
    lines += ["         GET  r0, ID", "         ST   r7, r0, 0", "         HALT", "round:"]
    for level in (1, 0):
        for lane in range(4):
            lines += [f"         WAIT L{lane}={level}, edge", "         ADV  8", "         NOP", "         NOP", f"         WAIT L{lane}={level}, edge", f"         WAIT L{lane}={level}, +A", f"         WAIT L{lane}={level}, edge", "         GET  r1, S", "         GET  r2, S",
                      "         SET  +B", f"         WAIT L{lane}={level}", "         GET  r3, S", "         JAL  r4, mix"]
    lines += ["         JR   r0", "mix:"]
    for item in ("r1", "r2", "r3", "S", "D"):
        lines += [f"         GET  r1, {item}"] if item in "SD" else []
        lines += [f"         XOR  r7, {'r1' if item in 'SD' else item}", "         CRC  r7, A"]
    lines += ["         ADV  96", "         JR   r4"]
    asm = "\n".join(lines) + "\n"
    words = 4 + 16 * 5 + 3 + 8 * 13 + 1 + 5 * 2 + 2 + 2
    frames = 56
    script = f"load {FOLDER}/w7_every_input.hex @0; wait 300; write 1 15"
    start = Host(script, _Later(words), None, True).at
    script += "".join("; read 6 1; wait 40; write 6 0x5555; wait 24" for _ in range(frames))
    script += "; write 6 0; read 7 4; read 0x10 1; read 0x11 1; read 0x12 1; read 0x13 1"
    pins = [f"ui_in[{i}]" for i in (2, 3, 7)] + [f"uio[{i}]" for i in range(8)]
    begin = start - 300
    senders = [Sender(pin, begin + 3 * i, HALF, 0x55, 0) for i, pin in enumerate(pins)]
    host = Host(script, _Later(words), None, True)
    cycles = host.at + 40
    busy = host.edges[-6][0]  # the program must be done before the host reads the results
    for s in senders:
        s.count = (busy - begin) // (10 * HALF) + 1
    ui, uio = outside(host, senders, cycles)
    levels = [a | b << 8 for a, b in zip(ui, uio)]
    seen = [every_input_result(levels, host.edges[2][0] + 7 + t + 12 + 40) for t in range(4)]
    if len({s for s, _ in seen}) != 1:
        raise Wrong("the four threads should see the same")
    if seen[0][1] > busy - 200:
        raise Wrong(f"the program ends in cycle {seen[0][1]}, the results are read in {busy}")
    dptr = [([v], "DPTR, only to move the pins of the host link and their copies") for v in [0] + [0x55] * (frames - 1)]
    return Scenario(
        "w7_every_input",
        ["Every input lane of every thread on every pin, 0 to 15: both edges and both levels, found when they are 2 to 13 cycles old, 13 cycles without an edge, and snapshots of all lanes in exact cycles.",
         "The inputs are square waves that change every 32 cycles, each at another time, and the pins of the host link, which works all the while.",
         "All results of a thread are mixed into one word. All four threads must have the same word, because an event has one cycle, whatever slot looks at it (isa.md sections 4.3 and 4.5)."],
        asm, script, cycles, senders,
        [*dptr, ([seen[0][0]] * 4, "DDATA: the mixed results of threads 0 to 3")] + [([0x60], f"STAT{t}: halted, no fault, so no WAIT and no SET was late") for t in range(4)])


class _Later:
    """Stands for the root while a hex file is not there yet: only its number of words matters for the times of the host."""

    def __init__(self, words: int, others: dict[str, int] | None = None) -> None:
        self.words, self.others = words, others or {}

    def __truediv__(self, name: str) -> "_Later":
        return _Later(self.others.get(name.split("/")[-1], self.words))

    def with_suffix(self, suffix: str) -> "_Later":
        return self

    def is_file(self) -> bool:
        return False

    def read_text(self) -> str:
        return "0\n" * self.words


def every_input_result(levels: list[int], deadline: int) -> tuple[int, int]:
    """The word of one thread by ISA 4.2, 4.3, 4.5 and 5.2, and the cycle of its last event. No slot is needed, because nothing is late."""
    def find(pin: int, level: int, since: int, edge: bool) -> int:
        while levels[since] >> pin & 1 != level or edge and levels[since - 1] >> pin & 1 == level:
            since += 1
        return since

    word = 0
    for k in range(16):
        lanes = lanes_in(k)

        def snapshot(cycle: int) -> int:
            return sum((levels[cycle] >> pin & 1) << lane for lane, pin in enumerate(lanes))  # noqa: B023

        for level in (1, 0):
            for lane in range(4):
                event = find(lanes[lane], level, find(lanes[lane], level, deadline, True) + 8, True)
                again = find(lanes[lane], level, event - 4, False)
                third = find(lanes[lane], level, again, True)
                look = third + 2 * HALF
                last = find(lanes[lane], level, look, False)
                for item in (snapshot(again), snapshot(third), snapshot(look), snapshot(last), last % 65536):
                    word ^= item
                    word = word >> 1 ^ (0xFFFC if word & 1 else 0)  # LB stays 0: nothing is shifted
                deadline = last + 96
    return word, deadline


# --- every fault -----------------------------------------------------------------------------------------------------------------


def every_fault() -> Scenario:
    lines = ["; Every fault that a thread can set, isa.md section 2. All four threads run it.", "         .raw",
             "         CFG  OUT0, uo5           ; PIN: the pin of the host link", "         NOW  0", "         SET                      ; LATE: D is 4 cycles before this slot",
             "         PULL                     ; UNDER: TX is empty", *["         PUSH"] * 4, "         PUSH                     ; OVER: RX has 4 words", "         .word 0xE000             ; ILL"]
    begin = len(lines) - 2
    lines += ["; MSB first: the first bit of a word is the one below the threshold, and comes straight from TX. Each thread has four of the 16 thresholds."]
    for t in range(4):
        lines += [f"         LDW  r6, 0x8A5A          ; thread {t}", f"         LDI  r7, {t + 1}"]
        lines += [x for n in range(4) for x in (f"         CFG  OSR, {4 * n + t + 1}, msb, auto", "         BIT", "         CRC  r7, r6")] + [f"         LDI  r0, {t}", "         ST   r7, r0, 0", "         HALT"]
    size = begin + 4 * 18
    script = f"load {FOLDER}/w7_every_fault.hex @0; write 1 15; wait 100"
    faults, reads = [0x1F] * 4, []

    def read_all(what: str) -> str:
        reads.extend(([0x1060 + f], f"STAT{t}: {what}") for t, f in enumerate(faults))
        return "".join(f"; read {0x10 + t:#x} 1" for t in range(4))

    script += read_all("all five faults, halted, four words in RX")
    for turn in range(5):
        for t in range(4):
            bit = (turn + 2 * t) % 5
            script += f"; write {0x10 + t:#x} {1 << bit:#x}"
            faults[t] &= ~(1 << bit)
        script += read_all(f"bit {', '.join(str((turn + 2 * t) % 5) for t in range(4))} of threads 0 to 3 cleared")
    script += "".join(f"; tx {t} {' '.join(str(w) for w in range(t + 1))}; read {0x1C + t:#x} {t + 1}" for t in range(4))
    reads += [([0] * (t + 1), f"RX{t}: {t + 1} of the four words") for t in range(4)]
    for t in range(4):
        script += f"; read {0x10 + t:#x} 1"
        reads.append(([(3 - t) << 10 | (t + 1) << 7 | 0x60 | faults[t]], f"STAT{t}: another number of words in each TX and RX"))
    script += "; write 1 0; write 1 15; wait 100"
    faults = [0x1F] * 4
    script += read_all("all five again after a stop and a start")
    several = (0b00111, 0b11001, 0b11010, 0b11100)  # any two bits are together in one of them
    for turn in range(4):
        script += "; write 1 0; write 1 15; wait 100" if turn else ""
        for t in range(4):
            script += f"; write {0x10 + t:#x} {several[(turn + t) % 4]:#x}"
            faults[t] = 0x1F & ~several[(turn + t) % 4]
        script += read_all("three bits cleared at once")
    script += "; write 1 0"
    for t in range(4):
        script += f"; write 1 {1 << t}; wait 100; read 0x1 1"
        reads.append(([1 << t], f"RUN: only thread {t} runs"))
        faults = [0x1F if other == t else -0x1060 for other in range(4)]
        script += read_all(f"thread {t} is halted, the others are stopped")
        for count in range(1, 5):
            script += f"; tx {t} {count}; read {0x10 + t:#x} 1"
            reads.append(([0x107F | count << 7], f"STAT{t}: {count} words in TX"))
        faults = [0x21F if other == t else -0x1060 for other in range(4)]
        script += read_all(f"four words in TX and in RX of thread {t}, none in the others")
    script += "; write 1 0"
    reads += [([0], f"STAT{t} after the stop") for t in range(4)]
    script += "".join(f"; read {0x10 + t:#x} 1" for t in range(4))
    rng = random.Random(1)
    words = [[rng.randrange(65536) for _ in range(4)] for _ in range(4)]
    for flip in (0, 0xFFFF):  # each of these bits is once 0 and once 1
        script += "; write 1 0" + "".join(f"; write {0x14 + t:#x} {begin + 18 * t}" for t in range(4)) + "".join(f"; tx {t} {' '.join(f'{w ^ flip:#x}' for w in words[t])}" for t in range(4))
        script += "; write 1 15; wait 100; write 6 0; read 7 4"
        reads.append(([None] * 4, "the first bits of four words, in each thread"))
    return Scenario("w7_every_fault",
                    ["Every sticky fault in every thread: all threads set all five, and the host clears them one at a time, in each thread in another order.",
                     "STAT of all threads after each round shows that a write clears what it names and nothing else (architecture.md section 7)."],
                    "\n".join(lines) + "\n", script, Host(script, _Later(size), None, True).at + 40, [], reads, traced=True)


# --- the whole state of every thread ----------------------------------------------------------------------------------------------

STATE_SEED = 2  # the first one with which every thread takes every conditional jump and does not take it
CLEAR = 5  # words at the end that clear the data memory
STUB = 13  # words of a stub
PAIRS = ("ADD", "SUB", "AND", "OR", "XOR", "SHL", "SHR", "CRC", "CMP", "LTU")
CONDITIONS = ("Z", "NZ", "TO", "NTO", "LB", "NLB", "TXE", "RXF", "OSN", "P0", "P1", "P2", "P3", "TXN", "MORE")


def mixed_body(rng: random.Random) -> list[str]:
    """Every kind of instruction in a random order, once or more. r7 collects: only steps that lose nothing write it (ADD, a CRC step with a fixed word, ADDI)."""
    pieces: list[list[str]] = []
    label = iter(range(1000))

    def low() -> str:
        return f"r{rng.randrange(7)}"

    def any_one() -> str:
        return f"r{rng.randrange(8)}"

    def collect(register: str) -> str:
        return f"ADD  r7, {register}"

    for name in PAIRS:
        for _ in range(1 + (name in ("SUB", "LTU"))):
            d = low()
            pieces.append([f"{name:4} {d}, {any_one()}", collect(d)] if name not in ("CMP", "LTU") else [f"{name:4} {any_one()}, {any_one()}"])
    for name in ("ADDI", "ANDI", "CMPI", "TSTI", "LDIH"):
        pieces.append([f"{name} {low()}, {rng.randrange(-128, 128) if name == 'ADDI' else rng.randrange(256)}"])
    def skip(jump: str, step: str = "") -> list[str]:
        here = f"s{next(label)}"
        return [f"{jump}, {here}", step or f"ADDI r7, {rng.randrange(1, 128)}", f"{here}:"]

    for condition in CONDITIONS:  # behind something that makes it true in some rounds and false in others
        before = []
        if condition == "Z":  # and these must leave Z alone
            before = [f"TSTI r7, {1 << rng.randrange(1, 8)}", "MOV  r1, r3", "SWAP r2, r1", "CRC  r3, r2", "GET  r0, ID", "LDI  r0, 0"]
        elif condition == "NZ":
            before = [f"TSTI r7, {1 << rng.randrange(1, 8)}"]
        elif condition in ("LB", "NLB"):
            before = ["BIT"]
        elif condition in ("OSN", "MORE"):  # a new threshold in one of four rounds
            before = [f"TSTI r7, {3 << rng.randrange(1, 7)}", *skip("JMP  NZ", f"CFG  OSR, {'16, msb' if condition == 'OSN' else 11}, auto")]
        elif condition in ("TO", "NTO"):
            lane = int(condition == "NTO")
            before = [f"LDI  B, {rng.randrange(8, 40)}", "NOW  12", f"OUT L{lane}=d", "NOW  18", f"WAIT L{lane}={rng.randrange(2)}, to=B"]
        elif condition in ("P0", "P1"):
            before = ["NOW  12", f"OUT L{condition[1]}=d, in", "NOW  18", "SET"]
        pieces.append([*before, *skip(f"JMP  {condition}")])
    for item in ("D", "OSR", "ISR", "S"):
        d = low()
        pieces += [[f"GET  {d}, {item}", collect(d)] for _ in range(2)]
    for step in ("CFG  ISR, 13", "PUSH", "PULL", "PUT  OSR, r1"):  # only in one of eight rounds: they cut words short
        pieces.append([f"TSTI r7, {7 << rng.randrange(1, 6)}", *skip("JMP  NZ", step)])
    pieces += [["BIT"], ["BIT"], [f"PUT  D, {any_one()}", f"ADV  {rng.randrange(4096)}", "GET  r0, D", collect("r0")]]
    pieces += [[f"IN   L{lane}"] for lane in range(4)] + [[f"CFG  INLANE, L{rng.randrange(4)}"] for _ in range(2)]
    for _ in range(3):
        d, a = low(), low()
        pieces += [[f"LD   {d}, {a}, {rng.randrange(32)}", collect(d)], [f"ST   {any_one()}, {a}, {rng.randrange(32)}"]]
    pieces += [["MOV  r4, r7", "ANDI r4, 3", *skip("DJNZ r4")], ["JAL  r6, sub", collect("r6")]]
    timed = ["SET L0=0, L1=t, L2=1, in, +A", "SET L0=t, L3=0, +B", "SET L0=1, L1=z, L3=0, in", "SET L1=t, L3=t", "SET L1=1, L2=t, +A", "OUT L1=n, L2=0, in", "OUT L0=o, L1=d, peek, +B"]
    timed += [f"WAIT L{lane}={rng.randrange(2)}, edge, to=B{', +A' if lane % 2 else ''}" for lane in range(4)]
    for one in timed:
        pieces.append([f"LDI  A, {rng.randrange(1, 24)}", f"LDI  B, {rng.randrange(8, 40)}", f"NOW  {rng.randrange(6, 24)}", one] if "+" in one or "to=" in one else [f"NOW  {rng.randrange(6, 24)}", one])
    rng.shuffle(pieces)
    return [line for piece in pieces for line in piece]


def every_state(seed: int = STATE_SEED) -> Scenario:
    rng = random.Random(seed)
    lines = ["; All kinds of instructions in a random order, in a loop, in all four threads. r7 collects what they compute, and the host reads it.",
             "; Stub k claims uio(2k) and uio(2k+1). A thread sees its own pins, one of its neighbour and HMOSI. It looks at S first: 0 after a stop.", "         .raw"]
    for k in range(4):
        lines += [f"stub{k}:   GET  r1, S", "         ADD  r7, r1", f"         CFG  OUT0, uio{2 * k}", f"         CFG  OUT1, uio{2 * k + 1}", f"         CFG  OUT2, uio{2 * k + 1}",
                  f"         CFG  OUT3, uio{2 * k}", f"         CFG  IN0, uio{2 * k}", f"         CFG  IN1, uio{2 * k + 1}", f"         CFG  IN2, uio{(2 * k + 2) % 8}", "         CFG  IN3, ui6",
                  f"         CFG  ISR, {(16, '16, msb', 7, '12, msb')[k]}, auto", f"         CFG  OSR, {('16, msb', 16, 9, '14, msb')[k]}, auto", "         JAL  r4, loop"]
    lines += ["loop:"] + [("" if line.endswith(":") else "         ") + line for line in mixed_body(rng)]
    lines += ["         GET  r0, ID", "         LD   r1, r0, 16          ; what the loop left before, also from another life of this thread", "         ADD  r7, r1", "         LDW  r1, 0x8A5A          ; with bit 15 a CRC step loses nothing",
              "         CRC  r7, r1", "         ST   r7, r0, 16", "         JMP  loop", "sub:     ADDI r7, 99", "         JR   r6",
              "clear:   LDI  r1, 255             ; at first the host lets one thread clear the data memory, of which nobody knows what is in it",
              "word:    ST   r0, r1, 0", "         DJNZ r1, word", "         ST   r0, r0, 0", "         HALT"]
    asm = "\n".join(lines) + "\n"
    words = sum(1 + (line.split()[0] == "LDW") for line in lines if line.split() and line[0] != ";" and not line.endswith(":") and ".raw" not in line)
    if words > 256:
        raise Wrong(f"the program of w7_every_state has {words} words")
    script, reads = f"load {FOLDER}/w7_every_state.hex @0", []
    entry = [0, 1, 2, 3]

    def do(command: str, what: str = "") -> None:
        nonlocal script
        script += f"; {command}"
        if what:
            reads.append(([None] * int(command.split()[2]), what))

    def enter(t: int, k: int) -> None:
        entry[t] = k
        do(f"write {0x14 + t:#x} {k * STUB:#x}")

    def tx(t: int, count: int) -> None:
        do(f"tx {t} " + " ".join(f"{rng.randrange(65536):#x}" for _ in range(count)))

    do(f"write 0x14 {words - CLEAR:#x}")
    do("write 1 1")
    do("wait 2100")
    do("read 0x10 1", "STAT0: halted")
    do("write 1 0")
    for t in range(4):
        enter(t, t)
    do("write 1 15")
    for turn in range(20):
        t = turn % 4
        others = [o for o in range(4) if o != t]
        for o in rng.sample(others, 2):
            tx(o, rng.randrange(1, 5))
        o = rng.choice(others)
        do(f"read {0x1C + o:#x} {rng.randrange(2, 5)}", f"RX{o}")
        o = rng.choice(others)
        do(f"write {0x10 + o:#x} {rng.randrange(32):#x}")
        do(f"read {0x10 + o:#x} 1", f"STAT{o}, some faults cleared before")
        do(f"wait {rng.randrange(1, 40)}")
        do(f"write 1 {15 & ~(1 << t):#x}")
        do(f"wait {rng.randrange(1, 40)}")
        do(f"read {0x10 + t:#x} 1", f"STAT{t}, stopped")
        enter(t, rng.choice([k for k in range(4) if k not in [entry[o] for o in others]] + [rng.randrange(4)]))
        o = rng.randrange(4)
        do(f"read {0x14 + o:#x} 1", f"ENTRY{o}")
        do("write 1 15")
        tx(t, 4)
        do(f"write 6 {16 + rng.randrange(4)}")
        do("read 7 1", "one of the four words that collect all")
    for t in range(4):
        do(f"read {0x1C + t:#x} 5", f"RX{t}")
        do(f"read {0x10 + t:#x} 1", f"STAT{t}")
    do("write 1 0")
    do("write 6 0")
    do("read 7 24", "the data memory; words 16 to 19 collect all")
    scenario = Scenario(
        "w7_every_state",
        ["All state of every thread: registers, D, shift registers, flags, FIFOs, snapshots, last levels and PC take many values in every thread, with every kind of instruction and condition.",
         "The host stops one thread after the other and starts it again elsewhere, while the other three run, fills and empties their FIFOs and clears faults. Nobody may notice it who should not.",
         "What the program computes is collected in four words of the data memory. Any wrong bit that goes into them changes them for good."],
        asm, script, Host(script, _Later(words), None, True).at + 40, [], reads, loops=tuple(range(8, 16)), traced=True)
    return scenario


# --- stops and starts --------------------------------------------------------------------------------------------------------------

ROUND = 52  # cycles of one round of the loop


def every_stop() -> Scenario:
    lines = [f"; All threads run one loop of {ROUND} cycles, in step. The host stops one of them in a chosen cycle of the loop and starts it again, so that it is in step again.",
             "; Each start looks at all that a stop must clear, then goes on with the sum in the data memory. At that time ui0, the pin of all input lanes after a stop, is 1,",
             "; and ui1, ui2, ui3, ui4 and uio0 are 0, so a lane on another pin is noticed.", "         .raw"]
    for k in range(4):
        lines += [f"stub{k}:   ADD  r7, r4", "         JAL  r4, fresh", f"         CFG  OUT0, uio{2 * k + 1}", f"         CFG  IN0, uio{(2 * k + 3) % 8}", f"         CFG  IN1, uio{(2 * k + 7) % 8}",
                  "         JMP  loop"]
    lines += ["fresh:", *(f"         ADD  r7, r{r}" for r in (0, 1, 2, 3, 5, 6)), "         LDW  r2, 0x8A5A          ; with bit 15 a CRC step loses nothing"]
    for item in ("S", "OSR", "ISR", "D"):
        lines += [f"         GET  r0, {item}", "         ADD  r7, r0", "         CRC  r7, r2"]
    for n, condition in enumerate(("TO", "LB", "OSN", "MORE")):
        lines += [f"         JMP  {'N' * (n < 2)}{condition}, f{n}", f"         ADDI r7, {n + 1}", f"f{n}:"]
    lines += ["         LDW  r1, 0xB5C2          ; thresholds are 16, LSB first and without auto, INLANE is 0, and all input lanes are on ui0", "         PUT  OSR, r1", "         NOW  8", "         SET", "         NOP", "         NOP",
              "         GET  r0, S", "         ADD  r7, r0"]
    lines += ["         BIT", "         CRC  r7, r2", "         IN   L0"] * 3 + ["         BIT", "         IN   L0"] * 12
    lines += ["         JMP  OSN, f8             ; one bit is left", "         ADDI r7, 9", "f8:      BIT", "         JMP  OSN, f9             ; none", "         ADDI r7, 10", "f9:      CRC  r7, r2", "         IN   L0"]
    lines += [f"         CFG  IN{lane}, ui3" for lane in (1, 2, 3)]
    lines += ["         NOW  8", "         SET", "         NOP", "         NOW  8", "         SET  in                  ; the first bit of the second word, a 1 from lane 0", "         IN   L1                  ; 0",
              "         GET  r0, ISR", "         ADD  r7, r0", "         CRC  r7, r2",
              "         GET  r0, ID", "         LD   r1, r0, 16", "         ADD  r7, r1", f"         LDI  A, {ROUND - 12}", "         LDI  B, 12", "         LDI  r1, 0", "         CFG  IN3, ui3", "         JR   r4",
              "loop:    NOW  8", "round:   CFG  IN2, ui7", "         SET  L0=t, +A            ; the snapshot still sees ui7, a 1", "         CFG  IN2, ui3            ; so S changes with each snapshot, and a lost one is noticed", "         LD   r1, r0, 20", "         GET  r3, S", "         ADD  r7, r3",
              "         WAIT L3=0, +B            ; nothing to wait for: ui3 is 0", "         ADD  r7, r1", "         GET  r3, S", "         ADD  r7, r3", "         CRC  r7, r2", "         ST   r7, r0, 16", "         JMP  round"]
    asm = "\n".join(lines) + "\n"
    words = sum(1 + (line.split()[0] == "LDW") for line in lines if line.split() and line[0] != ";" and not line.endswith(":") and ".raw" not in line)
    rng = random.Random(1)
    script = f"load {FOLDER}/w7_every_stop.hex @0; write 6 16; write 7 " + " ".join(f"{rng.randrange(65536):#x}" for _ in range(8))
    script += "".join(f"; write {0x14 + t:#x} {6 * t}" for t in range(4))
    at = Host(script, _Later(words), None, True).at
    begin = at + -at % ROUND
    script += f"; at {begin}; write 1 15; write 6 16"
    at = begin + 1000
    for phase in range(ROUND):
        for t in range(4):
            at += (phase - at) % ROUND
            script += f"; at {at}; write 1 {15 & ~(1 << t)}"
            at += 400
            at += (begin - at) % ROUND
            script += f"; at {at}; write 1 15; write 6 16"  # the second frame holds HCS_N, ui4, at 0
            at += 800
    script += "; wait 600; read 0x10 1; read 0x11 1; read 0x12 1; read 0x13 1; write 1 0; write 6 16; read 7 4"
    reads = [([0x40], f"STAT{t}: runs, no fault") for t in range(4)] + [([None] * 4, "the four sums")]
    end = Host(script, _Later(words), None, True).at
    senders = [*(Sender(f"ui_in[{i}]", 1000, end // 9, 0x00, 1) for i in (2, 3)), Sender("uio[0]", 1000, end // 9, 0x00, 1)]
    return Scenario(
        "w7_every_stop",
        ["The host stops and starts each thread in every cycle of a loop, while snapshots, loads, pin actions and changes of input lanes of all threads are under way.",
         "What belongs to the stopped thread must be gone when it starts again, and what belongs to the others must arrive (architecture.md section 4.3)."],
        asm, script, end + 40, senders, reads, loops=tuple(range(8, 16)), traced=True)


# --- the first instructions after a stop ------------------------------------------------------------------------------------------------


def every_start() -> Scenario:
    look = "         ADD  r7, r0\n         CRC  r7, r6"
    blocks = {
        "dirty": ["LDW  r0, 0xFFFF", *(f"LDW  r{r}, {0x8001 | r << 4 | 1 << r + 7:#x}" for r in range(1, 8)), "CFG  OSR, 7, msb, auto  ; threshold 7, MSB first, auto-pull",
                  "CFG  ISR, 5, msb, auto  ; threshold 5, MSB first, auto-push", "CFG  INLANE, L3", "PUSH", "PUSH", "PUT  OSR, r1", "NOW  8", "SET", "LDI  A, 3", "WAIT L0=0, to=A          ; TO, S",
                  "IN   L0                  ; LB", "CMP  r0, r0              ; Z", *(f"CFG  IN{lane}, uio0" for lane in range(4)), "NOW  8", "WAIT L3=1                ; for ever: uio0 is 0"],
        "fresh": ["JMP  NZ, z0              ; every flag, before anything can change it", "ADDI r7, 1", "z0:", "JMP  NLB, lb0", "ADDI r7, 2", "lb0:", "JMP  NTO, to0", "ADDI r7, 4", "to0:",
                  "JMP  OSN, osn1", "JMP  empty", "osn1:", "ADDI r7, 8", "empty:",
                  "ADD  r7, r6", "LDW  r6, 0x8A5A          ; with bit 15 a CRC step loses nothing", "CRC  r7, r6", look,
                  *(x for r in range(1, 6) for x in (f"ADD  r7, r{r}", "CRC  r7, r6")), *(x for item in ("D", "OSR", "ISR", "S") for x in (f"GET  r0, {item}", look)),
                  "BIT                      ; TX has two words, but without auto-pull this finds nothing: a 1 and UNDER", "CRC  r7, r6", "GET  r0, OSR", look, "PULL                     ; so this is the first word",
                  *["BIT", "CRC  r7, r6"] * 15, "JMP  OSN, one            ; the threshold is 16: one bit is left", "ADDI r7, 16", "one:", "BIT", "CRC  r7, r6", "JMP  OSN, two            ; none", "ADDI r7, 32", "two:",
                  "PULL                     ; the second word", "GET  r0, OSR", look, "CFG  IN1, ui1", "CFG  IN2, ui1", "CFG  IN3, ui1            ; lane 0 is still on ui0, a 1; these are 0", "NOW  12", "SET",
                  *["IN   L0"] * 8, "GET  r0, ISR", look, *["IN   L0"] * 7, "IN   L1", "GET  r0, ISR             ; 16 bits, LSB first", look, "NOW  8", "SET  in                  ; a 1 from lane 0, the first bit again",
                  "GET  r0, ISR", look, "GET  r0, ID", "ST   r7, r0, 16", "HALT"],
        "timed": ["SET  in                  ; D is 0, which has passed: LATE. It shifts one bit in, a 0, as nothing has been seen", "NOW  8", "SET", "IN   L0                  ; so this 1 is the second bit",
                  "GET  r7, ISR", "GET  r0, ID", "ST   r7, r0, 20", "HALT"],
        "waits": ["WAIT L0=1                ; D is 0, the next cycle with T = 0: the 1 that is there now does not count", "HALT"],
    }
    lines, begin, address = ["; What a stop must leave behind, seen by the first instructions of the next run. All four threads run each part.", "         .raw"], {}, 0
    for label, body in blocks.items():
        begin[label] = address
        lines.append(f"{label}:")
        for line in "\n".join(body).split("\n"):
            line = line.strip()
            lines.append(line if line.endswith(":") else f"         {line}")
            address += 0 if line.endswith(":") else 1 + line.startswith("LDW")

    def run(label: str) -> str:
        return "; write 1 0; " + "; ".join(f"write {0x14 + t:#x} {begin[label]:#x}" for t in range(4))

    reads: list[tuple[list[int | None], str]] = []

    def status(value: int, what: str) -> str:
        reads.extend(([value], f"STAT{t}: {what}") for t in range(4))
        return "".join(f"; read {0x10 + t:#x} 1" for t in range(4))

    script = f"load {FOLDER}/w7_every_start.hex @0{run('dirty')}; write 1 15; wait 600" + status(0x40 | 2 << 10, "waits, two words in RX")
    script += run("fresh") + "".join(f"; tx {t} {0xA6C5 + 0x1111 * t:#x} {0x5939 + 0x1111 * t:#x}" for t in range(4)) + "; write 1 15; wait 800" + status(0x64, "UNDER, halted, both FIFOs empty")
    script += run("waits") + "; write 1 15; wait 600" + status(0x40, "waits for D = 0") + "; wait 1; write 1 0; write 1 15"  # and again, stopped an odd number of cycles later
    starts = [Host(script, _Later(address), None, True).at]
    script += "; wait 600" + status(0x40, "still waits: T is above 32,768, so D = 0 lies ahead")
    starts.append(Host(script, _Later(address), None, True).at)
    script += run("dirty") + "; write 1 15; wait 600" + run("timed")
    starts.append(Host(script, _Later(address), None, True).at)
    script += "; write 1 15; wait 200" + status(0x61, "LATE, halted") + "; write 6 16; read 7 8; write 1 0"
    end = Host(script, _Later(address), None, True).at
    if not 32768 < starts[0] < starts[1] < 65536 < starts[2]:
        raise Wrong("w7_every_start: T is not where D = 0 lies ahead, and later behind")
    reads += [([None] * 4 + [2] * 4, "what each thread found: a sum of all its start values; the ISR after two bits, 0 and 1")]
    return Scenario(
        "w7_every_start",
        ["The start values of isa.md section 2 in every thread, after a stop in the middle of a WAIT with everything changed: registers, D, flags, shift registers, thresholds, bit order,",
         "auto-pull with a full TX, input lanes. The first instruction of a run is also a SET with `in`, and a WAIT whose D lies ahead (isa.md section 4)."],
        "\n".join(lines) + "\n", script, end + 40, [Sender("uio[0]", 1000, end // 9, 0x00, 1)], reads, traced=True)


# --- the results of every operation ---------------------------------------------------------------------------------------------------


def every_result() -> Scenario:
    fold = ["ADD  r7, r0", "CRC  r7, r6"]
    body = []
    operations = [f"{op:4} r0, r2" for op in ("MOV", "ADD", "SUB", "AND", "OR", "XOR", "SHL", "SHR", "SWAP", "CRC")]
    operations += [f"{op:4} r0, {i}" for op in ("ADDI", "ANDI", "LDIH", "LDI") for i in (0x5A, 0xA5 if op != "ADDI" else -0x5B)]
    for n, operation in enumerate(operations):  # Z is 1 before each: an operation that sets it must now clear it, and the others must not
        body += ["CMP  r1, r1", "MOV  r0, r1", operation, f"JMP  Z, z{n}", f"ADDI r7, {n + 40}", f"z{n}:", *fold]
    body += ["JAL  r0, even", "even:", *fold, "JAL  r0, odd", "odd:", *fold]
    body += ["PUT  OSR, r1", "GET  r0, OSR", *fold, "BIT                      ; the last bit takes part in every CRC", "PUT  D, r2", "GET  r0, D", *fold]
    # Flags. r3 has one bit, in each round another: a difference in this bit alone must count, and no difference must not.
    body += ["MOV  r0, r1", "XOR  r0, r3               ; r1 with one bit changed"]
    tests = [("CMP  r0, r1", "Z"), ("CMP  r1, r1", "NZ"), ("LTU  r0, r1", "Z"), ("LTU  r1, r2", "Z"), ("LTU  r2, r1", "Z"), ("LTU  r1, r1", "Z"), ("CMPI r1, 0x5A", "Z"), ("CMPI r3, 0x40", "Z"), ("TSTI r1, 0x18", "Z"),
             ("TSTI r3, 0xA5", "Z"), ("AND  r0, r3", "Z")]
    for n, (test, condition) in enumerate(tests):
        body += [test, f"JMP  {condition}, t{n}", f"ADDI r7, {2 * n + 1}", f"t{n}:"]
    body += ["ADD  r0, r7", "MOV  r0, r3", "DJNZ r0, more", "ADDI r7, 99               ; only if r3 is 1", "more:"]
    lines = ["; Every operation on many pairs of words. Each result goes into a sum that keeps every difference. All four threads run it, each with other words.", "         .raw",
             "LDW  r6, 0x8A5A          ; with bit 15 a CRC step loses nothing", "GET  r4, ID", "LD   r1, r4, 16", "LD   r2, r4, 20", "LDI  r3, 1", "LDI  r5, 32", "round:", *body,
             "ADD  r1, r7              ; the next pair", "CRC  r2, r6", "XOR  r2, r1", "SHL  r3, r3", "JMP  NZ, next", "LDI  r3, 1", "next:", "ST   r7, r4, 24", "DJNZ r5, round",
             *(x for r in (0, 1, 2, 3, 5, 6) for x in (f"LD   r{r}, r4, 16         ; into every register", f"ADD  r7, r{r}", "ST   r7, r4, 24")), "LDW  r6, 0x8A5A", "CRC  r7, r6", "ST   r7, r4, 24",
             "LD   r7, r4, 20", "ST   r7, r4, 28", "LD   r4, r4, 16", "GET  r0, ID", "ST   r4, r0, 12", "HALT"]
    asm = "\n".join(x if x.endswith(":") or x[0] in "; " else f"         {x}" for x in lines) + "\n"
    words = sum(1 + x.startswith("LDW") for x in lines if not x.endswith(":") and x[0] not in "; ")
    rng = random.Random(2)
    script = f"load {FOLDER}/w7_every_result.hex @0; write 6 16; write 7 " + " ".join(f"{rng.randrange(65536):#x}" for _ in range(8)) + "; " + "; ".join(f"write {0x14 + t:#x} 0" for t in range(4))
    script += "; write 1 15; wait 28000" + "".join(f"; read {0x10 + t:#x} 1" for t in range(4)) + "; write 6 24; read 7 8; write 6 12; read 7 4"
    reads = [([0x60], f"STAT{t}: halted, no fault") for t in range(4)] + [([None] * 8, "the four sums, and what LD gave r7"), ([None] * 4, "and r4")]
    return Scenario("w7_every_result", ["The result and the Z flag of every operation, isa.md section 5.2, with 128 pairs of words, and GET and PUT of OSR and D.",
                                        "Any wrong bit in any result changes the sum of its thread for good."],
                    asm, script, Host(script, _Later(words), None, True).at + 40, [], reads, traced=True)


# --- words that mean nothing ----------------------------------------------------------------------------------------------------------


def illegal_words() -> list[int]:
    """Every word that differs from an instruction with operands 0 in one fixed bit and is no instruction, and the registers and selectors that ISA section 5 does not name."""
    near: dict[int, set[str]] = {}
    for name, pattern in ENCODING.items():
        word = int("".join(c if c in "01" else "0" for c in pattern), 2)
        for i, c in enumerate(pattern):
            if c in "01" and DECODED[word ^ 0x8000 >> i][0] == ILLEGAL:
                near.setdefault(word ^ 0x8000 >> i, set()).add(name)
    unnamed = [0x3000 | r << 8 for r in range(11, 16)] + [0x7000 | x for x in (5, 6, 7)] + [0x7400 | x for x in range(2, 8)]
    if any(DECODED[w][0] != ILLEGAL for w in unnamed):
        raise Wrong("a word that should be illegal is not")
    first = [w for w, names in near.items() if names & {"WAIT", "HALT"}]  # taken for one of these, it would only be missed in STAT
    return first + [0xE800] * (-len(first) % 4) + [w for w in {**near, **dict.fromkeys(unnamed)} if w not in first]


def every_illegal() -> Scenario:
    bad = illegal_words()
    bad += [0xF000] * (-len(bad) % 4)
    watched = 5
    lines = ["; Each run of a thread takes the next illegal word. It must halt there. If it does not, it leaves a word in the data memory.", "         .raw",
             "         GET  r1, ID", "         LD   r3, r1, 0", "         ADDI r3, 8", "         ST   r3, r1, 0", "         LDI  r0, 6               ; wrong: for a word that is taken for JR r0", "         JR   r3", "wrong:   ST   r0, r1, 4", "         HALT"]
    for word in bad:
        lines += [f"         .word {word:#06x}", "         JAL  r2, wrong"]
    size = 8 + 2 * len(bad)
    if size > 256:
        raise Wrong(f"{size} words")
    script = f"load {FOLDER}/w7_every_illegal.hex @0; write 6 0; write 7 " + " ".join(str((8 + 2 * t - 8) % 65536) for t in range(4)) + " 0 0 0 0"
    script += "".join(f"; write {0x14 + t:#x} 0" for t in range(4))
    reads = []
    for turn in range(len(bad) // 4):
        script += "; write 1 0 15; wait 80"
        if turn < watched or turn == len(bad) // 4 - 1:
            script += "".join(f"; read {0x10 + t:#x} 1" for t in range(4))
            reads += [([0x62], f"STAT{t}: ILL, halted, by {bad[4 * turn + t]:#06x}") for t in range(4)]
    script += "; write 6 0; read 7 8"
    reads.append(([(8 + 2 * t + 2 * (len(bad) - 4)) for t in range(4)] + [0] * 4, "the address of the last word of each thread; nobody went on after an illegal word"))
    return Scenario("w7_every_illegal", [f"{len(bad)} illegal words: each instruction with one wrong bit, if that is no other instruction, and what isa.md section 5 does not name. Each halts its thread."],
                    "\n".join(lines) + "\n", script, Host(script, _Later(size), None, True).at + 40, [], reads, traced=True)


# --- the limits of time -----------------------------------------------------------------------------------------------------------


def every_time() -> Scenario:
    fold = ["ADD  r4, r0", "CRC  r4, r3"]
    pull = ["PUSH                     ; the host sees a word in RX, looks at LATE, and sends a word", "p{0}:", "JMP  TXE, p{0}", "PULL"]

    def asked(n: int) -> list[str]:
        return [line.format(n) for line in pull]

    # A word and its complement go into RX, bit by bit, by PUSH and by auto-push. The host reads them back.
    word = ["PUT  OSR, r3", "LDI  r5, 16", "bit{0}:", "BIT", "JMP  LB, one{0}", "IN   L1", "JMP  next{0}", "one{0}:", "IN   L0", "next{0}:", "DJNZ r5, bit{0}"]
    fifo = ["CFG  IN1, ui1", "NOW  8", "SET                      ; S[0] is 1 and S[1] is 0", "LDW  r2, 0xFFFF"]
    for n in range(4):
        fifo += [*(["CFG  ISR, 16, auto"] if n == 2 else []), *(x.format(n) for x in word), *(["PUSH"] if n < 2 else []), "XOR  r3, r2"]
    fifo += ["CFG  ISR, 16"]
    grid = []
    for n, wait in enumerate(("L0=1, edge, +B, to=C", "L0=0, edge, +B", "L0=0, +B, to=C", "L0=1, edge, +B, to=C", "L0=1, +B")):
        grid += ["NOW  0", f"WAIT {wait}", *((f"JMP  NTO, nt{n}", "ADDI r4, 16", f"nt{n}:") if "to=" in wait else ()), "GET  r0, D", *fold, "BIT", "IN   L0"] + ([f"JMP  TO, to{n}", f"ADDI r4, {n + 1}", f"to{n}:"] if "to=" in wait else [])
    lines = ["; The instruction after NOW 0 begins 4 cycles after D. With +B, D' is then 4 - B cycles old.",
             "; WAIT: D' is 13 cycles old to 2 cycles ahead and the limit is 1 to 13 cycles after it, in all pairs, while ui2 changes every 9 cycles.", "         .raw",
             "LDW  r3, 0x8A5A", *fifo, "GET  r4, ID", "CFG  IN0, ui2", "CFG  IN1, ui4            ; the pins of the host", "CFG  IN2, ui5", "CFG  IN3, ui6", "LDW  r6, 0xFFF7", "LDI  r7, 1", "LDI  r1, 208", "grid:", "PUT  OSR, r4             ; so that other state is different each time", *grid, "NOW  5", "SET  +C", "NOP", "NOP", "GET  r0, S               ; the levels 2 to 14 cycles after the begin of SET", *fold,
             "ADDI r6, 1", "CMPI r6, 7", "JMP  NZ, b", "LDW  r6, 0xFFF7", "b:", "ADDI r7, 1", "CMPI r7, 14", "JMP  NZ, c", "LDI  r7, 1", "c:", "DJNZ r1, grid",
             "; SET 2 to 5 cycles before its deadline: just in time.", *(x for n in (6, 7, 8, 9) for x in (f"NOW  {n}", "SET", "GET  r0, D", *fold)),
             "; Limits of 65,536 - (2 to the power of 0 to 15) have not been reached. D' is 8 cycles old. The sum -8 + limit differs in one bit from that of a limit",
             "; that ends in the oldest cycle that is looked at, or it is 1, 2 or 4 cycles older than that one.",
             "LDI  r2, 1", "limit:", "XOR  r7, r7", "SUB  r7, r2", "NOW  0", "NOP", "WAIT L0=1, to=C", "GET  r0, D", *fold, "JMP  NTO, nt", "ADDI r4, 6", "nt:", "SHL  r2, r2", "JMP  NZ, limit",
             "; A limit in each register. The long ones pass through a 0 and a 1 of the bits 0 to 13.", "PUT  OSR, r4", "LDI  r5, 40", "LDI  r6, 50", "LDI  r7, 60", "LDI  r1, 70",
             "LDW  r2, 3413", "LDW  r3, 4778", "LDW  r4, 10240", "NOW  0", *(f"WAIT L1=1, edge, to=r{r}" for r in range(1, 8)), "GET  r0, D", "GET  r4, OSR", "LDW  r3, 0x8A5A", *fold,
             *asked(0), "; A deadline that is far ahead.", "GET  r2, OSR", "NOW  0", "GET  r0, D", "ADD  r0, r2", "PUT  D, r0", "GET  r5, ID", "CMPI r5, 2", "JMP  Z, wait",
             "SET", "JMP  far", "wait:", "WAIT L0=1", "far:", "GET  r0, D", *fold, "NOW  0                   ; when did it end?", "GET  r0, D", *fold,
             *asked(1), "; Too late by 1 to 4 cycles: SET, then WAIT.", "GET  r6, OSR", "NOW  0", "SET  +B", "GET  r0, D", *fold,
             *asked(2), "GET  r6, OSR", "NOW  0", "WAIT L0=1, +B", "GET  r0, D", *fold,
             *asked(3), "; Far too late: 2 to the power of 4 to 14, and up to 3 cycles more.", "LDI  r2, 16", "CFG  IN1, ui0", "LDI  r7, 5", "power:", "LDI  r1, 4", "XOR  r6, r6", "SUB  r6, r2", "ADDI r6, 3", "more:", "NOW  0", "WAIT L1=1, +B            ; ui0 is 1 all the time, so D is 13 cycles before the WAIT began", "GET  r0, D", *fold, "NOW  0", "WAIT L1=0, +B, to=C      ; and here the limit counts from there", "GET  r0, D", *fold,
             "ADDI r6, -1", "DJNZ r1, more", "SHL  r2, r2", "LDW  r0, 0x8000", "CMP  r2, r0", "JMP  NZ, power",
             "GET  r0, ID", "ST   r4, r0, 16", "PUSH", "HALT"]
    asm = "\n".join(x if x.endswith(":") or x[0] in "; " else f"         {x}" for x in lines) + "\n"
    size = sum(1 + x.startswith("LDW") for x in lines if not x.endswith(":") and x[0] not in "; ")
    script = f"load {FOLDER}/w7_every_time.hex @0" + "".join(f"; write {0x14 + t:#x} 0" for t in range(4))
    script += "; write 1 15; wait 1900" + "".join(f"; read {0x1C + t:#x} 4" for t in range(4)) + "; cut 3 0xA0 0" * 150
    reads: list[tuple[list[int | None], str]] = [([0x8A5A, 0x75A5] * 2, f"RX{t}: a word and its complement, by PUSH and by auto-push") for t in range(4)]

    def look(wait: int, late: bool, what: str, words: list[int] | None = None) -> str:
        reads.extend(([len(rx) << 10 | 0x40 | late], f"STAT{t}: {what}") for t in range(4))
        text = f"; wait {wait}" + "".join(f"; read {0x10 + t:#x} 1" for t in range(4)) + ("".join(f"; write {0x10 + t:#x} 1" for t in range(4)) if late else "")
        rx.append(0)
        return text + "".join(f"; tx {t} {w:#x}" for t, w in enumerate(words or []))

    rx = [0]
    script += look(60000, False, "no LATE in all pairs, and for a SET that is just in time", [8262, 16454, 16455, 4100])
    script += look(16600, False, "no LATE after a deadline that was far ahead", [5, 4, 3, 2])
    script += look(200, True, "LATE, a SET", [0xFFF6, 0xFFF5, 0xFFF4, 0xFFF3])
    script += look(200, True, "LATE, a WAIT", [0] * 4)
    script += "; wait 8000; write 6 16; read 7 4"
    reads.append(([None] * 4, "a sum of every D that was found, for each thread"))
    end = Host(script, _Later(size), None, True).at
    return Scenario("w7_every_time", ["WAIT with every pair of an age of D' and an age of the event or the limit, up to 13 cycles; the last cycle in which a SET or a WAIT is not late, and the first in which it is;",
                                      "deadlines that lie up to 16,384 cycles ahead or behind (isa.md sections 4.1 to 4.5)."],
                    asm, script, end + 40, [Sender("ui_in[2]", 1000, 9, 0x55, end // 90)], reads, traced=True)


# --- four threads with other lanes ------------------------------------------------------------------------------------------------


def every_map() -> Scenario:
    fold = ["ADD  r7, r0", "CRC  r7, r6"]
    lines = ["; Each thread drives one pin with its four output lanes, in steps with an odd and an even number of slots between them, and looks at it.",
             "; Then it goes round a ring of 16 maps of the input lanes, from another place than the others: at any time each thread has other pins on its lanes.", "         .raw"]
    for t in range(4):
        lines += [f"thread{t}:", *(f"CFG  OUT{lane}, uio{4 + t}" for lane in range(4)), f"CFG  IN0, uio{4 + t}", "JAL  r1, begin", f"JMP  map{5 * t}"]
    for k in range(16):
        lines += [f"map{k}:", *(f"CFG  IN{lane}, {INPUTS[pin]}" for lane, pin in enumerate(lanes_in(k))), "JAL  r1, see"]
    look = ["NOP", "NOP", "JAL  r2, look"]
    lines += ["JMP  map0", "begin:", "LDW  r6, 0x8A5A", "LDI  A, 20", "LDI  r3, 16"]
    for lane in range(4):
        lines += ["NOW  8", f"SET  L{lane}=0", ("CFG  OSR, 6, msb         ; no claim, although the bits are the same", "CFG  ISR, 6, msb", "NOP", "NOP")[lane], "NOW  8", f"SET  L{lane}=t               ; 3 slots later", *look[1:], "NOW  8", f"SET  L{lane}=t", *look[1:]]
    lines += ["JR   r1", "look:", "NOW  8", "SET", "NOP", "NOP", "GET  r0, S", *fold, "JR   r2",
              "see:", "JAL  r2, look"]
    for lane in range(4):
        lines += ["NOW  0", f"WAIT L{lane}=1, to=A", "GET  r0, D", *fold, "NOW  0", f"WAIT L{lane}=0, edge, to=A", "GET  r0, D", *fold]
    lines += ["DJNZ r3, back", "GET  r0, ID", "ST   r7, r0, 16", "HALT", "back:", "JR   r1"]
    asm = "\n".join(x if x.endswith(":") or x[0] in "; " else f"         {x}" for x in lines) + "\n"
    size = sum(1 + x.startswith("LDW") for x in lines if not x.endswith(":") and x[0] not in "; ")
    script = f"load {FOLDER}/w7_every_map.hex @0" + "".join(f"; write {0x14 + t:#x} {7 * t}" for t in range(4)) + "; write 1 15"
    begin = Host(script, _Later(size), None, True).at - 300
    script += "; read 1 1; read 1 1; wait 12000" + "".join(f"; read {0x10 + t:#x} 1" for t in range(4)) + "; write 6 16; read 7 4"
    pins = ["ui_in[2]", "ui_in[3]", "ui_in[7]", *(f"uio[{i}]" for i in range(4))]
    end = Host(script, _Later(size), None, True).at
    senders = [Sender(pin, begin + 3 * i, HALF - 1 - 2 * i, 0x55, (end - begin) // (10 * (HALF - 1 - 2 * i))) for i, pin in enumerate(pins)]
    reads: list[tuple[list[int | None], str]] = [([15], "RUN"), ([15], "RUN")] + [([0x60], f"STAT{t}: halted, no fault") for t in range(4)] + [([None] * 4, "what each thread has seen")]
    return Scenario("w7_every_map", ["Four threads with other pins on their input lanes at the same time, for WAIT and for the snapshots; toggles of every output lane with an odd and an even number of slots between them.",
                                     "Each thread looks at its own pin, uio 4 to 7."],
                    asm, script, end + 40, senders, reads, loops=(12, 13, 14, 15), traced=True)


# --- four lanes in one instruction ---------------------------------------------------------------------------------------------------------


JOINT_BITS = 0xA3C5  # the data bits of the OUTs, LSB first


def joints(count: int, outs: int) -> list[str]:
    """SET and OUT that change several lanes at once, chosen so that any two lanes have had every two of driven or released, and every two of the levels 0 and 1, and each lane every code after every level, also beside a toggle."""
    for seed in range(100000):
        rng, last, seen, found = random.Random(seed), ["1"] * 4, set(), []
        for n in range(count):
            is_out = n % (count // outs) == 1
            codes = rng.choice(("01t", "01z")) if not is_out else "01z"
            items = [rng.choice("dno" if is_out and lane < 2 else codes) if rng.random() < 0.8 else "" for lane in range(4)]
            if not any(items) or is_out and not items[0] + items[1]:
                items[0] = "d" if is_out else "0"
            found.append(("OUT  " if is_out else "SET  ") + ", ".join(f"L{lane}={item}" for lane, item in enumerate(items) if item))
            before = last[:]
            for lane, item in enumerate(items):
                if item in ("0", "1", "z"):
                    last[lane] = item
                elif item == "t" and last[lane] != "z":
                    last[lane] = "10"[int(last[lane])]
                elif item in ("d", "n", "o"):
                    last[lane] = {"d": "01", "n": "10", "o": "0z"}[item][JOINT_BITS >> n // (count // outs) & 1]
                    seen.add((lane, "OUT", item))
                if item:
                    seen.add((lane, before[lane], item))
                    if "t" in items:
                        seen.add((lane, before[lane], item, "with a toggle"))
            seen |= {(a, b, last[a], last[b]) for a in range(4) for b in range(4) if a != b and items[a] and items[b]}
        want = {(a, b, x, y) for a in range(4) for b in range(4) if a != b for x in "01z" for y in "01z"} | {(lane, x, y) for lane in range(4) for x in "01z" for y in "01tz"}
        want |= {(lane, x, x, "with a toggle") for lane in range(4) for x in "01"}
        if want <= seen:
            return found
    raise Wrong("no choice has every pair")


def every_joint() -> Scenario:
    ring = [f"uio{i}" for i in range(8)] + [f"uo{i}" for i in range(8) if i != 5]
    lines = ["; Four lanes on four pins, changed by the same instruction. The host starts one thread at a time, each time with the lanes one pin further on.", "         .raw"]
    for k in range(len(ring)):  # what a claim changes for another lane is lost if that one is claimed later, so each lane is claimed before and after each other one
        claims = [f"         CFG  OUT{lane}, {ring[(k + lane) % len(ring)]}" for lane in range(4)]
        lines += [*claims, "         JAL  r4, begin", *reversed(claims), "         JMP  again"]
    lines += ["begin:   LDW  r1, " + f"{JOINT_BITS:#x}", "         PUT  OSR, r1             ; the data bits of OUT"]
    turns = joints(45, 9)
    for n, turn in enumerate(turns):
        lines += ["         JR   r4", "again:"] * (n == 14) + ["         NOW  8", f"         {turn}"]
    late = ["SET  L0=0, L1=0, L2=0, L3=0", "SET  L0=1, L1=1, L2=1, L3=1", "SET  L0=t, L1=t, L2=t, L3=t", "SET  L0=1, L1=0, L2=1, L3=0", "SET  L0=t, L1=t, L2=t, L3=t"]
    for n, turn in enumerate(late):
        lines += [f"         NOW  {5 - n}" + ("                    ; from here on the deadline is too near or has passed: the action leaves as early as it can" if n == 0 else ""), f"         {turn}"]
    lines += ["         HALT"]
    size = 10 * len(ring) + 2 + 1 + 1 + 2 * len(turns) + 2 * len(late) + 1
    script, reads = f"load {FOLDER}/w7_every_joint.hex @0", []
    for k in range(len(ring)):
        t = k % 4
        script += f"; write {0x14 + t:#x} {10 * k}; write 1 {1 << t}; wait {8 * len(turns) + 130}; read {0x10 + t:#x} 1; write 1 0"
        reads.append(([0x61], f"STAT{t}: halted, LATE"))
    return Scenario("w7_every_joint", ["SET and OUT that change up to four lanes on four pins at once: every pair of levels and of driven and released, on every pin with every lane, and actions that are too late",
                                       "(isa.md sections 4.1 and 4.2)."],
                    "\n".join(lines) + "\n", script, Host(script, _Later(size), None, True).at + 40, [], reads, loops=tuple(p for p in range(16) if p != 5), traced=True)


# --- words that are nearly another one ----------------------------------------------------------------------------------------------------


def _target(name: str, word: int) -> int:
    """The register that an instruction writes, if it writes one."""
    return word >> (8 if name in ("LD", "ST") else 9 if name in ("LDI", "LDIH", "ADDI", "CMPI", "ANDI", "TSTI") else 7 if name == "GET" else 5) & 7


def every_word() -> Scenario:
    """For each instruction and each of its fixed bits, a word that has this bit wrong and is another instruction. If the chip took it for the first one, or for both, the registers would differ."""
    rng, tests = random.Random(3), []
    for name, pattern in ENCODING.items():
        for i, fixed in enumerate(pattern):
            for _ in range(200 if fixed in "01" else 0):
                word = int("".join(("10"[int(c)] if j == i else c) if c in "01" else rng.choice("01") for j, c in enumerate(pattern)), 2)
                other, fields = DECODED[word]
                if other in ("SET", "OUT", "WAIT", "JMP", "DJNZ", "JAL", "JR", "HALT", "PULL", "PUSH", ILLEGAL) or other == "CFG" and word >> 8 & 15 < 4:
                    continue  # these need more around them, and other scenarios have them
                if other not in ("CFG", "BIT", "IN", "NOW", "ADV", "PUT") and _target(other, word) == 7:
                    continue  # r7 mixes
                tests.append((word, f"{other}, {name} with another bit {15 - i}"))
                break
    rng.shuffle(tests)
    lines = ["; Words that differ from another instruction in one fixed bit, in any order. In between the state is mixed into the registers.", "         .raw", "GET  r7, ID",
             "LD   r0, r7, 0", "LD   r1, r7, 4", "LD   r2, r7, 8", "MOV  r3, r0", "ADD  r3, r1", "MOV  r4, r1", "XOR  r4, r2", "MOV  r5, r3", "SUB  r5, r2", "SWAP r6, r4", "PUT  OSR, r3"]
    mixes = 0
    for n, (word, what) in enumerate(tests):
        lines.append(f".word {word:#06x}             ; {what}")
        if n % 6 == 5:
            a, b = mixes % 7, (mixes + 3) % 7
            lines += [f"GET  r7, {('ISR', 'OSR', 'D')[mixes % 3]}", f"ADD  r{a}, r7", f"CRC  r{b}, r{a}"]
            mixes += 1
    lines += [f"XOR  r{r + 1}, r{r}" for r in range(6)] + ["GET  r7, ID", "ST   r6, r7, 12", "HALT"]
    size = len(lines) - 2
    lines += ["clear:", "LDI  r1, 255", "more:", "ST   r1, r1, 0           ; no word of the data memory stays unknown", "DJNZ r1, more", "HALT"]
    clear, size = size, size + 4
    asm = "\n".join(x if x.endswith(":") or x[0] == ";" or x == "         .raw" else f"         {x}" for x in lines) + "\n"
    script = f"load {FOLDER}/w7_every_word.hex @0; write 0x14 {clear}; write 1 1; wait 2200; write 1 0; write 0x14 0"
    reads: list[tuple[list[int | None], str]] = []
    for turn in range(4):
        script += "; write 6 0; write 7 " + " ".join(f"{rng.randrange(65536):#x}" for _ in range(12)) + f"; write 1 15; wait {4 * size + 100}"
        script += "".join(f"; read {0x10 + t:#x} 1" for t in range(4)) + "; write 6 12; read 7 4; write 1 0"
        reads += [([None], f"STAT{t}") for t in range(4)] + [([None] * 4, "the mixed registers of each thread")]
    return Scenario("w7_every_word", [f"{len(tests)} words that would be another instruction if one fixed bit were read wrongly, with 16 sets of registers."],
                    asm, script, Host(script, _Later(size), None, True).at + 40, [], reads, traced=True)


# --- the registers of the host ------------------------------------------------------------------------------------------------------


def every_register() -> Scenario:
    script, reads = "wait 8", []

    def read(register: int, words: list[int | None], what: str) -> None:
        nonlocal script
        script += f"; read {register:#x} {len(words)}"
        reads.append((words, what))

    def all_of(entries: list[int], pointers: list[int], words: int) -> None:
        for t in range(4):
            read(0x14 + t, [entries[t]], f"ENTRY{t}")
            read(0x10 + t, [words << 7], f"STAT{t}: {words} words in TX")
        for register, pointer in zip((4, 6), pointers):
            read(register, [pointer], "PPTR" if register == 4 else "DPTR")
        read(0, [0x4D01], "ID")
        read(1, [0], "RUN: no thread runs")

    for flip in (0, 0xFF):
        script += f"; rest {flip % 2}"  # an odd time between the command byte and the word
        script += "".join(f"; write {0x14 + t:#x} {0xFF00 * (t % 2) | v ^ flip:#x}" for t, v in enumerate((0x0F, 0x33, 0x55, 0x96)))
        script += f"; write 4 {0x5A ^ flip:#x}; write 6 {0xFFC3 ^ flip:#x}" + "".join(f"; tx {t} {t + 1:#x}" for t in range(4))
        script += "; rest 0"
        entries, pointers = [v ^ flip for v in (0x0F, 0x33, 0x55, 0x96)], [0x5A ^ flip, 0xC3 ^ flip]
        all_of(entries, pointers, 2 if flip else 1)
    unlisted = sorted({r ^ 1 << i for r in READABLE for i in range(7)} - READABLE - set(range(0x18, 0x1C)))
    for register in (*unlisted[:: 3], 0x18, 0x1B):
        read(register, [0], f"{register:#04x} is not listed, or cannot be read")
        read(2, [8], "HERR[3]")
        script += "; write 2 8"
    for register in (0, 3, 0x0C, 0x1D, 0x21, 0x41, 0x44, 0x56, 0x54):
        script += f"; write {register:#x} 0xF"
    read(2, [8], "HERR[3], by writes")
    script += "; write 2 7"
    read(2, [8], "a 0 clears nothing")
    script += "; write 2 8; cut 23 1 0xF; cut 9 0x14 0xFFFF; cut 16 0x80 0"
    read(2, [0], "HERR: frames that end early do nothing. HMISO is 1 again when a read ends early after a 0")
    for t in range(4):
        read(0x14 + t, [entries[t]], f"ENTRY{t} is the same")
    read(1, [0], "RUN too")
    script += "; cut 16 0x80 0"
    read(0, [0x4D01], "ID")
    script += "; tx 1 7 7 7"
    read(2, [2], "HERR[1]: a fifth word for TX")
    read(0x1E, [0], "RX2 is empty")
    read(2, [6], "HERR[2]")
    script += "; write 2 2"
    read(2, [4], "one bit cleared")
    script += "; write 2 4"
    read(2, [0], "none is left")
    return Scenario("w7_every_register", ["The registers of the host (architecture.md section 7) while all threads are stopped: every bit of ENTRY and of the pointers as 0 and as 1, addresses that differ from a listed one in one bit,",
                                          "writes that must do nothing, each bit of HERR, frames that end early."],
                    "         .raw\n         HALT\n", script, Host(script, _Later(1), None, True).at + 40, [], reads)


# --- the host's way to the memories -----------------------------------------------------------------------------------------------


def every_access() -> Scenario:
    busy = 20
    lines = [f"; Four threads use the data memory in {4 * busy} cycles without a pause, then not for 4 cycles.", "         .raw", "         GET  r2, ID", "         SWAP r2, r2",
             *["         SHR  r2, r2"] * 4, "         ADDI r2, -128            ; 16 words for each thread, from 128 on", "loop:"]
    lines += [line for k in range(busy // 2) for line in (f"         ST   r3, r2, {k}", f"         LD   r1, r2, {k}")] + ["         JMP  loop", "         HALT"]
    rng = random.Random(1)
    script, reads = "wait 8", []

    def do(command: str, what: str = "") -> None:
        nonlocal script
        script += f"; {command}"
        if what:
            reads.append(([None] * int(command.split()[2]), what))

    def some(count: int) -> str:
        return " ".join(f"{rng.randrange(65536):#x}" for _ in range(count))

    for pointer, name in ((6, "data"), (4, "program")):
        for base in (0x06, 0x0D, 0x7E, 0xBD, 0xFD):
            do(f"write {pointer} {base:#x}")
            for odd in (1, 3):
                do(f"write {pointer + 1} {some(2)}")
                do(f"wait {odd}")
            do(f"read {pointer} 1", f"the pointer of the {name} memory after four words")
            do(f"write {pointer} {base:#x}")
            for count in (1, 2, 1):
                do(f"read {pointer + 1} {count}", f"the {name} memory")
                do("wait 1")
            do(f"read {pointer} 1", "the pointer")
    do("write 6 0x40")
    do(f"write 7 {some(19)}")
    do("low 9")  # the time between two edges of HSCK is odd: whatever changes back in every second cycle is noticed
    do(f"load {FOLDER}/w7_every_access.hex @0")
    do("write 6 0x60")
    do(f"write 7 {some(12)}")
    do("low 8")
    do("write 4 0")
    do("read 5 8", "the program, as it was written with odd times")
    do("write 6 0x60")
    do("read 7 12", "12 words, the same")
    host = Host(script + "; write 1 15", _Later(7 + busy + 2), None, True)
    do("write 1 15")
    do("write 4 0xF0")
    do("write 5 0x1234")
    do("read 5 1", "the program memory is busy: refused")
    do("read 4 1", "PPTR did not move")
    do("read 2 1", "HERR")
    do("write 2 0xE")
    do("read 2 1", "HERR[0] stays")
    do("write 2 1")
    free = host.edges[-1][0] + 7 + 4 * (7 + busy)  # ARCH section 7: the slot of the first JMP; the other threads follow
    period = 4 * (busy + 1)
    for number, wait in enumerate((0, 1, 2, 5, 9, 15, 17, 23, 31, 31, 32, 33, 40, 60, 30, 30, 29, 33, 80)):
        do(f"write 6 {0x40 + number:#x}")
        at = Host(script, _Later(7 + busy + 2), None, True).at
        first = 128 + (8 if number % 2 else 248) + 4  # from the begin of a frame to the cycle of the access
        at += (free - wait - at - first) % period
        do(f"at {at}")
        do(*(("read 7 1", f"DDATA, {wait} cycles before the memory is free") if number % 2 else (f"write 7 {some(1)}",)))
        do("read 6 1", "DPTR moves unless the access was refused")
        do("read 2 1", "HERR[0]: 1 if refused")
        do("write 2 1")
    do("write 1 11")
    do("write 4 0xF0")
    do(f"write 5 {some(2)}")
    do("write 4 0xF0")
    do("read 5 2", "the program memory, now that a thread is stopped")
    do("read 2 1", "HERR")
    halt = 8 + busy  # HALT
    for t in range(4):
        do(f"write 1 {15 & ~(1 << t)}")
        do(f"write 4 {0xE0 + 4 * t}")
        do(f"write 5 {some(1)}")
        do(f"write {0x14 + t:#x} {halt}")
        do("write 1 15")
        do(f"write 5 {some(1)}")
        do(f"write 4 {0xE0 + 4 * t}")
        do("read 5 2", f"the program memory: thread {t} alone was stopped for the first word, and is halted since")
        do(f"write {0x14 + t:#x} 0")
        do(f"write 1 {15 & ~(1 << t)} 15")
    do("read 2 1", "HERR")
    do("write 1 0")
    do("write 6 0x40")
    do("read 7 19", "the data memory: what was written and what was refused")
    return Scenario(
        "w7_every_access",
        ["The host writes and reads both memories. The pointers count over many carries, with pauses. Then all four threads keep the memories busy, and the host asks for the data memory 0 to 80",
         "cycles before it is free. It must get it in up to 32 cycles, 0 to 31, or be refused, and see that in HERR and in the pointer (architecture.md section 7)."],
        "\n".join(lines) + "\n", script, Host(script, _Later(7 + busy + 2), None, True).at + 40, [], reads, traced=True)


MAKERS = [every_output, every_input, every_state, every_stop, every_start, every_result, every_joint, every_illegal, every_word, every_time, every_map, every_register, every_access, every_fault]


def files(assembler: Path, root: Path = ROOT) -> dict[str, str]:
    """The text of every file, by its path from the root. Raises Wrong if the rules above and the model of `root` disagree."""
    found = {}
    for make in MAKERS:
        s = make()
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / FOLDER).mkdir(parents=True)
            for program, asm in ({s.name: s.asm} | s.more).items():
                path = folder / FOLDER / f"{program}.hex"
                path.with_suffix(".asm").write_text(asm)
                done = subprocess.run([assembler, "build", path.with_suffix(".asm"), "-o", path, "--cert", folder / "cert"], capture_output=True, text=True)
                if done.returncode:
                    raise Wrong(done.stderr)
                found |= {f"{FOLDER}/{program}.asm": asm, f"{FOLDER}/{program}.hex": path.read_text()}
            host = Host(s.script, folder, None, True)
            ui, uio = outside(host, s.senders, s.cycles)
            run = model(root, host, s.script, uio, ui, s.cycles)
            if s.traced:
                same_trace(s, run, [int(w, 16) for w in (folder / FOLDER / f"{s.name}.hex").read_text().split()])
            compare(s, run, host)
            found[f"{FOLDER}/{s.name}.yaml"] = s.yaml()
    return found


def same_trace(s: Scenario, run: Run, words: list[int]) -> None:
    """Every record of every cycle, by the reference of W10 and by the model. Then the answers are the expected words."""
    for a, b in zip_longest(Reference({}, run.host, run.pins, s.cycles).records, run.records):
        if a != b:
            raise Wrong(f"{s.name}: {a} by w10_spec.py, {b} in the model")
    executed = Counter((int(r[3]), int(r[4], 16)) for r in map(str.split, run.records) if r[0] == "I")
    for address, word in enumerate(words[:-CLEAR]):
        if s.name == "w7_every_state" and 0x81 <= word >> 8 <= 0x97:  # JMP with a condition, DJNZ: each skips one word
            for t in range(4):
                if not 1 < executed[t, address + 1] < executed[t, address] - 1:
                    raise Wrong(f"{s.name}: thread {t} always or never jumps in {address}: choose another STATE_SEED")
    answers = iter(run.answers)  # compare() looks at those that were known before
    s.reads = [([known if word is None else word for word, known in zip(expected, answers)], what) for expected, what in s.reads]


def compare(s: Scenario, run: Run, host: Host) -> None:
    """The levels and words that the rules give against those of the model."""
    if host.at + 3 > s.cycles:
        raise Wrong(f"{s.name}: the host needs {host.at + 3} cycles")
    for pin in range(16):
        if pin == HOST_PIN or pin in s.loops or any(p.pin == f"uio[{pin - 8}]" for p in s.senders):
            continue
        for cycle, levels in enumerate(run.levels):
            want = s.waves[pin][cycle] if pin in s.waves else 1
            if levels >> pin & 1 != want:
                raise Wrong(f"{s.name}: {NAMES[pin]} in cycle {cycle}: {want} by the rules, {levels >> pin & 1} in the model")
    want, got = [w for words, _ in s.reads for w in words], run.answers
    if want != got:
        raise Wrong(f"{s.name}: the host reads {[f'{w:04x}' for w in want]} by the rules, {[f'{w:04x}' for w in got]} in the model")


def main() -> int:
    made = files(Path(sys.argv[1]).resolve())
    wrong = [name for name, text in made.items() if not (ROOT / name).is_file() or (ROOT / name).read_text() != text]
    for name in wrong:
        if "--check" not in sys.argv:
            (ROOT / name).write_text(made[name])
        print(("differs: " if "--check" in sys.argv else "wrote: ") + name)
    return int("--check" in sys.argv and bool(wrong))


if __name__ == "__main__":
    sys.exit(main())
