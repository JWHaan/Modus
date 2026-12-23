"""Runs modus_core in core_bench.v, makes the trace of spec/architecture.md ("ARCH") from its ports, and judges the ports.

`run` has the arguments and the result of `run` in test/model/w2_bench.py, but the trace comes from the RTL. For every run it

1. checks the outputs of the core in each cycle against the tables of ARCH "Module interfaces" (`check_ports`, which says what it leaves out),
2. makes the records as ARCH "The same records from the RTL" says (`make_trace`),
3. compares all of them with the trace of `python -m model` for the same input files.

The test that called it then compares the records with the values that it states itself. So a run counts only if the RTL agrees
with the specification as the test's author read it, and with the model.

The simulator runs the candidate's Verilog in a process of its own, confined; this process only reads what the bench wrote.
"""
from __future__ import annotations

import functools
import re
import sys
from pathlib import Path

from factory import env
from factory.testing import candidate_root

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "model"))
import w2_bench as w2  # noqa: E402

HALT, ILL = w2.HALT, w2.ILL
SIM_TIMEOUT_S = 300
LONG_RUN = 20_000  # cycles; Icarus needs about 5 s for 66,000
BUILD: list[Path] = []  # one folder for the whole session, set by conftest.py

# --- build ----------------------------------------------------------------------------------------


def sources() -> list[Path]:
    """All Verilog of the candidate. The bench elaborates only what modus_core contains."""
    return sorted(p for p in (candidate_root() / "src").rglob("*") if p.suffix in (".v", ".sv"))


def command(argv: list, folder: Path, timeout: float = SIM_TIMEOUT_S) -> str:
    done = env.run(argv, cwd=folder, timeout=timeout, writable=[folder], readable=[candidate_root() / "src", HERE])
    assert not done.timed_out, f"{Path(argv[0]).name} did not finish in {timeout} s"
    assert done.returncode == 0, f"{Path(argv[0]).name} exited with {done.returncode}: {done.output[-1500:]}"
    return done.output


@functools.cache
def _compile(bench: str, top: str, engine: str, extra: tuple[Path, ...]) -> tuple[Path | None, str]:
    for name in ("core.v", "fifo.v", "project.v"):  # ARCH section 2
        if not (candidate_root() / "src" / name).is_file():
            return None, f"src/{name} does not exist; ARCH section 2 names it"
    folder = BUILD[0] / f"{top}_{engine}"
    folder.mkdir()
    files = sources()
    include = candidate_root() / "src"
    out = folder / "sim"
    try:
        if engine == "netlist":
            read = "\n".join(f"read_verilog -sv -I{include} {f}" for f in files if f.name != "project.v")
            made = folder / "netlist.v"
            (folder / "make.ys").write_text(f"{read}\nhierarchy -check -top modus_core\nproc\nflatten\nopt\nmemory -nomap\nopt_clean\nwrite_verilog -noattr {made}\n")
            command([env.tool("yosys"), "-q", "-s", folder / "make.ys"], folder)
            files = [made]
        if engine == "verilator":
            options = ["--binary", "--timing", "-Wno-fatal", "-Wno-lint", "-Wno-style", "--x-initial", "unique", "--x-assign", "unique", "-O3"]
            files = [f for f in files if f.name != "project.v"]  # it needs the SRAM macro, and the bench does not contain it
            command([env.tool("verilator"), *options, f"-I{include}", "--top-module", top, "--Mdir", folder / "obj", "-o", out, HERE / bench, *extra, *files], folder)
        else:
            command([env.tool("iverilog"), "-g2012", f"-I{include}", "-s", top, "-o", out, HERE / bench, *extra, *files], folder)
    except AssertionError as problem:
        return None, str(problem)
    return out, ""


def start(bench: str, top: str, folder: Path, plusargs: dict, engine: str = "icarus", extra: tuple[Path, ...] = ()) -> None:
    """Build if necessary, then run one simulation in `folder`.

    icarus: the source, all registers unknown at first, so a value that reset forgets shows as x. netlist: the same for what Yosys
    makes of the source. verilator: the source, about 15 times as fast, all registers random at first, from a fixed seed.
    """
    program, problem = _compile(bench, top, engine, extra)
    assert program, f"{bench} cannot be built around the candidate: {problem}"
    first = [program, "+verilator+rand+reset+2", "+verilator+seed+7"] if engine == "verilator" else [env.tool("vvp"), "-n", program]
    command([*first, *(f"+{key}={value}" for key, value in plusargs.items())], folder)


