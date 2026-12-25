"""Programs through the pins. Done when: "A program loads through pins and runs; a second program, loaded later without a reset, runs as well."

Expected pin changes are worked out from isa.md ("ISA") sections 4.2 and 5.1 and from ARCH (spec/architecture.md) section 7, "Exact times":
the first slot of a thread is its first one in or after n + 7, where n is the cycle of the 16th rising edge of the word for RUN."""
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "model")]
from test_host import THREADS, Script, expect  # noqa: E402
from w2_bench import CFG, HALT, NOP, OUT, SET, first_slot, jmp, map_in, map_out, op, shifter  # noqa: E402
from w7_rtl import DDATA, DPTR, ENTRY, HERR, PDATA, PPTR, RUN, RX, STAT, TX, play  # noqa: E402


def toggler(base: int, pin: str, period: int) -> list[int]:
    """CFG, LDI A, NOW 8, then SET t,+A for ever. With the first slot f: D = f + 8 + 8, and change k (from 1) is in f + 16 + k * period (ISA 4.2)."""
    return [map_out(0, pin), op("LDI", d=5, i=period), op("NOW", n=8), SET("t---", "A"), jmp("AL", base + 3)]


def toggles(thread: int, period: int, started: int, stopped: int | None, end: int) -> list[tuple[int, str]]:
    """The changes of a uo pin of a toggler, from the edges n of the RUN words. A stop: the pin may still change in n + 4 and is at rest, 1, from n + 5 on."""
    f, level, found = first_slot(thread, started + 7), 1, []
    for c in range(f + 16 + period, end if stopped is None else stopped + 5, period):
        level ^= 1
        found.append((c, str(level)))
    return found if stopped is None or level else [*found, (stopped + 5, "1")]


def same_changes(run, pin: str, expected: list[tuple[int, str]]) -> None:
    actual = run.changes(pin)
    for i in range(max(len(actual), len(expected))):
        a, e = (x[i] if i < len(x) else None for x in (actual, expected))
        assert a == e, f"{pin}, change {i} as (cycle, level): expected {e}, got {a}; before it: {expected[max(0, i - 2):i]}"


def loopback(base: int, pin: str) -> list[int]:
    """Each word from TX goes out on a uio pin, bit by bit every 16 cycles, is read back from the same pin (ISA 4.3: the snapshot of cycle D' is visible one
    instruction later) and is in RX after its 16th bit."""
    a = base
    return [map_out(0, pin), map_in(0, pin), CFG("OSR", shifter(16, auto=True)), CFG("ISR", shifter(16, auto=True)), op("LDI", d=5, i=16),
            jmp("TXE", a + 5), op("NOW", n=8), OUT("d---", "A"), NOP, op("IN", l=0), jmp("OSN", a + 7), jmp("AL", a + 5)]


def test_second_program_without_reset(tmp_path):
    """The sentence of "done when". Two programs one after the other at the same addresses, by the steps of ARCH "Loading a program", each with data from and to the host.
    Bugs: a loader that works once after reset; a start that uses the old ENTRY, the old program or old thread state; TX emptied by the start; pins that stay claimed."""
    s = Script()
    first, second = toggler(0x10, "uo2", 40), loopback(0x10, "uio6")
    s.load(0x10, first)
    s.write(PPTR, 0x10)
    s.check(PDATA, *first)
    s.write(ENTRY + 1, 0x10)
    on = s.write(RUN, 2)[0]
    s.at += 500
    s.check(STAT + 1, 0x40)
    off = s.write(RUN, 0)[0]
    s.load(0x10, second)
    s.write(PPTR, 0x10)
    s.check(PDATA, *second)
    words = [0xBEEF, 0x0001, 0x8000, 0x5AA5]
    s.write(TX + 1, *words)  # ARCH "Starting and stopping": TX may be filled before
    s.check(STAT + 1, 4 << 7)
    s.write(RUN, 2)
    s.at += 4 * 16 * 18
    s.check(STAT + 1, 0x40 | 4 << 10, about="TX is empty, RX has four words")
    s.check(RX + 1, *words)
    s.write(TX + 1, 0x1234)
    s.at += 400
    s.check(RX + 1, 0x1234)
    s.check(STAT + 1, 0x40)
    s.check(HERR, 0)
    run = play(tmp_path, s)
    expect(run, s.wanted)
    same_changes(run, "uo2", toggles(1, 40, on, off, run.end))
    for pin in ("uo0", "uo1", "uo3", "uo4", "uo6", "uo7", "uio0", "uio1", "uio2", "uio3", "uio4", "uio5", "uio7"):
        same_changes(run, pin, [])


