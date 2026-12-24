"""modus_pins alone, every output in every cycle, against ARCH 5.2 to 5.4 and the port table "`modus_core` and `modus_pins`".

`play` compares with a reference; the directed tests also state the cycles and levels that follow from the table, so that a fault of the
reference cannot hide there. `test_random` has only the reference. The proofs in formal/ look at all inputs, but with registers of 0 or 1: here they begin as x."""
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from w6_rtl import Cycle, play  # noqa: E402

CLAIM = 16
QUIET = 40


def script(length: int, events: dict[int, Cycle]) -> list[Cycle]:
    return [events.get(c, Cycle()) for c in range(length)]


@pytest.mark.parametrize("thread", range(4))
def test_action_shows_in_its_cycle(tmp_path, thread):
    """P1. For each δ a uo and a uio pin change in exactly ε + 2 + δ, both in the same cycle, value and enable together. Bugs: one cycle early or late for some δ
    or thread; an enable that comes later than its value; a second action, one slot after one with δ = 3, that is lost."""
    a, events, expected = thread + 4, {}, []
    events[a], events[a + 4] = Cycle(cfg=(0, CLAIM + 6)), Cycle(cfg=(3, CLAIM + 8 + 2))
    e, level = a + 8, 0
    for delay in (0, 1, 2, 3, 3, 0, 3, 2, 1, 0):
        events[e] = Cycle(act=(delay, {0: str(level), 3: str(level)}))
        expected.append((e + 2 + delay, level))
        e, level = e + 4, 1 - level
    rows = play(tmp_path, script(e + 12, events))
    changes = [(c, int(rows[c]["uo_out"][1])) for c in range(1, len(rows)) if rows[c]["uo_out"] != rows[c - 1]["uo_out"]]
    assert changes == expected, f"thread {thread}: uo[6]: expected changes (cycle, level) {expected}, got {changes}"
    uio = [(c, int(rows[c]["uio_out"][5])) for c in range(expected[0][0], len(rows)) if c == expected[0][0] or rows[c]["uio_out"] != rows[c - 1]["uio_out"]]
    assert uio == expected, f"thread {thread}: uio[2]: expected (cycle, level) {expected}, got {uio}"
    first = next(c for c, row in enumerate(rows) if row["uio_oe"] != "00000000")
    assert first == expected[0][0], f"thread {thread}: uio_oe[2]: expected 1 from cycle {expected[0][0]} on, got it in {first}"


def test_release(tmp_path):
    """ARCH 5.2: a release turns only the enable of a uio pin off and drives a uo pin to 1. Bugs: a release that drives a 1 for a cycle or clears the value; a
    uo pin that keeps its 0."""
    events = {4: Cycle(cfg=(0, CLAIM + 0)), 8: Cycle(cfg=(1, CLAIM + 8)), 12: Cycle(cfg=(2, CLAIM + 9))}
    events |= {16: Cycle(act=(0, {0: "0", 1: "0", 2: "1"})), 20: Cycle(act=(0, {0: "z", 1: "z", 2: "z"})), 24: Cycle(act=(0, {1: "0"}))}
    rows = play(tmp_path, script(40, events))
    for c, expected in ((17, "11111111 00000000 00000000"), (18, "11111110 00000010 00000011"), (21, "11111110 00000010 00000011"), (22, "11111111 00000010 00000000"), (26, "11111111 00000010 00000001")):
        actual = " ".join(rows[c][name] for name in ("uo_out", "uio_out", "uio_oe"))
        assert actual == expected, f"cycle {c}: uo_out uio_out uio_oe: expected {expected}, got {actual}"


def test_lower_lane_wins(tmp_path):
    """isa.md 5.4: two lanes on one pin. Only touched lanes count. Bugs: the higher lane wins; a lane that is kept hides one that is not."""
    events = {4 + 4 * lane: Cycle(cfg=(lane, CLAIM + 3)) for lane in range(4)}
    cases = [({0: "0", 1: "1", 2: "1", 3: "1"}, "0"), ({1: "1", 2: "0", 3: "0"}, "1"), ({2: "0", 3: "1"}, "0"), ({3: "1"}, "1")]
    events |= {20 + 4 * i: Cycle(act=(0, lanes)) for i, (lanes, _) in enumerate(cases)}
    rows = play(tmp_path, script(QUIET + 8, events))
    for i, (lanes, level) in enumerate(cases):
        actual = rows[22 + 4 * i]["uo_out"][4]
        assert actual == level, f"uo[3] in cycle {22 + 4 * i} after {lanes}: expected {level}, got {actual}"