# --- one run --------------------------------------------------------------------------------------

COLUMNS = """run host_thread txq_push rxq_pop stat_clear host_addr host_we host_wdata
pmem_req p_refused pmem_done dmem_req d_refused dmem_done rxq_word stat halted pmem_word dmem_word
pmem_en pmem_we pmem_addr pmem_wdata pmem_rdata dmem_en dmem_we dmem_addr dmem_wdata dmem_rdata
x_thread act_valid act_delay snap_valid snap_age cfg_valid cfg_reg cfg_data stop
tr_valid tr_first tr_last tr_pc tr_word tr_faults tr_d tr_we tr_rd tr_data tr_ld_we tr_ld_data
entry act_touch act_level act_drive look_lane look snap cfg_refused uo_out uio_out uio_oe""".split()
# Ports that have a meaning in every cycle, so none of them may ever be unknown.
ALWAYS = """pmem_done dmem_done stat halted rxq_word pmem_en dmem_en x_thread act_valid snap_valid cfg_valid stop
tr_valid tr_first tr_last tr_faults tr_we tr_ld_we uo_out uio_out uio_oe""".split()


class Ports:
    """Every port of the core but clk and rst_n, and the pins of the bench, in every cycle: as text, and as a number where a check needs it."""

    def __init__(self, path: Path, cycles: int, about: str):
        self.about = about
        rows = [line.split() for line in path.read_text().splitlines()] if path.is_file() else []
        assert len(rows) == cycles, f"{about}: the simulation wrote {len(rows)} cycles, expected {cycles}"
        self.text = dict(zip(COLUMNS, zip(*rows)))
        self.cycles = cycles
        self.known = {name: self._numbers(name) for name in (*ALWAYS, *COLUMNS[:7], "pmem_req", "p_refused", "dmem_req", "d_refused")}

    def _numbers(self, name: str) -> list[int]:
        try:
            return [int(v, 16) for v in self.text[name]]
        except ValueError:
            c, v = next((c, v) for c, v in enumerate(self.text[name]) if not re.fullmatch("[0-9a-f]+", v))
            raise AssertionError(f"{self.about}: cycle {c}: {name} is {v}, expected a known value in every cycle after reset") from None

    def __call__(self, name: str, c: int) -> int:
        if name in self.known:
            return self.known[name][c]
        value = self.text[name][c]
        assert re.fullmatch("[0-9a-f]+", value), f"{self.about}: cycle {c}: {name} is {value}, expected a known value"
        return int(value, 16)


KINDS = {"run": 0, "entry": 1, "tx": 2, "rx": 3, "stat": 4, "clear": 5, "pread": 6, "pwrite": 7, "dread": 8, "dwrite": 9}


def _events(host: list[str], pins: list[str]) -> str:
    """The files of ARCH "Trace", "Input", as port movements. ARCH "The same records from the RTL": tx and clear act in k - 1."""
    found = []
    for line in host:
        k, action, *rest = line.split(";")[0].split()
        numbers = [*(int(x, 16) for x in rest), 0, 0]
        found.append((int(k) - (action in ("tx", "clear")), KINDS[action], numbers[0], numbers[1]))
    for line in pins:
        k, ui, uio = line.split(";")[0].split()
        found.append((int(k), 10, int(ui, 16), int(uio, 16)))
    return "".join(f"{c} {kind} {a:x} {b:x}\n" for c, kind, a, b in sorted(found, key=lambda e: e[0]))


