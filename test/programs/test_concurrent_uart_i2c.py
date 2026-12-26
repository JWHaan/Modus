"""W12: `programs/uart.asm` and `programs/i2c.asm` in one chip at the same time. No edge of one may move by a cycle, whatever the other does.

As test_concurrent_uart_spi.py, which says how to read these tests; i2c.asm goes to thread 2 and to the words behind uart.asm (w12_i2c_beside.py). It uses no data memory.
On the RTL and its netlist: the scenarios w12_uart_and_i2c, w12_uart_while_i2c_hangs and w12_i2c_while_uart_gets_garbage. Here, in the model, more rates, random stretching and more kinds of stall.
"""
from __future__ import annotations

import functools
import json
import random

import pytest

import w12_i2c_beside
from factory.testing import candidate_root
from test_concurrent_uart_spi import FAULTS, HALTED, UART, garbage, same, uart_input
from w12_beside import build
from w12_judge import accept, change

I2C = ("uio[2]", "uio[3]")  # SCL, SDA
FREE = [f"uo_out[{i}]" for i in (0, 1, 2, 3, 6, 7)] + [f"uio[{i}]" for i in (0, 1, 4, 5, 6, 7)]
CYCLES = 30_000
LIMIT = 30_000  # of i2c.asm: so long it waits for SCL


def _assembler(program):
    return next(p for p in (program.folder.parent / "build").rglob("modus-asm") if p.is_file())


@pytest.fixture(scope="session")
def pair(programs, tmp_path_factory):
    """pair(stall): both programs as one image from address 0, with one certificate for all threads."""
    uart, i2c = programs("uart"), programs("i2c")

    @functools.cache
    def get(stall: str = ""):
        folder = tmp_path_factory.mktemp("beside")
        text, certificate = build(_assembler(i2c), w12_i2c_beside.placed((i2c.folder / "programs/i2c.asm").read_text(), len(uart.words), stall), folder, "i2c")
        certificate = json.loads(certificate)
        assert certificate["base"] == len(uart.words), f"i2c.asm must start behind the {len(uart.words)} words of uart.asm, not at {certificate['base']}"
        both = {"base": 0, "words": len(uart.words) + certificate["words"], "threads": uart.certificate["threads"] + certificate["threads"]}
        return type(uart)(folder, "".join(f"{w:04x}\n" for w in uart.words) + text, both)

    return get


def i2c_input(seed: str, khz: int, until: int, stretch: bool = True) -> tuple[list[str], dict[int, int], dict, list[int]]:
    """Transfers of up to four words with a target that stretches at random: writes, reads, and writes with a repeated START and a read.
    Returns (host actions, levels of uio, the check of the oracle, the words that must be in RX)."""
    rng = random.Random(f"i2c {seed}")
    low, high = (90, 60) if khz == 400 else (300, 300)
    host, uio, transactions, idle, words, free, seen = [], {}, [], [], [], 0, 1202  # a slot of thread 2: 2 more than a multiple of 4
    while True:
        pins, got = {}, []
        address, byte = rng.randrange(128), lambda: rng.randrange(256)
        # (byte, read by the controller, acknowledged, flags [11:9] of the word)
        items = {"write": [(address << 1, 0, 1, 0x800), (byte(), 0, 1, 0x800), (byte(), 0, 1, 0x800), (byte(), 0, 1, 0xC00)], "read": [(address << 1 | 1, 0, 1, 0x800), (byte(), 1, 1, 0), (byte(), 1, 0, 0x400)],
                 "both": [(address << 1, 0, 1, 0x800), (byte(), 0, 1, 0xA00), (address << 1 | 1, 0, 1, 0x800), (byte(), 1, 0, 0x400)]}[kind := rng.choice(["write", "read", "both"])]  # fmt: skip
        asked = [f"{seen + 2 * i} tx 2 {flags | (0x1FE | (not ack) if reads else b << 1 | 1):04x}" for i, (b, reads, ack, flags) in enumerate(items)]
        start = seen + 12
        fall = start + high
        for b, reads, ack, flags in items:
            nine = b << 1 | (not ack)
            for i in range(8, -1, -1):
                sda = nine >> i & 1 if (reads if i else not reads) else 1
                hold = low + rng.randrange(1, 400) if stretch and not rng.randrange(4) else 0
                pins[fall + 2] = 0xFF & ~(8 * (not sda)) & ~(4 * bool(hold))
                if hold:
                    pins[fall + 2 + hold] = 0xFF & ~(8 * (not sda))
                fall += (2 + hold if hold else low) + high
            pins[fall + 2] = 0xFF
            got.append(nine)
            fall += low + 2 * high if flags & 0x200 else 0
        if fall + low + high + 100 > until:
            break  # this transfer would not end in time
        idle.append(start - free)
        free = fall + low + high
        uio |= pins
        words += got
        host += asked + [f"{free + 40 + 2 * i} rx 2" for i in range(len(items))]
        seen = (free + rng.randrange(300, 900)) // 4 * 4 + 2
        data = [b for b, *_ in items]
        if kind == "both":
            transactions += [{"address": address, "rw": "write", "data": data[1:2], "acks": [True] * 2, "end": "restart"}, {"address": address, "rw": "read", "data": data[3:], "acks": [True, False], "end": "stop"}]
        else:
            transactions.append({"address": address, "rw": kind, "data": data[1:], "acks": [bool(ack) for _, _, ack, _ in items], "end": "stop"})
    exact = {"low_cycles": low, "high_cycles": high, "data_offset_cycles": 50, "idle_cycles": idle}
    config = {"clock_hz": 60_000_000, "speed": "fast" if khz == 400 else "standard", "exact": exact}
    return host, uio, {"protocol": "i2c", "pins": {"scl": "uio[2]", "sda": "uio[3]"}, "config": config, "expect": {"transactions": transactions}}, words