def test_owners(tmp_path):
    """P6 and ARCH 5.4. Thread 0 claims uo[0]; thread 1 is refused, also in the cycle in which thread 0 stops, and gets the pin one slot later. uo[5] is refused to all.
    A refused CFG leaves the lane on its old pin; an unmapped lane does nothing, but the claim stays. Bugs: a claim that takes a pin; one that is seen too early."""
    events = {
        4: Cycle(cfg=(0, CLAIM + 0)), 5: Cycle(cfg=(1, CLAIM + 1)), 9: Cycle(cfg=(1, CLAIM + 0)), 13: Cycle(act=(0, {1: "0"})), 12: Cycle(cfg=(2, CLAIM + 5)),
        16: Cycle(cfg=(0, 0)), 17: Cycle(cfg=(0, CLAIM + 0)), 20: Cycle(act=(0, {0: "0", 2: "0"})), 25: Cycle(cfg=(0, CLAIM + 0), stop=1), 29: Cycle(cfg=(0, CLAIM + 0)),
        33: Cycle(act=(1, {0: "0"})), 37: Cycle(cfg=(3, 5)), 41: Cycle(cfg=(4, CLAIM + 5)), **{c: Cycle(cfg=(1, CLAIM + 5)) for c in (45, 46, 47)},
    }  # fmt: skip
    rows = play(tmp_path, script(50, events))
    expected = {4: "0", 5: "0", 9: "1", 12: "1", 16: "0", 17: "1", 25: "1", 29: "0", 37: "0", 41: "0", 45: "1", 46: "1", 47: "1"}
    actual = {c: rows[c]["cfg_refused"] for c in expected}
    assert actual == expected, f"cfg_refused by cycle: expected {expected}, got {actual}"
    for c, uo in ((15, "11111101"), (24, "11111101"), (35, "11111101"), (36, "11111100")):
        assert rows[c]["uo_out"] == uo, f"cycle {c}: uo_out: expected {uo}, got {rows[c]['uo_out']}"


@pytest.mark.parametrize("since", range(1, 9))
def test_stop(tmp_path, since):
    """ARCH, port `stop`: 1 to 8 cycles after an action with δ = 3 and a CFG INn. The pins are at rest in the next cycle, and action, snapshot and mapping are dropped,
    also on the edge on which they would arrive; S is 0. ui[0] is 0 and all other inputs are 1: look and, after a new start, a snapshot show that the input lanes are on ui[0],
    and an action then moves no pin. Another thread stops with it, a third goes on. Bugs: something that arrives after the stop; a lane that stays mapped; a stop of one thread only."""
    events = {}
    for t in range(3):
        events |= {4 + t: Cycle(cfg=(0, CLAIM + t)), 8 + t: Cycle(cfg=(1, CLAIM + 8 + t)), 12 + t: Cycle(cfg=(5, 9)), 16 + t: Cycle(act=(0, {0: "0", 1: "1"})), 20 + t: Cycle(act=(0, {}))}
    events |= {28 + t: Cycle(act=(3, {0: "1", 1: "0"})) for t in range(3)} | {32 + t: Cycle(cfg=(4, 12)) for t in range(3) if 32 + t < 28 + since}
    s = 28 + since
    if s in (28, 29, 30):  # nothing executes for a stopped thread
        events.pop(s) if s % 4 < 2 else None
    events = {c: e for c, e in events.items() if c < s or c % 4 == 2}
    events[s] = Cycle(act=events[s].act, cfg=events[s].cfg, stop=0b0011) if s in events else Cycle(stop=0b0011)
    events |= {48 + t: Cycle(act=(0, {0: "0", 1: "1"})) for t in range(2)}  # started again
    cycles = [Cycle(**{**vars(cycle), "pads": 0xFFFE}) for cycle in script(60, events)]
    rows = play(tmp_path, cycles)
    assert rows[28]["snap"] == "0010", f"before the stop: snap of the action in 20, lane 1 on uio[1]: expected 0010, got {rows[28]['snap']}"
    for c in range(s + 1, 60):
        actual = rows[c]["uo_out"][6:] + rows[c]["uio_out"][6:] + rows[c]["uio_oe"][6:]
        assert actual == "110000", f"stop in {s}: cycle {c}: uo[1:0] uio_out[1:0] uio_oe[1:0] at rest: expected 110000, got {actual}"
        if c % 4 < 2:
            assert rows[c]["snap"] == "0000", f"stop in {s}: cycle {c}: snap: expected 0000, got {rows[c]['snap']}"
            assert rows[c]["look"] == "0" * 13, f"stop in {s}: cycle {c}: look of lane 0, on ui[0]: expected 13 times 0, got {rows[c]['look']}"
    assert rows[50]["uo_out"][5] == "1" and rows[34]["uo_out"][5] == "0" and rows[35]["uo_out"][5] == "1", "thread 2 does not stop: uo[2] rises in cycle 35 = 30 + 2 + 3"


