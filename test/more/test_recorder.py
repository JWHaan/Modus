"""W22: programs/recorder.asm and tools/recorder/decode.py together say what two pins did.

- In the model: every change, and only those, if the changes are at least 17 cycles apart. Random signals with fixed seeds, and pulses placed
  around the cycle in which a search runs out. There a pulse of 16 cycles is lost in one phase. The random signals with 16 cycles do not meet it.
- The limit in the head of the program: closer changes can be lost, and nothing says so. A test shows it, so that no text can promise more.
- The decoder refuses words that the program cannot have written.
- On the RTL in Icarus: both scenarios recorder_*.yaml, with the words that the host reads against the pins of the same waveform. The sim gate
  runs these scenarios too, but there the oracle judges only the other pins: this file is the judge of the words.
- Planted mistakes in the program and in the decoder are noticed.

The model, the assembler and the decoder run in processes of their own. "ARCH" is spec/architecture.md.
"""
from __future__ import annotations

import json
import random
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from factory import env, testing
from factory.gates import sim
from factory.gates.common import Context, load_design, macro_file
from oracle.trace import PinTrace

ROOT = Path(__file__).resolve().parents[2]
STEP, LIMIT = 16, 65024  # as in the head of the program: written here a second time on purpose
HALF = 117  # words of each thread: the first cycle and 116 searches
PLACES = {2: 22, 3: 139}  # thread: its first data word
ORIGIN = 40  # RUN is written in one of the cycles from here on


# --- the tools under test ---------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def assemble(tmp_path_factory):
    base = tmp_path_factory.mktemp("recorder")
    assembler = testing.build_assembler(testing.candidate_root(), base / "build")

    def build(source: str) -> tuple[Path, dict]:
        """The .hex file and the certificate of a source that the assembler accepts."""
        folder = Path(tmp_path_factory.mktemp("program"))
        (folder / "p.asm").write_text(source)
        done = testing.run_program(folder, [assembler, "build", "p.asm", "-o", "p.hex", "--cert", "p.cert.json"])
        assert done.returncode == 0, f"modus-asm refuses it: {done.stderr[-600:]}"
        return folder / "p.hex", json.loads((folder / "p.cert.json").read_text())

    return build


def source() -> str:
    return (testing.candidate_root() / "programs/recorder.asm").read_text()


def decoder() -> Path:
    return testing.candidate_root() / "tools/recorder/decode.py"


class Refused(Exception):
    """The decoder does not take these words."""


def decode(words: list[int], script: Path | None = None) -> tuple[int, list[tuple[int, int, int]]]:
    done = testing.run_program(testing.candidate_root(), [env.PYTHON, "-P", script or decoder()], stdin="\n".join(f"{w:04x}" for w in words))
    if done.returncode == 1 and done.stderr.strip() and "Traceback" not in done.stderr:
        raise Refused(done.stderr.strip())
    assert done.returncode == 0, f"decode.py exits with {done.returncode}: {done.stderr[-600:]}"
    start, *found = done.stdout.splitlines()
    return int(start), [tuple(int(x) for x in line.split()) for line in found]


# --- signals and the model --------------------------------------------------------------------------------------------------------


def signal(rng: random.Random, low: int, high: int, count: int) -> dict[int, int]:
    """{cycle: new level}, with `low` to `high` cycles between two changes. Cycle 0 gives the first level."""
    at, level = rng.randint(1, 400), rng.randrange(2)
    out = {0: level}
    for _ in range(count):
        level ^= 1
        out[at] = level
        at += rng.randint(low, high)
    return out


