"""Done when: "Matches the model's trace on directed tests".

The directed tests are those of W2 in test/model. Each states a program, host actions, pin levels and the exact records that
spec/isa.md and spec/architecture.md demand, worked out by hand and with the bug that it catches in its docstring. ARCH "Trace" gives
the model and the RTL one format, so here the same tests run with `run` of w5_rtl.py in the place of the model's: the records then come from
the ports of modus_core. That `run` also judges the outputs of the core in every cycle and compares each run with the model.

W2's tests of the command line are left out: they are about files and exit codes, which RTL does not have. One test of test_host.py mixes both; its legal
cases are in test_a_write_that_changes_no_waiting_word below.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import w5_rtl  # noqa: E402
from w2_bench import NOP, SET, jmp, map_out, op, same  # noqa: E402

MODEL_TESTS = Path(__file__).resolve().parents[1] / "model"
# How many test functions each file had when this was written. Fewer means that checks of the RTL were lost.
FILES = {"instructions": 32, "timing": 22, "host": 29, "loops": 10}
NOT_FOR_RTL = {
    # It looks at the exit code and message of the model's command line. In four of its cases a waiting word changes, which is an error there
    # and undefined for the RTL, ARCH section 15, point 11. The other four are defined: test_a_write_that_changes_no_waiting_word.
    ("host", "test_a_write_under_a_waiting_instruction_is_an_error"),
}


def _no_model(*_):
    raise AssertionError("this directed test starts the model by itself and cannot judge the RTL; list it in NOT_FOR_RTL")


def _load(name: str) -> dict:
    spec = importlib.util.spec_from_file_location(f"w5_directed_{name}", MODEL_TESTS / f"test_{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.run = w5_rtl.run
    module.launch = _no_model
    return {key: value for key, value in vars(module).items() if key.startswith("test_") and callable(value)}


LOADED = {name: _load(name) for name in FILES}
for _file, _tests in LOADED.items():
    for _name, _test in _tests.items():
        if (_file, _name) not in NOT_FOR_RTL:
            globals()[f"test_{_file}_{_name.removeprefix('test_')}"] = _test


@pytest.mark.parametrize("name", FILES)
def test_no_directed_test_was_lost(name):
    """Bug: a test/model file that was renamed or emptied, so that the RTL is judged by less than before."""
    assert len(LOADED[name]) >= FILES[name], f"test/model/test_{name}.py: expected at least {FILES[name]} tests, got {len(LOADED[name])}"
    lost = [test for file, test in NOT_FOR_RTL if file == name and test not in LOADED[name]]
    assert not lost, f"NOT_FOR_RTL names tests that do not exist: {lost}"


@pytest.mark.parametrize("k,word", [(12, NOP), (65, NOP), (66, NOP), *((k, SET("0---")) for k in (12, 14, 15, 16, 17, 18, 19, 58, 62, 63, 64, 65, 66))])
def test_a_write_that_changes_no_waiting_word(tmp_path, k, word):
    """ARCH "Trace", "Writes to a running program": the word of an instruction is the one at its address in its first fetch cycle σ - 3. The SET at 01 waits from
    16 to 68, so it is fetched in 13, 17, ... 65. Threads 1 to 3 are stopped, so a `pwrite` in k is done in k, or in k + 1 if k is one of these cycles.
    Defined, and so tested, are a write before the first fetch (12: the new word executes at once), one after the last fetch (66: the SET still
    executes, and the new word the next time), and one with the same word at any time, in each phase and at both ends of the wait.
    The words (12, 65 and 66, NOP) and (15, the same word) are the legal cases of test_a_write_under_a_waiting_instruction_is_an_error.
    Bugs: a write that takes the fetch cycle of the thread that waits, or gives it a word that is not its own; a write that ends the wait or starts it anew;
    a word read at the start of the program only."""
    w = k + (k % 4 == 1)
    early = NOP if (w, word) == (12, NOP) else SET("0---")  # what the first round executes at 01
    trace = w5_rtl.run(tmp_path, [op("NOW", n=60), SET("0---"), map_out(0, "uo4"), op("NOW", n=20), jmp("AL", 0)], ["9 run 1", f"{k} pwrite 01 {word:04x}"], 260)
    same(trace.H, [f"H {w} pwrite 01 {word:04x} done"], f"pwrite in {k}")
    # By hand from ISA section 4.2: a round is NOW in s, D = s + 60; SET from s + 4 to the first slot from D - 5 on, s + 56, or a NOP in s + 4; and 3 more slots.
    expected, pins, s, mapped = [], [], 12, False
    for word_at_1 in (early, word, word):
        e = s + 4 if word_at_1 == NOP else s + 56
        expected += [f"I {s} {s} 0 00 b03c - {s + 60:04x} 00", f"I {s + 4} {e} 0 01 {word_at_1:04x} {'r0=0000' if word_at_1 == NOP else '-'} {s + 60:04x} 00"]
        if word_at_1 != NOP and mapped and not pins:
            pins = [f"P {s + 60} ef 00 00"]
        expected += [f"I {e + 4} {e + 4} 0 02 3014 - {s + 60:04x} 00", f"I {e + 8} {e + 8} 0 03 b014 - {e + 28:04x} 00", f"I {e + 12} {e + 12} 0 04 8000 - {e + 28:04x} 00"]
        s, mapped = e + 16, True
    same(trace.I[:15], expected, f"pwrite of {word:04x} in {k}, done in {w}")
    same(trace.P[:1], pins, f"pwrite of {word:04x} in {k}, done in {w}")
