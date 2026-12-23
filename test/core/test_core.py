"""What test_directed.py does not show of modus_core: the example of the specification, a reset in the middle of a run, and dense
programs on three simulations of the same source. w5_rtl.run also judges the ports in every cycle and compares with the model."""
import collections
import itertools
import random
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import w2_bench  # noqa: E402
import w5_rtl  # noqa: E402
from factory import env  # noqa: E402
from factory.testing import candidate_root  # noqa: E402
from w2_bench import (  # noqa: E402
    CFG, HALT, ILL, LATE, NOP, OUT, OVER, PIN, SET, UNDER, WAIT, Listing, Trace, get, jmp, map_in, map_out, op, same, shifter,
)

ENGINES = ["icarus", "netlist", "verilator"]


@pytest.mark.parametrize("engine", ENGINES)
def test_the_example_of_the_specification(tmp_path, engine):
    """ARCH "Trace", "Output": the four records are printed there. Bugs: a pipeline that is a slot early or late, T that is not
    0 in cycle 0, a delay δ that is off by one, a source that means something else after synthesis."""
    trace = w5_rtl.run(tmp_path, [0x3014, 0xB008, 0x0040, HALT], ["4 run 1"], 24, engine=engine)
    expected = ["I 8 8 0 00 3014 - 0000 00", "I 12 12 0 01 b008 - 0014 00", "I 16 16 0 02 0040 - 0014 00", "P 20 ef 00 00", "I 20 20 0 03 7d00 - 0014 00"]
    same(trace.lines, expected, f"the example of ARCH, {engine}")


DIRTY_WORDS = 39
LOOK_BASE = 4 * DIRTY_WORDS  # behind the four busy programs, which leave no gap and do not overlap
BUSY_PINS = ["150 a5 ff"]  # `uio` is high in every cycle, so a WAIT for a falling edge there never ends


def _dirty(thread: int, end: str) -> Listing:
    """Leaves something other than the start value in every part of the state of ISA section 2, with the records that show it. Then the
    thread waits for ever (`end` = "wait") or is halted by an illegal word ("halt"). Started by `40 run f`, with 1235 and 1236 in TX."""
    one = Listing(thread, 40, DIRTY_WORDS * thread)
    value = [0x51 + 16 * thread + r for r in range(8)]
    one.add(op("BIT"), faults=UNDER)  # OSR is empty at the start and there is no auto-pull, ISA 4.4
    for r in range(8):
        one.add(op("LDI", d=r, i=value[r]), f"r{r}={value[r]:04x}")
    for word in (CFG("OSR", shifter(5, True, True)), CFG("ISR", shifter(6, True, True)), CFG("INLANE", 3)):
        one.add(word)
    for lane in range(4):
        one.add(map_in(lane, f"uio{lane}"))
    one.add(map_out(0, f"uo{thread}"))
    one.add(map_out(1, f"uio{4 + thread}"))
    one.add(map_out(2, "uo5"), faults=PIN)  # the pin of the host link, ISA 5.4
    one.add(op("NOW", n=9), d=one.slot + 9)
    one.add(SET("01--"))  # 5 cycles ahead: ends in its first slot. All input lanes are 1 in its snapshot
    one.add(op("ST", d=7, s=2, o=1))  # so that the LD below brings something other than 0
    one.add(op("PUT", s=6, p=1))
    one.add(op("BIT"))
    one.add(op("IN", l=1))
    for _ in range(4):
        one.add(op("PUSH"))
    one.add(op("PUSH"), faults=OVER)  # the fifth word
    one.add(op("IN", l=2))  # ISR = 1, icnt = 1, LB = 1
    one.add(op("CMPI", d=1, i=value[1]))  # Z = 1
    one.add(op("LDI", d=4, i=2), "r4=0002")
    now = one.add(op("NOW", n=0), d=one.slot)
    one.add(WAIT(0, 0, to=4), d=now + 2)  # the lane is 1, so the limit decides: TO = 1
    one.add(op("LD", d=3, s=2, o=1), f"r3={value[7]:04x}")
    one.add(op("PULL"))  # OSR = 1235, ocnt = 0, one word stays in TX
    one.add(SET("t1--"), faults=LATE)  # 14 cycles after D
    if end == "wait":
        one.skip(WAIT(2, 0, edge=True))  # executes until the reset, so it has no record
    else:
        one.add(0xE000, faults=ILL)  # the first digit 1110 is free, ISA section 3
    assert len(one.words) == DIRTY_WORDS, f"bad test: _dirty has {len(one.words)} words"
    return one


