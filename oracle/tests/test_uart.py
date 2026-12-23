import itertools

import pytest

from oracle.check import ConfigError
from oracle.judge import judge
from oracle.trace import PinTrace
from oracle.wavegen import SETTLE_DEFECTS, UART_DEFECTS, random_words, uart, unsettled

PIN = "uo_out[4]"


def scenario(data, **config):
    return {"name": "t", "checks": [{"id": "tx", "protocol": "uart", "pins": {"data": PIN},
                                     "config": config, "expect": {"bytes": data}}]}


def codes(data, levels, **config):
    return [f["code"] for f in judge(scenario(data, **config), PinTrace.from_levels(levels))]


def typed(line):
    """A hand-typed line after two reset cycles."""
    return {PIN: [1, 1, *line], "rst_n": [0, 0] + [1] * len(line)}


# 0x41 = 0100_0001, LSB first 1,0,0,0,0,0,1,0. Two cycles per bit.
GOLDEN_41 = "1111" "00" "11" "00" "00" "00" "00" "00" "11" "00" "11" "1111"


def test_golden_0x41_8n1():
    assert codes([0x41], typed(GOLDEN_41), cycles_per_bit=2) == []
    assert codes([0x82], typed(GOLDEN_41), cycles_per_bit=2) == ["UART_DATA"]
    assert codes([0x82], typed(GOLDEN_41), cycles_per_bit=2, lsb_first=False) == []


def test_golden_parity():
    # 0x07 has three ones: even parity bit 1, odd parity bit 0. 0x03 has two: even 0, odd 1.
    ones, twos = "111" "0" "11100000", "111" "0" "11000000"
    assert codes([7], typed(ones + "1" "1" "111"), cycles_per_bit=1, parity="even") == []
    assert codes([7], typed(ones + "0" "1" "111"), cycles_per_bit=1, parity="odd") == []
    assert codes([3], typed(twos + "0" "1" "111"), cycles_per_bit=1, parity="even") == []
    assert codes([3], typed(twos + "1" "1" "111"), cycles_per_bit=1, parity="odd") == []
    assert codes([3], typed(twos + "1" "1" "111"), cycles_per_bit=1, parity="even") == ["UART_PARITY"]


def test_golden_fractional_boundaries():
    # 2.5 cycles per bit, 0x55: edges at 2.5 5 7.5 10 ... ; a half may round either way.
    up = "1" "000" "11" "000" "11" "000" "11" "000" "11" "000" "11" "111111"
    down = "1" "00" "111" "00" "111" "00" "111" "00" "111" "00" "111" "111111"
    assert codes([0x55], typed(up), cycles_per_bit=2.5) == []
    assert codes([0x55], typed(down), cycles_per_bit=2.5) == []
    # Rounding error must not accumulate: 3 cycles for every bit is wrong.
    assert codes([0x55], typed("1" + "000111" * 5 + "1111"), cycles_per_bit=2.5) == ["UART_BIT_TIMING"]


@pytest.mark.parametrize("cycles, data_bits, parity, stop_bits, lsb_first", itertools.product(
    [1, 2, 16, 26.0416667, 521], [5, 7, 8, 9], ["none", "even", "odd"], [1, 2], [True, False]))
def test_clean_is_accepted(cycles, data_bits, parity, stop_bits, lsb_first):
    config = dict(cycles_per_bit=cycles, data_bits=data_bits, parity=parity, stop_bits=stop_bits, lsb_first=lsb_first)
    for seed, gap in ((1, 0), (2, 7)):
        data = random_words(seed, 4, data_bits)
        assert codes(data, uart(PIN, data, gap=gap, **config), **config) == []


EXPECTED = {
    "slow_by_one": "UART_BIT_TIMING", "fast_by_one": "UART_BIT_TIMING", "slow_2_percent": "UART_BIT_TIMING",
    "fast_2_percent": "UART_BIT_TIMING", "late_edge": "UART_BIT_TIMING", "missing_stop": "UART_STOP_MISSING",
    "short_stop": "UART_STOP_SHORT", "bad_parity": "UART_PARITY", "glitch": "UART_SHORT_PULSE",
    "short_start": "UART_SHORT_PULSE", "x_bit": "PIN_UNDEFINED", "wrong_bit": "UART_DATA",
    "reversed_bits": "UART_DATA", "extra_byte": "UART_EXTRA_DATA", "missing_byte": "UART_MISSING_DATA",
    "trace_cut": "UART_TRUNCATED", "idle_low": "UART_IDLE_LEVEL", "inverted": "UART_IDLE_LEVEL",
    "stops_mid_byte": "UART_DATA",
}


