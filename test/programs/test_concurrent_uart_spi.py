"""W12: `programs/uart.asm` and `programs/spi.asm` in one chip at the same time. No edge of one may move by a cycle, whatever the other does.

uart.asm needs two threads, 0 and 1. spi.asm goes to thread 2, to the words behind uart.asm and to M[18..21]: w12_beside.py says how and why.

Two ways to look at it, both in the model (the scenarios w12_uart_and_spi, w12_uart_while_spi_hangs and w12_spi_while_uart_gets_garbage do it on the RTL and its netlist):
- the oracle judges both buses with tolerance 0 while both are busy;
- the pins of a program are compared in every cycle with a run in which the other program does something else, or nothing.
A certificate holds no times of edges. It says that every timed instruction can start in time, with so many cycles to spare (spec/isa.md section 7.6); the times follow from the program and its input.
So the times come from test/programs/README.md, and of the certificates the tests use the entries and the spare cycles.
"""
from __future__ import annotations

import functools
import json
import random

import pytest

import w12_beside
from factory.testing import candidate_root
from w12_judge import accept, change

UART = ("uo_out[4]",)
SPI = ("uio[0]", "uio[1]", "uio[3]")  # CS, MOSI, SCK
FREE = [f"uo_out[{i}]" for i in (0, 1, 2, 3, 6, 7)] + [f"uio[{i}]" for i in (4, 5, 6, 7)]
FAULTS = 0x13  # LATE, ILL and PIN in STAT, architecture.md section 7
HALTED = 0x20
CYCLES = 30_000


@pytest.fixture(scope="session")
def pair(programs, tmp_path_factory):
    """pair(stall, move): both programs as one image from address 0, with one certificate for all threads."""
    uart, spi = programs("uart"), programs("spi")
    assembler = next(p for p in (spi.folder.parent / "build").rglob("modus-asm") if p.is_file())

    @functools.cache
    def get(stall: str | None = None, move: int = w12_beside.MOVE):
        folder = tmp_path_factory.mktemp("beside")
        text, certificate = w12_beside.build(assembler, w12_beside.placed((spi.folder / "programs/spi.asm").read_text(), len(uart.words), stall, move), folder, "spi")
        certificate = json.loads(certificate)
        assert certificate["base"] == len(uart.words), f"spi.asm must start behind the {len(uart.words)} words of uart.asm, not at {certificate['base']}"
        both = {"base": 0, "words": len(uart.words) + certificate["words"], "threads": uart.certificate["threads"] + certificate["threads"]}
        return type(uart)(folder, "".join(f"{w:04x}\n" for w in uart.words) + text, both)

    return get


# --- what goes in ------------------------------------------------------------------------------------------------------------------------------------------


def uart_input(seed: str, bit: int, until: int) -> tuple[dict[int, int], list[int], list[int]]:
    """Frames with short pauses from cycle 1000 on. Returns (levels of ui, bytes, idle times of the echo)."""
    rng = random.Random(f"uart {seed}")
    ui, data, idle, at, free = {}, [], [], 1000 + rng.randrange(8), 0
    while max(free, at + 12 * bit) + 10 * bit < until:
        data.append(rng.randrange(256))
        for k, level in enumerate([0, *(data[-1] >> i & 1 for i in range(8)), 1]):
            ui[at + k * bit] = 0xFF if level else 0xF7
        begin = max(free, at + 12 * bit)
        idle.append(begin - free)
        free = begin + 10 * bit
        at += 10 * bit + rng.choice([0, 1, rng.randrange(bit)])
    return ui, data, idle


def garbage(seed: str, until: int) -> dict[int, int]:
    """Edges on ui[3] at any distance from 1 cycle on: no frame that anybody sent."""
    rng, ui, at, level = random.Random(f"garbage {seed}"), {}, 1000, 1
    while (at := at + rng.choice([1, 2, 3, rng.randrange(1, 60), rng.randrange(1, 900)])) < until:
        level ^= 1
        ui[at] = 0xFF if level else 0xF7
    return ui


