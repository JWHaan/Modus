"""The test of the programs' files (test/surprise/test_programs.py) tried on planted mistakes."""
import copy

import pytest

from test.surprise.test_programs import PROGRAMS, SCENARIOS, TEST, faults, scenarios, unjudged

SOURCE = ".org 85\n.thread 2\nloop: WAIT EV ; LD would be a comment\n"
GOOD = {"base": 85, "words": 60, "threads": [{"thread": 2, "entry": 85, "pins": ["uo6"], "events": [{"line": 3}],
                                             "patches": [{"register": "A", "address": 90, "value": 25000, "low": 500, "high": 25000, "least": 8},
                                                         {"register": "r0", "address": 94, "value": 7, "low": 7, "high": 7, "least": None}]}]}


def test_a_good_one():
    assert faults("dali", SOURCE, 60, GOOD) == []


@pytest.mark.parametrize("change", [
    lambda c: c.update(base=0), lambda c: c.update(words=172), lambda c: c["threads"].append(c["threads"][0]), lambda c: c["threads"][0].update(thread=1),
    lambda c: c["threads"][0].update(pins=["uo6", "uo4"]), lambda c: c["threads"][0].update(events=[]), lambda c: c["threads"][0]["patches"].pop(0),
    lambda c: c["threads"][0]["patches"][0].update(value=24999), lambda c: c["threads"][0]["patches"][0].update(low=501)])
def test_a_planted_mistake(change):
    bad = copy.deepcopy(GOOD)
    change(bad)
    assert faults("dali", SOURCE, bad["words"], bad)


@pytest.mark.parametrize("name", PROGRAMS)
def test_only_a_program_with_divided_times_needs_an_ldw_in(name):
    pins, speedup = PROGRAMS[name]
    assert (speedup == 1) == (name in ("mdio", "mil1553", "can_send", "can_receive", "usb"))
    plain = copy.deepcopy(GOOD)
    plain["threads"][0].update(pins=sorted(pins), patches=[GOOD["threads"][0]["patches"][1]])  # only an LDW without `in`
    found = faults(name, SOURCE, 60, plain)
    assert found == ([] if speedup == 1 else ["no LDW ... in, so the scenarios cannot divide the times"])


@pytest.mark.parametrize("name", PROGRAMS)
def test_the_scratch_pin_is_optional_for_three_programs(name):
    pins, speedup = PROGRAMS[name]

    def found(claimed):
        cert = copy.deepcopy(GOOD)
        cert["threads"][0]["pins"] = sorted(claimed)
        if speedup > 1:
            cert["threads"][0]["patches"][0].update(value=25000, low=500, high=25000)
        else:
            cert["threads"][0]["patches"].pop(0)
        return [f for f in faults(name, SOURCE, 60, cert) if f.startswith("output pins")]

    assert not found(pins)
    strange = min({"uio3", "uo1"} - pins)  # a pin that this program does not own
    if "uio7" in pins:  # jtag has TDI there, so it is no scratch pin and may not be missing
        assert name == "jtag" and found(pins - {"uio7"})
    else:
        assert bool(found(pins | {"uio7"})) == (name not in ("mil1553", "can_send", "can_receive"))
    assert found(pins | {strange}) and found(pins | {"uio7", strange})
    if pins:
        assert found(pins - {min(pins)} | {"uio7"})


def test_size_and_data_memory():
    assert faults("dali", SOURCE, 59, GOOD)
    for line in ("LD r0, r1, 0", "again: st r0, r1, 3"):
        assert faults("dali", SOURCE + line + "\n", 60, GOOD) == ["line 4: data memory belongs to the other threads"]


def test_a_program_without_its_scenarios_is_noticed():
    waiting, active = scenarios(TEST / "surprise" / "scenarios"), scenarios(TEST / "scenarios")
    for name, least in SCENARIOS.items():
        assert waiting.count(name) + active.count(name) == least  # each scenario is in exactly one of the two folders
        assert unjudged(name, [name] * least, []) == []
        assert unjudged(name, [name] * (least - 1), []) and unjudged(name, [name] * (least - 1), [name]) and unjudged(name, [name] * least, [name])
