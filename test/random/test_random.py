"""W10. "Done when: Model and RTL agree in every cycle of random programs that cover V1 to V7 and V11 of docs/SPEC.md section 10.2."

- test_traces: every case of w10_cases.py gives the same trace on RTL, model and the reference of w10_spec.py, which is written from the specification.
  Any difference in a pin edge, a slot, a register, D, a fault or a host answer fails, whatever the bug is.
- test_isolation: V7, judged on the traces of the RTL alone.
- test_probe_after_each_stop, test_probe_sees: V6a. The probe behind each stop gives the start values of ISA section 2, and would show each single one that a stop forgets.
- test_covers: the cases really contain what each row of section 10.2 asks for. The reference alone counts, so a candidate cannot change the
  result; a failure here is a fault of the generator. Each `need` says what it is for.
- test_example, test_before_cycle_0: the reference itself, against numbers that the specification gives or that are worked out here.

All seeds are fixed. ISA is spec/isa.md, ARCH is spec/architecture.md (its section 10.2 is that of docs/SPEC.md).
"""
from __future__ import annotations

import collections
import functools

import pytest

import w10_cases
import w10_run
from w10_cases import FIRSTS, GROUPS, LOOP, PROBE_ENTRY, SECONDS, STEPS, STOP_KINDS, group, probe
from w10_spec import DECODED, ENCODING, ILL, ILLEGAL, LATE, OVER, PIN, SETS_Z, UNDER, Reference, encode as op

PARTS = 6  # a group is run in parts, so that a failure names a small one
THREADS = range(4)


@pytest.mark.parametrize("name, part", [(g, part) for g, size in GROUPS.items() if g != "isolation" for part in range(min(PARTS, size))])
def test_traces(name, part):
    """V1 to V6a and V11: RTL and model give the reference's records. Bugs: any that shows in a pin, a slot, a result, D or a fault of these programs."""
    cases = group(name)[part::PARTS]
    assert cases, f"bad test: part {part} of group {name} is empty"
    traces = w10_run.judge(list(cases))
    assert len(traces) == len(cases) and all(traces), f"{name}: expected {len(cases)} traces with records, got {[len(t) for t in traces]}"


# --- V7 -------------------------------------------------------------------------------------------


def _own(trace: list[str], thread: int, pins: list[int]) -> list[str]:
    """The instructions of a thread, the host's reads of its FIFO and STAT, and each change of its pins, with their cycles."""
    kept, shown = [], None
    for record in trace:
        kind, *f = record.split()
        if kind == "I" and int(f[2]) == thread or kind == "H" and f[1] in ("rx", "stat") and int(f[2]) == thread:
            kept.append(record)
        elif kind == "P":
            uo, uio, oe = (int(x, 16) for x in f[1:])
            now = [uo >> p & 1 if p < 8 else (uio >> p - 8 & 1, oe >> p - 8 & 1) for p in pins]
            if shown is not None and now != shown or shown is None and now != [1 if p < 8 else (0, 0) for p in pins]:  # at rest: ARCH section 5.2
                kept.append(f"pins {pins} from cycle {f[0]}: {now}")
            shown = now
    return kept


@pytest.mark.parametrize("victim", THREADS)
def test_isolation(victim):
    """V7: pins, slots, registers and D of a thread are the same beside 0, 1, 2 and 3 random programs with random host traffic. Bugs: a register, a flag, a FIFO, a pending action,
    a snapshot or the choice between them that one thread shares with another; a host access that takes a fetch; also if the model and the reference had the same bug."""
    cases = [c for c in group("isolation") if f"thread {victim} beside" in c.about]
    assert len(cases) == 8, f"bad test: {len(cases)} cases"
    for four in (cases[:4], cases[4:]):
        traces = w10_run.judge(four)
        pins = sorted({f["i"] & 15 for w in four[0].programs[192] for name, f in [DECODED[w]] if name == "CFG" and f["r"] < 4 and f["i"] & 16} - {5})
        alone = _own(traces[0], victim, pins)
        assert sum(r.startswith("pins") for r in alone) >= 20, f"bad test: {four[0].about}: the pins {pins} hardly move: {len(alone)} records"
        for case, trace in zip(four[1:], traces[1:]):
            beside = _own(trace, victim, pins)
            differ = next(((a, b) for a, b in zip([*alone, "end"], [*beside, "end"]) if a != b), None)
            assert differ is None, f"{case.about}: thread {victim}: expected {differ[0]!r} as without neighbours, got {differ[1]!r}"


