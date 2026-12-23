"""Exact times of SET, OUT and WAIT, and the snapshots: ISA sections 4.2, 4.3 and 4.5, ARCH V1 to V5."""
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from w2_bench import (  # noqa: E402
    HALT, LATE, NOP, OUT, SET, UNDER, WAIT, Listing, first_slot, get, jmp, map_in, map_out, op, pin_records, run, same, start,
)  # fmt: skip

BASES = {0: 0, 1: 64, 2: 128, 3: 192}
NEAR_WRAP = 65483  # the programs below then pass from T = 65,535 to 0


def programs(listings: list[Listing]) -> dict[int, list[int]]:
    return {l.base: l.words for l in listings}


def everywhere(run_cycle: int) -> list[Listing]:
    return [Listing(t, run_cycle, BASES[t]) for t in range(4)]


# --- outputs --------------------------------------------------------------------------------------


def fits(slot: int, deadline: int) -> tuple[int, int, bool]:
    """ISA section 4.2 for a SET or OUT that starts in `slot`: (ε, cycle of the pin change, late).

    Both are true cycle numbers, not modulo 65,536, with a deadline of -13 to 32,767 cycles ahead.
    """
    if deadline - slot < 2:
        return slot, slot + 2, True
    return max(slot, first_slot(slot % 4, deadline - 5)), deadline, False


def deadlines(tmp_path, run_cycle: int, kind: str, distances) -> list[tuple[int, int]]:
    """In all threads one event for each D' - σ in `distances`. Returns the pairs (σ, D') as true cycles."""
    pairs = []
    listings, changes = everywhere(run_cycle), []
    for one in listings:
        name = f"uo{one.thread}"
        one.add(map_out(0, name))
        if kind == "OUT":
            one.load(1, 0x5555)  # data bits 1, 0, 1, 0 ...
            one.add(op("PUT", s=1, p=1))
        level = 1
        for ahead in distances:
            now = one.slot
            one.add(op("NOW", n=4 + ahead), d=now + 4 + ahead)
            pairs.append((now + 4, now + 4 + ahead))
            eps, change, late = fits(now + 4, now + 4 + ahead)
            word = SET("t---") if kind == "SET" else OUT("n---")
            level = 1 - level  # the inverted data bits are 0, 1, 0, 1 ... as well
            one.add(word, faults=LATE if late else 0, end=eps)
            changes.append((change, {name: level}))
        one.add(HALT)
    trace = run(tmp_path, programs(listings), start(BASES, run_cycle), run_cycle + 250)
    for one in listings:
        one.check(trace)
    same(trace.P, pin_records(changes), f"{kind} with D' - σ in {list(distances)}, {trace.about}")
    return pairs


@pytest.mark.parametrize("run_cycle", [9, NEAR_WRAP])
@pytest.mark.parametrize("kind", ["SET", "OUT"])
def test_deadline_boundary(tmp_path, run_cycle, kind):
    """V1: D' - σ from -3 to 9 in all threads. On time from 2 on; below that LATE, the pin changes in
    σ + 2, and D is D' all the same. Bugs: a boundary off by one, a late instruction that sets D to the real
    time, a pin change tied to the slot. The second run goes on while T passes from 65,535 to 0."""
    deadlines(tmp_path, run_cycle, kind, range(-3, 10))


@pytest.mark.parametrize("ahead", range(-3, 10))
@pytest.mark.parametrize("kind", ["SET", "OUT"])
def test_deadline_boundary_across_the_wrap(tmp_path, kind, ahead):
    """V4: V1 again with σ = 65,534 to 65,537 in the four threads, so that for every distance but 0 the counter wraps between
    σ and D' in at least one thread. Bug: a comparison without the 16-bit wrap, which is wrong only if D' and σ are on different sides."""
    before = 8 if kind == "SET" else 20  # CFG, NOW; with OUT also LDI, LDIH, PUT
    pairs = deadlines(tmp_path, 65534 - 3 - before, kind, [ahead])
    assert sorted(sigma for sigma, _ in pairs) == [65534, 65535, 65536, 65537], f"bad test: {pairs}"
    assert ahead == 0 or any((sigma < 65536) != (due < 65536) for sigma, due in pairs), f"bad test: {pairs}"