def _busy(end: str) -> tuple[list[Listing], list[str]]:
    """The four listings and the host lines of the busy run."""
    listings = [_dirty(thread, end) for thread in range(4)]
    host = []
    for thread, listing in enumerate(listings):
        host += [f"{1 + 2 * thread} entry {thread} {listing.base:02x}"]
        host += [f"{11 + 4 * thread + 2 * i} tx {thread} {0x1235 + i:04x}" for i in range(2)]
    host.sort(key=lambda line: int(line.split()[0]))  # ARCH "Trace", "Host": each action comes after the one before
    return listings, [*host, "40 run f"]


@pytest.mark.parametrize("end", ["wait", "halt"])
def test_the_busy_run(tmp_path, end):
    """The run that test_reset_clears_everything cuts off is what that test says: each thread executes its own program up to the last word and
    then waits or is halted, in every cycle from 202 on. STAT shows all faults but ILL (all five after "halt"), 1 word in TX and 4 in RX. Without this, a
    mistake in `_dirty` would weaken the reset test silently. Bug in the RTL: a wrong fault or count when many things happen side by side."""
    listings, host = _busy(end)
    host += [f"{204 + 2 * thread} stat {thread}" for thread in range(4)]
    trace = w5_rtl.run(tmp_path, {one.base: one.words for one in listings}, host, 300, BUSY_PINS)
    for one in listings:
        assert int(one.records[-1].split()[2]) <= 198, f"bad test: thread {one.thread} is not done in cycle 202: {one.records[-1]}"
        one.check(trace)
    # STAT, ARCH section 7: faults [4:0], halted [5], RUN [6], TX [9:7], RX [12:10]
    stat = 4 << 10 | 1 << 7 | 1 << 6 | LATE | UNDER | OVER | PIN | (0 if end == "wait" else 1 << 5 | ILL)
    same(trace.H, [f"H {204 + 2 * thread} stat {thread} {stat:04x}" for thread in range(4)], f"STAT of the busy run, {end}")


def _look(thread: int, run_cycle: int) -> tuple[Listing, int]:
    """Every value of the table in ISA section 2 that a program can see, read right after a start. Start values as given there.

    Also returns the first slot after the PULL: from then on, and before the last BIT, the host must put 9600 + thread into TX. ui0 must be 1 and uio7 0.
    """
    one = Listing(thread, run_cycle, LOOK_BASE)
    for register in range(8):
        one.add(op("MOV", d=register, s=register), f"r{register}=0000")
    for source in ("S", "D", "OSR", "ISR"):
        one.add(get(0, source), "r0=0000")
    for condition in ["Z", "TO", "LB", "TXN", "RXF", "OSN", "MORE", "P0", "P3"]:
        one.add(jmp(condition, 0xFF))  # not taken: the flag is 0, the FIFOs and OSR are empty
    for _ in range(16):  # ISR threshold 16: `icnt` is 0 again after 16 zeros. No auto-push: RX stays empty, see STAT at the end
        one.add(op("IN", l=0))
    one.add(op("PULL"), faults=UNDER)
    feed = one.slot
    one.add(op("LDI", d=1, i=0x03), "r1=0003")
    one.add(op("PUT", s=1, p=1))
    for bit in (1, 1, 0):  # OSR: LSB first
        one.add(op("BIT"))
        one.add(jmp("LB" if bit else "NLB", one.pc + 2))
        one.skip(HALT)
    for _ in range(12):
        one.add(op("BIT"))
    one.add(jmp("OSN", one.pc + 2))  # 15 of 16 bits used
    one.skip(HALT)
    one.add(op("BIT"))
    one.add(op("BIT"), faults=UNDER)  # the threshold is 16, and without auto-pull the word in TX stays there
    one.add(op("PULL"))
    one.add(get(0, "OSR"), f"r0={0x9600 + thread:04x}")
    one.add(map_in(3, "uio7"))
    one.add(op("NOW", n=8), d=one.slot + 8)
    one.add(SET("00--"))  # no output lane is mapped, so no pin moves. Snapshot: lanes 0 to 2 are on ui0, which is 1; lane 3 is 0
    one.add(NOP, "r0=" + f"{0x9600 + thread:04x}")
    one.add(op("IN", l=0))
    one.add(op("IN", l=3))
    one.add(get(0, "ISR"), "r0=0001")  # LSB first, from bit 0 on. MSB first would give 2
    one.add(op("NOW", n=8), d=one.slot + 8)
    one.add(SET("----", take=True))  # INLANE is 0: a 1 goes in, from the lane 3 it would be a 0
    one.add(get(0, "ISR"), "r0=0005")
    now = one.add(op("NOW", n=12), d=one.slot + 12)
    one.add(WAIT(0, 1), d=now + 12, end=now + 16)  # ui0 is 1 before D' as well, which must not count: "D' has passed" is 0 again
    one.add(HALT)
    assert one.pc <= 0xFF, "bad test: the target of the jumps is inside the program"
    return one, feed


