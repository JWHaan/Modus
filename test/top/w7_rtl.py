"""Drives the pads of the whole chip as a host would, and judges the host link in every cycle. "ARCH" is spec/architecture.md, "ISA" spec/isa.md.

- `Link` turns register accesses into levels of HCS_N, HSCK and HMOSI (ARCH section 7).
- `play` simulates the chip and calls `check_host`, so every test judges the link in all of its cycles, whatever else it looks at.
- `check_host` is a reference for modus_host. It decodes the pads itself and works out every port from ARCH "Exact times" and the port table
  "`modus_core` and `modus_host`". From the RTL it takes only what the core answers (stat, rxq_word, halted, the memory words).

Left out on purpose: HMISO during the words of a write frame, and the exact cycle of HERR[1] to HERR[3] (ARCH section 15, points 8 and 9).
Cycle numbers are those of ARCH section 3. The simulator runs the candidate's Verilog in a confined process; this one only reads what the bench wrote.
"""
from __future__ import annotations

import functools
from pathlib import Path

from factory import env
from factory.gates.common import macro_file
from factory.testing import candidate_root

HERE = Path(__file__).resolve().parent
TOP = "tt_um_jwhaan_modus"
MACRO = "RM_IHPSG13_1P_256x16_c2_bm_bist"
BUILD: list[Path] = []  # one folder for the session, set by conftest.py
ORIGIN = 5  # row of cycle 0: rst_n rises in row 3, and cycle 0 is two later (ARCH section 3)
CS, SCK, MOSI = 4, 5, 6  # ui_in, ARCH section 6
ID, RUN, HERR, PPTR, PDATA, DPTR, DDATA, STAT, ENTRY, TX, RX = 0, 1, 2, 4, 5, 6, 7, 0x10, 0x14, 0x18, 0x1C  # ARCH section 7

# --- build ----------------------------------------------------------------------------------------


def sources() -> list[Path]:
    return sorted(p for p in (candidate_root() / "src").rglob("*") if p.suffix in (".v", ".sv") and MACRO not in p.name)


def command(argv: list, folder: Path, timeout: float = 200) -> str:
    done = env.run(argv, cwd=folder, timeout=timeout, writable=[folder], readable=[candidate_root() / "src", HERE])
    assert not done.timed_out, f"{Path(argv[0]).name} did not finish in {timeout} s"
    assert done.returncode == 0, f"{Path(argv[0]).name} exited with {done.returncode}: {done.output[-1500:]}"
    return done.output


@functools.cache
def _build() -> tuple[Path | None, str]:
    for name in ("project.v", "core.v", "fifo.v", "pins.v", "host.v"):  # ARCH section 2
        if not (candidate_root() / "src" / name).is_file():
            return None, f"src/{name} does not exist; ARCH section 2 names it"
    folder = BUILD[0] / "chip"
    folder.mkdir()
    out = folder / "sim"
    try:
        command([env.tool("iverilog"), "-g2012", f"-I{candidate_root() / 'src'}", "-s", "top_bench_w7", "-o", out, HERE / "top_bench_w7.v",
                 macro_file("model", MACRO), *sources()], folder)
    except AssertionError as problem:
        return None, str(problem)
    return out, ""


# --- the host -------------------------------------------------------------------------------------