def record(folder: Path, program: tuple[Path, dict], signals: tuple[dict, dict], run_at: int, cycles: int) -> tuple[list[int], list[int], list[int]]:
    """The model records uio[2] and uio[3]. Returns the words of both threads and the two STAT words."""
    image, certificate = program
    folder.mkdir(parents=True)
    levels, lines = [1, 1], []
    for cycle in sorted({*signals[0], *signals[1]}):
        levels = [s.get(cycle, old) for s, old in zip(signals, levels)]
        lines.append(f"{cycle} ff {0xF3 | levels[0] << 2 | levels[1] << 3:02x}")
    (folder / "pins").write_text("\n".join(lines) + "\n")
    entries = [f"{2 + 2 * i} entry {t['thread']} {t['entry']:x}" for i, t in enumerate(certificate["threads"])]
    reads = [f"{cycles + 40 * i} dread {a:x}" for i, a in enumerate(range(22, 256))]
    end = cycles + 40 * len(reads)
    host = [*entries, f"{run_at} run c", *reads, f"{end} stat 2", f"{end + 4} stat 3"]
    (folder / "host").write_text("\n".join(host) + "\n")
    root = testing.candidate_root()
    argv = [env.PYTHON, "-P", root / "factory/launch.py", "model", "--program", f"{image}@{certificate['base']}", "--pins", folder / "pins", "--host", folder / "host",
            "--cycles", str(end + 20), "--out", folder / "out"]  # fmt: skip
    done = testing.run_program(root, argv, timeout=120)
    assert done.returncode == 0, f"the model exits with {done.returncode}: {(done.stdout + done.stderr)[-600:]}"
    results = [int(line.split()[-1], 16) for line in (folder / "out").read_text().splitlines() if line.startswith("H ")]
    assert len(results) == 2 * HALF + 2, "the model did not do every read"
    return results[:HALF], results[HALF:2 * HALF], results[2 * HALF:]


# --- the comparison --------------------------------------------------------------------------------------------------------------


def end_of(words: list[int]) -> int:
    """The cycle of the last word, counted like the first one."""
    return words[0] + sum((b - a) % 65536 for a, b in zip(words, words[1:]))


def differences(truth: dict[int, int], start: int, end: int, found: list[tuple[int, int, int]]) -> list[str]:
    """What the decoded changes say wrongly about the levels in the cycles from `start` to `end`. `truth` has a level for a cycle before them."""
    times = sorted(truth)
    real = [(c, truth[c]) for c in times if start < c <= end]
    out = []
    if found and found[0][:2] == (start, start + STEP):  # not a change: the level at the first look
        level = truth[times[bisect_right(times, start + STEP) - 1]]
        if found[0][2] != level:
            out.append(f"the recording begins with {found[0][2]}, the pin was {level}")
        inside = [c for c, _ in real if c <= start + STEP]
        if inside and real[0][1] == level:
            real = real[1:]  # that change came before the first look and is part of this entry
        found = found[1:]
    if len(real) != len(found):
        out.append(f"{len(found)} changes instead of {len(real)}")
    for (cycle, level), (first, last, seen) in zip(real, found):
        if seen != level or not first <= cycle <= last or last - first > STEP:
            out.append(f"{first} to {last} level {seen}, the pin changed to {level} in {cycle}")
    return out


RANGES = {"exactly_16": (16, 16, 140), "16_to_20": (16, 20, 140), "16_to_300": (16, 300, 140), "17_to_2000": (17, 2000, 140)}


def recordings(folder: Path, program, low: int, high: int, count: int, seeds: range):
    """(name, truth, words, stat) of both pins for each seed."""
    for seed in seeds:
        rng = random.Random(f"{low} {high} {seed}")
        signals = (signal(rng, low, high, count), signal(rng, low, high, count))
        *halves, stats = record(folder / f"seed{seed}", program, signals, ORIGIN + rng.randrange(40), max(map(max, signals)) + 200)
        for pin, truth, words, stat in zip(("uio[2]", "uio[3]"), signals, halves, stats):
            yield f"seed {seed}, {pin}", truth, words, stat