@pytest.mark.parametrize("engine", ["icarus", "netlist"])
@pytest.mark.parametrize("end,cut", [("wait", 208), ("wait", 209), ("wait", 210), ("wait", 211), ("wait", 260), ("halt", 210), ("halt", 261)])
def test_reset_clears_everything(tmp_path, end, cut, engine):
    """ARCH section 8: a reset in the middle of a run clears every register of ISA section 2, T, the FIFO pointers, faults, and the
    pipeline. Four threads in the state that test_the_busy_run shows are cut off in cycle `cut` by a reset of 2 clock edges; the run after it must be the
    same as the first after power-up, and its values are stated in `_look`. Bug: any register without reset, on which a simulation of one power-up says
    nothing: Icarus alone cannot show one that is written before it is read."""
    listings, host = _busy(end)
    looks = [_look(thread, 20) for thread in range(4)]
    programs = {one.base: one.words for one in listings} | {LOOK_BASE: looks[0][0].words}
    # FIFO counts and faults of all threads in STAT before the start: nothing may be left
    after = [f"{1 + 2 * thread} stat {thread}" for thread in range(4)]
    after += [f"{9 + 2 * thread} entry {thread} {LOOK_BASE:02x}" for thread in range(4)] + ["20 run f"]
    feed = max(slot for _, slot in looks) + 4  # the last BIT comes more than 60 cycles later
    after += [f"{feed + 2 * thread} tx {thread} {0x9600 + thread:04x}" for thread in range(4)]
    done = max(one.slot for one, _ in looks) + 4
    after += [f"{done + 2 * thread} stat {thread}" for thread in range(4)]
    cycles = done + 20
    ports = w5_rtl.simulate(tmp_path, programs, after, cycles, ["2 ff 7f"], engine, before=(host, BUSY_PINS, cut, 2))
    w5_rtl.check_ports(ports)
    trace = Trace(w5_rtl.make_trace(ports, cycles, after), ports.about)
    about = f"reset in cycle {cut} of a busy run ({end}), {engine}"
    for one, _ in looks:
        one.check(trace)
    # At the end: halted, RUN, UNDER, and both FIFOs empty
    expected = [f"H {1 + 2 * thread} stat {thread} 0000" for thread in range(4)] + [f"H {done + 2 * thread} stat {thread} 0064" for thread in range(4)]
    same(trace.H, expected, about)
    same(trace.P, [], about)


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("loader", range(4))
def test_a_load_beside_threads_that_write_registers(tmp_path, loader, engine):
    """ARCH section 4.1: the result of an LD enters its register at the end of x + 2, in which another thread executes; "the registers have two
    write ports". One thread loads and reads back, and the other three write the register of the same number in every slot, so that each
    LD meets a write in x + 1, x + 2 and x + 3. The `tr_` ports would show the word even if the register missed it, so the next
    instruction reads it. Bugs: one write port, on which the LD or the other thread loses; a result written to the wrong thread."""
    listings = [Listing(thread, 9, 0x30 * thread) for thread in range(4)]
    one = listings[loader]
    one.add(op("LDI", d=1, i=0x40), "r1=0040")
    for n in range(6):
        value = 0xA5C3 ^ 0x1111 * n
        one.load(2, value)
        one.add(op("ST", d=2, s=1, o=n))
        one.add(op("LD", d=3, s=1, o=n), f"r3={value:04x}")
        one.add(op("MOV", d=4, s=3), f"r4={value:04x}")
    one.add(HALT)
    for other in listings:
        if other is not one:
            for n in range(32):
                other.add(op("ADDI", d=3, i=1), f"r3={n + 1:04x}")
            other.add(HALT)
    host = [f"{1 + 2 * thread} entry {thread} {0x30 * thread:02x}" for thread in range(4)] + ["9 run f"]
    trace = w5_rtl.run(tmp_path, {listing.base: listing.words for listing in listings}, host, 160, engine=engine)
    for listing in listings:
        listing.check(trace)