class Link:
    """Frames at the fastest allowed rate, unless `half` (cycles of each HSCK level) or `gap` (around HCS_N) say otherwise.

    HMOSI has the bit from the cycle before the rising edge to the one after it. In the 5 cycles before that, and from then on until 6 cycles before the next
    rising edge, it has the opposite level of this same bit. "HMOSI is sampled at the rising edge": a link that takes the level of 2 to 6 cycles before the
    edge, or of any cycle from 2 after it to 1 after the falling edge, reads every bit inverted, whatever the bits around it are.
    """

    def __init__(self, at: int = 10, half: int = 8, gap: int = 8, rng=None):
        self.at, self.half, self.gap, self.rng = at, half, gap, rng
        self.levels: list[tuple[int, int, int]] = []  # cycle, pin, level
        self.reads: list[tuple[int, int, list[int]]] = []  # register, cycle n of the first dummy edge, the 16 cycles in which a host samples
        self.rises: list[int] = []

    def _some(self, least: int) -> int:
        return least if self.rng is None else self.rng.randint(least, least + 15)

    def select(self) -> None:
        self.levels.append((self.at, CS, 0))
        self.at += self._some(self.gap)
        self.rises = []

    def bits(self, value: int, count: int) -> None:
        for i in reversed(range(count)):
            bit, rise = value >> i & 1, self.at
            fall = rise + self._some(self.half)
            self.at = fall + self._some(self.half)
            self.levels += [(rise - 6, MOSI, 1 - bit), (rise - 1, MOSI, bit), (rise, SCK, 1), (rise + 2, MOSI, 1 - bit), (fall, SCK, 0)]
            self.rises.append(rise)

    def deselect(self) -> None:
        self.at += self._some(self.gap) - self.gap  # the low half of the last bit is already 8 cycles
        self.levels.append((self.at, CS, 1))
        self.at += self._some(self.gap)

    def write(self, register: int, *words: int) -> list[int]:
        """One frame. Returns the cycle n of the 16th rising edge of each word."""
        self.select()
        self.bits(register, 8)
        found = []
        for word in words:
            self.bits(word, 16)
            found.append(self.rises[-1])
        self.deselect()
        return found

    def read(self, register: int, count: int = 1) -> list[int]:
        """One frame. Returns the position of each word in `Run.values`."""
        self.select()
        self.bits(0x80 | register, 8)
        first = len(self.reads)
        for _ in range(count):
            self.bits(0, 24)
            self.reads.append((register, self.rises[-24], self.rises[-16:]))
        self.deselect()
        return list(range(first, first + count))

    def aim(self, cycle: int, edge: int) -> None:
        """Wait, so that rising edge number `edge` (from 1) of the next frame is in `cycle`. Bug in the test if that is too soon."""
        assert self.rng is None
        at = cycle - self.gap - 2 * self.half * (edge - 1)
        assert at >= self.at, f"bad test: the frame would have to start in {at}, before {self.at}"
        self.at = at

    def load(self, base: int, words: list[int]) -> None:
        """ARCH section 7, "Loading a program": the pointer, then all words."""
        self.write(PPTR, base)
        self.write(PDATA, *words)


# --- a run ----------------------------------------------------------------------------------------

COLUMNS = """uo uio oe run entry host_thread host_wdata txq_push rxq_pop rxq_word stat stat_clear halted host_addr host_we
pmem_req pmem_done pmem_word dmem_req dmem_done dmem_word tr_valid tr_word x_thread""".split()


class Run:
    def __init__(self, folder: Path, rows: int, pads: list[int], link: Link):
        lines = (folder / "log.txt").read_text().split("\n")[:-1]
        assert len(lines) == rows, f"expected {rows} cycles, the simulation wrote {len(lines)}"
        self.text = dict(zip(COLUMNS, zip(*(line.split() for line in lines))))
        self.first, self.end, self.pads, self.link = -ORIGIN, rows - ORIGIN, pads, link
        self.pmem, self.dmem = (self._memory(folder / f"{m}.hex") for m in ("pmem", "dmem"))
        self.values = [self._value(edges) for _, _, edges in link.reads]

    @staticmethod
    def _memory(path: Path) -> list[str]:
        words = [w for line in path.read_text().splitlines() if not line.startswith("//") for w in line.split()]
        assert len(words) == 256, f"bench: {path.name} has {len(words)} words"
        return words

    def raw(self, name: str, c: int) -> str:
        return self.text[name][c - self.first]

    def __call__(self, name: str, c: int) -> int:
        text = self.raw(name, c)
        try:
            return int(text, 16)
        except ValueError:
            raise AssertionError(f"cycle {c}: {name} is {text}, expected a known value") from None

    def pad(self, bit: int, c: int) -> int:
        """Level of a ui_in pin."""
        return self.pads[c - self.first] >> bit & 1

    def pin(self, name: str, c: int) -> str:
        """0 or 1 if the chip drives the pin, else z."""
        bit = int(name[-1])
        if name.startswith("uio"):
            return str(self("uio", c) >> bit & 1) if self("oe", c) >> bit & 1 else "z"
        return str(self("uo", c) >> bit & 1)

    def changes(self, name: str, start: int = 0) -> list[tuple[int, str]]:
        found, before = [], self.pin(name, start)
        for c in range(start + 1, self.end):
            now = self.pin(name, c)
            if now != before:
                found.append((c, now))
                before = now
        return found

    def _value(self, edges: list[int]) -> int | None:
        """The word that a host reads: HMISO at the rising edges, MSB first."""
        bits = "".join({"0": "0", "1": "1"}.get(self._miso(c), "x") for c in edges)
        return None if "x" in bits else int(bits, 2)

    def _miso(self, c: int) -> str:
        digit = self.raw("uo", c)[0]  # uo_out[7:4]
        return str(int(digit, 16) >> 1 & 1) if digit in "0123456789abcdef" else "x"