def simulate(folder: Path, programs, host: list[str], cycles: int, pins=(), engine: str = "icarus", before=None) -> Ports:
    """`before` = (host, pins, cycles, resets): a run that a reset of that many clock edges cuts off, in the same simulation."""
    folder.mkdir(parents=True, exist_ok=True)
    memory = [0xFFFF] * 256  # ARCH "Trace": words that no file gives
    taken: dict[int, int] = {}
    for base, words in programs.items():
        for address, word in enumerate(words, base):  # ARCH "Trace": files fit below 256 and do not overlap
            assert address < 256, f"bad test: the program at {base:#x} has {len(words)} words and does not fit"
            assert address not in taken, f"bad test: the programs at {taken[address]:#x} and {base:#x} overlap in {address:#x}"
            taken[address] = base
            memory[address] = word
    (folder / "pmem.hex").write_text("".join(f"{w:04x}\n" for w in memory))
    (folder / "events.txt").write_text(_events(host, list(pins)))
    log = folder / "ports.txt"
    log.unlink(missing_ok=True)
    more = 4  # the word of an LD or of a host read comes 2 cycles later
    plusargs = {"pmem": folder / "pmem.hex", "events": folder / "events.txt", "log": log, "cycles": cycles + more}
    if before:
        (folder / "events0.txt").write_text(_events(before[0], before[1]))
        plusargs |= {"events0": folder / "events0.txt", "before": before[2], "resets": before[3]}
    start("core_bench.v", "core_bench", folder, plusargs, engine)
    about = f"RTL ({engine}), host {host[:12]}, pins {list(pins)[:8]}, {cycles} cycles, inputs in {folder}"
    return Ports(log, cycles + more, about)


def run(folder: Path, programs, host: list[str], cycles: int, pins=(), engine: str = "") -> "w2.Trace":
    if isinstance(programs, list):
        programs = {0: programs}
    pins, host = list(pins), list(host)
    ports = simulate(folder, programs, host, cycles, pins, engine or ("verilator" if cycles > LONG_RUN else "icarus"))
    check_ports(ports)
    trace = w2.Trace(make_trace(ports, cycles, host), ports.about)
    trace.ports = ports
    (folder / "rtl_trace.txt").write_text(trace.text)  # to look at after a failure
    model = w2.run(folder / "model", programs, host, cycles, pins)
    w2.same(trace.lines, model.lines, f"{ports.about}: RTL (got) against the model (expected)")
    return trace


# --- records --------------------------------------------------------------------------------------


def make_trace(v: Ports, cycles: int, host: list[str]) -> str:
    """ARCH "The same records from the RTL", row by row."""
    records = []
    sigma, faults, pins = [0] * 4, [0] * 4, (0xFF, 0, 0)
    asked = [line.split(";")[0].split() for line in host]
    simple = {int(a[0]): a[1:] for a in asked if a[1] in ("rx", "stat")}
    memory = {kind: [a[1:] for a in asked if a[1][1:] in ("read", "write") and a[1][0] == kind] for kind in "pd"}
    for c in range(cycles):
        now = v("uo_out", c), v("uio_out", c), v("uio_oe", c)
        if now != pins:
            records.append(f"P {c} {now[0]:02x} {now[1]:02x} {now[2]:02x}")
            pins = now
        if c in simple:
            action, thread = simple[c][0], int(simple[c][1])
            records.append(f"H {c} {action} {thread} {v('rxq_word' if action == 'rx' else 'stat', c):04x}")
        for kind in "pd":
            done, refused = v(f"{kind}mem_done", c), v(f"{kind}_refused", c)
            if done or refused:
                assert memory[kind], f"{v.about}: cycle {c}: {kind}mem_done is 1 for an access that nobody asked for"
                action, address, *word = memory[kind].pop(0)
                result = "refused" if refused else "done" if word else f"{v(f'{kind}mem_word', c + 2):04x}"
                fields = [action, f"{int(address, 16):02x}", *(f"{int(w, 16):04x}" for w in word), result]
                records.append(f"H {c} " + " ".join(fields))
        if v("tr_valid", c):
            t = v("x_thread", c)
            if v("tr_first", c):
                sigma[t], faults[t] = c, 0
            faults[t] |= v("tr_faults", c)
            if v("tr_last", c):
                word, register = v("tr_word", c), "-"
                if v("tr_we", c):
                    register = f"r{v('tr_rd', c)}={v('tr_data', c):04x}"
                elif word >> 11 == 0b10100:  # LD
                    value = f"{v('tr_ld_data', c + 2):04x}" if v("tr_ld_we", c + 2) else "----"
                    register = f"r{word >> 8 & 7}={value}"
                records.append(f"I {sigma[t]} {c} {t} {v('tr_pc', c):02x} {word:04x} {register} {v('tr_d', c):04x} {faults[t]:02x}")
    return "".join(r + "\n" for r in records)


# --- ports ----------------------------------------------------------------------------------------