@pytest.mark.parametrize("engine", ENGINES)
def test_loads_and_stores_in_every_cycle(tmp_path, engine):
    """ARCH "`modus_core`: memories": an LD in x has its word on `dmem_rdata` in x + 1 and in the output register in x + 2, while other threads use the memory. All
    threads execute 48 LD and ST in a row, in an order from a fixed seed, each at its own 8 addresses, so the memory is used in every cycle and each of LD and ST follows
    each. Values by ISA section 5.3: M is 0 at first, and an LD gives the last word stored. Bugs: an address, a word or a write enable that is
    kept from the cycle before; a result taken one cycle early or late, which is then another thread's word."""
    rng = random.Random(5)
    listings, order = [], []
    for thread in range(4):
        one = Listing(thread, 9, 0x40 * thread)
        base = 0xF0 if thread == 0 else 0x20 * thread  # with the offsets 16 to 23: 0x00 to 0x07 for thread 0, past 0xff, and 0x30, 0x50, 0x70 and up
        one.add(op("LDI", d=1, i=base), f"r1={base:04x}")
        value = {r: 0x1C35 * (6 * thread + r) & 0xFFFF for r in range(2, 8)}
        for r in value:
            one.load(r, value[r])
        memory = [0] * 8
        for i in range(48):  # first a word for each address
            n, r = i if i < 8 else rng.randrange(8), rng.randrange(2, 8)
            if i < 8 or rng.random() < 0.5:
                order.append((one.slot, "ST"))
                one.add(op("ST", d=r, s=1, o=16 + n))
                memory[n] = value[r]
            else:
                order.append((one.slot, "LD"))
                value[r] = memory[n]
                one.add(op("LD", d=r, s=1, o=16 + n), f"r{r}={value[r]:04x}")
        one.add(HALT)
        listings.append(one)
    follows = {(a, b) for (c, a), (d, b) in itertools.pairwise(sorted(order)) if d == c + 1}
    assert len(follows) == 4, f"bad test: only {follows} follow each other"
    host = [f"{1 + 2 * thread} entry {thread} {0x40 * thread:02x}" for thread in range(4)] + ["9 run f"]
    trace = w5_rtl.run(tmp_path, {one.base: one.words for one in listings}, host, 280, engine=engine)
    for one in listings:
        one.check(trace)


