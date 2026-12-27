"""The DALI checker on waveforms made without it: clean ones pass, each fault is found under its own code."""
import pytest

from oracle.check import ConfigError
from oracle.judge import judge
from oracle.tests.dali_wave import SPEEDUP, TE, drawn, levels
from oracle.trace import PinTrace

QUERY, ANSWER, OFF = 0x0390, 0x04, 0xFF00
EXPECT = [{"forward": QUERY, "answer": ANSWER}, {"forward": OFF, "answer": "none"}]


def bus(first=(TE,), second=(TE,), wait=9000, gap=17000, answer=drawn(ANSWER, 8), forward=drawn(QUERY, 16), last=drawn(OFF, 16)):
    return [("tx", forward, list(first)), ("gap", wait), ("rx", answer, list(second)), ("gap", gap), ("tx", last, list(first))]


def codes(wave, expect=EXPECT, **config):
    if isinstance(wave, list):
        wave = levels(wave)
    check = {"id": "c", "protocol": "dali", "pins": {"tx": "uo_out[6]", "rx": "ui_in[7]"},
             "config": {"clock_hz": 60_000_000, "speedup": SPEEDUP, **config}, "expect": {"frames": expect}}
    return [f["code"] for f in judge({"name": "t", "checks": [check]}, PinTrace.from_levels(wave))]


def test_the_example_of_the_sheet():
    assert drawn(QUERY, 16).startswith("_-" "-_" "-_") and len(drawn(QUERY, 16)) == 34
    assert drawn(ANSWER, 8) == "_-" "-_-_-_-_-_" "_-" "-_-_"


def test_clean():
    assert codes(bus()) == []
    assert codes(bus(), te_cycles=500) == []
    ones = bus(answer=drawn(0xFF, 8), forward=drawn(0xFFFF, 16), last=drawn(0x0001, 16))  # the last bit is a 1
    assert codes(ones, [{"forward": 0xFFFF, "answer": 0xFF}, {"forward": 1, "answer": "none"}], te_cycles=500) == []


def test_real_speed():
    slow = {pin: [level for level in line for _ in range(50)] for pin, line in levels(bus()).items()}
    assert codes(slow, speedup=1, te_cycles=25000) == []


def test_every_limit_is_legal_up_to_its_last_cycle():
    for half in (450, 550):
        assert codes(bus(first=(half,))) == []
    for half in (400, 600):
        assert codes(bus(second=(half,))) == []
    assert codes(bus(second=(400, 600))) == []  # every level of 2 Te then lasts 1000 cycles
    for wait in (6600, 12600):
        assert codes(bus(wait=wait)) == []
    assert codes(bus(gap=16200)) == []


@pytest.mark.parametrize("change, code", [
    ({"first": (449,)}, "DALI_BIT_TIMING"), ({"first": (551,)}, "DALI_BIT_TIMING"),
    ({"second": (399,)}, "DALI_BIT_TIMING"), ({"second": (601,)}, "DALI_BIT_TIMING"),
    ({"wait": 6599}, "DALI_ANSWER_TIME"), ({"wait": 12601}, "DALI_ANSWER_TIME"),
    ({"gap": 16199}, "DALI_GAP"),
])
def test_one_cycle_outside_a_limit(change, code):
    assert codes(bus(**change)) == [code]


def test_the_gap_when_no_answer_comes():
    def two(gap):
        return [("tx", drawn(QUERY, 16), [TE]), ("gap", gap), ("tx", drawn(OFF, 16), [TE])]
    expect = [{"forward": QUERY, "answer": "none"}, {"forward": OFF, "answer": "none"}]
    assert codes(two(16200), expect) == []
    assert codes(two(16199), expect) == ["DALI_GAP"]
    assert codes(two(2000), expect) == ["DALI_STOP"]


def test_exact_times():
    assert codes(bus(first=(501,)), te_cycles=500) == ["DALI_EXACT"]
    assert codes(bus(first=(499,)), te_cycles=500) == ["DALI_EXACT"]
    one_edge = [500] * 7 + [501, 499] + [500] * 25
    assert codes(bus(first=one_edge), te_cycles=500) == ["DALI_EXACT"]
    assert codes(bus(first=one_edge), te_cycles=500, tolerance_cycles=1) == []
    assert codes(bus(first=one_edge)) == []