def writes_register(word: int) -> bool:
    """ISA section 5: the legal words that write a general register in their own slot, so not LD."""
    top, code = word >> 12, word >> 8 & 15
    if top == 5 or top == 13:  # ADDI and ANDI, not CMPI and TSTI
        return not word >> 8 & 1
    return top == 4 or (top == 6 and code < 10) or (top == 7 and code < 4) or top == 9


LANE = {0: None, 1: (1, 0), 2: (1, 1), 3: (0, 0)}  # code of a lane: (act_drive, act_level), as the first column of ISA section 4.2


def lane_actions(word: int, last: list, bit: int) -> list:
    """ISA section 4.2: what a SET or OUT does to each lane, None for keep, else (drive, level) with level 0 for a release.
    `last` is LS0 to LS3 in the same form, `bit` the data bit of an OUT."""
    actions = []
    for lane in range(4):
        code = word >> 6 - 2 * lane & 3
        action = LANE[code]
        if word >> 12 == 0 and word >> 11 & 1 and code == 3:  # toggle; a released lane stays released
            action = (1, 1 - last[lane][1]) if last[lane][0] else (0, 0)
        elif word >> 12 == 1 and lane < 2 and code:
            action = {1: (1, bit), 2: (1, 1 - bit), 3: (0, 0) if bit else (1, 0)}[code]
        actions.append(action)
    return actions