def run(program, bit: int, khz: int, ui: dict[int, int], uio: dict[int, int], host: list[str], threads=(0, 1, 2), cycles: int = CYCLES):
    """Returns (levels by pin, words read from RX of thread 2, STAT of threads 0 to 2)."""
    uart, i2c = change("uart", bit), change("i2c", khz)
    of_i2c = {p["address"] for t in program.certificate["threads"] if t["thread"] == 2 for p in t["patches"]}
    assert not of_i2c & {p["address"] for t in program.certificate["threads"] if t["thread"] != 2 for p in t["patches"]}
    values = {p["value"] for t in program.certificate["threads"] if t["thread"] == 2 for p in t["patches"]}
    assert not values & {p["value"] for t in program.certificate["threads"] if t["thread"] != 2 for p in t["patches"] if p["low"] < p["high"]}, "a rate of one program would change the other"
    new = lambda value: i2c(value) if value in values else uart(value)  # noqa: E731
    entry = {t: program.entries(t)[0] for t in threads}
    levels, reads = program.run(new, entry, [*host, *(f"{cycles - 20 + 2 * t} stat {t}" for t in range(3))], ui, uio, cycles)
    return levels, reads[:-3], reads[-3:]


@pytest.mark.parametrize("bit, khz", [(521, 400), (60, 400), (87, 400), (61, 400), (260, 100), (60, 100)])
def test_both_at_once(pair, bit, khz):
    """Both programs work all the time, and the oracle knows the one legal cycle of each edge. Bugs: any influence of one on the other."""
    cycles = CYCLES if khz == 400 else 2 * CYCLES
    seed = f"both {bit} {khz}"
    ui, data, idle = uart_input(seed, bit, cycles - 200)
    host, uio, bus, words = i2c_input(seed, khz, cycles - 200)
    levels, reads, stats = run(pair(), bit, khz, ui, uio, host, cycles=cycles)
    echo = {"protocol": "uart", "pins": {"data": "uo_out[4]"}, "config": {"cycles_per_bit": bit, "idle_cycles": idle}, "expect": {"bytes": data}}
    accept(levels, echo, FREE, f"UART at {bit} cycles per bit beside I2C")
    accept(levels, bus, FREE, f"I2C at {khz} kHz beside UART")
    assert len(bus["expect"]["transactions"]) > 1 and reads == words, f"RX: expected {words}, got {reads}"
    assert not any(s & (FAULTS | HALTED) for s in stats), f"expected three running threads without LATE, ILL or PIN, STAT is {[f'{s:04x}' for s in stats]}"