def test_deadline_as_far_ahead_as_possible(tmp_path):
    """V4: 32,767 cycles ahead is the future, 32,768 is the past (d is -32,768 to 32,767, ISA 4.1).
    Bug: an unsigned or a non-strict comparison."""
    listings, changes = everywhere(9)[:2], []
    for one, ahead in zip(listings, (32767, 32768)):
        name = f"uo{one.thread}"
        one.add(map_out(0, name))
        now = one.slot
        one.add(op("NOW", n=0), d=now)
        for n in [4095] * 8 + [ahead + 40 - 8 * 4095]:  # σ of the SET is now + 40
            one.add(op("ADV", n=n), d=one.d + n)
        assert one.slot == now + 40, "bad test"
        eps = first_slot(one.thread, one.slot + ahead - 5) if ahead == 32767 else one.slot
        changes.append((one.slot + ahead if ahead == 32767 else one.slot + 2, {name: 0}))
        one.add(SET("0---"), faults=0 if ahead == 32767 else LATE, end=eps)
        one.add(HALT)
    trace = run(tmp_path, programs(listings), start({0: 0, 1: 64}), 33000)
    for one in listings:
        one.check(trace)
    same(trace.P, pin_records(changes), "deadlines 32,767 and 32,768 cycles ahead")


@pytest.mark.parametrize("kind", ["OUT", "WAIT"])
def test_far_deadlines_made_by_a_step(tmp_path, kind):
    """V4 for OUT and WAIT, with D' = σ + A: 32,767 cycles ahead is the future; 32,768 ahead and 5,000 behind are the past. A late WAIT starts
    its search at σ - 13, and its lane is always 1. Bugs: a step cut to fewer bits, a WAIT that takes a far past for the future."""
    listings, changes = everywhere(9)[:3], []
    for one, step in zip(listings, (32767, 32768, 65536 - 5000)):
        name = f"uo{one.thread}"
        one.add(map_out(0, name))
        one.load(5, step)
        one.add(op("PUT", s=0, p=1))  # OSR = 0000: the bit is 0
        one.add(op("NOW", n=4), d=one.slot + 4)
        sigma, future = one.slot, step == 32767
        if kind == "OUT":
            one.add(OUT("d---", "A"), d=sigma + step, faults=0 if future else LATE, end=first_slot(one.thread, sigma + step - 5) if future else sigma)
            changes.append((sigma + (step if future else 2), {name: 0}))
        elif future:
            one.add(WAIT(0, 1, "A"), d=sigma + step, end=first_slot(one.thread, sigma + step + 2))
        else:
            one.add(WAIT(0, 1, "A"), d=sigma - 13, faults=LATE)
        one.add(HALT)
    trace = run(tmp_path, programs(listings), start({0: 0, 1: 64, 2: 128}), 33000)
    for one in listings:
        one.check(trace)
    same(trace.P, pin_records(changes), f"{kind} with far deadlines")


def test_steps_and_exact_spacing(tmp_path):
    """ISA 7.4: pin changes are exactly the steps and ADV apart, with any number of instructions between.
    Bug: a step taken from the wrong register, a step added to T instead of D, ADV that is an event."""
    one = Listing()
    changes = []
    one.add(map_out(0, "uo0"))
    for rd, value in ((5, 23), (6, 38), (7, 301)):
        one.load(rd, value)
    one.add(op("NOW", n=8), d=one.slot + 8)
    due, level = one.d, 1
    for step, adv, between in [("", 0, 0), ("A", 0, 2), ("B", 0, 0), ("C", 0, 5), ("A", 9, 1), ("B", 4095, 0), ("", 16, 0), ("A", 0, 0)]:
        if adv:
            one.add(op("ADV", n=adv), d=one.d + adv)
        for _ in range(between):
            one.add(NOP, "r0=0000")
        due += {"": 0, "A": 23, "B": 38, "C": 301}[step] + adv
        level = 1 - level
        eps, change, late = fits(one.slot, due)
        assert not late, "bad test"
        changes.append((change, {"uo0": level}))
        one.add(SET("t---", step), d=due, end=eps)
    one.add(HALT)
    trace = run(tmp_path, one.words, start({0: 0}), 5200)
    one.check(trace)
    same(trace.P, pin_records(changes), "steps 23, 38, 301 and ADV")