def test_isolation_has_neighbours():
    """V7: the threads beside really run, use the shared data memory and get traffic, in each of the runs."""
    for case in group("isolation"):
        beside = [int(x) for x in case.about.split("[")[1].strip("]").split(",") if x.strip()]
        slots = collections.Counter(int(r.split()[3]) for r in case.reference.records if r[0] == "I")
        assert all(slots[t] >= 60 for t in beside), f"{case.about}: expected 60 instructions of each thread at least, got {dict(slots)}"
        assert not beside or any(r.split()[2] in ("dread", "dwrite", "pread") for r in case.reference.records if r[0] == "H"), f"{case.about}: no access to a memory"
        victim = int(case.about.split("thread ")[1][0])
        loads = [r for r in case.reference.records if r[0] == "I" and int(r.split()[3]) == victim and DECODED[int(r.split()[5], 16)][0] == "LD"]
        assert not loads, f"{case.about}: bad test: the thread loads from the shared memory: {loads[:2]}"


# --- coverage -------------------------------------------------------------------------------------


@functools.cache
def seen(name: str = "") -> collections.Counter:
    return sum((case.reference.seen for g in ([name] if name else GROUPS) for case in group(g)), collections.Counter())


def _product(*parts):
    keys = [()]
    for part in parts:
        keys = [(*k, x) for k in keys for x in part]
    return keys