@pytest.mark.parametrize("step", range(5))
def test_an_action_handed_over_while_the_last_one_is_due(tmp_path, step):
    """ARCH section 5.2: the next action of a thread "arrives at the end of cycle ε + 4 at the earliest, when the last possible action (δ = 3) leaves". The first SET ends
    in ε = D' - 5, so its pin changes in D' = ε + 5. The second one executes in ε + 4 with the deadline D' + step: on time from 1 on, and with 0 late, with its
    change in ε + 6. Each SET moves another lane, so both changes must be seen, up to one cycle apart. All four threads do it side by side.
    Bugs: a first action that is lost or changed by the second; a δ that belongs to the other one. No test in test/model has this case."""
    listings, moves = [], []
    for thread in range(4):
        one = Listing(thread, 9, 0x20 * thread)
        one.add(map_out(0, f"uo{thread}"))
        one.add(map_out(1, f"uio{thread}"))
        one.add(op("LDI", d=5, i=step), f"r5={step:04x}")
        due = one.slot + 9
        one.add(op("NOW", n=9), d=due)
        one.add(SET("0---"), end=due - 5)
        one.add(SET("-1--", "A"), d=due + step, end=due - 1, faults=0 if step else LATE)
        one.add(HALT)
        moves += [(due, 0, 1 << thread), (due + max(step, 1), 1, 1 << thread)]
        listings.append(one)
    host = [f"{1 + 2 * thread} entry {thread} {0x20 * thread:02x}" for thread in range(4)] + ["9 run f"]
    trace = w5_rtl.run(tmp_path, {one.base: one.words for one in listings}, host, 60)
    for one in listings:
        one.check(trace)
    expected, uo, uio = [], 0xFF, 0
    for cycle in sorted({cycle for cycle, _, _ in moves}):
        uo &= ~sum(bit for c, lane, bit in moves if (c, lane) == (cycle, 0))
        uio |= sum(bit for c, lane, bit in moves if (c, lane) == (cycle, 1))
        expected.append(f"P {cycle} {uo:02x} {uio:02x} {uio:02x}")
    same(trace.P, expected, f"two actions, step {step}")


def _illegal(rng: random.Random) -> int:
    """A word without a meaning, ISA sections 3 and 5: a free first digit, a selector or register that is not named, or a 1 where the encoding has 0."""
    return rng.choice([
        lambda: rng.randrange(0xE000, 0x10000),
        lambda: CFG("OUT0", rng.randrange(256)) | rng.randrange(11, 16) << 8,
        lambda: get(rng.randrange(8), "D") | rng.randrange(5, 8),
        lambda: op("PUT", s=rng.randrange(8), p=rng.randrange(2, 8)),
        lambda: WAIT(rng.randrange(4), rng.randrange(2), to=4) | rng.randrange(1, 8),
        lambda: op("ADD", d=rng.randrange(8), s=rng.randrange(8)) | rng.randrange(1, 4),
        lambda: op("ADD", d=1, s=2) | rng.randrange(12, 16) << 8,
        lambda: op(rng.choice(["PULL", "PUSH", "BIT", "HALT"])) | 1 << rng.randrange(8),
        lambda: op("IN", l=rng.randrange(4)) | 1 << rng.randrange(6),
        lambda: op("JR", s=rng.randrange(8)) | 1 << rng.randrange(5),
        lambda: 0x7E00 | rng.randrange(512),
    ])()


def _deck(rng: random.Random, cards: list) -> Iterator:
    """The cards in a random order, again and again, so that none is left out for long."""
    while True:
        yield from rng.sample(cards, len(cards))