# --- (a) the promise, (b) its limit ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", RANGES)
def test_every_change_is_found(assemble, tmp_path, name):
    """140 changes on each pin are more than it can hold, so each recording is full and both threads have halted, without a fault."""
    low, high, count = RANGES[name]
    total = exact = 0
    for where, truth, words, stat in recordings(tmp_path, assemble(source()), low, high, count, range(6)):
        assert stat == 0x60, f"{where}: STAT is {stat:#x}, expected halted, RUN = 1 and no fault"
        start, found = decode(words)
        wrong = differences(truth, start, end_of(words), found)
        assert not wrong, f"{where}: {wrong[:3]}"
        changes = [f for f in found if f[:2] != (start, start + STEP)]
        assert len(changes) >= 114, f"{where}: {len(changes)} changes in a full recording"
        total += len(changes)
        exact += sum(first == last for first, last, _ in changes[1:])  # the change after the start may come before the first look
    if low > STEP:
        assert exact == total - 12, f"{exact} of {total} changes have their exact cycle"


def test_long_silence(assemble, tmp_path):
    """Pauses longer than the counter T: a search ends after LIMIT without a match, and the times still fit."""
    rng = random.Random(5)
    signals = tuple(signal(rng, 40_000, 200_000, 7) for _ in range(2))
    *halves, stats = record(tmp_path / "run", assemble(source()), signals, ORIGIN, max(map(max, signals)) + 70_000)
    for truth, words, stat in zip(signals, halves, stats):
        assert stat == 0x40, f"STAT is {stat:#x}, expected a thread that still runs, without a fault"
        while words[-1] == 0:
            words.pop()
        gaps = {(b - a) % 65536 for a, b in zip(words, words[1:])}
        assert STEP + LIMIT in gaps, "bad test: no search ran out"
        start, found = decode(words)
        assert not differences(truth, start, end_of(words), found)


def timeouts(folder: Path, program) -> list[list[int]]:
    """For a pin that stays at 0 and one that stays at 1: the cycles in which a search runs out."""
    *halves, _ = record(folder, program, ({0: 0}, {0: 1}), ORIGIN, 140_000)
    out = []
    for words in halves:
        ends = [words[0] + sum((b - a) % 65536 for a, b in zip(words[:n], words[1:n + 1])) for n in range(1, HALF) if (words[n] - words[n - 1]) % 65536 == STEP + LIMIT]
        out.append(ends)
    assert all(len(ends) == 2 for ends in out), f"bad test: the searches run out in {out}"
    return out


def pulse_near_timeout(folder: Path, program, begins: tuple[int, int], width: int):
    """(truth, words, stat) of both pins: a long silence, a pulse of `width` cycles from the given cycles on, and later a slow one."""
    signals = tuple({0: idle, at: 1 - idle, at + width: idle, at + width + 200: 1 - idle, at + width + 400: idle} for idle, at in enumerate(begins))
    *halves, stats = record(folder, program, signals, ORIGIN, max(map(max, signals)) + 200)
    for truth, words, stat in zip(signals, halves, stats):
        while words[-1] == 0:
            words.pop()
        yield truth, words, stat


@pytest.mark.parametrize("turn", [0, 1])
def test_a_pulse_around_the_cycle_in_which_a_search_runs_out(assemble, tmp_path, turn):
    """17 cycles are found in every phase. 16 are lost, both edges and without a warning, if they begin in exactly that cycle."""
    program = assemble(source())
    ends = [e[turn] for e in timeouts(tmp_path / "quiet", program)]

    def wrong(width: int, offset: int) -> list[list[str]]:
        out = []
        for truth, words, stat in pulse_near_timeout(tmp_path / f"{width}_{offset}", program, tuple(e + offset for e in ends), width):
            assert stat == 0x40, f"STAT is {stat:#x}, expected a thread that still runs, without a fault"
            start, found = decode(words)
            out.append(differences(truth, start, end_of(words), found))
        return out

    for offset in range(-20, 4):
        assert wrong(17, offset) == [[], []], f"a pulse of 17 cycles, {offset} cycles after the search ran out"
    assert wrong(16, -1) == wrong(16, 1) == [[], []]
    # If this ever fails because nothing is lost, the texts may promise 16.
    assert [found[:1] for found in wrong(16, 0)] == [["2 changes instead of 4"]] * 2