def test_a_late_step_keeps_the_rhythm(tmp_path):
    """ISA 4.2, step 5: D := D' when late, so the next event is on the old grid. The data bit is taken too.
    Bug: D restarted from the late change, or a late instruction that is dropped."""
    one = Listing()
    one.add(map_out(0, "uo0"))
    one.load(5, 20)
    base = one.slot
    one.add(op("NOW", n=8), d=base + 8)
    one.add(SET("0---"))
    for _ in range(6):
        one.add(NOP, "r0=0000")
    late_slot = one.slot  # base + 32, while D' = base + 28
    one.add(OUT("n---", "A"), d=base + 28, faults=LATE | UNDER)  # an empty OSR gives 1, inverted 0
    one.add(SET("1---", "A"), d=base + 48, end=first_slot(0, base + 43))
    one.add(HALT)
    assert late_slot == base + 32, "bad test"
    trace = run(tmp_path, one.words, start({0: 0}), 120)
    one.check(trace)
    same(trace.P, pin_records([(base + 8, {"uo0": 0}), (base + 48, {"uo0": 1})]), "late OUT between two SET")


# --- WAIT -----------------------------------------------------------------------------------------


def pulses(level: int, at: list[tuple[int, int]]) -> list[str]:
    """Pins file: ui0 has `level` in the cycles from a to b - 1 of each pair, else the other one."""
    on, off = (0xFF, 0xFE) if level else (0xFE, 0xFF)
    return [f"0 {off:02x} ff"] + [line for a, b in at for line in (f"{a} {on:02x} ff", f"{b} {off:02x} ff")]


@pytest.mark.parametrize("run_cycle", [9, 65507, 65511])
@pytest.mark.parametrize("edge", [False, True])
@pytest.mark.parametrize("behind", range(10, 17))
def test_wait_looks_back_13_cycles(tmp_path, behind, edge, run_cycle):
    """V2 and V4: the level is there in cycle D' only. Found if σ - D' is at most 13. From 14 on LATE is set and
    σ - 13 takes the place of D', also for the limit of 20 cycles. Bug: a history that is one cycle too short
    or too long, an edge that needs one cycle more than is kept, a limit counted from the old D'. In the runs from
    65,507 and 65,511 on, D' is at most 65,535 and σ at least 65,536 in every thread. Bug: σ - D' > 13 without the wrap."""
    listings, pins = everywhere(run_cycle), []
    sigmas = {}
    for one in listings:
        one.add(map_in(0, "uio" + str(one.thread)))
        one.load(1, 20)
        now = one.slot
        one.add(op("NOW", n=16 - behind), d=now + 16 - behind)
        for _ in range(3):
            one.add(NOP, "r0=0000")
        sigma, wanted = one.slot, now + 16 - behind
        sigmas[one.thread] = wanted
        assert run_cycle == 9 or wanted < 65536 <= sigma, f"bad test: D' = {wanted}, σ = {sigma}"
        if behind <= 13:
            one.add(WAIT(0, 1, edge=edge, to=1), d=wanted)
            one.add(jmp("NTO", one.pc + 2))
            one.skip(HALT)
        else:
            one.add(WAIT(0, 1, edge=edge, to=1), d=sigma + 7, faults=LATE, end=sigma + 12)  # first slot from σ + 9 on
            one.add(jmp("TO", one.pc + 2))
            one.skip(HALT)
        one.add(HALT)
    cycles = sorted({c + i for c in sigmas.values() for i in (0, 1)} | {0})
    pins = [f"{c} ff {0xF0 | sum(1 << t for t in sigmas if sigmas[t] == c):02x}" for c in cycles]
    trace = run(tmp_path, programs(listings), start(BASES, run_cycle), run_cycle + 80, pins)
    for one in listings:
        one.check(trace)