def test_every_defect_has_an_expected_code():
    assert set(EXPECTED) == set(UART_DEFECTS)


@pytest.mark.parametrize("defect", UART_DEFECTS)
@pytest.mark.parametrize("cycles", [16, 86.8, 521])
def test_defect_is_rejected_with_one_first_cause(defect, cycles):
    data = [0x35, 0xA2, 0x0F]
    config = dict(cycles_per_bit=cycles, parity="even")
    assert codes(data, uart(PIN, data, defect=defect, **config), **config) == [EXPECTED[defect]]


@pytest.mark.parametrize("seed", range(20))
def test_one_cycle_baud_error_is_seen_in_random_data(seed):
    data = random_words(seed, 3, 8)
    for defect in ("slow_by_one", "fast_by_one"):
        assert codes(data, uart(PIN, data, cycles_per_bit=521, defect=defect), cycles_per_bit=521) \
            == ["UART_BIT_TIMING"]


@pytest.mark.parametrize("cycles, gap", [(16, 0), (16, 7), (86.8, 0), (520.8333, 0), (520.8333, 3)])
def test_idle_cycles(cycles, gap):
    data = [0x35, 0xA2, 0x0F]
    levels = uart(PIN, data, cycles_per_bit=cycles, gap=gap)
    idle = [20, gap, gap]
    assert codes(data, levels, cycles_per_bit=cycles, idle_cycles=idle) == []
    assert codes(data, levels, cycles_per_bit=cycles, idle_cycles=[None] * 3) == []
    for i in range(3):
        for off in (-1, 1):
            if idle[i] + off >= 0:
                wrong = [*idle[:i], idle[i] + off, *idle[i + 1:]]
                assert codes(data, levels, cycles_per_bit=cycles, idle_cycles=wrong) == ["UART_IDLE_TIME"]
                assert codes(data, levels, cycles_per_bit=cycles, idle_cycles=wrong, tolerance_cycles=1) == []


def test_the_first_idle_time_counts_from_the_end_of_reset_also_when_the_line_settles():
    s = scenario([0x35], cycles_per_bit=16, idle_cycles=[20])
    s["checks"][0]["settle_cycles"] = 12
    levels = unsettled(uart(PIN, [0x35], cycles_per_bit=16), PIN, 1, 12)
    assert judge(s, PinTrace.from_levels(levels)) == []


def test_a_fractional_rate_restarts_at_each_start_bit():
    """A baud generator that runs on across frames is off by up to a cycle in each frame that follows."""
    edges = [round(k * 520.8333) for k in range(31)]
    line = [1] * 20
    for k in range(30):
        line += [[0, *[1, 0] * 4, 1][k % 10]] * (edges[k + 1] - edges[k])
    assert codes([0x55] * 3, typed(line + [1] * 20), cycles_per_bit=520.8333) == ["UART_BIT_TIMING"]
    assert codes([0x55] * 3, uart(PIN, [0x55] * 3, cycles_per_bit=520.8333), cycles_per_bit=520.8333) == []


def test_every_single_flipped_cycle_is_rejected():
    clean = uart(PIN, [0xA5], cycles_per_bit=3)
    assert codes([0xA5], clean, cycles_per_bit=3) == []
    for cycle in range(clean["rst_n"].index(1), len(clean[PIN])):
        broken = {**clean, PIN: list(clean[PIN])}
        broken[PIN][cycle] ^= 1
        assert codes([0xA5], broken, cycles_per_bit=3), cycle


def test_the_stop_bit_must_be_seen_in_full():
    levels = uart(PIN, [0x35], cycles_per_bit=16)
    begin = levels[PIN].index(0)
    for length, want in ((160, []), (159, ["UART_TRUNCATED"]), (150, ["UART_TRUNCATED"]), (145, ["UART_TRUNCATED"])):
        cut = {pin: wave[:begin + length] for pin, wave in levels.items()}
        assert codes([0x35], cut, cycles_per_bit=16) == want


@pytest.mark.parametrize("at", range(0, 160, 7))
@pytest.mark.parametrize("length", [1, 7])
def test_a_short_pulse_is_rejected_anywhere(at, length):
    levels = uart(PIN, [0x35], cycles_per_bit=16)
    begin = levels[PIN].index(0)
    for c in range(begin + at, begin + at + length):
        levels[PIN][c] ^= 1
    assert codes([0x35], levels, cycles_per_bit=16)