NEED = {
    # a pin moved in D' (on time) or σ + 2 (late), for each thread and distance
    "V1": [("V1", t, a) for t in THREADS for a in range(-3, 10)] + [("V1 by", n, a) for n in ("SET", "OUT") for a in range(-3, 10)],
    # the line had the level in D': found up to 13, not found and LATE from 14 on
    "V2": [("V2", t, b) for t in THREADS for b in range(10, 17)],
    "V3": [("V3 pulse", *k) for k in _product((1, 2, 3, 4), range(4), (0, 1))]  # length, phase of its first cycle to the thread's slots, level
    + ["V3 limit and match in one cycle", ("V3 late with a limit", "limit"), ("V3 late with a limit", "match"), ("V3 two WAIT edge", "same"), ("V3 two WAIT edge", "other")]
    + [("found", "in the first slot"), ("found", "later"), ("WAIT that ends before cycle 0", "limit"), ("WAIT that ends before cycle 0", "match")],
    # σ at most 16 cycles from the wrap, and D' on the other side of it than σ for late, just on time and waiting ones
    "V4": [("V4 V1", t, a) for t in THREADS for a in range(-3, 10)]
    + [("V4 V1 across", t, a) for t in THREADS for a in range(-3, 10) if (t < -a if a < 0 else a >= 4 - t)]  # σ = 65,536 + t if late, else 65,532 + t
    + [("V4 V2", t, b) for t in THREADS for b in range(10, 17)]
    + [("V4 pulse", *k) for k in _product((1, 2, 3, 4), range(4))] + ["V4 limit and match in one cycle", "V4 late with a limit"]
    + [("V4 deadline 32767 ahead",), ("V4 deadline 32768 ahead is late",), "V4 WAIT 32767 ahead", "V4 WAIT of more than 65536 cycles"]
    + [("V4 limit 65535 behind", b) for b in (2, 5, 9, 12, 13, 14)]  # σ - D', 14 for any late one: a match ends it, not the cycle D' - 1
    + [("limit", n) for n in (0, 1, 32767, 32768, 65532, 65533, 65534, 65535)],
    # the two snapshots differ in the lane that is read. Phases: D' - ε (a SET) or ε - t* (a WAIT that waited, 2 to 5)
    "V5": [(w, r) for w in ("V5 directly after", "V5 one later") for r in ("IN", "in", "GET S", "JMP P")]
    + [(w, (n, p)) for w in ("V5 directly after, phase", "V5 one later, phase") for n in ("SET", "WAIT") for p in (2, 3, 4, 5)]
    + [("V5 behind an instruction that waits", p) for p in (2, 3, 4, 5, "WAIT")] + [("V5 with CFG IN directly after the event", n) for n in ("SET", "WAIT")],
    "V6": [("V6 TX push and take", n) for n in range(5)] + [("V6 RX push and pop", n) for n in range(5)]
    + [("V6 TX push", t, n) for t in THREADS for n in range(5)] + [("V6 RX pop", t, n) for t in THREADS for n in range(5)]
    + ["auto-pull", ("V6 UNDER with a pin edge in D'",), ("V6 OVER with a pin edge in D'",), "clear of a fault on the edge that sets it"],
    # counted in the group "stops" alone, when the probe behind such a stop has run to its end: a stop without a probe shows nothing.
    # dropped pin change: cycles from the stop to it, 1 is the same clock edge; dropped snapshot: 0 is the same clock edge
    "V6a": [("V6a", PROBE_ENTRY, "stop", f"{d} after {n}") for n, d in STOP_KINDS if n not in ("WAIT", "snapshot")] + [("V6a", PROBE_ENTRY, "stop", "in a WAIT")]
    + [("V6a", PROBE_ENTRY, "a stop drops a pin change", d) for d in (1, 2, 3)] + [("V6a", PROBE_ENTRY, "a stop drops a snapshot", d) for d in (0, 1, 2)]
    + [("V6a", PROBE_ENTRY, "a stop drops a word that is not 0", d) for d in (1, 2)],
    "starts": [("first instruction", n, w) for n in ("SET", "OUT", "WAIT") for w in ("after cycle 0", "after a stop")],
    "V11": [("illegal", "0011", r) for r in range(11, 16)] + [("illegal", "011100", p) for p in (5, 6, 7)] + [("illegal", "011101", p) for p in range(2, 8)] + [("executed", n, t) for n in SECONDS for t in THREADS] + [("pair", a, b) for a in FIRSTS for b in SECONDS]
    + [("JMP", 0, True)] + [("JMP", c, h) for c in range(1, 16) for h in (False, True)] + [("DJNZ", w) for w in ("from 0", "to 0", "taken")]
    + [("TO seen", x) for x in (0, 1)] + [("Z seen", n, z) for n in SETS_Z for z in (0, 1)] + [("CRC", a, b) for a in (0, 1) for b in (0, 1)]
    + [("fault", *k) for k in [("SET", LATE), ("OUT", LATE), ("WAIT", LATE), (ILLEGAL, ILL), ("OUT", UNDER), ("BIT", UNDER), ("PULL", UNDER), ("SET", OVER), ("OUT", OVER), ("IN", OVER),
                               ("PUSH", OVER), ("CFG", PIN)]] + [("fault of thread", t, b) for t in THREADS for b in (LATE, ILL, UNDER, OVER, PIN)]
    + [("PIN", "host"), ("PIN", "owned"), "CFG OUT off", "CFG with unnamed bits", ("peek", 0), ("peek", 1), "JR with high bits", "LD", "ST"]
    + [("register written", t, r) for t in THREADS for r in range(8)] + [("lane", t, lane) for t in THREADS for lane in range(4)]
    + [("pin", p, v) for p in range(16) if p != 5 for v in ((0, 1) if p < 8 else (0, 1, "z"))]
    + [("wait on pin", p) for p in range(16)] + [("wait lane", t, lane) for t in THREADS for lane in range(4)] + [("snapshot of pin", p) for p in range(16)]
    + [("two lanes on one pin", d) for d in (False, True)] + [("toggle", v) for v in (0, 1, "z")] + [("toggle right after CFG OUT", p) for p in range(16) if p != 5]
    + [("OSR used up", n, m) for n in range(1, 17) for m in (0, 1)] + [("ISR full", n, m, a) for n in range(1, 17) for m in (0, 1) for a in (0, 1)]
    + [("access", a, h) for a in ("pread", "pwrite", "dread", "dwrite") for h in ("at once", "later", "refused")]
    + [("data memory", "done", d) for d in (0, 1, 30, 31)] + [("data memory", "refused", 31)],
}