@pytest.mark.parametrize("run_cycle,sigma", [(9, 28), (65529, 65548)])
@pytest.mark.parametrize("edge", [False, True])
def test_a_late_wait_can_still_find_its_oldest_cycle(tmp_path, edge, run_cycle, sigma):
    """V3 and V4: late by one, and the level is there in σ - 13 only: the first cycle that counts, 65,535 in the second run.
    Bug: a late WAIT that gives up, or starts at σ or at σ - 12."""
    one = Listing(0, run_cycle)
    now = one.slot
    one.add(op("NOW", n=2), d=now + 2)
    for _ in range(3):
        one.add(NOP, "r0=0000")
    assert one.slot == sigma, "bad test"
    one.add(WAIT(0, 1, edge=edge), d=one.slot - 13, faults=LATE)
    one.add(HALT)
    trace = run(tmp_path, one.words, start({0: 0}, run_cycle), run_cycle + 71, pulses(1, [(now + 3, now + 4)]))
    one.check(trace)


@pytest.mark.parametrize("begin", [101, 65535 - 8 * 41, 65536 - 8 * 41])
@pytest.mark.parametrize("edge", [False, True])
@pytest.mark.parametrize("level", [0, 1])
def test_wait_finds_every_pulse_exactly(tmp_path, level, edge, begin):
    """V3 and V4: pulses of 1 to 4 cycles in all four phases, two WAIT in a row for each. D is the cycle of the
    change, ε the first slot from D + 2 on. Bug: D is the slot in which the program noticed it, a short
    pulse between two slots is missed. The ninth pulse begins in cycle 65,535 or 65,536 in the later runs."""
    one, at, cycle = Listing(0, begin - 92), [], begin
    one.add(op("NOW", n=0), d=one.slot)
    for width in (1, 2, 3, 4):
        for phase in range(4):
            at.append((cycle, cycle + width))
            one.add(WAIT(0, level, edge=edge), d=cycle, end=first_slot(0, cycle + 2))
            back = cycle + width  # the second WAIT may start after its event: then ε = σ
            one.add(WAIT(0, 1 - level, edge=edge), d=back, end=max(one.slot, first_slot(0, back + 2)))
            cycle += 41  # 41 mod 4 = 1: the next phase
    one.add(HALT)
    trace = run(tmp_path, one.words, start({0: 0}, begin - 92), cycle + 40, pulses(level, at))
    one.check(trace)


@pytest.mark.parametrize("rise", [300, 65535])
def test_level_edge_and_the_same_event_twice(tmp_path, rise):
    """ISA 4.5: a level that is there already ends WAIT in cycle D', an edge must be new, and the search
    includes D' itself, so a second WAIT ... edge finds the same edge until D moves on. Bug: `edge` ignored, or the
    search begins at D' + 1. V4: with the edge in 65,535 the next WAITs start behind the wrap."""
    one = Listing(0, rise - 291)
    now = one.slot
    one.add(op("NOW", n=30), d=now + 30)
    one.add(WAIT(0, 0), d=now + 30, end=first_slot(0, now + 32))  # low already: D' itself
    one.add(WAIT(0, 1, edge=True), d=rise, end=first_slot(0, rise + 2))
    one.add(WAIT(0, 1, edge=True), d=rise)  # the same edge again
    one.add(op("ADV", n=9), d=rise + 9)
    one.add(WAIT(0, 1), d=rise + 9)  # still high
    one.add(WAIT(0, 1, edge=True), d=rise + 41, end=first_slot(0, rise + 43))
    one.add(HALT)
    trace = run(tmp_path, one.words, start({0: 0}, rise - 291), rise + 80, pulses(1, [(rise, rise + 30), (rise + 41, rise + 70)]))
    one.check(trace)


def test_wait_ignores_everything_before_its_deadline(tmp_path):
    """D' = D + step may be far ahead. A pulse before it does not count, and the limit counts from D'.
    Bug: the search begins at σ, the step is ignored, the limit counts from σ."""
    one = Listing()
    one.load(5, 200)
    one.load(2, 50)
    now = one.slot
    one.add(op("NOW", n=3), d=now + 3)
    d = now + 203
    one.add(WAIT(0, 1, "A", to=2), d=d + 50, end=first_slot(0, d + 52))
    one.add(jmp("TO", one.pc + 2))
    one.skip(HALT)
    d += 250
    one.add(WAIT(0, 1, "A", to=2), d=d + 49, end=first_slot(0, d + 51))
    one.add(jmp("NTO", one.pc + 2))
    one.skip(HALT)
    one.add(HALT)
    pins = pulses(1, [(now + 10, now + 12), (now + 100, now + 202), (d - 40, d), (d + 49, d + 50)])
    trace = run(tmp_path, one.words, start({0: 0}), 700, pins)
    one.check(trace)


