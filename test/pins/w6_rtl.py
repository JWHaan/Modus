"""Builds and runs the two benches of W6, and holds the reference for modus_pins. "ARCH" is spec/architecture.md.

The simulator runs the candidate's Verilog in a confined process of its own; this process only reads what the bench wrote."""
from __future__ import annotations

import functools
import random
from dataclasses import dataclass, field
from pathlib import Path

from factory import env
from factory.gates.common import macro_file
from factory.testing import candidate_root

HERE = Path(__file__).resolve().parent
MACRO = "RM_IHPSG13_1P_256x16_c2_bm_bist"
BUILD: list[Path] = []  # one folder for the session, set by conftest.py


def sources() -> list[Path]:
    return sorted(p for p in (candidate_root() / "src").rglob("*") if p.suffix in (".v", ".sv"))


def command(argv: list, folder: Path) -> str:
    done = env.run(argv, cwd=folder, timeout=120, writable=[folder], readable=[candidate_root() / "src", HERE])
    assert not done.timed_out, f"{Path(argv[0]).name} did not finish in 120 s"
    assert done.returncode == 0, f"{Path(argv[0]).name} exited with {done.returncode}: {done.output[-1500:]}"
    return done.output


@functools.cache
def _build(bench: str) -> tuple[Path | None, str]:
    if not (candidate_root() / "src" / "pins.v").is_file():
        return None, "src/pins.v does not exist; ARCH section 2 names it"
    folder = BUILD[0] / bench
    folder.mkdir()
    files, extra = sources(), []
    if bench == "chip_bench":  # a file that only declares the macro must not hide the trusted model
        files = [f for f in files if MACRO not in f.name]
        extra = [macro_file("model", MACRO)]
    else:
        files = [f for f in files if f.name != "project.v" and MACRO not in f.name]
    out = folder / "sim"
    try:
        command([env.tool("iverilog"), "-g2012", f"-I{candidate_root() / 'src'}", "-s", bench, "-o", out, HERE / f"{bench}.v", *extra, *files], folder)
    except AssertionError as problem:
        return None, str(problem)
    return out, ""


def simulate(bench: str, folder: Path, plusargs: dict) -> list[list[str]]:
    program, problem = _build(bench)
    assert program, f"{bench} cannot be built around the candidate: {problem}"
    command([env.tool("vvp"), "-n", program, *(f"+{k}={v}" for k, v in plusargs.items()), f"+log={folder / 'log.txt'}"], folder)
    return [line.split() for line in (folder / "log.txt").read_text().splitlines()]


# --- modus_pins alone -----------------------------------------------------------------------------


@dataclass
class Cycle:
    """The inputs of one cycle. What has no meaning gets noise from `play`."""
    rst_n: int = 1
    pads: int = 0xFFFF  # ui in bits 0 to 7, uio in 8 to 15
    miso: int = 1
    act: tuple[int, dict[int, str]] | None = None  # act_delay, and for each touched lane "0", "1" or "z"
    snap: int | None = None  # snap_age
    look: int = 0
    cfg: tuple[int, int] | None = None  # cfg_reg, cfg_data
    stop: int = 0


