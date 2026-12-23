"""The actions of the host, in their exact cycles: ARCH "Trace", "Host", and section 7."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from w2_bench import (  # noqa: E402
    CFG, HALT, ILL, LATE, NOP, OUT, OVER, PIN, SET, UNDER, WAIT, Listing, first_slot, get, jmp, launch, map_in, map_out, names_line, op, pin_records, run, same, shifter, start, started, write_inputs,
)  # fmt: skip

PULL, PUSH = op("PULL"), op("PUSH")
SPIN = [0x8000]  # JMP AL, 0


# --- run, entry, stop -----------------------------------------------------------------------------


@pytest.mark.parametrize("k", [9, 10, 11, 12])
def test_first_slot_and_last_slot(tmp_path, k):
    """A start in k has its first slot in or after k + 3, a stop in s leaves nothing in or after s. ENTRY counts as it was
    in the last cycle with RUN = 0 and may change later. Bug: k + 4, a slot in s itself, ENTRY read again."""
    for stop in range(k + 20, k + 24):
        host = [f"{k - 2 * t - 2} entry {t} {16 * t + 1:02x}" for t in (3, 2, 1, 0)] + [f"{k} run f", f"{k + 2} entry 0 05", f"{stop} run 0"]
        trace = run(tmp_path, [NOP] * 80, host, k + 60)
        for t in range(4):
            slots = range(started(t, k), stop, 4)
            expected = [f"I {c} {c} {t} {16 * t + 1 + i:02x} 6000 r0=0000 0000 00" for i, c in enumerate(slots)]
            same(trace.thread(t), expected, f"thread {t}, run in {k}, stop in {stop}")


def test_run_changes_only_the_bits_that_differ(tmp_path):
    """A bit that stays 1 goes on, one that stays 0 does not start. Bug: `run` that restarts every thread of MASK."""
    trace = run(tmp_path, [NOP] * 100, ["4 run 1", "12 run 3", "24 run 6", "36 run 2"], 60)
    ranges = {0: (8, 24), 1: (17, 60), 2: (30, 36), 3: (0, 0)}  # k + 3 = 7, 15, 27; the first slots from there on
    for t, (first, end) in ranges.items():
        expected = [f"I {c} {c} {t} {i:02x} 6000 r0=0000 0000 00" for i, c in enumerate(range(first, end, 4))]
        same(trace.thread(t), expected, f"thread {t}")


@pytest.mark.parametrize("k", range(30, 39))
def test_stop_drops_the_pin_action(tmp_path, k):
    """From k + 1 on the pins are at rest. The action for cycle 36 of a SET that ended in 32 still shows if k is at least 36.
    If the stop leaves the same edge, in k = 35, the stop wins. Bugs: an action that arrives after the stop, pins
    at rest one cycle early or late, a uio value that stays 1, owners that stay."""
    words = [map_out(0, "uo0"), map_out(1, "uio0"), op("NOW", n=8), SET("01--"), op("NOW", n=8), SET("10--"), HALT]
    host = ["9 run 1", f"{k} run 0", f"{k + 2} entry 1 07", f"{k + 8} run 2"]
    words += [map_out(0, "uo0"), map_out(1, "uio0"), HALT]
    trace = run(tmp_path, words, host, 80)
    changes = [(28, {"uo0": 0, "uio0": 1})]  # slots 12, 16, 20, 24
    changes += [(36, {"uo0": 1, "uio0": 0})] if k >= 36 else []  # slots 28, 32
    changes.append((k + 1, {"uo0": "rest", "uio0": "rest"}))
    same(trace.P, pin_records(changes), f"stop in {k}")
    # Another thread can claim the pins now: no PIN fault.
    assert [line.split()[8] for line in trace.thread(1)] == ["00"] * 3, f"stop in {k}: expected free pins, got {trace.thread(1)}"


@pytest.mark.parametrize("name", ["uo0", "uio0"])
@pytest.mark.parametrize("thread", [1, 2, 3])
def test_claim_around_the_stop_of_the_owner(tmp_path, thread, name):
    """ARCH "modus_core and modus_pins": the owner is looked up as it is at the beginning of the cycle, so a claim in the cycle k
    in which `run` stops the owner is still refused; one in k + 1 is accepted. Thread 0 owns the pin and holds it at 0, another
    thread claims it in x and again in x + 4. Bugs: owners freed at the beginning of k, or only after k + 1; a refused claim that is
    remembered and comes into force later, or that keeps the next one from being accepted."""
    owner = [map_out(0, name), op("NOW", n=8), SET("0---"), jmp("AL", 3)]  # slots 12, 16, 20: the pin is 0 from 24 on
    x = first_slot(thread, 40)
    for k in (x - 1, x, x + 1, x + 3, x + 4):
        one = Listing(thread, 9, 64)
        while one.slot < x:
            one.add(NOP, "r0=0000")
        one.add(map_out(0, name), faults=PIN if k >= x else 0)
        one.add(map_out(0, name), faults=PIN if k >= x + 4 else 0)
        one.add(op("NOW", n=8), d=one.slot + 8)
        one.add(SET("0---"))  # moves the pin only if one of the claims was accepted
        one.add(HALT)
        changes = [(24, {name: 0}), (k + 1, {name: "rest"})]
        changes += [(one.d, {name: 0})] if k < x + 4 else []
        host = ["5 entry %d 40" % thread, f"9 run {1 | 1 << thread:x}", f"{k} run {1 << thread:x}"]
        trace = run(tmp_path, {0: owner, 64: one.words}, host, one.slot + 8)
        about = f"thread {thread} claims {name} in {x} and {x + 4}, its owner is stopped in {k}"
        same(trace.thread(thread), one.records, about)
        same(trace.P, pin_records(changes), about)


@pytest.mark.parametrize("when", ["LD", "CFG", "SET", "WAIT"])
@pytest.mark.parametrize("after", [1, 2, 3, 4])
def test_everything_has_its_start_value_after_a_stop(tmp_path, when, after):
    """V6a. The first program leaves something in every part of the state and is stopped 1 to 4 cycles after the slot of its
    last instruction, which is still waiting if it is the WAIT; the second one looks. The records of the first program are
    checked too, so that the last instruction has really run. Bug: any register, flag, lane, threshold, FIFO or snapshot
    that survives, or a late result that arrives in the fresh state."""
    last = {"LD": op("LD", d=0, s=4, o=0), "CFG": map_in(0, "ui6"), "SET": SET("0000"), "WAIT": WAIT(2, 0)}[when]
    one = Listing(2, 13)
    for r in range(8):
        one.add(op("LDI", d=r, i=r + 1), f"r{r}={r + 1:04x}")
    for word in [*(map_in(n, "ui1") for n in range(4)), CFG("INLANE", 3), CFG("OSR", shifter(5, True, True)), CFG("ISR", shifter(3, True, True))]:
        one.add(word)
    one.add(op("LDI", d=4, i=0x33), "r4=0033")
    for word in (op("ST", d=4, s=4, o=0), op("PUT", s=4, p=1), op("BIT"), PUSH, op("PUT", s=4, p=1)):
        one.add(word)
    one.add(op("NOW", n=0), d=one.slot)
    one.add(WAIT(1, 1, to=3))  # ui1 is 1 in cycle D'
    one.add(op("NOW", n=0), d=one.slot)
    # ui1 stays 1, so the limit r5 = 6 decides: t* = D' + 6. σ is D' + 4, so ε is D' + 8, the second slot. TO = 1.
    one.add(WAIT(1, 0, to=5), d=one.d + 6, end=one.slot + 4)
    for word in (op("CMPI", d=1, i=2), op("IN", l=1), op("BIT"), map_out(0, "uo0")):  # Z = 1, LB = 1
        one.add(word)
    one.add(map_out(1, "uo5"), faults=PIN)
    for word in (map_out(1, "uo1"), map_out(2, "uio1"), map_out(3, "uio2")):
        one.add(word)
    one.add(op("NOW", n=8), d=one.slot + 8)
    one.add(SET("0110"))
    changes = [(one.d, {"uo0": 0, "uo1": 1, "uio1": 1, "uio2": 0})]
    one.add(op("NOW", n=8), d=one.slot + 8)
    at = one.slot  # the slot of `last`; the thread is stopped in at + 1 to at + 4, and D is at + 4
    stop = at + after
    if when == "WAIT":
        one.skip(last)  # ui1 is never 0: it waits until the stop and leaves no record
    else:
        # A word that is loaded is dropped if the first cycle with RUN = 0 is x + 1 or x + 2 (ARCH "Trace").
        one.add(last, ("r0=----" if after <= 2 else "r0=0033") if when == "LD" else "-")
    if when == "SET" and after == 4:
        changes.append((at + 4, {"uo0": 0, "uo1": 0, "uio1": 0, "uio2": 0}))  # in the stop cycle itself: still seen
    changes.append((stop + 1, {name: "rest" for name in ("uo0", "uo1", "uio1", "uio2")}))
    one.skip(HALT)  # its slot would be at + 4: never reached
    dirty, first = one.words, one.records
    look, expected = len(dirty), []
    slot = started(2, stop + 10)

    def add(word: int, reg: str = "-", d: int = 0, faults: int = 0, end: int = 0, more: int = 1) -> None:
        nonlocal slot, look
        eps = end or slot
        expected.append(f"I {slot} {eps} 2 {look:02x} {word:04x} {reg} {d:04x} {faults:02x}")
        fresh.append(word)
        slot, look = eps + 4, look + more
        fresh.extend([HALT] * (more - 1))

    fresh: list[int] = []
    for condition in ("Z", "TO", "LB", "RXF", "OSN", "P0", "P1", "P2", "P3"):
        add(jmp(condition, 255))
    for r in range(8):
        add(op("ADDI", d=r, i=0), f"r{r}=0000")
    for n, source in enumerate(("D", "OSR", "ISR", "S")):
        add(get(n, source), f"r{n}=0000")
    add(SET("0000"), faults=LATE)  # D = 0 is long ago; no lane is mapped
    add(op("BIT"), faults=UNDER)  # LB = 1: no auto-pull, though TX has a word
    add(NOP, "r0=0000")
    # The lanes are on ui0 again, which is 0, while ui1 to ui7 are 1.
    add(get(1, "S"), "r1=0000")
    # Threshold 16, LSB first, no auto: OSR = 8000 gives a 0 first, still has a bit after 15, then gives a 1 and is empty.
    add(op("LDIH", d=2, i=0x80), "r2=8000")
    add(op("PUT", s=2, p=1))
    add(op("BIT"))
    add(jmp("NLB", look + 2), more=2)
    for _ in range(14):
        add(op("BIT"))
    add(jmp("OSN", look + 2), more=2)
    add(op("BIT"))
    add(jmp("LB", look + 2), more=2)
    add(jmp("OSN", 255))
    # The input side, INLANE 0: bits 1, 0, 0 by IN and a fourth one, 1, by the flag, which uses lane 0. LSB first that is 9.
    # Twelve more zeros make 16 bits, and without auto-push RX stays empty (STAT below).
    add(map_in(0, "ui1"))
    add(SET(), faults=LATE)
    add(NOP, "r0=0000")
    for lane in (0, 1, 1):
        add(op("IN", l=lane))
    add(SET(take=True), faults=LATE)
    add(get(1, "ISR"), "r1=0009")
    for _ in range(12):
        add(op("IN", l=1))
    add(get(1, "ISR"), "r1=0009")
    # A toggle right after the claim: LSn is 1 on uo.
    for lane, name in enumerate(("uo0", "uo1", "uio1", "uio2")):
        add(map_out(lane, name))
    d = slot + 8
    add(op("NOW", n=8), d=d % 65536)
    add(SET("tttt"), d=d % 65536)
    add(HALT, d=d % 65536)
    host = [*(f"{1 + 2 * i} tx 2 ffff" for i in range(4)), "13 run 4", f"{stop} run 0", f"{stop + 2} stat 2", f"{stop + 4} rx 2",
            f"{stop + 6} entry 2 {len(dirty):02x}", f"{stop + 8} tx 2 0000", f"{stop + 10} run 4", f"{slot + 4} stat 2"]  # fmt: skip
    trace = run(tmp_path, [*dirty, *fresh], host, slot + 20, ["0 fe ff"])
    same(trace.thread(2), first + expected, f"stopped {after} after the slot {at} of {when}, second start from address {len(dirty):02x} on")
    same(trace.H, [f"H {stop + 2} stat 2 0000", f"H {stop + 4} rx 2 0000", f"H {slot + 4} stat 2 00e5"], "STAT and RX after the stop")
    # Only the claimed lanes move a pin: the lanes of the first run are gone, so SET 0000 changed nothing.
    same(trace.P, [*pin_records(changes), f"P {d} fc 00 00"], f"pins, stopped {after} after {when}")


@pytest.mark.parametrize("lane", range(4))
def test_output_lanes_are_unmapped_after_a_stop(tmp_path, lane):
    """ARCH "modus_core and modus_pins", `stop`: "its lanes are unmapped". The lane drove uo0 and uio1 in turn before the stop. Then
    another lane of the same thread claims both pins, so that they have the right owner again, and the old lane must move
    nothing. Bug: a mapping that survives the stop, which no pin shows as long as the pin has no owner."""
    other = (lane + 1) % 4
    only = lambda n, code: "".join(code if i == n else "-" for i in range(4))  # noqa: E731
    for name in ("uo0", "uio1"):
        first = [map_out(lane, name), op("NOW", n=8), SET(only(lane, "0")), HALT]  # slots 12, 16, 20: 0 from 24 on
        one = Listing(0, 41, 16)
        one.add(map_out(other, name))
        one.add(op("NOW", n=8), d=one.slot + 8)
        one.add(SET(only(lane, "0")))  # this lane has no pin
        one.add(op("NOW", n=8), d=one.slot + 8)
        one.add(SET(only(other, "0")))
        changes = [(24, {name: 0}), (33, {name: "rest"}), (one.d, {name: 0})]
        one.add(HALT)
        trace = run(tmp_path, {0: first, 16: one.words}, ["9 run 1", "32 run 0", "34 entry 0 10", "41 run 1"], one.slot + 8)
        about = f"lane {lane} had {name} before the stop in 32, lane {other} has it now"
        same(trace.I[4:], one.records, about)
        same(trace.P, pin_records(changes), about)


def test_a_stop_drops_the_result_of_a_load(tmp_path):
    """`----` if the first cycle with RUN = 0 is x + 1 or x + 2, else the word. Bug: x + 3, a word that is shown, or one that the stop of another thread drops."""
    x = 24  # LDI, LDI, ST, LD from slot 12 on
    for stop, value in ((x + 1, "----"), (x + 2, "----"), (x + 3, "0007"), (x + 4, "0007")):
        words = [op("LDI", d=1, i=7), op("LDI", d=2, i=9), op("ST", d=1, s=2, o=3), op("LD", d=6, s=2, o=3), NOP]
        trace = run(tmp_path, words, ["9 run 1", f"{stop} run 0"], 60)
        same(trace.I[3:], [f"I {x} {x} 0 03 {words[3]:04x} r6={value} 0000 00"], f"LD in {x}, stop in {stop}")
        after = run(tmp_path, words, ["9 run 1"], stop)
        assert after.I[3].split()[6] == "r6=0007", f"end of the run in {stop}: that is no stop, expected r6=0007, got {after.I[3]!r}"
        # The stop of another thread drops nothing here.
        other = run(tmp_path, {0: words, 64: [NOP] * 20}, ["7 entry 1 40", "9 run 3", f"{stop} run 1"], 60)
        same(other.thread(0)[3:4], [f"I {x} {x} 0 03 {words[3]:04x} r6=0007 0000 00"], f"LD of thread 0 in {x}, stop of thread 1 in {stop}")


def test_waiting_instruction_leaves_no_record_when_stopped(tmp_path):
    """ARCH "Trace": no record at the end of the run or of the thread. But LATE of a WAIT is in STAT from σ + 1 on
    (ISA 4.5). Bug: a record at the stop, LATE only at the end."""
    words = [WAIT(0, 1), HALT]
    host = ["57 run 1", "59 stat 0", "61 stat 0", "65 stat 0", "80 run 0", "82 stat 0", "88 run 1"]
    trace = run(tmp_path, words, host, 120, ["0 fe ff"])
    same(trace.lines, ["H 59 stat 0 0040", "H 61 stat 0 0041", "H 65 stat 0 0041", "H 82 stat 0 0000"], "a WAIT without an end")


# --- FIFOs, STAT, clear ---------------------------------------------------------------------------


def test_tx_can_be_seen_from_its_cycle_on(tmp_path):
    """`k tx`: the word is there in k. A thread that looks in slot k sees it, one in k - 1 does not. Bug: one cycle off."""
    for k in (20, 21, 24):
        trace = run(tmp_path, [jmp("TXE", 0), PULL, get(1, "OSR"), HALT], ["9 run 1", f"{k} tx 0 1a2b"], 60)
        seen = first_slot(0, k)
        polls = [f"I {c} {c} 0 00 8700 - 0000 00" for c in range(12, seen + 1, 4)]
        rest = [f"I {seen + 4} {seen + 4} 0 01 7800 - 0000 00", f"I {seen + 8} {seen + 8} 0 02 7081 r1=1a2b 0000 00", f"I {seen + 12} {seen + 12} 0 03 7d00 - 0000 00"]
        same(trace.I, polls + rest, f"tx in {k}")


@pytest.mark.parametrize("k", [24, 25, 26])
def test_a_word_for_a_full_tx_is_lost(tmp_path, k):
    """Lost if TX is full in k - 1, even if the thread takes a word in this cycle (ARCH 4.2). PULL is in slot 24: a word of
    25 meets a full TX, one of 26 does not. In 24 TX is full as well. Bug: pop before push."""
    lost = k <= 25
    host = [f"{1 + 2 * i} tx 0 000{i + 1}" for i in range(4)] + ["9 run 1", f"{k} tx 0 0005", "30 stat 0"]
    words = [NOP, NOP, NOP, *[PULL, get(1, "OSR")] * 5, HALT]
    trace = run(tmp_path, words, host, 90)
    values = [r["reg"] for pc in range(4, 13, 2) for r in trace.at(pc)]
    assert values == [1, 2, 3, 4, 4 if lost else 5], f"tx in {k}: expected the fifth word to be {'lost' if lost else 'kept'}, got {values}"
    # In 30 one word has gone: 3 are left, or 4 with the new one. RUN is bit 6.
    same(trace.H, [f"H 30 stat 0 {(0x40 | (3 if lost else 4) << 7):04x}"], f"STAT after tx in {k}")


@pytest.mark.parametrize("offset", [-1, 0, 1])
@pytest.mark.parametrize("held", range(5))
@pytest.mark.parametrize("way", ["PUSH", "IN", "SET"])
def test_rx_around_the_cycle_of_a_push(tmp_path, way, held, offset):
    """ARCH 4.2 and 7, "Simultaneous events", V6: `rx` in the cycle x of a push, one before and one after, with 0 to 4 words in RX.
    Both see the state at the beginning of x: `rx` of an empty RX gives 0000 and leaves the word that arrives, and a push into
    a full RX is lost and sets OVER though a word is read. All words differ and none is 0000. The push is PUSH, the last bit of
    an auto-push by IN, or that of the `in` flag, which belongs to slot σ while its SET waits until σ + 20 (ISA 4.2, step 1).
    Bugs: push before pop or pop before push, a word that is lost or read twice, the flag done in ε."""
    one = Listing(0, 9)
    one.add(op("NOW", n=8), d=one.slot + 8)
    one.add(SET())
    one.add(NOP, "r0=0000")  # S[0] = 1 from here on: ui0 is always 1
    words = [(2 << n) - 1 for n in range(held)]  # n + 1 ones, LSB first: 0001, 0003, 0007, 000f
    for n in range(held):
        for _ in range(n + 1):
            one.add(op("IN", l=0))
        one.add(PUSH)
    one.add(CFG("ISR", shifter(16 if way == "PUSH" else 5, auto=way != "PUSH")))
    for _ in range(5 if way == "PUSH" else 4):
        one.add(op("IN", l=0))
    one.add(op("NOW", n=28), d=one.slot + 28)
    x = one.slot
    lost = held == 4 and offset >= 0  # room only if a word was read before x
    if way == "SET":
        one.add(SET(take=True), end=x + 20, faults=OVER if lost else 0)  # D' = x + 24, ε >= D' - 5
    else:
        one.add(PUSH if way == "PUSH" else op("IN", l=0), faults=OVER if lost else 0)
    one.add(HALT)
    # What the first `rx` gives: the oldest word, or, if there was none, the new one only if it is a cycle later.
    left = words + ([] if lost else [0x001F])
    first = left.pop(0) if held or offset > 0 else 0
    cycles = [x + offset + 2 * i for i in range(7)]
    results = ([first, *left] + [0] * 7)[:7]
    trace = run(tmp_path, one.words, ["9 run 1", *(f"{c} rx 0" for c in cycles)], x + 40)
    about = f"{way} in {x} with {held} words in RX, first rx in {x + offset}"
    same(trace.I, one.records, about)
    same(trace.H, [f"H {c} rx 0 {w:04x}" for c, w in zip(cycles, results)], about)


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_full_rx_seen_by_a_jump_around_an_rx(tmp_path, offset):
    """ARCH 7, "Simultaneous events": JMP RXF in slot x and `rx` in the same cycle both see the state at the beginning of x, so RX is still
    full; only an `rx` in x - 1 makes the condition false. Bug: a condition that is evaluated after the host has read."""
    one = Listing(0, 9)
    for _ in range(4):
        one.add(PUSH)
    x = one.add(NOP, "r0=0000") + 4
    one.add(jmp("RXF", one.pc + 2))
    one.add(NOP, "r0=0000") if offset < 0 else one.skip(NOP)
    one.add(HALT)
    trace = run(tmp_path, one.words, ["9 run 1", f"{x + offset} rx 0"], x + 20)
    same(trace.I, one.records, f"JMP RXF in {x}, rx in {x + offset}")
    same(trace.H, [f"H {x + offset} rx 0 0000"], "rx")


@pytest.mark.parametrize("way", ["SET", "OUT", "OUT with in"])
def test_faults_of_a_waiting_instruction_in_stat(tmp_path, way):
    """ISA 4.2: the `in` flag acts in slot σ, so its OVER is in STAT from σ + 1 on while the SET still waits. OUT takes its bit in slot ε, so
    its UNDER is there from ε + 1 on and not before. Bugs: faults that wait for the end of the instruction, a bit taken in σ."""
    one = Listing(0, 9)
    for _ in range(4):
        one.add(PUSH)
    one.add(CFG("ISR", shifter(1, auto=True)))
    one.add(op("NOW", n=28), d=one.slot + 28)
    sigma, eps = one.slot, one.slot + 20  # D' = σ + 24, ε >= D' - 5
    word, over, under = {"SET": (SET(take=True), OVER, 0), "OUT": (OUT(), 0, UNDER), "OUT with in": (OUT(take=True), OVER, UNDER)}[way]
    one.add(word, end=eps, faults=over | under)
    one.add(HALT)
    for cycle in (sigma, sigma + 1, sigma + 5, eps, eps + 1):
        trace = run(tmp_path, one.words, ["9 run 1", f"{cycle} stat 0"], eps + 20)
        same(trace.I, one.records, f"{way} from {sigma} to {eps}")
        value = 0x40 | 4 << 10 | (over if cycle > sigma else 0) | (under if cycle > eps else 0)
        same(trace.H, [f"H {cycle} stat 0 {value:04x}"], f"{way} from {sigma} to {eps}, STAT in {cycle}")


@pytest.mark.parametrize("offset", [-1, 0, 1, 2])
@pytest.mark.parametrize("held", range(5))
@pytest.mark.parametrize("way", ["PULL", "BIT", "OUT"])
def test_tx_around_the_cycle_of_a_pull(tmp_path, way, held, offset):
    """The same for TX. A word of `k tx` is written at the end of k - 1, so in k = x + 1 the host and the thread use TX in the same
    cycle x: an empty TX gives UNDER and keeps the new word, a full one loses it though a word is taken, else both take effect.
    The word is taken by PULL, by the auto-pull of BIT, or by that of an OUT that waits 20 cycles and takes its bit in slot ε, not in
    σ (ISA 4.2, step 3). Bugs: push before pop or pop before push, a word lost or taken twice, an auto-pull in σ."""
    one = Listing(0, 13)
    one.add(CFG("OSR", shifter(16, auto=True)))
    one.add(op("NOW", n=28), d=one.slot + 28)
    sigma = one.slot
    x = sigma + 20 if way == "OUT" else sigma
    words = [0x1111 * (n + 1) for n in range(held)]
    kept = held < 4 or offset == 2  # lost if TX is full in k - 1
    there = words + ([0xBEEF] if kept else [])
    osr, under = 0, held == 0 and offset > 0  # the new word comes after x
    if not under:
        osr = there.pop(0)
    faults = UNDER if under else 0
    if way == "OUT":
        one.add(OUT("----"), end=x, faults=faults)
    else:
        one.add(PULL if way == "PULL" else op("BIT"), faults=faults)
    one.add(get(1, "OSR"), f"r1={osr:04x}")
    for _ in range(5):  # PULL from an empty TX leaves OSR as it is
        faults = 0 if there else UNDER
        osr = there.pop(0) if there else osr
        one.add(PULL, faults=faults)
        one.add(get(1, "OSR"), f"r1={osr:04x}")
    one.add(HALT)
    host = [*(f"{1 + 2 * i} tx 0 {w:04x}" for i, w in enumerate(words)), "13 run 1", f"{x + offset} tx 0 beef"]
    trace = run(tmp_path, one.words, host, one.slot + 4)
    same(trace.I, one.records, f"{way} takes a word in {x} with {held} words in TX, tx in {x + offset}")


def test_stat_around_a_push(tmp_path):
    """STAT counts a word that is pushed in x from x + 1 on, and OVER is there from x + 1 on. Bug: a count
    or a fault that shows in the cycle in which it is made."""
    words = [op("NOW", n=8), SET(), NOP, CFG("ISR", 0x10 | 15), op("IN", l=0), PUSH, op("IN", l=0), op("IN", l=0), PUSH, PUSH, PUSH, PUSH, HALT]
    # Slots: PUSH 1 in 32, PUSH 3 in 44, 48, 52; the fifth word in 56 meets a full RX.
    trace = run(tmp_path, words, ["9 run 1", "32 stat 0", "34 stat 0", "56 rx 0", "58 stat 0", "60 rx 0", "62 rx 0", "64 rx 0", "66 rx 0"], 90)
    assert trace.at(11)[0]["faults"] == OVER, f"PUSH into a full RX in the cycle of `rx`: expected OVER, got {trace.at(11)}"
    same(trace.H, ["H 32 stat 0 0040", "H 34 stat 0 0440", "H 56 rx 0 0001", "H 58 stat 0 0c48", "H 60 rx 0 0003", "H 62 rx 0 0003", "H 64 rx 0 0003", "H 66 rx 0 0000"], "rx and stat")
    for c, value in ((33, 0x0440), (56, 0x1040), (57, 0x1048)):
        same(run(tmp_path, words, ["9 run 1", f"{c} stat 0"], 90).H, [f"H {c} stat 0 {value:04x}"], "PUSH in 32, and the one that is lost in 56")


def test_fifos_of_a_stopped_thread(tmp_path):
    """TX may be filled before the start and is kept; a stop empties both. Bug: FIFOs cleared at the start, or held empty while
    RUN is 0, or not cleared at the stop."""
    words = [PUSH, PUSH, HALT]
    host = ["1 tx 3 1111", "3 stat 3", "5 tx 3 2222", "7 run 8", "24 stat 3", "26 run 0", "28 stat 3", "30 tx 3 3333", "32 stat 3", "34 stat 2"]
    trace = run(tmp_path, words, host, 50)
    same(trace.H, ["H 3 stat 3 0080", "H 24 stat 3 0960", "H 28 stat 3 0000", "H 32 stat 3 0080", "H 34 stat 2 0000"], "FIFOs around a stop")


def test_stat_and_clear(tmp_path):
    """Every fault has its bit and is sticky; `clear` takes only the bits that it names; a fault that the thread sets at the end
    of k - 1 stays, one that is older goes; the record of an instruction shows a fault again though the flag is set
    already. Bug: clear that wins over the thread, halted that shows one cycle early, clear of all bits."""
    words = [SET(), op("BIT"), PUSH, PUSH, PUSH, PUSH, PUSH, map_out(0, "uo5"), op("BIT"), op("BIT"), 0xE000]
    # Slots from 12 on: SET 12, BIT 16, PUSH 20 to 36, CFG 40, BIT 44 and 48, illegal 52. D = 0 is late in slot 12.
    host = ["9 run 1", "12 stat 0", "14 stat 0", "17 stat 0", "19 clear 0 01", "21 stat 0", "38 stat 0", "41 stat 0",
            "45 clear 0 1f", "47 stat 0", "49 stat 0", "51 clear 0 04", "53 clear 0 08", "55 stat 0", "57 clear 0 1f", "59 stat 0"]  # fmt: skip
    trace = run(tmp_path, words, host, 80)
    expected = {12: 0x40, 14: 0x41, 17: 0x45, 21: 0x44 | 1 << 10, 38: 0x4C | 4 << 10, 41: 0x5C | 4 << 10,
                47: 0x44 | 4 << 10, 49: 0x44 | 4 << 10, 55: 0x62 | 4 << 10, 59: 0x60 | 4 << 10}  # fmt: skip
    same(trace.H, [f"H {c} stat 0 {v:04x}" for c, v in expected.items()], "STAT")
    faults = [int(line.split()[8], 16) for line in trace.I]
    assert faults == [LATE, UNDER, 0, 0, 0, 0, OVER, PIN, UNDER, UNDER, ILL], f"faults of the records: got {faults}"
    # The flag `halted` is a register: 0 in the slot of HALT, 1 in the next cycle.
    for c, value in ((12, 0x40), (13, 0x60)):
        same(run(tmp_path, [HALT], ["9 run 1", f"{c} stat 0"], 30).H, [f"H {c} stat 0 {value:04x}"], "halted, HALT in slot 12")


FAULTS = [SET(), op("BIT"), *[PUSH] * 5, map_out(0, "uo5"), 0xE000]  # LATE, UNDER, OVER with the fifth PUSH, PIN, ILL


@pytest.mark.parametrize("thread", range(4))
def test_clear_takes_one_bit_of_one_thread(tmp_path, thread):
    """ARCH "Trace", `k clear T BITS`: all four threads have all five faults and are halted. Each bit is cleared alone in one thread.
    Bugs: `clear` for the wrong thread or for all, one that takes other bits too, a halted thread that keeps its faults."""
    host, expected, left = ["9 run f"], [], 0x1F
    order = (LATE, OVER, PIN, ILL, UNDER)
    for i, bit in enumerate(order[thread:] + order[:thread]):  # another bit first in each thread
        c = 60 + 10 * i
        left &= ~bit
        host += [f"{c} clear {thread} {bit:02x}"] + [f"{c + 2 + 2 * t} stat {t}" for t in range(4)]
        # RUN, halted, four words in RX
        expected += [f"H {c + 2 + 2 * t} stat {t} {0x60 | 4 << 10 | (left if t == thread else 0x1F):04x}" for t in range(4)]
    same(run(tmp_path, FAULTS, host, 120).H, expected, f"clear of single bits in thread {thread}")


def test_fifos_of_a_halted_thread(tmp_path):
    """ARCH 7: a halted thread keeps its state until it is stopped, and the host may still use its FIFOs. Bug: `tx` or `rx` that is
    ignored, or FIFOs that are emptied, when the thread halts."""
    words = [op("NOW", n=8), SET(), NOP, op("IN", l=0), PUSH, HALT]
    host = ["1 tx 0 1111", "9 run 1", "40 tx 0 2222", "42 stat 0", "44 rx 0", "46 rx 0", "48 stat 0"]
    same(run(tmp_path, words, host, 60).H, ["H 42 stat 0 0560", "H 44 rx 0 0001", "H 46 rx 0 0000", "H 48 stat 0 0160"], "FIFOs after HALT")


@pytest.mark.parametrize("stopped", range(4))
def test_a_stop_leaves_the_other_threads_alone(tmp_path, stopped):
    """ARCH 4.3 and 7: a stop frees the pins, drops the action and empties the FIFOs of its own thread only. All threads toggle a uo and a
    uio pin every 13 cycles, take bits from TX, collect snapshots and have PIN set once at the start. One is stopped, in every phase of these 13 cycles. The others must
    leave the records of the run without a stop, whose times and values are the subject of the other tests; here only its size is
    checked. Bugs: pins of all threads freed, actions of all threads dropped, FIFOs, faults or snapshots cleared for all."""
    programs, k0 = {}, 33
    for t in range(4):
        loop = 64 * t + 9
        programs[64 * t] = [map_out(0, f"uo{t}"), map_out(1, f"uio{t}"), CFG("OSR", shifter(3, auto=True)), CFG("ISR", shifter(2, auto=True)), op("LDI", d=5, i=13),
                            map_out(2, "uo5"), op("NOW", n=8), SET("01--"), NOP, SET("tt--", "A", take=True), op("BIT"), jmp("AL", loop)]  # fmt: skip
    begin = [*(f"{1 + 2 * i} tx {i % 4} {0x35 + i:04x}" for i in range(12)), *start({t: 64 * t for t in range(4)}, k0)]
    others = [t for t in range(4) if t != stopped]
    mine = 1 << stopped

    def look(k: int | None) -> tuple[list[str], list[str], list[tuple[int, ...]], list[tuple[int, ...]]]:
        host = [*begin, *([f"{k} run {15 ^ mine:x}"] if k else []), *(f"{180 + 2 * i} stat {t}" for i, t in enumerate(others)), *(f"{190 + 2 * i} rx {t}" for i, t in enumerate(others))]
        trace = run(tmp_path, programs, host, 200)
        pins, own = [], []
        for line in trace.P:
            cycle, levels = int(line.split()[1]), [int(v, 16) for v in line.split()[2:]]
            for found, mask in ((pins, 0xFF ^ mine), (own, mine)):
                now = tuple(v & mask for v in levels)
                if now != (found[-1][1:] if found else (0xFF & mask, 0, 0)):
                    found.append((cycle, *now))
        return [line for line in trace.I if int(line.split()[3]) != stopped], trace.H, pins, own

    records, host_records, pins, own = look(None)
    assert len(records) > 90 and len(pins) > 25 and len(own) > 8, f"without a stop: expected about 3 events in 13 cycles, got {len(records)} records, {len(pins)} pin changes"
    for k in range(120, 133):
        about = f"thread {stopped} is stopped in {k}"
        got = look(k)
        same(got[0], records, f"{about}, instructions of the others")
        same(got[1], host_records, f"{about}, STAT and RX of the others")
        same([str(p) for p in got[2]], [str(p) for p in pins], f"{about}, pins of the others (cycle, uo, uio value, uio enable)")
        before = [p for p in own if p[0] <= k]  # at rest from k + 1 on, ARCH "Trace"
        same([str(p) for p in got[3]], [str(p) for p in [*before, (k + 1, mine, 0, 0)]], f"{about}, its own pins")


def test_a_stop_keeps_both_memories(tmp_path):
    """ARCH 7: a stop resets the state of the thread (ISA section 2), and the memories are not part of it. The upper half of the program
    memory can be written like the lower one. Bug: words that are lost at a stop, an address of 7 bits."""
    words = [op("LDI", d=1, i=0x5A), op("ST", d=1, s=0, o=9), HALT]
    host = ["9 run 1", "30 pwrite 80 1234", "71 pwrite ff 4321", "112 run 0", "120 dread 09", "161 pread 80", "202 pread ff", "243 pread 7f", "284 pread 01"]
    expected = ["H 30 pwrite 80 1234 done", "H 71 pwrite ff 4321 done", "H 120 dread 09 005a", "H 161 pread 80 1234", "H 202 pread ff 4321", "H 243 pread 7f ffff", f"H 284 pread 01 {words[1]:04x}"]
    same(run(tmp_path, words, host, 330).H, expected, "memories around a stop")


# --- memories -------------------------------------------------------------------------------------


@pytest.mark.parametrize("k", [40, 41, 42, 43])
def test_program_memory_access_uses_free_fetch_cycles(tmp_path, k):
    """The fetch cycles of thread t are the c with (c + 3) mod 4 = t. With one thread stopped the access waits for its cycle,
    with none it is refused in k, with one halted it uses that one. Bug: access in k in any case, a free slot
    taken for a fetch cycle, a halted thread that does not count."""
    for free in range(4):
        fetch = next(c for c in range(k, k + 4) if (c + 3) % 4 == free)
        host = ["9 run " + f"{15 ^ 1 << free:x}", f"{k} pread 00", f"{k + 40} pwrite 7f 1234", f"{k + 80} pread 7F"]
        trace = run(tmp_path, SPIN, host, k + 120)
        expected = [f"H {fetch} pread 00 8000", f"H {fetch + 40} pwrite 7f 1234 done", f"H {fetch + 80} pread 7f 1234"]
        same(trace.H, expected, f"thread {free} stopped, accesses from {k} on")
        halting = {0: SPIN, 16: [HALT]}
        host = start({t: 16 if t == free else 0 for t in range(4)}) + [f"{k} pread 10"]
        same(run(tmp_path, halting, host, k + 40).H, [f"H {fetch} pread 10 7d00"], f"thread {free} halted, access in {k}")
    host = ["9 run f", f"{k} pread 00", f"{k + 40} pwrite 00 6000", f"{k + 80} pread 00"]
    trace = run(tmp_path, SPIN, host, k + 120)
    same(trace.H, [f"H {k} pread 00 refused", f"H {k + 40} pwrite 00 6000 refused", f"H {k + 80} pread 00 refused"], "four running threads")
    assert {line.split()[5] for line in trace.I} == {"8000"}, "a refused pwrite must not change the word"


def test_program_memory_when_the_fourth_thread_halts(tmp_path):
    """A thread that halts in slot x is halted from x + 1 on, which is its next fetch cycle. In k = x all four still run.
    Bug: halted one cycle early or late."""
    for k, record in ((24, "H 24 pread 00 refused"), (25, "H 25 pread 00 8000")):
        programs = {0: SPIN, 16: [NOP, NOP, HALT]}  # thread 0 halts in slot 24 if it starts in 16
        host = start({0: 16, 1: 0, 2: 0, 3: 0}, 13) + [f"{k} pread 00"]
        same(run(tmp_path, programs, host, 80).H, [record], f"HALT in slot 24, access in {k}")


def test_data_memory_waits_for_a_cycle_without_load_or_store(tmp_path):
    """Done in the first cycle from k to k + 31 without LD or ST, else refused in k + 31. Bug: a limit of 31 or 33 cycles, an ST that
    does not count, a refused write that writes."""
    # Four threads with only LD or ST in their slots from 16 to 16 + 4 n - 1; NOP follows.
    for n, k, result in ((12, 20, None), (12, 33, 64), (12, 32, None), (12, 34, 64)):
        block = [op("LD", d=1, s=0, o=1), op("ST", d=0, s=0, o=1)] * (n // 2) + [NOP] * 20
        programs = {64 * t: block for t in range(4)}
        trace = run(tmp_path, programs, start({t: 64 * t for t in range(4)}, 13) + [f"{k} dwrite 05 beef", f"{k + 40} dread 05"], 140)
        first = f"H {result} dwrite 05 beef done" if result else f"H {k + 31} dwrite 05 beef refused"
        same(trace.H, [first, f"H {max(k + 40, 64)} dread 05 {'beef' if result else '0000'}"], f"cycles 16 to 63 busy, dwrite in {k}")


def test_data_memory_between_host_and_thread(tmp_path):
    """The thread sees what the host wrote and the other way round, at the ends of the address range. Bug: two memories, an address
    of 7 bits."""
    words = [op("LDI", d=1, i=0xFF), jmp("TXE", 1), op("LD", d=2, s=1, o=0), op("ST", d=2, s=1, o=1), op("ST", d=1, s=1, o=0), HALT]
    host = ["1 dwrite ff 8421", "41 run 1", "43 tx 0 0000", "80 dread 00", "120 dread FF", "160 dread 7f"]
    trace = run(tmp_path, words, host, 200)
    assert [r["reg"] for r in trace.at(2)] == [0x8421], f"LD after dwrite ff 8421: got {trace.at(2)}"
    same(trace.H, ["H 1 dwrite ff 8421 done", "H 80 dread 00 8421", "H 120 dread ff 00ff", "H 160 dread 7f 0000"], "data memory")


@pytest.mark.parametrize("offset", [-1, 0, 1])
@pytest.mark.parametrize("name", ["LD", "ST"])
def test_data_memory_next_to_a_load_or_store(tmp_path, name, offset):
    """`dwrite` around an LD in slot x, `dread` around an ST: what is done in x - 1 comes before it, what is done in x + 1 after it, and in x itself
    the memory is busy, so the access is done in x + 1. Bug: an LD that reads after x, a store or a dwrite that is seen too late."""
    one = Listing(0, 45)
    one.load(1, 0xBEEF)
    x = one.slot
    done = x - 1 if offset < 0 else x + 1
    if name == "LD":
        one.add(op("LD", d=2, s=0, o=5), f"r2={0xCAFE if done < x else 0x8421:04x}")
        action, result = "dwrite 05 cafe", "dwrite 05 cafe done"
    else:
        one.add(op("ST", d=1, s=0, o=5))
        action, result = "dread 05", f"dread 05 {'8421' if done < x else 'beef'}"
    one.add(HALT)
    trace = run(tmp_path, one.words, ["1 dwrite 05 8421", "45 run 1", f"{x + offset} {action}"], x + 50)
    same(trace.I, one.records, f"{name} in {x}, {action} in {x + offset}")
    same(trace.H, ["H 1 dwrite 05 8421 done", f"H {done} {result}"], f"{name} in {x}, {action} in {x + offset}")


def test_a_write_to_a_running_program_counts_from_the_next_fetch(tmp_path):
    """The word of an instruction is that of cycle σ - 3. `pwrite` is done in cycle w: the first instruction at ADDR with
    σ - 3 > w has the new word. Thread 1 is stopped, so w is a cycle with w mod 4 = 2. Bug: a program read once at
    the start, a word read in σ."""
    for k in range(41, 49):
        w = next(c for c in range(k, k + 4) if (c + 3) % 4 == 1)
        trace = run(tmp_path, [NOP, jmp("AL", 0)], ["9 run d", f"{k} pwrite 00 4177"], 100)
        same(trace.H, [f"H {w} pwrite 00 4177 done"], f"pwrite in {k}")
        for line in trace.I:
            fields = line.split()
            if fields[4] == "00":
                word = "4177" if int(fields[1]) - 3 > w else "6000"
                assert fields[5] == word, f"pwrite done in {w}: expected the word {word} in {line!r}"


LONG = [op("NOW", n=60), SET(), NOP, NOP, jmp("AL", 4)]  # SET: σ = 16, D' = 72, ε = 68


@pytest.mark.parametrize("k,word", [(12, 0x6000), (14, 0x6000), (15, 0x6000), (58, 0x6000), (64, 0x6000), (65, 0x6000), (66, 0x6000), (15, SET())])
def test_a_write_under_a_waiting_instruction_is_an_error(tmp_path, k, word):
    """ARCH "Trace", "Writes to a running program": an error if σ - 3 < w < s - 3 for a later slot s, and the word differs.
    With σ = 16 and the last slot 68 these are the w from 14 to 64. Threads 1 to 3 are stopped, so w is k, or k + 1
    if k is a fetch cycle of thread 0. The `pwrite` is in line 87 of the host file, a number that is no cycle, address or
    count of actions here. Bugs: the case ignored, or refused too widely; the line of another action, or a line number that
    does not count the comments."""
    w = next(c for c in range(k, k + 4) if (c + 3) % 4 != 0)
    allowed = word == LONG[1] or not 13 < w < 65
    host = ["9 run 1", f"{k} pwrite 01 {word:04x}"]
    out = tmp_path / "out.txt"
    arguments = write_inputs(tmp_path, {0: LONG}, [], ["; a comment line"] * 85 + host)
    done = launch([*arguments, "--cycles", "150", "--out", str(out)])
    about = f"SET waits from 16 to 68, pwrite done in {w}, word {word:04x} for {LONG[1]:04x}"
    if allowed:
        assert done.returncode == 0 and out.is_file(), f"{about}: expected success, got {done.returncode}, {done.stderr!r}"
        return
    assert done.returncode == 2, f"{about}: expected exit code 2, got {done.returncode}, {done.stderr!r}"
    assert not out.exists(), f"{about}: expected no output file"
    message = done.stderr.removesuffix("\n")
    assert "\n" not in message and names_line(message, [("host.txt", 87)]), f"{about}: expected one line that names host.txt and line 87, got {done.stderr!r}"


def test_a_write_after_the_waiting_thread_was_stopped(tmp_path):
    """There is no later slot after a stop, so this is no error. Bug: an instruction that still counts as waiting."""
    trace = run(tmp_path, LONG, ["9 run 1", "28 run 0", "30 pwrite 01 6000", "70 run 1"], 94)
    same(trace.H, ["H 30 pwrite 01 6000 done"], "pwrite after a stop")
    words = [line.split()[5] for line in trace.I]
    assert words == ["b03c", "b03c", "6000", "6000", "6000", "8004"], f"expected the new word at the second start, got {words}"