@pytest.mark.parametrize("limit,match,found,timeout", [
    (30, 30, 30, 1),  # both in the same cycle: the limit wins
    (30, 29, 29, 0),
    (30, 31, 30, 1),
    (0, 0, 0, 1),
    (1, 0, 0, 0),
    (1, 1, 1, 1),
])  # fmt: skip
@pytest.mark.parametrize("run_cycle", [9, 65509])
def test_limit_against_match(tmp_path, limit, match, found, timeout, run_cycle):
    """V3: t* is the smaller of match and limit, and the limit wins a draw. In all threads. V4: in the second run D' is
    65,533 to 65,536, so that the wrap lies between D' and t* in at least one thread if t* is not D'.
    Bug: a match that wins the draw, a limit of 0 taken for `no limit`, a limit off by one."""
    listings, pins, cycles = everywhere(run_cycle), [], {}
    for one in listings:
        one.add(map_in(2, f"uio{4 + one.thread}"))
        one.load(3, limit)
        now = one.slot
        one.add(op("NOW", n=9), d=now + 9)
        assert run_cycle == 9 or 65533 <= now + 9 <= 65536, f"bad test: D' = {now + 9}"
        cycles[one.thread] = now + 9 + match
        one.add(WAIT(2, 1, to=3), d=now + 9 + found, end=first_slot(one.thread, now + 9 + found + 2))
        one.add(jmp("TO" if timeout else "NTO", one.pc + 2))
        one.skip(HALT)
        one.add(jmp("NTO" if timeout else "TO", 0))  # not taken
        one.add(HALT)
    for c in sorted({0} | set(cycles.values())):
        pins.append(f"{c} ff {sum(16 << t for t in cycles if cycles[t] <= c):02x}")
    trace = run(tmp_path, programs(listings), start(BASES, run_cycle), run_cycle + 111, pins)
    for one in listings:
        one.check(trace)


def test_limits_on_a_quiet_line(tmp_path):
    """V4: limits of 0, 1, 32,767, 32,768 and 65,532 to 65,535 cycles are unsigned and exact, found by equality.
    Bug: a signed limit, an ordering test near 65,535 (ARCH 5.3)."""
    listings = [Listing(t, 9, 32 * t) for t in range(4)]
    for one, limits in zip(listings, ([65532], [65533, 0], [65534, 1], [65535])):
        for limit in limits:
            one.load(4, limit)
            now = one.slot
            one.add(op("NOW", n=5), d=now + 5)
            one.add(WAIT(3, 0, to=4), d=now + 5 + limit, end=first_slot(one.thread, now + 7 + limit))
            one.add(jmp("TO", one.pc + 2))
            one.skip(HALT)
        one.add(HALT)
    trace = run(tmp_path, programs(listings), start({l.thread: l.base for l in listings}), 66000)
    for one in listings:
        one.check(trace)
    signed = Listing()
    for limit in (32767, 32768):
        signed.load(4, limit)
        now = signed.slot
        signed.add(op("NOW", n=5), d=now + 5)
        signed.add(WAIT(3, 0, to=4), d=now + 5 + limit, end=first_slot(0, now + 7 + limit))
    signed.add(HALT)
    signed.check(run(tmp_path, signed.words, start({0: 0}), 66000))


def test_wait_longer_than_the_counter(tmp_path):
    """V4: a wait may last more than 65,536 cycles, also after its D' has come round again. ttt = 0 means no
    limit, even if r0 is not 0. Bug: cycles ignored again after half a turn of T, r0 used as the limit."""
    one = Listing()
    one.load(0, 100)
    one.add(op("NOW", n=5), d=one.slot + 5)
    rise = 100001
    one.add(WAIT(0, 1), d=rise, end=first_slot(0, rise + 2))
    one.add(jmp("NTO", one.pc + 2))
    one.skip(HALT)
    one.add(HALT)
    trace = run(tmp_path, one.words, start({0: 0}), rise + 40, pulses(1, [(rise, rise + 1)]))
    one.check(trace)