def spi_input(seed: str, mode: int, half: int, until: int) -> tuple[list[str], dict[int, int], dict]:
    """Transfers of 1 to 4 words. Returns (host actions, levels of uio, the check of the oracle)."""
    rng = random.Random(f"spi {seed}")
    host, uio, frames, idle, free, seen = [], {}, [], [], 0, 1202  # a slot of thread 2: 2 more than a multiple of 4
    while True:
        count = rng.randrange(1, 5)
        if seen + 1200 + 2 * (16 * count + 1) * half + 100 > until:
            break
        sent, first, second = ([rng.randrange(256) for _ in range(count)] for _ in range(3))
        host += [f"{seen + 2 * i} tx 2 {word:04x}" for i, word in enumerate(sent)]
        fall = seen + 1000
        for mosi, miso in ((sent, first), (first, second)):
            idle.append(fall - free)
            for j, bit in enumerate(b >> i & 1 for b in miso for i in range(7, -1, -1)):
                uio[fall + (2 * j + mode % 2) * half + 2] = 0xFF if bit else 0xFB
            frames.append({"mosi": mosi, "miso": miso})
            free = fall + (16 * count + 1) * half
            uio[free + 2] = 0xFF
            fall = free + 200
        seen = (free + rng.randrange(100, 700)) // 4 * 4 + 2
    config = {"mode": mode, "half_period_cycles": half, "min_setup_cycles": half - 2, "min_hold_cycles": half, "idle_cycles": idle, "lead_cycles": half, "lag_cycles": half}
    if mode % 2 == 0:
        config["first_data_cycles"] = 0
    pins = {"cs": "uio[0]", "mosi": "uio[1]", "miso": "uio[2]", "sck": "uio[3]"}
    return host, uio, {"protocol": "spi", "pins": pins, "config": config, "expect": {"frames": frames}, "settle_cycles": 1100}


# --- the runs ----------------------------------------------------------------------------------------------------------------------------------------------


def run(program, bit: int, half: int, mode: int, ui: dict[int, int], uio: dict[int, int], host: list[str], threads=(0, 1, 2)):
    """Returns (levels by pin, STAT of threads 0 to 2)."""
    uart, spi = change("uart", bit), change("spi", half)
    new = lambda value: spi(value) if value == 15 else uart(value)  # noqa: E731 - 15 is H, the only number in spi.asm that the host may change
    entry = {t: program.entries(t)[mode if t == 2 else 0] for t in threads}
    return program.run(new, entry, [*host, *(f"{CYCLES - 20 + 2 * t} stat {t}" for t in range(3))], ui, uio, CYCLES)


def same(what: str, pins: tuple[str, ...], alone: dict[str, list[int]], beside: dict[str, list[int]], moves: bool = True) -> None:
    for pin in pins:
        assert not moves or len(set(alone[pin][1200:])) == 2, f"{what}: {pin} does not even move, so the comparison shows nothing"
        moved = next((c for c, (a, b) in enumerate(zip(alone[pin], beside[pin], strict=True)) if a != b), None)
        assert moved is None, f"{what}: {pin} differs from cycle {moved - 1} on: {alone[pin][moved]} alone, {beside[pin][moved]} beside the other program"


@pytest.mark.parametrize("bit, half, mode", [(521, 15, 0), (60, 8, 1), (60, 15, 2), (87, 8, 3), (61, 11, 0), (260, 9, 3)])
def test_both_at_once(pair, bit, half, mode):
    """Both programs work all the time, and the oracle knows the one legal cycle of each edge. Bugs: any influence of one on the other; words of M that both use."""
    seed = f"both {bit} {half} {mode}"
    ui, data, idle = uart_input(seed, bit, CYCLES - 200)
    host, uio, bus = spi_input(seed, mode, half, CYCLES - 200)
    levels, stats = run(pair(), bit, half, mode, ui, uio, host)
    echo = {"protocol": "uart", "pins": {"data": "uo_out[4]"}, "config": {"cycles_per_bit": bit, "idle_cycles": idle}, "expect": {"bytes": data}}
    accept(levels, echo, FREE, f"UART at {bit} cycles per bit beside SPI")
    accept(levels, bus, FREE, f"SPI mode {mode}, H = {half}, beside UART")
    assert not any(s & (FAULTS | HALTED) for s in stats), f"expected three running threads without LATE, ILL or PIN, STAT is {[f'{s:04x}' for s in stats]}"