@pytest.mark.parametrize("how", ["nothing", "works", "no target", "SCL stuck at 0", *w12_i2c_beside.STALLS])
def test_uart_does_not_notice_i2c(pair, how):
    """Thread 2 works, is refused, waits for SCL and gives up, pauses, spins, halts or hammers the data memory. uo[4] is the same in every cycle as with thread 2 stopped."""
    stuck = how == "SCL stuck at 0"
    cycles = CYCLES + LIMIT if stuck else CYCLES
    ui, data, _ = uart_input("isolation", 60, cycles - 200)
    host, uio, *_ = i2c_input("isolation", 400, CYCLES - 200)
    alone, *_ = run(pair(), 60, 400, ui, {}, [], threads=(0, 1), cycles=cycles)
    once = [a for a in host if " tx " in a][:1]
    if how == "nothing":
        host = []
    elif how != "works":  # one word, or all of them if thread 2 goes on
        uio, host = {1202 + 12 + 60 + 4 * 150 + 2: 0xFB} if stuck else {}, [a for a in host if " tx " in a] if how in ("no target", "pause") else once
    program = pair(w12_i2c_beside.STALLS.get(how, ""))
    beside, _, stats = run(program, 60, 400, ui, uio, host, cycles=cycles)
    assert len(data) > 20
    same(f"thread 2: {how}", UART, alone, beside)
    assert not any(s & FAULTS for s in stats[:2]), f"thread 2: {how}; STAT of threads 0 and 1 is {[f'{s:04x}' for s in stats[:2]]}"
    if stuck:
        gives_up = 1202 + 12 + 60 + 4 * 150 + 90 + LIMIT
        assert stats[2] & HALTED and gives_up + 20_000 < cycles, "thread 2 did not give up, or too late to see what the UART does after that"
    if how in ("spin", "halt", "memory"):  # START, then nothing: SCL is held at 0
        assert beside["uio[2]"][-1] == 0 and sum(a != b for a, b in zip(beside["uio[2]"][1200:], beside["uio[2]"][1201:])) == 1, "thread 2 did not stall in the middle of a transfer"
    if stuck or how in w12_i2c_beside.STALLS or how == "no target":
        hung, *_ = run(program, 60, 400, {}, uio, host, threads=(2,), cycles=cycles)
        same(f"UART beside thread 2: {how}", I2C, hung, beside, moves=False)


@pytest.mark.parametrize("khz", [400, 100])
@pytest.mark.parametrize("how", ["quiet line", "good frames", "garbage", "line stuck at 0"])
def test_i2c_does_not_notice_uart(pair, how, khz):
    """The other way round. The host starts thread 2 alone, or with the UART in threads 0 and 1, whose input is as `how` says. Bug: a busy or confused receiver delays SCL."""
    cycles = CYCLES if khz == 400 else 2 * CYCLES
    host, uio, bus, words = i2c_input(f"isolation {khz}", khz, cycles - 200)
    ui = {"quiet line": {}, "good frames": uart_input("isolation", 60, cycles - 200)[0], "garbage": garbage(str(khz), cycles), "line stuck at 0": {1000: 0xF7}}[how]
    alone, *_ = run(pair(), 60, khz, {}, uio, host, threads=(2,), cycles=cycles)
    beside, reads, stats = run(pair(), 60, khz, ui, uio, host, cycles=cycles)
    same(f"UART: {how}", I2C, alone, beside)
    accept(beside, bus, FREE, f"I2C at {khz} kHz, UART: {how}")
    assert reads == words, f"UART: {how}; RX: expected {words}, got {reads}"
    assert not stats[2] & (FAULTS | HALTED), f"UART: {how}; STAT2 is {stats[2]:04x}"


def test_both_fit(programs, pair):
    """Program words, threads and output pins do not overlap, i2c.asm has no LD or ST, and the move cost no cycle: each timed instruction has as many to spare as before."""
    uart, i2c, both = programs("uart").certificate, programs("i2c").certificate, pair().certificate
    beside = [t for t in both["threads"] if t["thread"] == 2]
    assert both["words"] == uart["words"] + i2c["words"] <= 256, f"{both['words']} words do not fit"
    assert {t["thread"] for t in uart["threads"]} == {0, 1} and len(beside) == len(i2c["threads"]) == 1
    assert not {p for t in uart["threads"] for p in t["pins"]} & {p for t in beside for p in t["pins"]}
    assert [[e["spare_cycles"] for e in t["events"]] for t in beside] == [[e["spare_cycles"] for e in t["events"]] for t in i2c["threads"]]


def test_a_collision_would_be_seen(pair):
    """A thread 2 that writes into the words of uart.asm in the data memory. The UART must change, or the tests above could not see a collision."""
    ui, *_ = uart_input("isolation", 60, CYCLES - 200)
    alone, *_ = run(pair(), 60, 400, ui, {}, [], threads=(0, 1))
    beside, *_ = run(pair(w12_i2c_beside.WRONG), 60, 400, ui, {}, ["1202 tx 2 0941"])
    assert alone["uo_out[4]"] != beside["uo_out[4]"]


def test_files_of_the_scenarios(programs, tmp_path):
    """Bug: programs/i2c.asm changed, and the scenarios still load what the old one gave."""
    i2c, base = programs("i2c"), programs("uart").certificate["words"]
    made = build(_assembler(i2c), w12_i2c_beside.placed((i2c.folder / "programs/i2c.asm").read_text(), base), tmp_path, w12_i2c_beside.NAME)
    for suffix, content in zip((".hex", ".cert.json"), made):
        assert (candidate_root() / "test/scenarios" / (w12_i2c_beside.NAME + suffix)).read_text() == content, f"run test/programs/w12_i2c_beside.py: {w12_i2c_beside.NAME}{suffix} is old"