# --- snapshots ------------------------------------------------------------------------------------


def noise(cycles: int, seed: int) -> tuple[list[str], list[tuple[int, int]]]:
    """New random levels on all inputs in every cycle: a snapshot of a neighbouring cycle shows."""
    rng = random.Random(seed)
    levels = [(rng.randrange(256), rng.randrange(256)) for _ in range(cycles)]
    return [f"{c} {ui:02x} {uio:02x}" for c, (ui, uio) in enumerate(levels)], levels


def lanes(levels: list[tuple[int, int]], cycle: int, pins: list[str]) -> int:
    """S of ISA 4.3: bit n is the level of the pin of lane n in `cycle`."""
    return sum((levels[cycle][name.startswith("uio")] >> int(name[-1]) & 1) << n for n, name in enumerate(pins))


@pytest.mark.parametrize("seed", [11, 12])
def test_snapshot_cycle_and_when_it_can_be_seen(tmp_path, seed):
    """V5: SET and OUT look in cycle D' (late: in ε + 2). The instruction directly after the event still sees the
    older snapshot, the one after that the new one: ε + 8 ≤ σ. Bug: the snapshot of the slot, of D' - 1, or a new
    snapshot that is seen one instruction too early or too late."""
    pins, levels = noise(500, seed)
    listings = everywhere(9)
    for one in listings:
        names = [f"ui{one.thread}", f"uio{one.thread}", f"ui{7 - one.thread}", f"uio{7 - one.thread}"]
        for n, name in enumerate(names):
            one.add(map_in(n, name))
        old = 0  # no event yet: S = 0
        one.add(get(2, "S"), "r2=0000")
        for ahead in (0, 1, 2, 3, 4, 5, 6, 7, 30):
            now = one.slot
            one.add(op("NOW", n=4 + ahead), d=now + 4 + ahead)
            eps, looked, late = fits(now + 4, now + 4 + ahead)
            word = SET("----") if ahead % 2 else OUT("----", peek=True)
            one.add(word, faults=(LATE if late else 0) | (0 if ahead % 2 else UNDER), end=eps)
            one.add(get(1, "S"), f"r1={old:04x}")
            old = lanes(levels, looked, names)
            one.add(get(1, "S"), f"r1={old:04x}")
        one.add(HALT)
    trace = run(tmp_path, programs(listings), start(BASES), 500, pins)
    for one in listings:
        one.check(trace)


def test_snapshot_of_wait_is_that_of_its_result_cycle(tmp_path):
    """ISA 4.3: for WAIT the snapshot is that of t*, for every distance from t* to ε, 2 to 13 cycles. The next
    instruction still sees the older one. Bug: the snapshot of D' or of ε, or one that is seen too early."""
    pins, levels = noise(1600, 13)
    names = ["ui0", "ui1", "ui2", "uio7"]
    one = Listing()
    for n, name in enumerate(names):
        one.add(map_in(n, name))
    for rd, limit in ((1, 0), (2, 1), (3, 2), (4, 23)):
        one.load(rd, limit)
    old, distances = 0, set()
    for behind in (13, 12, 10, 7, 5, 2, 0):
        for register, limit in ((1, 0), (2, 1), (3, 2), (4, 23)):
            now = one.slot
            one.add(op("NOW", n=16 - behind), d=now + 16 - behind)
            for _ in range(3):
                one.add(NOP, "r0=0000")
            begin = now + 16 - behind
            hits = [t for t in range(begin, begin + limit) if levels[t][0] & 1]
            result = hits[0] if hits else begin + limit
            end = max(one.slot, first_slot(0, result + 2))
            distances.add(end - result)
            one.add(WAIT(0, 1, to=register), d=result, end=end)
            one.add(get(5, "S"), f"r5={old:04x}")
            old = lanes(levels, result, names)
            one.add(get(5, "S"), f"r5={old:04x}")
    assert distances == set(range(2, 14)), f"bad test: ε - t* is only {sorted(distances)}"
    one.add(HALT)
    trace = run(tmp_path, one.words, start({0: 0}), 1600, pins)
    one.check(trace)


