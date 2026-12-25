"""Runs one case on the RTL (random_bench.v), on the model and on the reference of w10_spec.py. ARCH is spec/architecture.md.

`judge` compares both candidates with the reference, record by record. Records hold every pin change with its cycle, every instruction with σ and ε, and
every answer to the host, so equal traces mean equality in every cycle. The candidates run in processes of their own; nothing of them is imported.
"""
from __future__ import annotations

import functools
import itertools
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from factory import env
from factory.testing import candidate_root, run_tool

import w10_spec

HERE = Path(__file__).resolve().parent
FOLDER: list[Path] = []  # one folder for the session, set by conftest.py
LONG_RUN = 20_000        # cycles; longer runs use Verilator, the others Icarus, in which a register that reset forgets is x
KINDS = dict(run=0, entry=1, tx=2, rx=3, stat=4, clear=5, pread=6, pwrite=7, dread=8, dwrite=9)
_numbers = itertools.count()


@dataclass(frozen=True)
class Case:
    about: str
    programs: dict  # base address: words
    host: list      # lines of ARCH "Trace", "Host"
    pins: list      # lines of ARCH "Trace", "Pins"
    cycles: int

    @functools.cached_property
    def reference(self) -> w10_spec.Reference:
        return w10_spec.Reference(self.programs, self.host, self.pins, self.cycles)


# --- RTL ------------------------------------------------------------------------------------------


def _command(argv: list, folder: Path) -> None:
    done = env.run(argv, cwd=folder, timeout=600, writable=[folder], readable=[candidate_root() / "src", HERE, FOLDER[0]])
    assert not done.timed_out, f"{Path(argv[0]).name} did not finish in 600 s"
    assert done.returncode == 0, f"{Path(argv[0]).name} exited with {done.returncode}: {done.output[-1500:]}"


@functools.cache
def _build(engine: str) -> tuple[Path | None, str]:
    source = candidate_root() / "src"
    for name in ("core.v", "fifo.v", "pins.v"):  # ARCH section 2
        if not (source / name).is_file():
            return None, f"src/{name} does not exist; ARCH section 2 names it"
    # project.v and a stub of the macro are left out: this bench has its own memories
    files = [f for f in sorted(source.rglob("*.v")) + sorted(source.rglob("*.sv")) if f.name != "project.v" and "RM_IHPSG13" not in f.name]
    folder = FOLDER[0] / f"build_{engine}"
    folder.mkdir()
    out = folder / "sim"
    if engine == "icarus":
        argv = [env.tool("iverilog"), "-g2012", f"-I{source}", "-s", "random_bench", "-o", out, HERE / "random_bench.v", *files]
    else:
        argv = [env.tool("verilator"), "--binary", "--timing", "-Wno-fatal", "-Wno-lint", "-Wno-style", "--x-initial", "unique", "--x-assign", "unique", "-O3",
                f"-I{source}", "--top-module", "random_bench", "--Mdir", folder / "obj", "-o", out, HERE / "random_bench.v", *files]
    try:
        _command(argv, folder)
    except AssertionError as problem:
        return None, str(problem)
    return out, ""


def prepare(cases) -> None:
    """Builds before the threads start, so that each engine is built once."""
    for engine in {_engine(case) for case in cases}:
        program, problem = _build(engine)
        assert program, f"random_bench.v cannot be built around the candidate: {problem}"


def _engine(case: Case) -> str:
    return "verilator" if case.cycles > LONG_RUN else "icarus"


def rtl_trace(case: Case, folder: Path) -> list[str]:
    program, problem = _build(_engine(case))
    assert program, problem
    memory = [0xFFFF] * 256  # ARCH "Trace", "Program": words that no file gives
    for base, words in case.programs.items():
        memory[base : base + len(words)] = words
    (folder / "pmem.hex").write_text("".join(f"{w:04x}\n" for w in memory))
    events = []
    for line in case.host:
        k, action, *rest = line.split()
        a, b = ([int(x, 16) for x in rest] + [0, 0])[:2]
        events.append((int(k) - (action in ("tx", "clear")), KINDS[action], a, b))  # ARCH "The same records from the RTL": these two act in k - 1
    events += [(int(k), 10, int(ui, 16), int(uio, 16)) for k, ui, uio in map(str.split, case.pins)]
    (folder / "events.txt").write_text("".join(f"{c} {kind} {a:x} {b:x}\n" for c, kind, a, b in sorted(events, key=lambda e: e[:2])))
    first = [program, "+verilator+rand+reset+2", "+verilator+seed+11"] if _engine(case) == "verilator" else [env.tool("vvp"), "-n", program]
    inputs = {"pmem": folder / "pmem.hex", "events": folder / "events.txt", "log": folder / "log.txt", "cycles": case.cycles + 3}  # the word of an LD comes 2 cycles later
    _command([*first, *(f"+{k}={v}" for k, v in inputs.items())], folder)
    return _records((folder / "log.txt").read_text().splitlines(), case)