def play(folder: Path, link: Link, more: int = 80, resets: list[tuple[int, int]] = (), ena: list[tuple[int, int]] = (), uio: list[tuple[int, int]] = ()) -> Run:
    """Simulate until `more` cycles after the last frame. `resets`: (first, last) cycle with rst_n = 0. `ena`, `uio`: (cycle, level)."""
    end = link.at + more
    events: dict[int, list] = {-ORIGIN + 3: [("rst", 0, 1)]}
    for c, bit, level in sorted(link.levels, key=lambda e: e[0]):
        events.setdefault(c, []).append(("ui", bit, level))
    for first, last in resets:
        events.setdefault(first, []).append(("rst", 0, 0))
        events.setdefault(last + 1, []).append(("rst", 0, 1))
    for what, changes in (("ena", ena), ("uio", uio)):
        for c, level in changes:
            events.setdefault(c, []).append((what, 0, level))
    state = {"rst": 0, "ena": 1, "ui": 1 << CS, "uio": 0xFF}
    pads, ops = [], []
    for c in range(-ORIGIN, end):
        for what, bit, level in events.get(c, ()):
            state[what] = state[what] & ~(1 << bit) | level << bit if what == "ui" else level
        if c in events:
            ops.append(f"{c + ORIGIN} {state['rst']} {state['ena']} {state['ui']:02x} {state['uio']:02x}\n")
        pads.append(state["ui"])
    program, problem = _build()
    assert program, f"the chip cannot be built: {problem}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ops.txt").write_text("".join(ops))
    files = {name: folder / file for name, file in (("ops", "ops.txt"), ("log", "log.txt"), ("pmem", "pmem.hex"), ("dmem", "dmem.hex"))}
    command([env.tool("vvp"), "-n", program, f"+rows={end + ORIGIN}", *(f"+{k}={v}" for k, v in files.items())], folder)
    run = Run(folder, end + ORIGIN, pads, link)
    starts = [0, *(last + 3 for _, last in resets)]
    ends = [*(first for first, _ in resets), end]
    for start, stop in zip(starts, ends):
        check_host(run, start, stop, cut=stop != end)
    return run


# --- the reference for the host link --------------------------------------------------------------