@pytest.mark.parametrize("row", NEED)
def test_covers(row):
    """Each row of section 10.2: everything it lists happens at least once in the runs that test_traces and test_isolation judge. Bug: a check that never tries the case it is for."""
    counts = seen("stops" if row == "V6a" else "")
    missing = [key for key in NEED[row] if not counts[key]]
    assert not missing, f"{row}: expected each of {len(NEED[row])} situations at least once; {len(missing)} never happened: {missing[:20]}"


def _probes(case) -> list[tuple[int, int, int, list[list[str]]]]:
    """(first cycle of the stop, that of the stop behind the probe, thread, the fields of the records of the probe behind it) for each stop of a case of the group "stops"."""
    found, host = [], [line.split() for line in case.host]
    for (k, action, *_), (_, *entry) in zip(host, host[1:]):
        if action == "run" and entry[0] == "entry" and int(entry[2], 16) == PROBE_ENTRY:
            end = next(int(line[0]) for line in host if line[1] == "run" and int(line[0]) > int(k) + 8)
            records = [r.split()[1:] for r in case.reference.records if r[0] == "I"]
            found.append((int(k), end, int(entry[1]), [f for f in records if f[2] == entry[1] and int(k) + 8 < int(f[1]) < end]))
    return found


def test_probe_after_each_stop():
    """V6a: "then started again: every register, lane and pin has its start value". Behind every stop the records of the probe are the ones that probe() works out from ISA section 2.
    test_traces then asks RTL and model for the same records. Bug: a reference that keeps something over a stop, or a stop that no probe follows."""
    for number, case in enumerate(group("stops")):
        found = _probes(case)
        assert len(found) == STEPS, f"{case.about}: expected {STEPS} probes, got {len(found)}"
        words = case.programs[PROBE_ENTRY]
        pins = [w & 15 for w in words if DECODED[w][0] == "CFG" and DECODED[w][1]["r"] < 4]
        rows = probe(number % 4, *pins)
        assert [w for w, _, _ in rows] == words, f"bad test: {case.about}: the program is not probe({number % 4}, {pins})"
        for k, _, _, records in found:
            once = [(int(f[3], 16) - PROBE_ENTRY, f[4], f[5], f[7]) for f in records if rows[int(f[3], 16) - PROBE_ENTRY][1] != LOOP]
            expected = [(n, f"{word:04x}", reg, f"{faults:02x}") for n, (word, reg, faults) in enumerate(rows) if reg != LOOP]
            assert once == expected, f"{case.about}, stop in {k}: expected (row, word, REG, FAULTS) {expected}, got {once}"
            rounds = collections.Counter(DECODED[int(f[4], 16)][0] for f in records if rows[int(f[3], 16) - PROBE_ENTRY][1] == LOOP)
            assert rounds == {"BIT": 16, "CRC": 16, "JMP": 16, "IN": 13, "DJNZ": 13}, f"{case.about}, stop in {k}: expected 16 bits out and 13 rounds of IN, got {rounds}"  # ISA section 2: thresholds 16


# What a stop could forget: the rows of ISA section 2, one by one. PC is ENTRY in every probe. LSn is left out: ARCH section 15, point 10, says that no pin shows it.
STATE = ("r", "D", "OSR", "ocnt", "ISR", "icnt", "taken", "LB", "Z", "TO", "out", "inn", "othr", "omsb", "oauto", "ithr", "imsb", "iauto", "inlane", "faults", "halted", "TX", "RX", "actions", "owner", "pins")
LEAKS = [(part, None) for part in STATE] + [("r", f"{d} after LD") for d in (1, 2)] + [("inn", f"{d} after CFG IN") for d in (1, 2, 3, 4)] + [(part, f"{d} after SET") for part in ("actions", "taken") for d in (1, 2, 3)]