def _dense(rng: random.Random, thread: int, operations: Iterator, conditions: Iterator) -> list[int]:
    """64 words without a plan, from a list of generators that has all 37 instructions and illegal words. Jumps go to the thread's own block, but a JR may
    also use whatever is in its register, and then the thread goes on in another one's block. Each block has one HALT and two illegal words; `run` starts the threads
    again. What twelve such runs together really execute is asserted in test_what_the_dense_programs_cover."""
    base = 64 * thread
    pins = [f"uo{thread}", f"uio{thread}", f"uio{thread + 4}", rng.choice(["uo6", "uo7", "uo5", "uio0"])]
    rng.shuffle(pins)
    words = [map_out(lane, name) for lane, name in enumerate(pins)]
    words += [map_in(lane, rng.choice(["ui0", "ui1", "ui7", "uio2", "uio5"])) for lane in range(4)]
    words += [CFG(name, shifter(rng.randint(1, 16), rng.random() < 0.5, rng.random() < 0.7)) for name in ("OSR", "ISR")]
    words += [op("LDI", d=5, i=rng.randint(4, 30)), op("LDI", d=6, i=rng.randint(0, 40)), op("LDI", d=7, i=rng.randint(0, 9)), op("LDI", d=4, i=rng.randint(0, 60))]

    def low() -> int:
        return rng.randrange(4)  # r0 to r3, so that steps and limits stay short

    def target() -> int:  # mostly a few words ahead, because a thread soon stays in a small loop if half of the jumps go back
        here = 14 + len(body)
        return base + (min(here + rng.randint(2, 12), 63) if rng.random() < 0.8 else rng.randrange(14, 64))

    def near() -> list[int]:  # a deadline that comes from a register, 4 to 24 cycles after the slot of the SET that uses it
        r = low()
        return [op("NOW", n=0), get(r, "D"), op("ADDI", d=r, i=rng.randint(20, 40)), op("PUT", s=r, p=0), SET("".join(rng.choice("-01z") for _ in range(4)))]

    def far() -> list[int]:  # a JR to a known place
        r = low()
        return [op("LDI", d=r, i=base + rng.randrange(14, 64)), op("JR", s=r)]

    body: list[int] = []
    kinds = _deck(rng, [
        lambda: [SET("".join(rng.choice("-01z") for _ in range(4)), rng.choice(" ABC").strip(), rng.random() < 0.3)],
        lambda: [SET("".join(rng.choice("-01t") for _ in range(4)), "A")],
        lambda: [OUT("".join(rng.choice("-dno") for _ in range(2)) + "".join(rng.choice("-01z") for _ in range(2)), rng.choice(" AB").strip(), rng.random() < 0.3, rng.random() < 0.2)],
        lambda: [WAIT(rng.randrange(4), rng.randrange(2), rng.choice(" ABC").strip(), rng.random() < 0.5, 4)],
        lambda: [WAIT(rng.randrange(4), rng.randrange(2), to=4), jmp(rng.choice(["TO", "NTO"]), target())],
        lambda: [op("NOW", n=rng.randint(0, 12))],
        lambda: [op("ADV", n=rng.randint(0, 12))],
        lambda: [op(next(operations), d=low(), s=rng.randrange(8))],
        lambda: [op(next(operations), d=low(), s=low())],
        lambda: [op(rng.choice(["LDI", "LDIH", "ADDI", "CMPI", "ANDI", "TSTI"]), d=low(), i=rng.randrange(256))],
        lambda: [get(low(), rng.choice(["D", "OSR", "ISR", "S", "ID"]))],
        lambda: [op("PULL")],
        lambda: [*[op("PUSH")] * rng.randint(1, 5), jmp("RXF", target())],
        lambda: [op("BIT")],
        lambda: [op("IN", l=rng.randrange(4))],
        lambda: [op("PUT", s=low(), p=1)],
        near,
        lambda: [op("PUT", s=rng.randrange(4, 8), p=0)],  # a small number, so D is far in the past: LATE until the next NOW
        lambda: [op(rng.choice(["LD", "ST"]), d=low(), s=low(), o=rng.randrange(32))],
        lambda: [jmp(next(conditions), target())],
        lambda: [jmp(next(conditions), target())],
        lambda: [op(rng.choice(["DJNZ", "JAL"]), r=low(), a=target())],
        far,
        lambda: [op("JR", s=low())] if rng.random() < 0.3 else [NOP],
        lambda: [map_in(rng.randrange(4), rng.choice(["ui0", "ui2", "uio3", "uio6"]))],
        lambda: [CFG("INLANE", rng.randrange(4))],
    ])
    while len(body) < 46:
        body += next(kinds)()
    body = body[:46]
    for word in (HALT, _illegal(rng), _illegal(rng)):
        body.insert(rng.randint(8, len(body)), word)
    return [*words, *body, jmp("AL", base + 14)]


DENSE_CYCLES = 2500
SEEDS = range(567, 579)  # chosen so that together they have everything that test_what_the_dense_programs_cover names