def test_faster_changes_are_lost_without_a_warning(assemble, tmp_path):
    """The documented limit. If this ever fails because nothing is lost, the texts may promise more."""
    lost = 0
    for where, truth, words, stat in recordings(tmp_path, assemble(source()), 4, 8, 1200, range(3)):
        assert stat == 0x60, f"{where}: STAT is {stat:#x}: something warned"
        start, found = decode(words)  # it does not refuse them
        real = sum(start < c <= end_of(words) for c in truth)
        lost += real - len(found)
    assert lost > 100, f"only {lost} changes are missing"


def test_a_short_pulse_is_lost_without_a_warning(assemble, tmp_path):
    """After a rise the pin falls for 5 cycles. All of it is over before the next look, 16 cycles after the rise."""
    pulse = {0: 0, 1000: 1, 1005: 0, 1010: 1, 2000: 0}
    calm = {0: 0, 1000: 1, 2000: 0}
    first, second, _ = record(tmp_path / "run", assemble(source()), (pulse, calm), ORIGIN, 3000)
    assert first[3:] == second[3:] == [0] * (HALF - 3), "bad test: more than the start and two changes"
    for words in (first, second):
        start, found = decode(words)
        assert found == [(start, start + STEP, 0), (1000, 1000, 1), (2000, 2000, 0)]


# --- (c) impossible words --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("words", [
    [100, 115], [100, 100], [100, 99], [100, 100 + STEP + LIMIT + 1], [65530, 5], [100, 116, 131], [100, 300, 200], [], [0, 0, 0],
], ids=lambda words: "_".join(map(str, words)) or "none")  # fmt: skip
def test_impossible_words_are_refused(words):
    """Less than STEP or more than STEP + LIMIT cycles after the word before, also over the end of the counter, and an empty recording."""
    with pytest.raises(Refused):
        decode(words)


def test_words_that_are_no_words_are_refused():
    for text in ("12345", "xyz", "-1"):
        done = testing.run_program(testing.candidate_root(), [env.PYTHON, "-P", decoder()], stdin=f"0064 {text}")
        assert done.returncode == 1 and "Traceback" not in done.stderr, f"{text}: exit {done.returncode}, {done.stderr[-200:]}"


def test_the_limits_themselves_are_taken():
    """The nearest words that are possible, worked out by hand from the head of the program."""
    assert decode([100, 116]) == (100, [(100, 116, 1)])  # the pin was 1 at the first look
    assert decode([100, 117]) == (100, [(100, 116, 0), (117, 117, 1)])
    assert decode([100, 100 + STEP + LIMIT]) == (100, [(100, 116, 0)])  # 0 all the time
    assert decode([65530, 11]) == (65530, [(65530, 65546, 0), (65547, 65547, 1)])  # over the end of the counter
    assert decode([100, 200, 216, 300, 0, 0]) == (100, [(100, 116, 0), (200, 200, 1), (201, 216, 0), (300, 300, 1)])


# --- (d) on the RTL --------------------------------------------------------------------------------------------------------------

SCENARIOS = {"recorder_two_lines": 100, "recorder_i2c": 100}  # the least number of changes on both pins together, so that a silent bench does not pass


def host_reads(trace: PinTrace) -> list[list[int]]:
    """The words of each read frame, from the copies of HCS_N and HSCK on ui_in[0] and ui_in[1] (test/tb/loader.py, `tap`) and from HMISO."""
    select, clock, data = (trace.levels(pin) for pin in ("ui_in[0]", "ui_in[1]", "uo_out[5]"))
    frames, bits = [], []
    for c in range(1, len(select)):
        if select[c] == "0" and clock[c - 1] + clock[c] == "01":
            bits.append(data[c])
        if select[c - 1] + select[c] == "01":
            frames.append([int("".join(bits[i + 8:i + 24]), 2) for i in range(8, len(bits), 24)])
            bits = []
    return frames