@pytest.mark.parametrize("part, kind", LEAKS)
def test_probe_sees(part, kind):
    """V6a: a chip that keeps `part` of a thread over a stop (over any stop, or only over one of this kind) gives other records than test_traces asks for, in the probe (the
    host's reads behind its HALT included). Only two show behind the stop that ends the probe: the owner of a pin, when the next thread claims it, and `halted`, when the thread runs again. The faulty chip is the reference with this one mistake. Bug: a start value that the probe claims to show and does not."""
    for case in group("stops"):
        wrong = Reference(case.programs, case.host, case.pins, case.cycles, leak=(part, kind)).records
        right = case.reference.records
        n = next((n for n, (a, b) in enumerate(zip(right, wrong)) if a != b), None)
        if n is None:
            continue
        first = min(int(r[n].split()[2 if r[n][0] == "I" else 1]) for r in (right, wrong))
        if part in ("owner", "halted") or any(k < first < end for k, end, _, _ in _probes(case)):
            return
    raise AssertionError(f"a stop that keeps {part!r} (stops: {kind or 'all'}): expected a different record in the probe of one of {len(group('stops'))} cases, got none")


# --- the reference --------------------------------------------------------------------------------


def test_example():
    """The example of ARCH "Trace", "Output": the text of the specification, not a value from an implementation."""
    records = Reference({0: [0x3014, 0xB008, 0x0040]}, ["4 run 1"], [], 21).records[:4]  # "the first records"; the word behind the program is illegal
    assert records == ["I 8 8 0 00 3014 - 0000 00", "I 12 12 0 01 b008 - 0014 00", "I 16 16 0 02 0040 - 0014 00", "P 20 ef 00 00"], f"got {records}"


@pytest.mark.parametrize("level, limit, d, to", [(0, 7, 0xFFFF, 1), (1, 7, 0xFFFF, 1), (1, 0, 0xFFFF, 0), (0, 0, 0x0003, 0)])
def test_before_cycle_0(level, limit, d, to):
    """A WAIT with σ = 8 and D' = -1, on RTL, model and reference. ISA 4.5: t* is the first match from D' on, or D' + lim (r7 = 0), and σ - D' = 9 is not late. ARCH "Trace", "Pins": levels
    before cycle 0 count as 1. So t* = -1 and D = ffff by the limit or by a match with 1; a 0 comes only with the pin, in cycle 3. Bug: a search that begins in cycle 0."""
    words = [op("ADDI", d=5, i=255), op("WAIT", e=0, v=level, s=1, l=0, t=limit), op("GET", d=1, p=0), op("JMP", c=3, a=5), op("HALT"), op("HALT")]
    case = w10_run.Case(f"WAIT before cycle 0, level {level}, limit r{limit}", {0: words}, ["1 run 1"], ["3 fe ff"], 40)
    trace = w10_run.judge([case])[0]
    last = 5 if to else 4
    expected = [f"I 8 8 0 01 {words[1]:04x} - {d:04x} 00", f"I 12 12 0 02 {words[2]:04x} r1={d:04x} {d:04x} 00", f"I 16 16 0 03 {words[3]:04x} - {d:04x} 00", f"I 20 20 0 {last:02x} 7d00 - {d:04x} 00"]
    assert trace[1:] == expected, f"{case.about}: expected {expected}, got {trace[1:]}"


def test_encodings():
    """The words of the generators are those of spec/isa.yaml. Bug: a typing mistake in w10_spec.py that the candidates would then be blamed for."""
    from factory import env
    from factory.testing import candidate_root

    listed = {i["name"]: i["encoding"].replace(" ", "") for i in env.load_yaml(candidate_root() / "spec" / "isa.yaml")["instructions"]}
    assert listed == ENCODING, f"differ: {[n for n in {*listed, *ENCODING} if listed.get(n) != ENCODING.get(n)]}"