def _dense_inputs(seed: int) -> tuple[dict[int, list[int]], list[str], list[str]]:
    """Programs, host lines and pin lines, all fixed by the seed."""
    rng, cycles = random.Random(seed), DENSE_CYCLES
    operations = _deck(rng, "MOV ADD SUB AND OR XOR SHL SHR CRC SWAP CMP LTU".split())
    conditions = _deck(rng, [name for name in w2_bench.COND if name != "AL"])
    programs = {64 * thread: _dense(rng, thread, operations, conditions) for thread in range(4)}
    memory = [word for words in programs.values() for word in words]
    host = [f"{1 + 2 * thread} entry {thread} {64 * thread:02x}" for thread in range(4)]
    host += [f"{10 + 2 * i} tx {i % 4} {rng.randrange(65536):04x}" for i in range(12)]
    host += [f"{36 + rng.randrange(4)} run f"]
    k, last_run, running = 60, 40, 15
    while k < cycles - 60:
        thread = rng.randrange(4)
        choice = rng.randrange(16)
        if k >= last_run + (100 if running == 15 else 12):  # stop one to three threads, or start all that are stopped
            for stopped in range(4):  # it starts anywhere in its block, so that all words are reached; now and then with its CFG words
                if not running >> stopped & 1:
                    host.append(f"{k} entry {stopped} {64 * stopped + rng.choice([0, rng.randrange(10, 64), rng.randrange(10, 64)]):02x}")
                    k += 2
            running = rng.randrange(1, 15) if running == 15 else 15
            host.append(f"{k} run {running:x}")
            last_run = k
        elif choice < 7:
            host.append(f"{k} tx {thread} {rng.randrange(65536):04x}")
        elif choice < 8:
            host.append(f"{k} rx {thread}")
        elif choice < 10:
            host.append(f"{k} stat {thread}")
        elif choice < 14:
            host.append(f"{k} clear {thread} {rng.randrange(32):02x}")
        else:  # `pwrite` only with the word that is there: another one could change a waiting instruction, which is undefined
            address = rng.randrange(256)
            action = rng.choice([f"dread {address % 64:02x}", f"dwrite {address % 64:02x} {rng.randrange(65536):04x}", f"pread {address:02x}", f"pwrite {address:02x} {memory[address]:04x}"])
            host.append(f"{k} {action}")
            k += 40
        k += rng.randint(2, 14)
    pins, c = [], 0
    while c < cycles - 30:
        pins.append(f"{c} {rng.randrange(256):02x} {rng.randrange(256):02x}")
        c += rng.choice([1, 1, 2, 3, 5, 9, 17, 30])
    return programs, host, pins


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("seed", SEEDS)
def test_dense_programs_match_the_model(tmp_path, seed, engine):
    """Four threads run the programs of `_dense` side by side, with traffic on the FIFOs, both memories, STAT and `run`, and pins
    that move. The model gives the expected records (done_when of W5), and check_ports the ports. Bugs: anything that needs a
    neighbour to show, such as a write port, a flag or a snapshot that two threads share, or a halt that disturbs the others; a design that answers only to the
    directed tests. Not here: a `pwrite` that changes a word, a WAIT without a limit, limits and deadlines of more than some hundred cycles; the directed tests
    have them. Full random coverage is W10."""
    programs, host, pins = _dense_inputs(seed)
    w5_rtl.run(tmp_path, programs, host, DENSE_CYCLES, pins, engine)


def _instructions() -> list[dict]:
    return env.load_yaml(candidate_root() / "spec" / "isa.yaml")["instructions"]