def check_ports(v: Ports) -> None:
    """The tables of ARCH "Module interfaces", in every cycle in which they give an output of the core a meaning. An unknown value fails there.

    Not looked at here, because the records show it or only they can judge it: the values tr_d (except against the deadline of a SET or OUT and
    the age of a WAIT), tr_rd and tr_data, rxq_word if RX is not empty, the counts in stat, pmem_word and dmem_word, and the data bit of an OUT (only that
    all its lanes show the same one). An output without a meaning in a cycle is free. For act_ that is a lane that is not mapped, which must
    only have a known act_touch, and the level of a release. Each `want` names the port, so a message says which rule broke.
    """
    def want(port: str, expected: int, why: str, actual: int | None = None) -> None:
        actual = v(port, c) if actual is None else actual
        assert actual == expected, f"{v.about}: cycle {c}: {port}: expected {expected:#x}, got {actual:#x}: {why}"

    before = 0                                   # run in the cycle before
    first_from = [None] * 4                      # the first slot is the first one in or after this cycle
    halted, sticky, fresh = [0] * 4, [0] * 4, [1] * 4
    held: list = [None] * 4                      # (pc, word) of an instruction that waits
    fetched: dict[int, tuple[int, int]] = {}     # slot: address and word of the fetch 3 cycles before
    loads: dict[int, tuple[int, int, int]] = {}  # cycle x + 2 of an LD: thread, x, register
    regs = [[0] * 8 for _ in range(4)]           # general registers, from what the trace ports say is written
    mapped = [[False] * 4 for _ in range(4)]     # output lanes
    levels = [[(0, 0)] * 4 for _ in range(4)]    # LS0 to LS3 as (drive, level); only looked at while the lane is mapped
    for c in range(v.cycles):
        now, th = v("run", c), c % 4
        for t in range(4):
            if now & ~before & 1 << t:
                first_from[t] = c + 3
        want("x_thread", th, "x_thread is c mod 4 in cycle c, whether the thread runs or not")
        want("stop", before & ~now, "1 in exactly one cycle, the first with run = 0 after run = 1")
        want("halted", sum(halted[t] << t for t in range(4)), "from x + 1 of a HALT or an illegal word to the end of the first cycle with run = 0")

        # STAT, for whatever thread host_thread names; the counts are judged by the records and by the last line
        h, stat = v("host_thread", c), v("stat", c)
        want("stat", sticky[h] | halted[h] << 5 | (now >> h & 1) << 6, f"bits 6 to 0 of STAT of thread {h}", stat & 0x7F)
        assert stat >> 7 & 7 <= 4 and stat >> 10 <= 4, f"{v.about}: cycle {c}: stat {stat:04x} shows more than 4 words in a FIFO"
        if stat >> 10 == 0:
            want("rxq_word", 0, "0 if RX is empty")
        if before & ~now == 0 and c and v("stop", c - 1) >> h & 1:
            want("stat", 0, f"thread {h} was stopped in the cycle before: no fault, both FIFOs empty", stat)

        # Execute
        runs = bool(now >> th & 1) and c >= first_from[th] and not halted[th]
        want("tr_valid", int(runs), f"thread {th} executes in all its slots from the first to a HALT or stop, and in no other cycle")
        last = v("tr_last", c)
        want("tr_first", int(runs and fresh[th]), "slot σ: the first after a start, or after the end of the instruction before")
        assert runs or not last, f"{v.about}: cycle {c}: tr_last is 1 but nothing executes"
        word = pc = group = 0
        if runs:
            pc, word = v("tr_pc", c), v("tr_word", c)
            group = word >> 12
            if fresh[th]:
                held[th] = pc, word
                if group > 2:
                    want("tr_last", 1, "only SET, OUT and WAIT can take more than one slot")
            assert (pc, word) == held[th], f"{v.about}: cycle {c}: a waiting instruction changed from {held[th]} to {(pc, word)}"
            assert c in fetched, f"{v.about}: cycle {c}: thread {th} executes, but nothing was fetched in cycle {c - 3}"
            want("pmem_addr", pc, f"cycle {c - 3} fetches the instruction that executes in {c}", fetched[c][0])
            want("tr_word", fetched[c][1], f"the word on pmem_rdata in cycle {c - 2}")
        faults = v("tr_faults", c)
        ends = {"act_valid": group in (0, 1), "snap_valid": group == 2 and not faults & ILL}
        for port, named in ends.items():
            want(port, int(bool(runs and last and named)), "1 in cycle ε of SET and OUT (act), of WAIT (snap), and in no other cycle")
        if v("act_valid", c):
            ahead = (v("tr_d", c) - c + 0x8000) % 0x10000 - 0x8000  # d(D', ε), ISA section 4.1
            assert ahead <= 5, f"{v.about}: cycle {c}: SET or OUT ends {ahead} cycles before its deadline, expected 5 at most"
            want("act_delay", max(ahead - 2, 0), "δ = D' - ε - 2, and 0 if late")
            want("tr_faults", int(ahead < 2), "LATE exactly if d(D', ε) < 2", faults & 1)
            _actions(v, c, word, mapped[th], levels[th])
        if runs and group == 2 and word & 7 == 0:
            want("look_lane", word >> 6 & 3, "the lane of the WAIT that executes, in each of its slots")
        if v("snap_valid", c):
            age = (c - v("tr_d", c)) % 0x10000
            assert 2 <= age <= 13, f"{v.about}: cycle {c}: WAIT ends with D {age} cycles ago, expected 2 to 13"
            want("snap_age", age, "the snapshot of a WAIT is that of its result cycle, D")
        cfg = bool(runs and group == 3 and word >> 8 & 15 < 8)
        want("cfg_valid", int(cfg), "1 in cycle x of CFG OUTn and INn, and in no other cycle")
        if cfg:
            want("cfg_reg", word >> 8 & 7, "OUTn 0 to 3, INn 4 to 7")
            unmap = not word >> 10 & 1 and not word >> 4 & 1
            mask = 0x0F if word >> 10 & 1 else 0x10 if unmap else 0x1F  # the other bits are ignored, ISA section 5.4
            want("cfg_data", word & mask, "bits 4 to 0 of the word", v("cfg_data", c) & mask)
            if not word >> 10 & 1 and not v("cfg_refused", c):
                mapped[th][word >> 8 & 3] = not unmap
                if not unmap:  # LSn := 1 on a uo pin, z on a uio pin, ISA section 5.4
                    levels[th][word >> 8 & 3] = (0, 0) if word >> 3 & 1 else (1, 1)
        if not runs:
            want("tr_faults", 0, "0 without tr_valid")
        want("tr_we", int(bool(last and writes_register(word) and not faults & ILL)), "1 exactly in slot ε of an instruction that writes a register, not for LD")

        # Result of an LD
        thread, x, target = loads.pop(c, (0, None, 0))
        kept = x is not None and v("run", c - 1) >> thread & 1 and now >> thread & 1
        want("tr_ld_we", int(bool(kept)), "1 only in x + 2 of an LD, and not if run was 0 in x + 1 or x + 2")
        if kept:
            want("tr_ld_data", v("dmem_rdata", c - 1), "the word that the data SRAM gave in x + 1")
            regs[thread][target] = v("tr_ld_data", c)
        if runs and word >> 11 == 0b10100:
            loads[c + 2] = th, c, word >> 8 & 7

        # Program memory: the fetch cycle of thread (c + 3) mod 4
        f = (c + 3) % 4
        fetches = bool(now >> f & 1) and not halted[f]
        asked = v("pmem_req", c)
        want("pmem_done", int(bool(asked and not fetches)), f"pmem_req is {asked}; thread {f}, whose fetch cycle this is, {'runs' if fetches else 'is stopped or halted'}")
        want("pmem_en", int(bool(fetches or asked)), "a fetch, else the host's access, else nothing")
        if fetches:
            want("pmem_we", 0, "a fetch is a read")
            if c + 1 < v.cycles:
                fetched[c + 3] = v("pmem_addr", c), v("pmem_rdata", c + 1)
        elif asked:
            _access(v, c, "pmem", want)

        # Data memory
        uses = runs and group == 10
        asked = v("dmem_req", c)
        want("dmem_done", int(bool(asked and not uses)), f"dmem_req is {asked}; {'an LD or ST' if uses else 'no LD or ST'} executes")
        want("dmem_en", int(bool(uses or asked)), "LD or ST, else the host's access, else nothing")
        if uses:
            want("dmem_we", word >> 11 & 1, "1 for ST, 0 for LD")
            want("dmem_addr", regs[th][word >> 5 & 7] + (word & 31) & 0xFF, "(rs + o) mod 256")
            if word >> 11 & 1:
                want("dmem_wdata", regs[th][word >> 8 & 7], "ST stores rd")
        elif asked:
            _access(v, c, "dmem", want)

        # The clock edge
        clear = v("stat_clear", c)
        sticky[h] &= ~clear
        if runs:
            sticky[th] |= faults
            fresh[th] = last
            halted[th] = int(bool(faults & ILL) or word == HALT)
            if v("tr_we", c):
                regs[th][v("tr_rd", c)] = v("tr_data", c)
        for t in range(4):
            if before & ~now & 1 << t:
                sticky[t], halted[t], fresh[t], first_from[t] = 0, 0, 1, None
                regs[t], mapped[t] = [0] * 8, [False] * 4
        before = now