def test_a_late_wait_in_every_other_respect(tmp_path):
    """ISA 4.5: in a late WAIT σ - 13 only takes the place of D'. The limit, TO, the draw between limit and match and the snapshot are as
    ever. ui0 is the line, the three other lanes see random levels. Bugs: TO = 0 because the WAIT was late, a snapshot of σ, of the
    old D' or of ε - 2, a limit that is not looked at in the first slot."""
    names = ["ui0", "ui3", "uio2", "ui6"]
    one, rises, old = Listing(), set(), 0
    _, levels = noise(1000, 15)
    for n, name in enumerate(names):
        one.add(map_in(n, name))
    # (limit, match), both counted from σ - 13; 11 is the last cycle that is known in σ
    for limit, match in [(0, None), (20, 0), (1, None), (20, 11), (5, 5), (5, 4), (11, None), (20, 12), (12, None), (20, 19), (20, 20), (20, 3)]:
        one.load(1, limit)
        now = one.slot
        one.add(op("NOW", n=0), d=now)
        for _ in range(3):
            one.add(NOP, "r0=0000")
        begin = one.slot - 13  # D' is now, 16 cycles before σ
        if match is not None:
            rises.add(begin + match)
        timeout = match is None or match >= limit
        result = begin + (limit if timeout else match)
        one.add(WAIT(0, 1, to=1), d=result, faults=LATE, end=max(one.slot, first_slot(0, result + 2)))
        for at in range(2):
            new = lanes([(ui & 0xFE | (c in rises), uio) for c, (ui, uio) in enumerate(levels)], result, names)
            one.add(get(2, "S"), f"r2={new if at else old:04x}")
        old = new
        one.add(jmp("TO" if timeout else "NTO", one.pc + 2))
        one.skip(HALT)
    one.add(HALT)
    pins = [f"{c} {ui & 0xFE | (c in rises):02x} {uio:02x}" for c, (ui, uio) in enumerate(levels)]
    one.check(run(tmp_path, one.words, start({0: 0}), 1000, pins))


def test_every_step_of_out_and_wait(tmp_path):
    """ISA 4.1: D' = D + step for all timed instructions, with A, B and C. Bug: OUT or WAIT with another table of steps than SET."""
    one = Listing()
    for rd, value in ((5, 24), (6, 41), (7, 58)):
        one.load(rd, value)
    one.add(op("PUT", s=5, p=1))
    one.add(op("NOW", n=12), d=one.slot + 12)
    for step, value in (("A", 24), ("B", 41), ("C", 58), ("", 0)):
        due = one.d + value
        one.add(WAIT(0, 1, step), d=due, end=max(one.slot, first_slot(0, due + 2)))  # ui0 is always 1: t* = D'
    one.add(op("NOW", n=12), d=one.slot + 12)
    for step, value in (("", 0), ("A", 24), ("B", 41), ("C", 58)):
        due = one.d + value
        one.add(OUT("----", step), d=due, end=max(one.slot, first_slot(0, due - 5)))
    one.add(HALT)
    one.check(run(tmp_path, one.words, start({0: 0}), one.slot + 8))


@pytest.mark.parametrize("behind", [13, 14, 16])
@pytest.mark.parametrize("level", [0, 1])
def test_a_level_from_before_the_oldest_cycle_is_no_edge(tmp_path, level, behind):
    """ISA 4.5: `edge` needs the other level in the cycle before, also for the first cycle that counts, σ - 13. The line has had the level
    since σ - 14, so only the change in σ - 4 matches. Bug: an edge that is assumed because the cycle before is not kept."""
    one = Listing()
    now = one.slot
    one.add(op("NOW", n=20 - behind), d=now + 20 - behind)
    for _ in range(4):
        one.add(NOP, "r0=0000")
    sigma = one.slot
    one.add(WAIT(0, level, edge=True), d=sigma - 4, faults=LATE if behind > 13 else 0)
    one.add(HALT)
    assert sigma - behind == now + 20 - behind, "bad test"
    pins = pulses(level, [(sigma - 14, sigma - 9), (sigma - 4, sigma)])
    one.check(run(tmp_path, one.words, start({0: 0}), sigma + 20, pins))