def test_start_and_stop_in_every_phase(tmp_path):
    """RUN from 0 to 1 and back, with its edge in each of the four phases, for all four threads at once. Also single bits. Bugs: a start one slot early or late in one phase; a stop
    that lets one more action through, or cuts one that is due in n + 4; bits of RUN that belong to the wrong thread; a restart that goes on where the thread was."""
    s = Script()
    periods = [20, 23, 26, 29]
    for t in THREADS:
        s.load(0x30 * t + 3, toggler(0x30 * t + 3, f"uo{t}", periods[t]))
        s.write(ENTRY + t, 0x30 * t + 3)
    spans: list[tuple[int, int, int]] = []  # mask, edge of the start, edge of the stop
    for i, mask in enumerate([15, 15, 15, 15, 1, 2, 4, 8]):
        n = s.at + 400
        s.aim(n - n % 4 + i % 4, 24)
        on = s.write(RUN, mask)[0]
        n = s.at + 600
        s.aim(n - n % 4 + (i * 3 + 1) % 4, 24)
        spans.append((mask, on, s.write(RUN, 0)[0]))
    assert {on % 4 for _, on, _ in spans} == {off % 4 for _, _, off in spans} == {0, 1, 2, 3}, "bad test: not every phase"
    run = play(tmp_path, s)
    for t in THREADS:
        same_changes(run, f"uo{t}", [c for mask, on, off in spans if mask >> t & 1 for c in toggles(t, periods[t], on, off, run.end)])


def test_second_program_beside_three(tmp_path):
    """V8 (ARCH section 10.2): a program is loaded, read back and started while three threads run, and their pins do not change by a cycle. Then one of the three is replaced.
    Bugs: a host access that takes the fetch cycle of a running thread; a write to RUN that restarts threads whose bit stays 1; a memory address from the wrong side."""
    s = Script()
    periods = [33, 27, 41, 21]
    base = [0x00, 0x20, 0x40, 0xC0]
    for t in (0, 1, 2):
        s.load(base[t], toggler(base[t], f"uo{t}", periods[t]))
        s.write(ENTRY + t, base[t])
    on = s.write(RUN, 0b0111)[0]
    fourth = toggler(base[3], "uo7", periods[3])
    s.load(base[3], fourth)
    s.write(PPTR, base[3])
    s.check(PDATA, *fourth)
    s.write(ENTRY + 3, base[3])
    joined = s.write(RUN, 0b1111)[0]
    s.at += 300
    off = s.write(RUN, 0b1101)[0]
    s.load(base[1], toggler(base[1], "uo6", 25))
    again = s.write(RUN, 0b1111)[0]
    s.at += 500
    s.check(HERR, 0)
    for t in THREADS:
        s.check(STAT + t, 0x40, about="running, no fault")
    run = play(tmp_path, s)
    expect(run, s.wanted)
    same_changes(run, "uo0", toggles(0, periods[0], on, None, run.end))
    same_changes(run, "uo1", toggles(1, periods[1], on, off, run.end))
    same_changes(run, "uo2", toggles(2, periods[2], on, None, run.end))
    same_changes(run, "uo7", toggles(3, periods[3], joined, None, run.end))
    same_changes(run, "uo6", toggles(1, 25, again, None, run.end))


def test_program_memory_refused(tmp_path):
    """Four running threads: refused, HERR[0], a read gives 0, the pointer stays, the memory too. With one of them halted: done. Bugs: a refusal that writes anyway or moves PPTR; a
    request that stays and is done later; a halted thread taken for a running one; HERR[0] without a refusal."""
    s = Script()
    for t in THREADS:
        s.load(0x20 * t, toggler(0x20 * t, f"uo{t}", 24))
        s.write(ENTRY + t, 0x20 * t)
    s.load(0xF0, [HALT, 0x1111, 0x2222])
    s.write(RUN, 15)
    s.write(PPTR, 0xF1)
    s.write(PDATA, 0xDEAD)
    s.check(HERR, 1)
    s.write(HERR, 1)
    s.check(PPTR, 0xF1, about="a refused access does not move the pointer")
    s.check(PDATA, 0, 0, about="refused")
    s.check(HERR, 1)
    s.check(PPTR, 0xF1)
    s.write(HERR, 1)
    s.write(RUN, 0b1011)
    s.check(PDATA, 0x1111, about="the word before the refused write")
    s.write(ENTRY + 2, 0xF0)
    s.write(RUN, 15)
    s.check(STAT + 2, 0x60, about="halted")
    s.write(PDATA, 0xCAFE)
    s.check(HERR, 0, about="all RUN bits are 1, but thread 2 is halted")
    s.write(PPTR, 0xF1)
    s.check(PDATA, 0x1111, 0xCAFE)
    s.check(HERR, 0)
    run = play(tmp_path, s)
    expect(run, s.wanted)
    assert run.pmem[0xF1:0xF3] == ["1111", "cafe"], f"program memory from f1: expected 1111 cafe, got {run.pmem[0xF1:0xF3]}"