def test_tolerance():
    levels = uart(PIN, [0x35], cycles_per_bit=16, defect="late_edge")
    assert codes([0x35], levels, cycles_per_bit=16, tolerance_cycles=1) == []
    levels = uart(PIN, [0x35], cycles_per_bit=16, defect="slow_by_one")
    assert codes([0x35], levels, cycles_per_bit=16, tolerance_cycles=1) == ["UART_BIT_TIMING"]


def test_finding_points_at_the_first_wrong_edge():
    levels = uart(PIN, [0x01], cycles_per_bit=10, defect="slow_by_one")
    finding = judge(scenario([0x01], cycles_per_bit=10), PinTrace.from_levels(levels))[0]
    begin = levels[PIN].index(0)
    assert finding["cycle"] == begin + 11 and finding["signal"] == PIN and finding["scenario"] == "t"
    assert finding["expected"] == f"cycle {begin + 10}" and finding["actual"] == f"cycle {begin + 11}"
    assert "___-" in finding["window"] and "^" in finding["window"]


def settling(levels, cycles):
    s = scenario([0x35], cycles_per_bit=16)
    s["checks"][0]["settle_cycles"] = cycles
    return [f["code"] for f in judge(s, PinTrace.from_levels(levels))]


def test_a_line_that_starts_low_needs_settle_cycles():
    clean = uart(PIN, [0x35], cycles_per_bit=16)
    levels = unsettled(clean, PIN, 1, 12)
    assert codes([0x35], levels, cycles_per_bit=16) == ["UART_IDLE_LEVEL"]
    assert settling(clean, 12) == settling(levels, 12) == settling(levels, 100) == []
    assert settling(clean, 0) == []


@pytest.mark.parametrize("defect, code", zip(
    SETTLE_DEFECTS, ["PIN_NOT_SETTLED", "UART_SHORT_PULSE", "PIN_NOT_SETTLED"], strict=True))
def test_a_line_that_does_not_settle_cleanly_is_rejected(defect, code):
    clean = uart(PIN, [0x35], cycles_per_bit=16)
    assert settling(unsettled(clean, PIN, 1, 12, defect), 12) == [code]


def test_settling_does_not_hide_a_wrong_frame_or_a_line_that_starts_right_and_wiggles():
    assert settling(unsettled(uart(PIN, [0x35], cycles_per_bit=16, defect="late_edge"), PIN, 1, 12), 12) \
        == ["UART_BIT_TIMING"]
    levels = uart(PIN, [0x35], cycles_per_bit=16)
    levels[PIN][6] = 0
    assert settling(levels, 12) == ["UART_SHORT_PULSE"]
    cut = {pin: wave[:8] for pin, wave in unsettled(levels, PIN, 1, 12).items()}
    assert settling(cut, 12) == ["PIN_NOT_SETTLED"]


@pytest.mark.parametrize("config", [
    {}, {"cycles_per_bit": 0}, {"cycles_per_bit": "16"}, {"cycles_per_bit": float("nan")}, {"cycles_per_bit": True},
    {"cycles_per_bit": 16, "data_bits": 4}, {"cycles_per_bit": 16, "data_bits": 10},
    {"cycles_per_bit": 16, "parity": "mark"}, {"cycles_per_bit": 16, "stop_bits": 3},
    {"cycles_per_bit": 16, "stop_bits": True}, {"cycles_per_bit": 16, "lsb_first": 1},
    {"cycles_per_bit": 16, "tolerance_cycles": 8}, {"cycles_per_bit": 5, "tolerance_cycles": 2}, {"cycles_per_bit": 16, "tolerance_cycles": -1},
    {"cycles_per_bit": 16, "tolerence_cycles": 0}, {"cycles_per_bit": 16, "idle_cycles": None},
    {"cycles_per_bit": 16, "idle_cycles": [0]}, {"cycles_per_bit": 16, "idle_cycles": [20, 0]},
    {"cycles_per_bit": 16, "idle_cycles": []}, {"cycles_per_bit": 16, "idle_cycles": 20},
])
def test_bad_config_raises(config):
    with pytest.raises(ConfigError):
        codes([0x41], uart(PIN, [0x41], cycles_per_bit=16), **config)


@pytest.mark.parametrize("data", [[], [256], [-1], ["A"], None, [True]])
def test_bad_expectation_raises(data):
    with pytest.raises(ConfigError):
        codes(data, uart(PIN, [0x41], cycles_per_bit=16), cycles_per_bit=16)