@pytest.mark.parametrize("how", ["nothing", "works", *w12_beside.STALLS])
def test_uart_does_not_notice_spi(pair, how):
    """Thread 2 works, pauses, hangs in a WAIT, spins, halts or hammers the data memory, each time in the middle of a frame. uo[4] is the same in every cycle as with thread 2 stopped."""
    ui, data, _ = uart_input("isolation", 60, CYCLES - 200)
    host, uio, _ = spi_input("isolation", 3, 15, CYCLES - 200)
    alone, _ = run(pair(), 60, 15, 3, ui, {}, [], threads=(0, 1))
    if how == "wait":
        uio = {}  # the level never comes
    host = [] if how == "nothing" else host[:1] if how in ("wait", "spin", "halt", "memory") else host
    beside, stats = run(pair(how if how in w12_beside.STALLS else None), 60, 15, 3, ui, uio, host)
    assert len(data) > 20
    same(f"thread 2: {how}", UART, alone, beside)
    assert not any(s & FAULTS for s in stats[:2]), f"thread 2: {how}; STAT of threads 0 and 1 is {[f'{s:04x}' for s in stats[:2]]}"
    if how in ("wait", "spin", "halt", "memory"):  # the frame began and never ended
        assert beside["uio[0]"][-1] == 0 and sum(a != b for a, b in zip(beside["uio[3]"][1200:], beside["uio[3]"][1201:])) == 1, "thread 2 did not stall in the middle of a frame"
        hung, _ = run(pair(how), 60, 15, 3, {}, uio, host, threads=(2,))
        same(f"UART beside a stalled thread 2: {how}", SPI, hung, beside, moves=False)


@pytest.mark.parametrize("mode", range(4))
@pytest.mark.parametrize("how", ["quiet line", "good frames", "garbage", "line stuck at 0"])
def test_spi_does_not_notice_uart(pair, how, mode):
    """The other way round. The host starts thread 2 alone, or with the UART in threads 0 and 1, whose input is as `how` says. Bug: a busy or confused receiver delays SCK."""
    host, uio, bus = spi_input(f"isolation {mode}", mode, 8, CYCLES - 200)
    ui = {"quiet line": {}, "good frames": uart_input("isolation", 60, CYCLES - 200)[0], "garbage": garbage(str(mode), CYCLES), "line stuck at 0": {1000: 0xF7}}[how]
    alone, _ = run(pair(), 60, 8, mode, {}, uio, host, threads=(2,))
    beside, stats = run(pair(), 60, 8, mode, ui, uio, host)
    same(f"UART: {how}", SPI, alone, beside)
    accept(beside, bus, FREE, f"SPI mode {mode}, UART: {how}")
    assert not stats[2] & (FAULTS | HALTED), f"UART: {how}; STAT2 is {stats[2]:04x}"


# --- the placing -------------------------------------------------------------------------------------------------------------------------------------------


def test_both_fit(programs, pair):
    """Program words, threads and output pins of the two do not overlap, and moving spi.asm cost no cycle: each timed instruction has as many to spare as before."""
    uart, spi, both = programs("uart").certificate, programs("spi").certificate, pair().certificate
    beside = [t for t in both["threads"] if t["thread"] == 2]
    assert both["words"] <= 256, f"{both['words']} words do not fit"
    assert {t["thread"] for t in uart["threads"]} == {0, 1} and len(beside) == 4
    assert not {p for t in uart["threads"] for p in t["pins"]} & {p for t in beside for p in t["pins"]}
    assert [[e["spare_cycles"] for e in t["events"]] for t in beside] == [[e["spare_cycles"] for e in t["events"]] for t in spi["threads"]]


def test_the_data_must_be_moved(pair):
    """With its data in M[1..4], where uart.asm keeps the times of its echoes, the pair fails. So the tests above can see a disturbance, and the warning in w12_beside.py is true."""
    ui, _, _ = uart_input("isolation", 60, CYCLES - 200)
    host, uio, _ = spi_input("isolation", 0, 15, CYCLES - 200)
    alone, _ = run(pair(), 60, 15, 0, ui, {}, [], threads=(0, 1))
    beside, _ = run(pair(None, 0), 60, 15, 0, ui, uio, host)
    assert alone["uo_out[4]"] != beside["uo_out[4]"]


@pytest.mark.parametrize("name", w12_beside.FILES)
def test_files_of_the_scenarios(programs, name, tmp_path):
    """Bug: programs/spi.asm changed, and the scenarios still load what the old one gave."""
    spi, base = programs("spi"), programs("uart").certificate["words"]
    assembler = next(p for p in (spi.folder.parent / "build").rglob("modus-asm") if p.is_file())
    made = w12_beside.build(assembler, w12_beside.placed((spi.folder / "programs/spi.asm").read_text(), base, w12_beside.FILES[name]), tmp_path, name)
    for suffix, content in zip((".hex", ".cert.json"), made):
        assert (candidate_root() / "test/scenarios" / (name + suffix)).read_text() == content, f"run test/programs/w12_beside.py: {name}{suffix} is old"