@pytest.mark.parametrize("write", [True, False])
def test_data_memory_limit(tmp_path, write):
    """All slots of all threads are LD or ST, except four cycles in a row every 164. The request is made for four exact places: the last free cycle is n + 4 or n + 3, the first
    free one n + 35 or n + 36. Each case has an address of its own, 40 to 43, with a word of its own before. Bugs: 31 or 33 cycles instead of 32; a refusal that moves DPTR,
    writes, or returns the word; a write that is lost although it was not refused; a host access that takes the cycle of an LD or ST."""
    s = Script()
    s.write(DPTR, 0)
    s.write(DDATA, 0x0F0F, 0xF0F0)
    memory = {0x40 + i: 0x3331 + 0x1111 * i for i in range(5)}  # 44 is the address behind the last case
    s.write(DPTR, 0x40)
    s.write(DDATA, *memory.values())
    ld, st = op("LD", d=1, s=0, o=0), op("ST", d=2, s=0, o=1)  # r0 = r2 = 0
    s.load(0, [ld, st] * 20 + [jmp("AL", 0)])
    s.write(DPTR, 0x40)
    n = s.write(RUN, 15)[0]
    first = n + 7  # the first slots of the four threads are n + 7 to n + 10 (each thread has one of these cycles)
    edge = 24 if write else 9
    for i, (name, offset) in enumerate((("free in n + 4", 3 - 4), ("last free one was n + 3", 4 - 4), ("free from n + 35", -35), ("free from n + 36", -36))):
        address, done = 0x40 + i, i in (0, 2)
        gap = s.at + 500 - (first + 160)
        free = first + 160 + 164 * (gap // 164 + 1)  # first of the four free cycles
        s.aim(free + offset, edge)
        if write:
            s.write(DDATA, 0x5550 + i)
            if done:
                memory[address] = 0x5550 + i
        else:
            s.check(DDATA, memory[address] if done else 0, about=name)
        s.check(HERR, 0 if done else 1, about=name)
        s.check(DPTR, address + done, about=name)
        s.write(HERR, 1)
        s.write(DPTR, address + 1)
    s.write(RUN, 0)
    s.write(DPTR, 0x40)
    s.check(DDATA, *memory.values(), about="40 to 44: a word that was written, or the one from before if the write was refused")
    s.write(DPTR, 0)
    s.check(DDATA, 0x0F0F, 0, about="written by the host; by ST")
    run = play(tmp_path, s)
    expect(run, s.wanted)
    for a, word in memory.items():
        assert run.dmem[a] == f"{word:04x}", f"data memory, address {a:02x}: expected {word:04x}, got {run.dmem[a]}"


def test_whole_memories(tmp_path):
    """All 256 words of both memories, in one frame each that begins in the middle and wraps. Bugs: an address bit that is stuck or crossed; the two memories mixed up; a pointer
    that stops at 255; the first word written twice; a bit mask of the macro that is not all 1. What the frame leaves in the SRAMs is read from them directly."""
    word = lambda memory, a: (a * 0x0101 ^ (0x3C5A if memory else 0xC3A5)) + a * a * 16 & 0xFFFF  # noqa: E731
    s = Script()
    s.write(PPTR, 0xA7)
    s.write(PDATA, *(word(0, (0xA7 + i) % 256) for i in range(256)))
    s.check(PPTR, 0xA7, about="after 256 words")
    s.write(DPTR, 0x59)
    s.write(DDATA, *(word(1, (0x59 + i) % 256) for i in range(256)))
    s.check(DPTR, 0x59, about="after 256 words")
    for memory, pointer, data in ((0, PPTR, PDATA), (1, DPTR, DDATA)):
        s.write(pointer, 0xFE)
        s.check(data, *(word(memory, a) for a in (0xFE, 0xFF, 0x00, 0x01)))
    run = play(tmp_path, s)
    expect(run, s.wanted)
    for memory, actual in ((0, run.pmem), (1, run.dmem)):
        for a in range(256):
            assert actual[a] == f"{word(memory, a):04x}", f"{'data' if memory else 'program'} memory, address {a:02x}: expected {word(memory, a):04x}, got {actual[a]}"


def test_data_memory_shared_with_a_program(tmp_path):
    """The host and a thread see the same words. Bugs: a data memory that only one side reaches; LD or ST that uses the pointer of the host."""
    s = Script()
    s.write(DPTR, 0x1E)
    s.write(DDATA, 0x1200, 0x00FF)
    s.load(0, [op("LDI", d=1, i=0x1E), op("LD", d=2, s=1, o=0), op("LD", d=3, s=1, o=1), op("ADD", d=2, s=3), op("ST", d=2, s=1, o=2), HALT])
    s.write(RUN, 1)
    s.check(STAT, 0x60)
    s.check(DPTR, 0x20)
    s.check(DDATA, 0x12FF, about="1200 + 00ff, stored by the thread")
    run = play(tmp_path, s)
    expect(run, s.wanted)


def test_all_threads_with_the_host(tmp_path):
    """Four threads send and receive for the host at the same time. Bugs: queues of two threads crossed; `host_thread` of the wrong cycle; a word lost when both sides use a queue."""
    s = Script()
    for t in THREADS:
        s.load(0x40 * t, loopback(0x40 * t, f"uio{2 * t}"))
        s.write(ENTRY + t, 0x40 * t)
    s.write(RUN, 15)
    data = {t: [0x1357 * (t + 1) + 0x2222 * i & 0xFFFF for i in range(6)] for t in THREADS}
    for i in range(0, 6, 2):
        for t in THREADS:
            s.write(TX + t, *data[t][i : i + 2])
        s.at += 300
        for t in reversed(THREADS):
            s.check(RX + t, *data[t][i : i + 2], about=f"thread {t}")
    for t in THREADS:
        s.check(STAT + t, 0x40)
    s.check(HERR, 0)
    run = play(tmp_path, s)
    expect(run, s.wanted)


@pytest.mark.parametrize("phase", range(4))
def test_second_reset(tmp_path, phase):
    """Reset while threads run and in the middle of a frame (ARCH section 8). A scenario cannot show this. The memories are not cleared, everything else is. Bugs: a register of the link or
    a thread without reset; pins that do not go to rest; a frame that goes on after the reset; a reset synchroniser with one register or three."""
    s = Script()
    s.load(0, toggler(0, "uo1", 24))
    s.load(8, [map_out(0, "uio3"), op("NOW", n=8), SET("0---"), HALT])
    s.write(ENTRY + 1, 8)
    s.write(TX + 2, 0x7777)
    s.write(0x03, 0)
    s.write(RUN, 3)
    s.at += 100 + phase
    s.select()
    s.bits(ENTRY, 8)
    s.bits(0x3, 5)
    begin = s.at + 45
    s.at = begin + 1
    s.deselect()
    last = begin + 12
    zero = last + 3  # rst_n is 1 at the end of cycle last + 1 for the first time; cycle 0 is two later
    s.at = zero + 20
    for register, value in ((RUN, 0), (HERR, 0), (PPTR, 0), (DPTR, 0), *((ENTRY + t, 0) for t in THREADS), *((STAT + t, 0) for t in THREADS)):
        s.check(register, value, about="after the second reset")
    s.check(PDATA, *toggler(0, "uo1", 24), about="the SRAM is not cleared")
    on = s.write(RUN, 1)[0]
    s.at += 200
    run = play(tmp_path, s, resets=[(begin, last)])
    expect(run, s.wanted)
    assert run.pin("uio3", begin - 1) == "0", "bad test or a program that did not run: uio3 must be 0 before the second reset"
    for c in range(begin + 2, on):
        pins = run("uo", c), run("uio", c), run("oe", c)
        assert pins[0] | 32 == 255 and pins[1:] == (0, 0), f"cycle {c}, second reset in {begin}: expected uo, uio_out, uio_oe at rest (ff 00 00), got {pins[0]:02x} {pins[1]:02x} {pins[2]:02x}"
        if c < zero:
            assert pins[0] == 255, f"cycle {c}: HMISO: expected 1 in reset, got 0"
    # The slots count from the new cycle 0.
    f = zero + first_slot(0, on + 7 - zero)
    actual = run.changes("uo1", on)
    assert actual[:2] == [(f + 40, "0"), (f + 64, "1")], f"uo1 after the second reset: expected the first changes in {f + 40} and {f + 64}, got {actual[:2]}"