@pytest.mark.parametrize("at", ["act0", "act1", "act2", "act3", *(f"age{a}" for a in range(2, 14))])
def test_snapshot(tmp_path, at):
    """P4. Lane 0 on ui[7], lane 1 on uio[3], lane 2 on ui[0], lane 3 on uio[7]. Their level is 1 only in cycle D', so a snapshot of any other cycle is 0. It is visible in
    ε + 8 and not in ε + 4, although a CFG INn moves the lanes in ε + 4 and another instruction with a snapshot follows. Bugs: a wrong cycle for one δ or age;
    the new mapping; a snapshot that is visible too early or late."""
    e, number = 33, int(at[3:])
    due = e + 2 + number if at[:3] == "act" else e - number
    events = {5 + 4 * i: Cycle(cfg=(4 + i, pin)) for i, pin in enumerate((7, 11, 0, 15))}
    events[e] = Cycle(act=(number, {})) if at[:3] == "act" else Cycle(snap=number)
    events[e + 4], events[e + 8] = Cycle(cfg=(4, 1)), Cycle(act=(0, {}))
    cycles = script(e + 24, events)
    wanted = 0x8881
    for c, cycle in enumerate(cycles):
        cycles[c] = Cycle(**{**vars(cycle), "pads": wanted if c == due else 0xFFFF ^ wanted})
    rows = play(tmp_path, cycles)
    for c, expected in ((e + 4, "0000"), (e + 8, "1111"), (e + 12, "1111"), (e + 16, "0001")):  # the last is of e + 10, with lane 0 on ui[1]
        assert rows[c]["snap"] == expected, f"{at} in ε = {e}, levels 1 only in {due}: snap in cycle {c}: expected {expected}, got {rows[c]['snap']}"


@pytest.mark.parametrize("pin", range(16))
def test_look_and_host_pins(tmp_path, pin):
    """One pin is 1 in four single cycles and 0 in all others; the other 15 pins have the opposite level, so a level of any of them in its place is wrong. A pulse is in look[k] 2 + k cycles
    later and in host_pins 2 cycles later (port table, last rule). A thread has a slot in every 4th cycle, so the pulses have all four distances to it: each of look[0] to look[12] sees one.
    CFG INn is in force from x + 4 on. Bugs: exchanged pins; one synchroniser register too few or too many, for look or for host_pins; a history that is one cycle short."""
    pulses = (21, 38, 55, 72)
    cycles = script(90, {4: Cycle(cfg=(6, pin))})
    for c, cycle in enumerate(cycles):
        cycles[c] = Cycle(**{**vars(cycle), "look": 2, "pads": 1 << pin if c in pulses else 0xFFFF ^ 1 << pin})
    rows = play(tmp_path, cycles)
    for c in range(16, 90, 4):  # slots of thread 0; look[12] in 16 is cycle 2
        expected = "".join("1" if c - 2 - k in pulses else "0" for k in reversed(range(13)))
        assert rows[c]["look"] == expected, f"pin {pin} was 1 only in cycles {pulses}: look in {c}: expected {expected}, got {rows[c]['look']}"
    for c in range(2, 90):
        expected = "".join("1" if (host == pin) == (c - 2 in pulses) else "0" for host in (6, 5, 4))
        assert rows[c]["host_pins"] == expected, f"pin {pin} was 1 only in cycles {pulses}, the others 0 only then: host_pins in {c}: expected {expected}, got {rows[c]['host_pins']}"


@pytest.mark.parametrize("seed", range(6))
def test_random(tmp_path, seed):
    """4,000 cycles in which four threads start, stop, claim the same few pins and act as often as they can, with resets in between. Bugs: whatever two threads or two
    instructions do to each other."""
    rng = random.Random(600 + seed)
    few = rng.sample([p for p in range(16) if p != 5], 5) + [5]
    run, age, cycles, n = [0] * 4, [8] * 4, [], 0
    for _ in range(4000):
        if rng.random() < 0.002:
            cycles += [Cycle(rst_n=0)] * rng.randint(1, 3)
            run, age, n = [0] * 4, [8] * 4, 0
        i = Cycle(pads=rng.getrandbits(16), miso=rng.getrandbits(1), look=rng.randrange(4))
        for t in range(4):
            age[t] += 1
            if n > 0 and age[t] >= 8 and rng.random() < (0.02 if run[t] else 0.2):
                i.stop |= run[t] << t
                run[t], age[t] = 1 - run[t], 0
        x = n % 4
        if run[x] and age[x] >= 3:
            kind = rng.random()
            if kind < 0.5:
                i.act = rng.randrange(4), {lane: rng.choice("01z") for lane in range(4) if rng.random() < 0.6}
            elif kind < 0.65:
                i.snap = rng.randint(2, 13)
            elif kind < 0.85:
                i.cfg = rng.randrange(4), rng.choice(few) + CLAIM * (rng.random() < 0.85)
            elif kind < 0.95:
                i.cfg = rng.randrange(4, 8), rng.choice(few)
        cycles.append(i)
        n += 1
    play(tmp_path, cycles)