def judge_words(trace: PinTrace) -> dict[str, int]:
    """The number of changes on each pin, all of them right. An AssertionError says what is wrong."""
    data, stats, herr = host_reads(trace)
    assert len(data) == 2 * HALF and len(stats) == 2 and herr == [0], f"{len(data)} words, STAT {stats}, HERR {herr}"
    assert all(s & 0x1F == 0 for s in stats), f"a fault flag is set: STAT2, STAT3 = {[hex(s) for s in stats]}"
    # ARCH section 3: cycle 0, in which T is 0, is two after the first one with rst_n = 1. T wraps, and the host cannot know which turn it was; the waveform can.
    zero, counted = trace.levels("rst_n").index("1") + 2, {}
    for pin, words in (("uio[2]", data[:HALF]), ("uio[3]", data[HALF:])):
        while words and words[-1] == 0:
            words.pop()  # the host cleared the memory before
        start, found = decode(words)
        levels = trace.levels(pin)
        truth = {0: int(levels[zero])} | {c - zero: int(levels[c]) for c in range(zero + 1, len(levels)) if levels[c] != levels[c - 1]}
        turns = [{c - turn: v for c, v in truth.items()} for turn in range(0, len(levels) - zero - end_of(words) + words[0], 65536)]
        fits = [t for t in turns if not differences(t, start, end_of(words), found)]
        assert len(fits) == 1, f"{pin}: {len(fits)} of {len(turns)} turns of T fit, for the nearest: {min((differences(t, start, end_of(words), found) for t in turns), key=len)[:3]}"
        counted[pin] = sum(start < c <= end_of(words) for c in fits[0])
    return counted


def simulate(folder: Path, simulator: str = "icarus") -> dict[str, Path]:
    """The waveforms of both scenarios, made with the bench of the sim gate."""
    ctx = Context(root=testing.candidate_root(), out=folder, policy=env.policy())
    design = load_design(ctx)
    sources = [*(macro_file("model", m) for m in design.macros), *(ctx.root / s for s in design.sources)]
    bench = sim.build(ctx, simulator, design.top, sources, folder / simulator)

    def one(name: str) -> Path:
        path = ROOT / f"test/scenarios/{name}.yaml"
        data = sim.read_scenario(path)
        work = folder / simulator / name
        work.mkdir()
        plusargs = [f"+{key}={value}" for key, value in data["plusargs"].items()]
        start = sim.UNKNOWN if simulator == "icarus" else sim.Start("ones", 1)
        problems = sim.simulate(ctx, bench, sim.Scenario(path, name, data["testbench"], plusargs), work, start)
        assert not problems, problems
        return work / "dump.vcd"

    with ThreadPoolExecutor(2) as pool:
        return dict(zip(SCENARIOS, pool.map(one, SCENARIOS)))


@pytest.fixture(scope="module")
def waveforms(tmp_path_factory):
    return simulate(tmp_path_factory.mktemp("rtl"))


@pytest.mark.parametrize("name", SCENARIOS)
def test_the_words_agree_with_the_pins_on_the_rtl(waveforms, name):
    counted = judge_words(PinTrace.from_vcd(waveforms[name]))
    assert sum(counted.values()) >= SCENARIOS[name] and all(counted.values()), f"too few changes: {counted}"


def test_a_wrong_word_is_noticed_in_the_waveform(waveforms, monkeypatch):
    """One word that the host read, one cycle more: the comparison with the pins must refuse it."""
    trace = PinTrace.from_vcd(waveforms["recorder_i2c"])
    data, *rest = host_reads(trace)
    data[10] += 1
    monkeypatch.setitem(globals(), "host_reads", lambda _: [data, *rest])
    with pytest.raises((AssertionError, Refused)):
        judge_words(trace)


# --- (e) planted mistakes --------------------------------------------------------------------------------------------------------