def check_host(run: Run, zero: int, end: int, cut: bool = False) -> None:
    """Every cycle from `zero`, the cycle 0 of a reset, to `end`. With `cut` a second reset ends the run there; edges in its last 40 cycles are ignored."""
    want: dict[str, dict[int, int]] = {n: {} for n in ("txq_push", "rxq_pop", "stat_clear", "pmem_req", "pmem_done", "dmem_req", "dmem_done")}
    either: set[tuple[str, int]] = set()  # where the specification allows 0 and 1
    runs, entries, miso, free = {zero: 0}, {zero: 0}, {zero: 1}, []
    now = {"run": 0, "entry": 0, "pptr": 0, "dptr": 0, "herr": 0}
    stored: dict[int, int] = {}  # program memory as the host wrote it; nobody else writes there

    def same(name: str, c: int, expected: int, why: str) -> None:
        actual = run(name, c)
        assert actual == expected, f"cycle {c}: {name}: expected {expected:x}, got {actual:x}; {why}"

    def access(memory: str, n: int, write: bool, word: int) -> int:
        """ARCH: rows "An access to the program memory" and "... data memory", ports `pmem_req` to `dmem_word`. Returns the word read."""
        k, pointer = n + 4, "pptr" if memory == "pmem" else "dptr"
        what = f"{'write' if write else 'read'} of {memory} at {now[pointer]:02x}, edge in cycle {n}"
        if memory == "pmem":
            if run("run", k) == 15 and run("halted", k) == 0:
                either.add(("pmem_req", k))
                now["herr"] |= 1
                return 0
            busy = lambda c: (run("run", c) & ~run("halted", c)) >> (c - zero + 3) % 4 & 1  # noqa: E731  the fetch cycle of a running thread
            limit = 8
        else:
            busy = lambda c: run("tr_valid", c) and run("tr_word", c) >> 12 == 10  # noqa: E731  LD or ST
            limit = 32
        done = next((c for c in range(k, k + limit) if not busy(c)), None)
        for c in range(k, (k + 31 if done is None else done) + 1):
            want[f"{memory}_req"][c] = 1
            same("host_addr", c, now[pointer], what)
            same("host_we", c, int(write), what)
            if write:
                same("host_wdata", c, word, what)
        if done is None:
            now["herr"] |= 1
            return 0
        want[f"{memory}_done"][done] = 1
        at, now[pointer] = now[pointer], (now[pointer] + 1) % 256
        if write:
            if memory == "pmem":
                stored[at] = word
            return 0
        if memory == "pmem" and at in stored:
            same("pmem_word", done + 2, stored[at], what)
        return run(f"{memory}_word", done + 2)

    def store(n: int, register: int, word: int) -> None:
        thread = register & 3
        if register == RUN:
            now["run"] = runs[n + 4] = word & 15
        elif register == HERR:
            now["herr"] &= ~word
        elif register in (PPTR, DPTR):
            now["pptr" if register == PPTR else "dptr"] = word & 255
        elif register in (PDATA, DDATA):
            access("pmem" if register == PDATA else "dmem", n, True, word)
        elif register & ~3 == STAT:
            if word & 31:
                want["stat_clear"][n + 3] = word & 31
                same("host_thread", n + 3, thread, f"write of STAT{thread}, edge in cycle {n}")
        elif register & ~3 == ENTRY:
            now["entry"] = entries[n + 4] = now["entry"] & ~(255 << 8 * thread) | (word & 255) << 8 * thread
        elif register & ~3 == TX:
            why = f"write of TX{thread}, edge in cycle {n}"
            same("host_thread", n + 3, thread, why)
            if run("stat", n + 3) >> 7 & 7 == 4:
                now["herr"] |= 2
                either.add(("txq_push", n + 3))
            else:
                want["txq_push"][n + 3] = 1
                same("host_wdata", n + 3, word, why)
        else:
            now["herr"] |= 8

    def fetch(n: int, register: int) -> int:
        thread = register & 3
        plain = {ID: 0x4D01, RUN: now["run"], HERR: now["herr"], PPTR: now["pptr"], DPTR: now["dptr"]}
        if register in plain:
            return plain[register]
        if register in (PDATA, DDATA):
            return access("pmem" if register == PDATA else "dmem", n, False, 0)
        if register & ~3 == ENTRY:
            return now["entry"] >> 8 * thread & 255
        if register & ~3 in (STAT, RX):
            same("host_thread", n + 4, thread, f"read of register {register:02x}, edge in cycle {n}")
            if register & ~3 == STAT:
                return run("stat", n + 4)
            if run("stat", n + 4) >> 10 == 0:
                now["herr"] |= 4
                either.add(("rxq_pop", n + 4))
                return 0
            want["rxq_pop"][n + 4] = 1
            return run("rxq_word", n + 4)
        now["herr"] |= 8
        return 0

    selected, command_, count, shift, value, words = False, None, 0, 0, 0, None
    last = end - 40
    for n in range(zero + 1, last):
        cs, sck, was = run.pad(CS, n), run.pad(SCK, n), run.pad(SCK, n - 1)
        if cs != run.pad(CS, n - 1):
            selected, command_, count, shift = not cs, None, 0, 0
            if cs:
                miso[n + 4] = 1
                if words is not None:
                    free.append((words, n + 4))
                    words = None
        elif selected and sck and not was:
            count, shift = count + 1, shift << 1 | run.pad(MOSI, n)
            if command_ is None:
                if count == 8:
                    command_, count, shift = shift, 0, 0
            elif command_ & 128:
                if count == 1:
                    value = fetch(n, command_ & 127)
                count %= 24
            elif count == 16:
                store(n, command_ & 127, shift)
                count, shift = 0, 0
        elif selected and was and not sck:
            if command_ is not None and not command_ & 128:
                words = n + 4 if words is None else words
            else:
                miso[n + 4] = value >> 23 - count & 1 if command_ is not None and count >= 8 else 1
    if words is not None:
        free.append((words, end))

    loose = {c for a, b in free for c in range(a, b)}
    level = {"run": 0, "entry": 0, "miso": 1}
    for c in range(zero, last if cut else end):
        level["run"], level["entry"], level["miso"] = runs.get(c, level["run"]), entries.get(c, level["entry"]), miso.get(c, level["miso"])
        assert run("run", c) == level["run"], f"cycle {c}: run: expected {level['run']:x}, got {run.raw('run', c)}; RUN was written with the last edge in {[k - 4 for k in runs if k <= c + 8][-2:]}"
        assert run("entry", c) == level["entry"], f"cycle {c}: entry: expected {level['entry']:08x}, got {run.raw('entry', c)}"
        for name, there in want.items():
            if (name, c) not in either:
                assert run(name, c) == there.get(c, 0), f"cycle {c}: {name}: expected {there.get(c, 0):x}, got {run.raw(name, c)}; expected not 0 in {[k for k in there if abs(k - c) < 40]}"
        if c not in loose:
            assert run._miso(c) == str(level["miso"]), f"cycle {c}: HMISO: expected {level['miso']}, got {run._miso(c)}; expected changes near it: {[i for i in miso.items() if abs(i[0] - c) < 40]}"