def _records(log: list[str], case: Case) -> list[str]:
    """ARCH "The same records from the RTL"."""
    assert log and log[-1] == "END", f"{case.about}: the simulation ended early: {log[-3:]}"
    lines = [line.split() for line in log[:-1]]
    late = {(row[0], int(row[1])): row for row in lines if row[0] in "LW"}
    asked = {kind: [line.split()[1:] for line in case.host if (line.split()[1][1:] in ("read", "write")) == kind] for kind in (True, False)}
    memory, simple = iter(asked[True]), iter([a for a in asked[False] if a[0] in ("rx", "stat")])
    sigma, faults, loads = {}, {}, set()
    found = []  # (cycle, P before H before I, record)
    for kind, c, *rest in lines:
        c = int(c)
        if kind == "P":
            found.append((c, 0, f"P {c} {' '.join(rest)}"))
        elif kind == "M":
            found.append((c, 0, f"uo_out[5] is {rest[0]} and host_miso {rest[1]} in cycle {c}; ARCH: the same signal in the same cycle"))
        elif kind == "H":
            action, thread = next(simple)
            found.append((c, 1, f"H {c} {action} {thread} {rest[0]}"))
        elif kind == "A":
            action, address, *word = next(memory, ("access that nobody asked for", "0"))
            result = rest[0] if rest[0] not in ("11",) else "done" if word else late.get(("W", c + 2), "???")[2]
            found.append((c, 1, " ".join(["H", str(c), action, f"{int(address, 16):02x}", *(f"{int(w, 16):04x}" for w in word), result])))
        elif kind == "I":
            valid, t, first, last, pc, word, new, d, we, rd, data = rest
            if (valid + first + last).strip("01") or "x" in new:
                found.append((c, 2, f"unknown value in the trace ports in cycle {c}: {rest}"))
                continue
            if first == "1":
                sigma[t], faults[t] = c, 0
            faults[t] = faults.get(t, 0) | int(new, 16)
            if last == "1":
                register = f"r{rd}={data}" if we != "0" else "-"
                if word[0] == "a" and word[1] in "01234567":  # LD, 1010 0
                    loads.add(c + 2)
                    kept = late.get(("L", c + 2))
                    register = f"r{int(word[1], 16)}={kept[3] if kept and kept[2] == '1' else '----'}"
                found.append((c, 2, f"I {sigma.get(t)} {c} {t} {pc} {word} {register} {d} {faults[t]:02x}"))
    for kind, c in late:
        if kind == "L" and c not in loads:
            found.append((c, 2, f"tr_ld_we is 1 in cycle {c}, but no LD ended in {c - 2}"))
    found.sort(key=lambda r: r[:2])
    return [record for c, _, record in found if c < case.cycles]


# --- model ----------------------------------------------------------------------------------------


def model_trace(case: Case, folder: Path) -> list[str]:
    arguments = []
    for base, words in case.programs.items():
        (folder / f"p{base}.hex").write_text("".join(f"{w:04x}\n" for w in words))
        arguments += ["--program", f"{folder / f'p{base}.hex'}@{base}"]
    (folder / "pins.txt").write_text("".join(f"{line}\n" for line in case.pins))
    (folder / "host.txt").write_text("".join(f"{line}\n" for line in case.host))
    out = folder / "model.txt"
    done = run_tool(candidate_root(), ["factory/launch.py", "model", *arguments, "--pins", str(folder / "pins.txt"), "--host", str(folder / "host.txt"), "--cycles", str(case.cycles), "--out", str(out)], timeout=600)
    assert done.returncode == 0, f"{case.about}: the model exited with {done.returncode}, expected 0: {done.stderr[-500:]}"
    return out.read_text().splitlines()


# --- judgement ------------------------------------------------------------------------------------


def _same(who: str, actual: list[str], expected: list[str], case: Case, folder: Path) -> None:
    if actual == expected:
        return
    n = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b), min(len(actual), len(expected)))
    got, want = (x[n] if n < len(x) else "no more records" for x in (actual, expected))
    raise AssertionError(f"{case.about}: record {n} of {who}: expected {want!r}, got {got!r}. Records before it: {expected[max(0, n - 6) : n]}. Inputs in {folder}")


def judge(cases: list[Case]) -> list[list[str]]:
    """Every case on RTL and model, against the reference. Returns the traces of the RTL."""
    prepare(cases)

    def one(case: Case) -> list[str]:
        folder = FOLDER[0] / f"run{next(_numbers)}"
        folder.mkdir()
        rtl, model = rtl_trace(case, folder), model_trace(case, folder)
        _same("the model", model, case.reference.records, case, folder)
        _same("the RTL", rtl, case.reference.records, case, folder)
        return rtl

    for case in cases:
        case.reference  # in this thread, once
    with ThreadPoolExecutor(6) as pool:
        return list(pool.map(one, cases))
