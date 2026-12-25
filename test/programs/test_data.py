"""W12: the programs on random data, in the model. The oracle judges the pins with tolerance 0; the times are those of test/programs/README.md.

Bugs that these find and the scenarios may not: a program that knows the bytes of the scenarios; one that works in some phases of its slots only; data that depends on the bits before.
"""
from __future__ import annotations

import random

import pytest

from w12_judge import accept, change

UO = [f"uo_out[{i}]" for i in (0, 1, 2, 3, 6, 7)]
UIO = [f"uio[{i}]" for i in range(8)]
FAULTS = 0x13  # LATE, ILL and PIN in STAT, architecture.md section 7
HALTED = 0x20


@pytest.mark.parametrize("seed", range(8))
def test_uart_echo(programs, seed):
    """Random bytes, start phases and pauses (none, or at least 2 bit times), at 521, 60 and other cycles per bit. In the pauses: pulses shorter than half a bit, and frames
    with stop bit 0, which are dropped (isa.md section 8.1). Bugs: no second look at the start bit, or none at the stop bit; a rate that works only for the scenarios."""
    rng = random.Random(f"uart {seed}")
    program, bit = programs("uart"), {0: 521, 1: 60, 2: 60, 3: 61}.get(seed) or rng.randrange(62, 300)
    data = [rng.randrange(256) for _ in range(5 if seed == 0 else 14)]
    at, free, ui, idle, events = 1000 + seed, 0, {}, [], []

    def frame(begin: int, value: int, stop: int) -> None:
        for k, level in enumerate([0, *(value >> i & 1 for i in range(8)), stop, 1]):
            ui[begin + k * bit] = 0xFF if level else 0xF7

    for byte in data:
        frame(at, byte, 1)
        echo = max(free, at + 12 * bit)
        idle.append(echo - free)
        free = echo + 10 * bit
        at += 10 * bit
        event = rng.choice(["none", "none", "pause", "pulse", "framing error"])
        if event != "none":
            at += rng.randrange(2 * bit, 6 * bit)
        if event == "pulse":
            ui[at], ui[at + rng.randrange(4, bit // 2 - 4)] = 0xF7, 0xFF
            at += rng.randrange(bit + 1, 3 * bit)  # section 8.1: a frame may begin one bit time after the beginning of the pulse
        elif event == "framing error":
            frame(at, rng.randrange(256), 0)
            at += 10 * bit + rng.randrange(bit, 3 * bit)
        events.append(event)
    threads = sorted({t["thread"] for t in program.certificate["threads"]})
    cycles = free + 15 * bit
    levels, stats = program.run(
        change("uart", bit), {t: program.entries(t)[-1] for t in threads},
        [f"{cycles - 20 + 2 * i} stat {t}" for i, t in enumerate(threads)], ui, {}, cycles)  # fmt: skip
    check = {"protocol": "uart", "pins": {"data": "uo_out[4]"}, "config": {"cycles_per_bit": bit, "idle_cycles": idle}, "expect": {"bytes": data}}
    accept(levels, check, UO + UIO, f"uart.asm, seed {seed}, {bit} cycles per bit, received {[f'{b:02X}' for b in data]}, after them {events}")
    assert not any(s & FAULTS for s in stats), f"seed {seed}: expected no LATE, ILL or PIN, STAT of threads {threads} is {[f'{s:04x}' for s in stats]}"


@pytest.mark.parametrize("half", [15, 8, 11])
@pytest.mark.parametrize("mode", range(4))
def test_spi_echo(programs, mode, half):
    """Four random transfers in each mode at each rate: 1, 2, 3 and 4 words, in random order. Half periods 15 and 8 with three words in all modes are the eight settings of V12
    (architecture.md section 10.2); 4 words is all that `TX` holds, and the rate 11 is in no scenario.
    Bugs: a frame that is kept in one or two 16-bit registers, a length that is fixed, words of an earlier transfer that come again."""
    rng = random.Random(f"spi {mode} {half}")
    program, entries = programs("spi"), programs("spi").entries(0)
    assert len(entries) == 4, f"expected 4 entries of thread 0, got {entries}"
    seen, frames, idle, host, uio, free = 1200, [], [], [], {}, 0
    for count in rng.sample([1, 2, 3, 4], 4):
        sent, first, second = ([rng.randrange(256) for _ in range(count)] for _ in range(3))
        apart = rng.choice([2, 256])  # at once, or as fast as the host link can (architecture.md section 7: 16 bits of 16 cycles)
        host += [f"{seen + apart * i} tx 0 {word:04x}" for i, word in enumerate(sent)]
        fall = seen + 1000
        for mosi, miso in ((sent, first), (first, second)):
            idle.append(fall - free)
            for j, bit in enumerate(b >> i & 1 for b in miso for i in range(7, -1, -1)):
                shift = fall + (2 * j + mode % 2) * half  # the edge that shifts; for the first bit in modes 0 and 2, CS
                uio[shift + 2] = 0xFF if bit else 0xFB
            frames.append({"mosi": mosi, "miso": miso})
            free = fall + (16 * count + 1) * half
            uio[free + 2] = 0xFF
            fall = free + 200
        seen = (free + rng.randrange(400, 900)) // 4 * 4
    cycles = free + 1800
    levels, stat = program.run(
        change("spi", half), {0: entries[mode]}, [*host, f"{cycles - 10} stat 0"], {}, uio, cycles)  # fmt: skip
    config = {"mode": mode, "half_period_cycles": half, "min_setup_cycles": half - 2, "min_hold_cycles": half, "idle_cycles": idle, "lead_cycles": half, "lag_cycles": half}
    if mode % 2 == 0:
        config["first_data_cycles"] = 0
    pins = {"cs": "uio[0]", "mosi": "uio[1]", "miso": "uio[2]", "sck": "uio[3]"}
    check = {"protocol": "spi", "pins": pins, "config": config, "expect": {"frames": frames}, "settle_cycles": 1100}
    what = f"spi.asm, mode {mode}, H = {half}, frames (MOSI, MISO): {[(f['mosi'], f['miso']) for f in frames]}"
    accept(levels, check, [*UO, "uo_out[4]", *UIO[4:]], what)
    assert not stat[0] & FAULTS, f"{what}: expected no LATE, ILL or PIN, STAT is {stat[0]:04x}"


@pytest.mark.parametrize("seed", range(8))
def test_i2c_transfer(programs, seed):
    """Even seeds: a write of random bytes, a repeated START and a read. Odd seeds: a write of which the target refuses a random byte; the program sends STOP and drops the
    other words (isa.md section 8.4). Then a second write. All with random stretching; seed 0 runs at 100 kHz.
    Bugs: no look at the acknowledge, words that are not dropped or too many that are, data that comes back wrong, an acknowledge to the last byte of a read."""
    rng = random.Random(f"i2c {seed}")
    program = programs("i2c")
    low, high, offset = (300, 300, 50) if seed == 0 else (90, 60, 50)
    address = rng.randrange(128)
    host, uio, expected, transactions, idle = [], {}, [], [], []
    target = {"sda": 1, "scl": 1}

    def some(least: int) -> list[int]:
        return [rng.randrange(256) for _ in range(rng.randrange(least, 4))]

    def outside(cycle: int, **levels: int) -> None:
        target.update(levels)
        uio[cycle] = 0xFF & ~((1 - target["scl"]) << 2) & ~((1 - target["sda"]) << 3)

    def transfer(seen: int, items: list[tuple[int, bool, bool, int]], refused: int | None = None) -> int:
        """The words of the host, first in TX in cycle `seen`, and what the target does. An item: byte, acknowledged, read, flags [11:9]. Returns the cycle of STOP."""
        fall = seen + 12 + high
        for n, (byte, ack, reads, flags) in enumerate(items):
            nine = byte << 1 | (not ack)
            word = flags | (0x1FE | (not ack) if reads else byte << 1 | 1)
            host.append((seen + 2 * n if n < 4 else fall - (low + high) * 18, f"tx 0 {word:04x}"))  # two bytes ahead: TX is never empty or full
            if refused is not None and n > refused:
                continue
            for i in range(8, -1, -1):
                stretch = rng.choice([0, 0, 0, low + rng.randrange(1, 400)])
                outside(fall + 2, sda=nine >> i & 1 if (reads if i else not reads) else 1, scl=0 if stretch else 1)
                rise = fall + low
                if stretch:
                    rise = fall + 2 + stretch
                    outside(rise, scl=1)
                fall = rise + high
            outside(fall + 2, sda=1)
            host.append((fall + 41, "rx 0"))
            expected.append(nine)
            if flags & 0x200:
                fall += low + high + high  # SCL is released, then START, then SCL falls
        return fall + low + high

    def write(data: list[int], refused: int | None, end: int) -> list[tuple[int, bool, bool, int]]:
        done = data if refused is None else data[:refused]  # without the address
        acks = [n != refused for n in range(len(done) + 1)]
        transactions.append({"address": address, "rw": "write", "data": done, "acks": acks, "end": "restart" if end == 0x200 else "stop"})
        return [(b, n != refused, False, 0x800 | (end if n == len(data) else 0)) for n, b in enumerate([address << 1, *data])]

    idle.append(1212)
    if seed % 2:
        data = some(1)
        refused = rng.randrange(len(data) + 1)
        stop = transfer(1200, write(data, refused, 0x400), refused)
    else:
        refused, items, data = None, write(some(1), None, 0x200), some(1)
        items += [(address << 1 | 1, True, False, 0x800), *((b, i < len(data) - 1, True, 0 if i < len(data) - 1 else 0x400) for i, b in enumerate(data))]
        transactions.append({"address": address, "rw": "read", "data": data, "acks": [True] + [i < len(data) - 1 for i in range(len(data))], "end": "stop"})
        stop = transfer(1200, items)
    seen = (stop + 1500 + rng.randrange(400)) // 4 * 4
    idle.append(seen + 12 - stop)
    cycles = transfer(seen, write(some(1), None, 0x400)) + 1500
    host.append((cycles - 10, "stat 0"))
    ordered = sorted(host)
    for i in range(1, len(ordered)):  # two actions are at least 2 cycles apart
        ordered[i] = (max(ordered[i][0], ordered[i - 1][0] + 2), ordered[i][1])
    levels, reads = program.run(change("i2c", 100 if seed == 0 else 400), {0: program.entries(0)[-1]}, [f"{k} {action}" for k, action in ordered], {}, uio, cycles)
    exact = {"low_cycles": low, "high_cycles": high, "data_offset_cycles": offset, "idle_cycles": idle}
    config = {"clock_hz": 60_000_000, "speed": "standard" if seed == 0 else "fast", "exact": exact}
    check = {"protocol": "i2c", "pins": {"scl": "uio[2]", "sda": "uio[3]"}, "config": config, "expect": {"transactions": transactions}}
    what = f"i2c.asm, seed {seed}, word refused: {refused}, {transactions}"
    accept(levels, check, [*UO, "uo_out[4]", *UIO[:2], *UIO[4:]], what)
    assert reads[:-1] == expected, f"{what}\nRX: expected {[f'{w:03x}' for w in expected]}, got {[f'{w:04x}' for w in reads[:-1]]}"
    assert reads[-1] == 0x40, f"{what}\nSTAT0: expected 0040 (runs, no fault, FIFOs empty), got {reads[-1]:04x}"


def _two_writes(second: int | None, stuck: int | None = None) -> tuple[list[str], dict[int, int], int]:
    """All four words of two writes to 0x50 are in TX from cycle 1200 on. The target acknowledges both bytes of the first, and of the second if its START is known.
    With `stuck`, the target pulls SCL low for ever from that bit on (counted from 0). Returns (host, uio, cycle of the first STOP)."""
    host = [f"{1200 + 2 * i} tx 0 {w:04x}" for i, w in enumerate((0x941, 0xC25, 0x941, 0xD4B))]
    uio, stop = {}, 0
    for start in (1212, second):
        if start is None:
            continue
        fall = start + 60
        for bit in range(18):
            uio[fall + 2] = 0xF7 if bit % 9 == 8 else 0xFF
            if start == 1212 and bit == stuck:
                uio[fall + 2] = 0xFB
                return host, uio, fall
            fall += 150
        uio[fall + 2] = 0xFF
        stop = stop or fall + 150
    return host, uio, stop


def test_i2c_bus_is_free_between_two_transfers(programs):
    """The words of the next transfer are in TX before the first one ends. Between STOP and START the bus must be free for 1.3 us (fast mode), 78 cycles at 60 MHz.
    How long it takes beyond that is the choice of the program, up to 300 cycles. Bug: the program sends START as soon as it can."""
    program = programs("i2c")
    entry = {0: program.entries(0)[-1]}
    host, uio, stop = _two_writes(None)
    levels, _ = program.run(change("i2c", 400), entry, host, {}, uio, stop + 400)
    scl, sda = levels["uio[2]"][1:], levels["uio[3]"][1:]  # without the cycle of reset in front
    assert sda[stop - 1 : stop + 1] == [0, 1] and scl[stop], f"expected STOP in cycle {stop}"
    start = next((c for c in range(stop + 1, stop + 400) if sda[c - 1] and not sda[c] and scl[c]), None)
    assert start is not None, f"no START within 400 cycles after the STOP in {stop}, with two words in TX"
    assert 78 <= start - stop <= 300, f"expected START 78 to 300 cycles after the STOP in {stop}, got {start - stop}"
    host, uio, _ = _two_writes(start)
    cycles = start + 60 + 18 * 150 + 150 + 1000
    levels, stat = program.run(change("i2c", 400), entry, [*host, f"{cycles - 10} stat 0"], {}, uio, cycles)
    exact = {"low_cycles": 90, "high_cycles": 60, "data_offset_cycles": 50, "idle_cycles": [1212, start - stop]}
    config = {"clock_hz": 60_000_000, "speed": "fast", "exact": exact}
    transactions = [{"address": 0x50, "rw": "write", "data": [byte], "acks": [True, True], "end": "stop"} for byte in (0x12, 0xA5)]
    check = {"protocol": "i2c", "pins": {"scl": "uio[2]", "sda": "uio[3]"}, "config": config, "expect": {"transactions": transactions}}
    accept(levels, check, [*UO, "uo_out[4]", *UIO[:2], *UIO[4:]], "i2c.asm, two writes without a pause of the host")
    assert not stat[0] & FAULTS, f"expected no LATE, ILL or PIN, STAT is {stat[0]:04x}"


def test_i2c_gives_up_when_scl_stays_low(programs):
    """isa.md section 8.4: a target may stretch for 30,000 cycles; then the thread halts, without a fault, and leaves SCL alone. Bug: a WAIT without a limit hangs for ever."""
    program = programs("i2c")
    host, uio, fall = _two_writes(None, stuck=3)
    limit = fall + 90 + 30_000
    host += [f"{limit - 200} stat 0", f"{limit + 200} stat 0"]
    levels, (before, after) = program.run(change("i2c", 400), {0: program.entries(0)[-1]}, host, {}, uio, limit + 400)
    assert not before & HALTED, f"expected thread 0 to wait until cycle {limit}, STAT is {before:04x} 200 cycles earlier"
    assert after & HALTED and not after & FAULTS, f"expected thread 0 halted without LATE, ILL or PIN, STAT is {after:04x} 200 cycles after the limit"
    assert not any(levels["uio_oe[2]"][-300:]), "expected SCL released"