GET_ISR = 2  # selector, ISA 5.3


def test_the_next_instruction_sees_the_old_snapshot_even_if_it_waits(tmp_path):
    """ISA 4.3: S is read in slot σ, so the `in` flag of a SET that waits long still takes the older snapshot, and
    ISA 4.2, step 1. Bug: the flag read in slot ε, or with the new snapshot because time has passed."""
    pins, levels = noise(1200, 14)
    one = Listing()
    one.add(op("CFG", r=10, i=1))  # INLANE 1
    one.add(map_in(1, "ui5"))
    one.load(5, 61)
    one.add(op("NOW", n=8), d=one.slot + 8)
    seen, looked = [], []
    previous = 0
    for i in range(16):
        due = one.d + (61 if i else 0)
        end = first_slot(0, due - 5)
        seen.append(previous)  # the snapshot of the event before is not yet visible: the one before that
        one.add(SET("----", "A" if i else "", take=True), d=due, end=max(end, one.slot))
        looked.append(levels[due][0] >> 5 & 1)
        previous = looked[i - 1] if i else 0
    one.add(op("GET", d=1, p=GET_ISR), f"r1={sum(b << i for i, b in enumerate(seen)):04x}")
    one.add(HALT)
    trace = run(tmp_path, one.words, start({0: 0}), 1200, pins)
    one.check(trace)


def test_snapshot_uses_the_lanes_of_its_own_slot(tmp_path):
    """ISA 4.3 and V5: a CFG INn directly after the event does not change the snapshot that is under way; one directly
    before the event counts. The next WAIT already looks at the new pin, also at its past."""
    one = Listing()
    one.add(map_in(0, "ui1"))
    now = one.slot
    one.add(op("NOW", n=11), d=now + 11)
    one.add(map_in(0, "ui2"))  # counts for the SET that follows
    one.add(SET())
    assert one.slot == now + 12, "bad test"
    one.add(map_in(0, "ui3"))
    one.add(get(1, "S"), "r1=0001")  # ui2 is 1 and ui1, ui3 are 0 in cycle now + 11
    one.add(op("NOW", n=0), d=one.slot)
    d = one.d
    one.add(map_in(0, "ui4"))
    one.add(WAIT(0, 1), d=d + 1)  # ui4 was 1 in d + 1 only, before CFG and WAIT
    one.add(NOP, "r0=0000")
    one.add(get(1, "S"), "r1=0001")
    one.add(HALT)
    pins = ["0 00 00", f"{now + 11} 04 00", f"{now + 12} 0a 00", f"{d} 00 00", f"{d + 1} 10 00", f"{d + 2} 0f 00"]
    trace = run(tmp_path, one.words, start({0: 0}), 100, pins)
    one.check(trace)


def test_levels_before_cycle_0_are_1(tmp_path):
    """ARCH "Trace": both pin groups are ff before the first line of the pins file, and the history before cycle 0
    is 1. A WAIT that starts in slot 7 can look back to cycle -6. Bug: a history that starts with 0."""
    trace = run(tmp_path, {0: [WAIT(0, 1, edge=True), HALT]}, ["4 run 8"], 60, ["0 00 ff", "20 01 ff"])
    # Thread 3: σ = 7, D' = 0, σ - D' = 7. ui0 falls in cycle 0, so the first rising edge is that of cycle 20.
    same(trace.I, [f"I 7 23 3 00 {WAIT(0, 1, edge=True):04x} - 0014 00", "I 27 27 3 01 7d00 - 0014 00"], trace.about)
    trace = run(tmp_path, {0: [WAIT(0, 0, edge=True), HALT]}, ["4 run 8"], 60, ["0 00 ff"])
    # A falling edge in cycle 0 needs a 1 in cycle -1.
    same(trace.I, [f"I 7 7 3 00 {WAIT(0, 0, edge=True):04x} - 0000 00", "I 11 11 3 01 7d00 - 0000 00"], trace.about)