class Reference:
    """ARCH sections 5.2 to 5.4 and the port table of `modus_pins`, one cycle after the other."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.value, self.enable = [1] * 8 + [0] * 8, [0] * 16
        self.past = [0xFFFF] * 15  # past[k] is the level of cycle c - k; [0] is filled in by `outputs`
        self.owner: dict[int, int] = {}
        self.out: dict[tuple[int, int], int] = {}
        self.inn = {(t, lane): 0 for t in range(4) for lane in range(4)}
        self.S = [0] * 4
        self.later: list[list] = []  # [cycles left, thread, kind, content]

    def refused(self, x: int, cfg) -> int:
        if cfg is None or cfg[0] > 3 or not cfg[1] & 16:
            return 0
        pin = cfg[1] & 15
        return int(pin == 5 or self.owner.get(pin, x) != x)

    def outputs(self, x: int, i: Cycle) -> tuple[str, ...]:
        uo = sum((i.miso if p == 5 else self.value[p]) << p for p in range(8))
        look = sum((self.past[2 + k] >> self.inn[x, i.look] & 1) << k for k in range(13))
        return (f"{uo:08b}", f"{sum(self.value[8 + p] << p for p in range(8)):08b}", f"{sum(self.enable[8 + p] << p for p in range(8)):08b}",
                f"{self.S[x]:04b}", f"{look:013b}", str(self.refused(x, i.cfg)), f"{self.past[2] >> 4 & 7:03b}")

    def edge(self, x: int, i: Cycle) -> None:
        """The clock edge that ends the cycle."""
        if not i.rst_n:
            return self.reset()
        self.past[0] = i.pads
        refused = self.refused(x, i.cfg)
        for item in self.later:
            item[0] -= 1
        for _, thread, kind, content in [item for item in self.later if item[0] < 0]:
            if kind == "act":  # the end of ε + 1 + δ
                for pin, what in content.items():
                    if what != "z":
                        self.value[pin], self.enable[pin] = int(what), int(pin > 7)
                    elif pin > 7:
                        self.enable[pin] = 0  # the value stays
                    else:
                        self.value[pin] = 1
            elif kind == "S":  # the end of ε + 7; the level of cycle D' of each lane
                lanes, age = content
                self.S[thread] = sum((lanes[lane] if age is None else self.past[age] >> lanes[lane] & 1) << lane for lane in range(4))
            else:  # the end of x + 3
                self.inn[thread, content[0]] = content[1]
        self.later = [item for item in self.later if item[0] >= 0]
        lanes = [self.inn[x, lane] for lane in range(4)]
        if i.act:
            delay, touched = i.act
            pins: dict[int, str] = {}
            for lane in sorted(touched):  # the lower lane wins
                if (x, lane) in self.out:
                    pins.setdefault(self.out[x, lane], touched[lane])
            self.later += [[delay, x, "act", pins], [6, x, "S", (lanes, 5 - delay)]]
        if i.snap:
            self.later.append([6, x, "S", ([self.past[i.snap] >> pin & 1 for pin in lanes], None)])
        if i.cfg and i.cfg[0] > 3:
            self.later.append([2, x, "in", (i.cfg[0] - 4, i.cfg[1] & 15)])
        elif i.cfg and not refused:
            self.out.pop((x, i.cfg[0]), None)
            if i.cfg[1] & 16:
                self.out[x, i.cfg[0]] = i.cfg[1] & 15
                self.owner[i.cfg[1] & 15] = x
        for thread in [t for t in range(4) if i.stop >> t & 1]:
            self.later = [item for item in self.later if item[1] != thread]
            self.S[thread] = 0
            for lane in range(4):
                self.inn[thread, lane] = 0
                self.out.pop((thread, lane), None)
            for pin in [p for p, t in self.owner.items() if t == thread]:
                del self.owner[pin]
                self.value[pin], self.enable[pin] = int(pin < 8), 0
        self.past = [0] + self.past[:14]


def _pack(x: int, i: Cycle, rng: random.Random) -> str:
    noise = lambda bits: rng.getrandbits(bits)  # noqa: E731
    delay, touched = i.act if i.act else (noise(2), None)
    touch = noise(4) if touched is None else sum(1 << lane for lane in touched)
    level, drive = noise(4), noise(4)
    for lane, what in (touched or {}).items():
        drive = drive & ~(1 << lane) | (what != "z") << lane
        if what != "z":  # for a release act_level is ignored
            level = level & ~(1 << lane) | int(what) << lane
    reg, data = i.cfg if i.cfg else (noise(3), noise(5))
    word = 0
    for value, bits in ((i.rst_n, 1), (i.pads & 255, 8), (i.pads >> 8, 8), (i.miso, 1), (x, 2), (int(bool(i.act)), 1), (delay, 2), (touch, 4), (level, 4), (drive, 4),
                        (int(i.snap is not None), 1), (noise(4) if i.snap is None else i.snap, 4), (i.look, 2), (int(i.cfg is not None), 1), (reg, 3), (data, 5), (i.stop, 4)):
        word = word << bits | value
    return f"{word:015x}"


OUTPUTS = ("uo_out", "uio_out", "uio_oe", "snap", "look", "cfg_refused", "host_pins")


def play(folder: Path, cycles: list[Cycle]) -> list[dict[str, str]]:
    """Three cycles of reset, then `cycles` from cycle 0 on. Compares every output in every cycle with the reference; returns what the RTL gave."""
    rng, all_ = random.Random(6), [Cycle(rst_n=0)] * 3 + cycles
    numbers, c = [], 0
    for i in all_:
        numbers.append(c)
        c = c + 1 if i.rst_n else 0
    (folder / "ops.txt").write_text("".join(_pack(n % 4, i, rng) + "\n" for n, i in zip(numbers, all_)))
    rows = simulate("pins_bench", folder, {"ops": folder / "ops.txt"})
    assert len(rows) == len(all_), f"expected {len(all_)} cycles, the simulation wrote {len(rows)}"
    reference = Reference()
    for at, (n, i, row) in enumerate(zip(numbers, all_, rows)):
        if i.rst_n:  # inside reset the outputs depend on the kind of reset, which is free
            for name, expected, actual in zip(OUTPUTS, reference.outputs(n % 4, i), row):
                if name == "cfg_refused" and i.cfg is None:
                    continue
                last = [(numbers[k], all_[k]) for k in range(max(0, at - 9), at + 1) if all_[k].act or all_[k].snap or all_[k].cfg or all_[k].stop]
                assert actual == expected, f"cycle {n} (row {at}), thread {n % 4}, look_lane {i.look}: {name}: expected {expected}, got {actual}. Before it: {last}"
        reference.edge(n % 4, i)
    return [dict(zip(OUTPUTS, row)) for row in rows[3:]]


# --- the whole chip -------------------------------------------------------------------------------


@dataclass
class ChipRun:
    first: int
    rows: list[list[str]] = field(repr=False)

    def pin(self, name: str, cycle: int) -> str:
        """0 or 1 if the chip drives the pin, else z."""
        row, bit = self.rows[cycle - self.first], 7 - int(name[-1])
        assert int(row[0]) == cycle, f"bench: cycle {cycle} is not in its row"
        return row[1][bit] if name.startswith("uo") and name[1:2] == "o" else row[2][bit] if row[3][bit] == "1" else "z"

    def changes(self, name: str) -> list[tuple[int, str]]:
        levels = [(c, self.pin(name, c)) for c in range(self.first, self.first + len(self.rows))]
        return [b for a, b in zip(levels, levels[1:]) if a[1] != b[1]]

    def instructions(self, thread: int) -> list[dict]:
        """σ, ε, address, D after it, faults, tr_data: ARCH "The same records from the RTL"."""
        found, sigma, faults = [], None, 0
        for row in self.rows:
            if row[5] == "1" and int(row[8], 2) == thread:
                if row[6] == "1":
                    sigma, faults = int(row[0]), 0
                faults |= int(row[11], 2)
                if row[7] == "1":
                    found.append({"start": sigma, "end": int(row[0]), "pc": int(row[9], 16), "D": int(row[10], 16), "faults": faults, "data": row[12]})
        return found


def chip(folder: Path, programs: dict[int, list[int]], cycles: int, pins: list[tuple[int, int, int]] = (), first: int = 0) -> ChipRun:
    """Programs by thread; thread t begins at address 64 t. `run` changes in cycle 1. Pins: (cycle, ui, uio), ff before the first."""
    memory = [0x7D00] * 256  # HALT, isa.md section 3
    for thread, words in programs.items():
        assert len(words) < 64, "bad test: the program is too long"
        memory[64 * thread : 64 * thread + len(words)] = words
    (folder / "prog.hex").write_text("".join(f"{w:04x}\n" for w in memory))
    (folder / "pins.txt").write_text("".join(f"{c} {ui:02x} {uio:02x}\n" for c, ui, uio in pins))
    mask = sum(1 << t for t in programs)
    rows = simulate("chip_bench", folder, {"cycles": cycles, "from": first, "mask": f"{mask:x}", "prog": folder / "prog.hex", "pins": folder / "pins.txt"})
    assert len(rows) == cycles - first, f"expected {cycles - first} cycles, the simulation wrote {len(rows)}"
    return ChipRun(first, rows)