def _actions(v: Ports, c: int, word: int, mapped: list, levels: list) -> None:
    """act_touch, act_drive and act_level in cycle ε of a SET or OUT, ARCH "`modus_core` and `modus_pins`" and ISA section 4.2.

    Bugs: an unknown act_touch on a lane that is kept, which a pin layer in simulation takes for 0; a toggle of a released lane; a level
    that is unknown while the lane is driven. A lane that is not mapped has no pin, so only its act_touch must be known."""
    v("act_touch", c)  # these three are in the file as 4 binary digits, so that a lane can be unknown alone

    wrong = []
    for bit in (0, 1):  # the data bit of an OUT is judged by the records; for a SET both rounds are the same
        actions, problem = lane_actions(word, levels, bit), ""
        for lane in range(4):
            if mapped[lane] and not problem:
                touch, drive, level = (v.text[name][c][3 - lane] for name in ("act_touch", "act_drive", "act_level"))
                want = actions[lane]
                expected = "touch 0" if want is None else "touch 1, drive 0" if not want[0] else f"touch 1, drive 1, level {want[1]}"
                actual = "touch 0" if touch == "0" else f"touch {touch}, drive {drive}" + (f", level {level}" if drive != "0" else "")
                if actual != expected:
                    problem = f"lane {lane}: expected {expected}, got {actual}" + (f" (data bit {bit})" if word >> 12 else "")
        if not problem:
            break
        wrong.append(problem)
    else:
        raise AssertionError(f"{v.about}: cycle {c}: act_touch, act_drive, act_level of {word:04x}: {'; or '.join(dict.fromkeys(wrong))}")
    for lane, action in enumerate(actions):
        if action is not None:
            levels[lane] = action


def _access(v: Ports, c: int, memory: str, want) -> None:
    want(f"{memory}_we", v("host_we", c), "the host's access")
    want(f"{memory}_addr", v("host_addr", c), "the host's access")
    if v("host_we", c):
        want(f"{memory}_wdata", v("host_wdata", c), "the host's access")