PROGRAM_BUGS = {
    "both_threads_on_one_pin": ("IN0, uio3", "IN0, uio2"),
    "step_of_17": (".equ STEP 16", ".equ STEP 17"),
    "step_of_20": (".equ STEP 16", ".equ STEP 20"),
    "limit_too_short": (".equ LIMIT 65024", ".equ LIMIT 60000"),
    "looks_for_0_first": ("look:   WAIT PIN=1, +A, to=B", "look:   WAIT PIN=0, +A, to=B"),
    "writes_over_a_word": ("ST   r1, r0, 1", "ST   r1, r0, 0"),
    "leaves_a_gap": ("ADDI r0, 2", "ADDI r0, 3"),
    "one_pair_less": ("LDI  r2, 58", "LDI  r2, 57"),
    "starts_one_word_late": ("LDI  r0, 139", "LDI  r0, 140"),
    "stores_the_pins_not_the_time": ("GET  r1, D\n        ST   r1, r0, 1", "GET  r1, S\n        ST   r1, r0, 1"),
}
DECODER_BUGS = {
    "step": ("STEP, LIMIT = 16,", "STEP, LIMIT = 15,"),
    "limit": ("STEP, LIMIT = 16, 65024", "STEP, LIMIT = 16, 65023"),
    "levels_exchanged": ("want = 1 - number % 2", "want = number % 2"),
    "forgets_the_wrap": ("gap = (word - now) % 65536", "gap = word - now"),
    "takes_a_timeout_for_a_change": ("if gap == STEP + LIMIT:", "if False:"),
    "one_cycle_late": ("found.append((now, now, want))", "found.append((now + 1, now + 1, want))"),
    "forgets_the_cycle_of_the_timeout": ("first = now  # no match", "first = now + 1  # no match"),
    "leaves_out_what_was_there": ("found.append((first, look, level))", "pass"),
    "wide_ranges": ("found.append((first, look, level))", "found.append((start, now + 65536, level))"),
}


def planted(text: str, change: tuple[str, str]) -> str:
    assert text.count(change[0]) == 1, f"bad test: {change[0]!r} is not there exactly once"
    return text.replace(*change)


@pytest.fixture(scope="module")
def right(assemble, tmp_path_factory):
    """Recordings of the right program: two sets of seeds, one with a long pause, and one with a change in the cycle in which a search runs out."""
    folder, program = tmp_path_factory.mktemp("right"), assemble(source())
    begins = tuple(ends[0] for ends in timeouts(folder / "quiet", program))
    return [*sample(folder, program), *(("pause", *rest) for rest in pulse_near_timeout(folder / "timeout", program, begins, 17))]


def sample(folder: Path, program):
    yield from recordings(folder / "near", program, 16, 20, 140, range(2))
    yield from recordings(folder / "far", program, 17, 2000, 140, range(1))
    truth = {0: 0, 500: 1, 100_000: 0, 100_100: 1}
    *halves, stats = record(folder / "pause", program, (truth, truth), ORIGIN, 101_000)
    for words, stat in zip(halves, stats):
        yield "pause", truth, words, stat


def noticed(samples, script: Path | None = None) -> bool:
    for where, truth, words, _ in samples:
        full = where != "pause"
        if full and 0 in words[1:]:  # no word of these seeds is 0 by itself: the test of the right program shows it
            return True
        while words and words[-1] == 0:
            words = words[:-1]
        try:
            start, found = decode(words, script)
        except Refused:
            return True
        if differences(truth, start, end_of(words), found):
            return True
    return False


def test_the_right_program_and_decoder_pass(right):
    assert not noticed(right)


@pytest.mark.parametrize("name", PROGRAM_BUGS)
def test_a_mistake_in_the_program_is_noticed(assemble, tmp_path, name):
    assert noticed(sample(tmp_path, assemble(planted(source(), PROGRAM_BUGS[name]))))


@pytest.mark.parametrize("name", DECODER_BUGS)
def test_a_mistake_in_the_decoder_is_noticed(right, tmp_path, name):
    script = tmp_path / "decode.py"
    script.write_text(planted(decoder().read_text(), DECODER_BUGS[name]))
    assert noticed(right, script)