@pytest.mark.parametrize("change, code", [
    ({"forward": drawn(QUERY ^ 0x0100, 16)}, "DALI_DATA"),
    ({"forward": drawn(0x09C0, 16)}, "DALI_DATA"),  # least significant bit first
    ({"forward": drawn(QUERY, 16)[2:]}, "DALI_DATA"),  # no start bit: the first low half is taken for one
    ({"forward": drawn(QUERY >> 1, 15)}, "DALI_LENGTH"),  # the last bit is missing
    ({"forward": drawn(QUERY * 2, 17)}, "DALI_STOP"),  # one bit too many
    ({"forward": drawn(QUERY, 16).translate(str.maketrans("_-", "-_"))}, "DALI_CODE"),  # the levels of 0 and 1 exchanged
    ({"answer": drawn(0x06, 8)}, "DALI_DATA"),
    ({"answer": drawn(ANSWER, 7)}, "DALI_DATA"),
    ({"answer": "_-" + "-_" * 3 + "__" + "-_" * 4}, "DALI_BIT_TIMING"),  # three halves low
    ({"answer": "_-" + "-_" * 4 + "--" + "_-" + "-_" * 2}, "DALI_CODE"),  # a bit without an edge in its middle
    ({"answer": "_-" + "-_" * 5}, "DALI_LENGTH"),
])
def test_wrong_frames(change, code):
    found = codes(bus(**change))
    assert found == [code], found


def test_missing_and_extra_frames():
    assert codes([("gap", 50000)]) == ["DALI_MISSING_FRAME"]
    assert codes(bus()[:4]) == ["DALI_MISSING_FRAME"]
    assert codes(bus(), EXPECT[:1]) == ["DALI_EXTRA_FRAME"]
    assert codes([("tx", drawn(QUERY, 16), [TE]), ("gap", 20000)], EXPECT[:1]) == ["DALI_NO_ANSWER"]
    assert codes(bus(), [{"forward": QUERY, "answer": "none"}, EXPECT[1]]) == ["DALI_BUS"]


def test_a_damaged_answer():
    broken = bus(answer="_-" + "-_-_" + "___" + "-_-_-")
    assert codes(broken, [{"forward": QUERY, "answer": "damaged"}, EXPECT[1]]) == []
    assert codes(broken) == ["DALI_BIT_TIMING"]


def low(wave, pin, begin, cycles):
    wave[pin][begin:begin + cycles] = [0] * cycles
    return wave


def test_pulses_and_collisions():
    after = 303 + 34 * TE + 3000
    pulse = low(levels(bus()), "ui_in[7]", after, 120)
    assert codes(pulse) == ["DALI_ANSWER_TIME"]
    assert codes(pulse, judge_device=False) == []
    assert codes(low(levels(bus()), "ui_in[7]", after, 121), judge_device=False) == ["DALI_ANSWER_TIME"]
    assert codes(low(levels(bus()), "ui_in[7]", 100, 5)) == ["DALI_BUS"]
    inside = low(levels(bus()), "ui_in[7]", 303 + 3 * TE + 600, 200)  # the gear pulls while the design sends
    assert codes(inside) == ["DALI_COLLISION"]
    glitch = low(low(levels(bus()), "uo_out[6]", after, 1), "ui_in[7]", after + 1, 1)  # the design pulls for one cycle
    assert codes(glitch) == ["DALI_NO_ANSWER"]


def test_the_delay_of_the_bus():
    assert codes(levels(bus(), delay=120)) == []
    assert codes(levels(bus(), delay=121)) == ["DALI_COLLISION"]


def test_levels_at_rest_and_undefined_levels():
    assert codes(low(levels(bus()), "ui_in[7]", 0, 30)) == ["DALI_IDLE_LEVEL"]
    wave = levels(bus())
    wave["uo_out[6]"][500] = "x"
    assert codes(wave) == ["PIN_UNDEFINED"]


@pytest.mark.parametrize("cut", [303 + 5000, 303 + 34 * TE + 2000, 303 + 34 * TE + 9000 + 3000, 303 + 34 * TE + 9000 + 18 * TE + 17000 + 34 * TE + 12000])
def test_a_trace_that_ends_early(cut):
    assert codes({k: v[:cut] for k, v in levels(bus()).items()}) == ["DALI_TRUNCATED"]


@pytest.mark.parametrize("expect", [[], [{"forward": 1}], [{"forward": 0x10000, "answer": "none"}], [{"forward": 1, "answer": 256}], [{"forward": 1, "answer": "yes"}],
                                    [{"forward": 1, "answer": None}], [{"forward": 1, "answer": "none", "te": 3}]])
def test_what_cannot_be_judged(expect):
    with pytest.raises(ConfigError):
        codes(bus(), expect)