def _count(trace: Trace) -> collections.Counter:
    """What happened in one dense run, by the names that test_what_the_dense_programs_cover uses."""
    names, seen = _instructions(), collections.Counter()
    v = trace.ports
    for thread in range(4):
        records = [line.split() for line in trace.thread(thread)]
        put = False
        for one, after in zip(records, [*records[1:], None]):
            word, faults, pc = int(one[5], 16), int(one[8], 16), int(one[4], 16)
            name = next((item["name"] for item in names if all(bit not in "01" or bit == f"{word:016b}"[i] for i, bit in enumerate(item["encoding"]))), "")
            name = "" if faults & ILL else name
            seen[name or "illegal word"] += 1
            for bit in (LATE, ILL, UNDER, OVER, PIN):
                seen[f"fault {bit:02x}"] += bool(faults & bit)
            if not name or name == "HALT":
                seen[f"thread {thread} halts by {name or 'an illegal word'}"] += 1
            if name == "PUT" and not word & 7:
                put = True
            elif name in ("NOW", "WAIT"):
                put = False
            elif put and name in ("SET", "OUT"):
                seen["SET or OUT on time with a deadline that PUT D gave"] += not faults & LATE
            if after and int(after[1]) == int(one[2]) + 4:  # else a stop came between
                target = int(after[4], 16)
                if name == "JMP":
                    condition = [*w2_bench.COND][word >> 8 & 15]
                    if word & 255 != pc + 1:
                        seen[f"JMP {condition}, {'taken' if target == word & 255 else 'not taken'}"] += 1
                seen["a JR to another block"] += name == "JR" and target // 64 != pc // 64
    seen["a refused access"] += sum(line.endswith("refused") for line in trace.H)
    waits = [False] * 4
    for c in range(DENSE_CYCLES):
        t, h, halted = v("x_thread", c), v("host_thread", c), v("halted", c)
        if v("tr_valid", c):
            waits[t] = not v("tr_last", c)
            seen[f"thread {t} executes beside a halted thread"] += halted != 0
        seen["a stop of a thread that waits"] += any(waits[n] and v("stop", c) >> n & 1 for n in range(4))
        if v("run", c) == 15 and halted and v("pmem_done", c):
            seen[f"{'pwrite' if v('host_we', c) else 'pread'} in the fetch cycle of a halted thread, RUN = f"] += 1
        clear = v("stat_clear", c)
        seen["clear of the ILL of a halted thread"] += bool(clear & ILL and halted >> h & 1 and v("stat", c) & ILL)
        seen["clear of a fault that the thread sets on the same edge"] += bool(h == t and clear & v("tr_faults", c))
        takes = v("tr_valid", c) and v("tr_word", c) == op("PULL") and not v("tr_faults", c)
        seen["a tx and a take from TX by another thread in one cycle"] += bool(takes and v("txq_push", c) and h != t)
    return seen


def test_what_the_dense_programs_cover(tmp_path):
    """The twelve runs together contain what the test above claims to try, counted in the records and ports of the RTL, which `run` has compared with the
    model. Bug: in the tests, a generator that never emits something, or programs that all stand still early."""
    seen: collections.Counter = collections.Counter()
    wanted = [item["name"] for item in _instructions()]
    wanted += [f"JMP {name}, {way}" for name in w2_bench.COND for way in ("taken", "not taken") if (name, way) != ("AL", "not taken")]
    wanted += [f"fault {bit:02x}" for bit in (LATE, ILL, UNDER, OVER, PIN)] + ["illegal word"]
    wanted += ["a JR to another block", "SET or OUT on time with a deadline that PUT D gave", "a stop of a thread that waits"]
    wanted += [f"thread {thread} {what}" for thread in range(4) for what in ("halts by HALT", "halts by an illegal word", "executes beside a halted thread")]
    wanted += ["pread in the fetch cycle of a halted thread, RUN = f", "pwrite in the fetch cycle of a halted thread, RUN = f", "a refused access"]
    wanted += ["clear of the ILL of a halted thread", "clear of a fault that the thread sets on the same edge", "a tx and a take from TX by another thread in one cycle"]
    for seed in SEEDS:
        programs, host, pins = _dense_inputs(seed)
        trace = w5_rtl.run(tmp_path / str(seed), programs, host, DENSE_CYCLES, pins, "verilator")
        seen += _count(trace)
    missing = [what for what in wanted if not seen[what]]
    assert not missing, f"seeds {[*SEEDS]}: expected each of these at least once, got none of {missing}; all counts: {dict(seen)}"
