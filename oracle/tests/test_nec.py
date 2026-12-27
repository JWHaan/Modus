"""The NEC checker on waveforms made without it: clean ones pass, each fault is found under its own code."""
import pytest

from oracle.check import ConfigError
from oracle.judge import judge
from oracle.tests.nec_wave import REPEAT, SPEEDUP, UNIT, light, line, scaled, units
from oracle.trace import PinTrace

DATA = [0x59, 0xA6, 0x16, 0xE9]
PERIOD = 129600  # 108 ms
FRAME = scaled(units(DATA))
END = 1000 + sum(FRAME) + 5000


def codes(wave, signals=(DATA,), pin="ui_in[2]", side="peer", speedup=SPEEDUP, **config):
    check = {"id": "c", "protocol": "nec", "pins": {"ir": pin}, "config": {"clock_hz": 60_000_000, "speedup": speedup, "side": side, **config}, "expect": {"signals": list(signals)}}
    return [f["code"] for f in judge({"name": "t", "checks": [check]}, PinTrace.from_levels(wave))]


def frame(lengths, n=None, **more):
    return line([(1000, lengths)], n or 1000 + sum(lengths) + 5000, **more)


def test_the_example_of_the_sheet():
    bits = "".join("1" if n == 3 else "0" for n in units(DATA)[3:-1:2])
    assert bits == "10011010" "01100101" "01101000" "10010111"
    assert sum(units(DATA)) * 562.5 == 68062.5


def test_clean():
    assert codes(frame(FRAME)) == []
    assert codes(frame(FRAME), side="design") == []
    assert codes(frame(FRAME, on=1), on_level=1) == []
    held = line([(1000, FRAME), (1000 + PERIOD, scaled(REPEAT)), (1000 + 2 * PERIOD, scaled(REPEAT))], 1000 + 2 * PERIOD + 20000)
    assert codes(held, [DATA, "repeat", "repeat"]) == []


def test_real_speed():
    assert codes(frame(scaled(REPEAT, 33750), 1000 + 21 * 33750 + 120000), ["repeat"], speedup=1) == []


def changed(place, by, lengths=FRAME):
    out = list(lengths)
    out[place] += by
    return out


# place in the row of lengths: 0 leader burst, 1 its space, 2 and 3 the first bit (a 1), 4 and 5 the second (a 0)
PEER = {0: (10103, 11529), 1: (4941, 5827), 2: (484, 898), 3: (1735, 2284), 5: (452, 866)}
DESIGN = {0: (10260, 11340), 1: (5130, 5670), 2: (642, 708), 3: (1924, 2126), 5: (642, 708)}


@pytest.mark.parametrize("side, place, low, high", [("peer", p, *v) for p, v in PEER.items()] + [("design", p, *v) for p, v in DESIGN.items()])
def test_every_limit_is_exact_to_one_cycle(side, place, low, high):
    code = "NEC_SPACE" if place % 2 else "NEC_BURST"
    for value, want in ((low, []), (high, []), (low - 1, [code]), (high + 1, [code])):
        lengths = list(FRAME)
        lengths[place] = value
        assert codes(frame(lengths), side=side) == want, value


@pytest.mark.parametrize("side, low, high", [("peer", 2376, 2992), ("design", 2565, 2835)])
def test_the_space_of_a_repeat_code(side, low, high):
    for value, want in ((low, []), (high, []), (low - 1, ["NEC_SPACE"]), (high + 1, ["NEC_SPACE"])):
        assert codes(frame([10800, value, 675]), ["repeat"], side=side) == want, value


def test_a_slow_and_a_fast_remote_behind_a_bad_module():
    for unit, longer in ((642, -157), (642, 189), (708, -157), (708, 189)):
        assert codes(frame(scaled(units(DATA), unit, longer))) == [], (unit, longer)


@pytest.mark.parametrize("gap, want", [(123120, []), (123119, ["NEC_PERIOD"]), (136080, []), (136081, ["NEC_PERIOD"])])
def test_the_time_between_repeat_codes(gap, want):
    assert codes(line([(1000, FRAME), (1000 + gap, scaled(REPEAT))], 160000), [DATA, "repeat"], side="design") == want


def test_a_second_frame_may_come_later_but_not_earlier():
    for gap, want in ((123119, ["NEC_PERIOD"]), (200000, [])):
        assert codes(line([(1000, FRAME), (1000 + gap, FRAME)], 300000), [DATA, DATA], side="design") == want


@pytest.mark.parametrize("wave, code", [
    (frame(scaled(units([0x59, 0xA6, 0x17, 0xE9]))), "NEC_DATA"),
    (frame(scaled(units([0x9A, 0x65, 0x68, 0x97]))), "NEC_DATA"),  # most significant bit first
    (frame(scaled(units(DATA[:3])), END), "NEC_SHORT_FRAME"),
    (frame(scaled(units(DATA + [0]))), "NEC_EXTRA"),
    (frame(FRAME[:-2], END), "NEC_SHORT_FRAME"),  # the last burst is missing
    (frame(scaled(REPEAT), END), "NEC_SPACE"),
    (frame(FRAME[2:], END), "NEC_BURST"),  # no leader
    (frame(changed(20, 675)), "NEC_BURST"),
    (line([(1000, FRAME), (120000, [50])], 130000), "NEC_EXTRA"),
    (line([(1000, FRAME), (500, [50])], END), "NEC_BURST"),
    (line([], 50000), "NEC_MISSING"),
    (frame(FRAME, on=1), "NEC_IDLE_LEVEL"),
    ({k: v[:40300] for k, v in frame(FRAME).items()}, "NEC_TRUNCATED"),
    ({k: v[:9000] for k, v in frame(FRAME).items()}, "NEC_TRUNCATED"),
])
def test_wrong_signals(wave, code):
    assert codes(wave) == [code]


def test_a_pulse_in_a_space():
    wave = frame(FRAME)
    wave["ui_in[2]"][1003 + sum(FRAME[:3]) + 1000] = 0
    assert codes(wave) == ["NEC_SPACE"]


# A sender with a carrier, divided by 20: 79 cycles per period, 26 of them light; 21 periods for a burst, 342 for the leader.
def shine(data=DATA, period=79, on=26, burst=21, leader=342, zero=3375, one=6750, lead=40500, tail=8000, change=None):
    starts, at = [(1000, leader)], 1000 + lead
    for byte in data:
        for k in range(8):
            starts.append((at, burst))
            at += one if byte >> k & 1 else zero
    starts.append((at, burst))
    if change:
        change(starts)
    return light(starts, at + tail, period, on)


EXACT = {"period_cycles": 79, "on_cycles": 26, "leader_periods": 342, "burst_periods": 21, "leader_cycles": 40500, "zero_cycles": 3375, "one_cycles": 6750}


def lit(wave, exact=EXACT, signals=(DATA,), **config):
    return codes(wave, signals, pin="uo_out[7]", side="design", speedup=20, carrier=True, exact=exact, **config)


def test_a_carrier():
    assert lit(shine()) == []
    assert lit(shine(), {}) == []
    assert lit(shine(burst=20), {}) == ["NEC_BURST"]
    assert codes(shine(), pin="uo_out[7]", side="design", speedup=20) == ["NEC_BURST"]  # the blinking is not a burst


@pytest.mark.parametrize("change", [{"period": 78}, {"period": 80}, {"on": 25}, {"on": 27}, {"leader": 341}, {"burst": 22}, {"zero": 3376}, {"one": 6749}, {"lead": 40501}])
def test_one_step_away_from_the_exact_times(change):
    assert lit(shine(**change)) == ["NEC_EXACT"]


@pytest.mark.parametrize("change, code", [({"period": 74, "on": 22, "burst": 23, "leader": 365}, "NEC_CARRIER"), ({"period": 84, "on": 25, "burst": 20, "leader": 321}, "NEC_CARRIER"),
                                          ({"on": 18}, "NEC_DUTY"), ({"on": 28}, "NEC_DUTY"), ({"on": 40}, "NEC_DUTY")])
def test_the_limits_of_the_carrier(change, code):
    assert lit(shine(**change), {}) == [code]


def test_one_flash_too_late():
    wave = shine()
    line = wave["uo_out[7]"]
    at = 1003 + 100 * 79
    line[at], line[at + 26] = 1, 0
    assert lit(wave, {}) == [] and lit(wave) == ["NEC_EXACT"]


@pytest.mark.parametrize("signals, config", [([], {}), ([[1, 2, 3]], {}), ([[1, 2, 3, 256]], {}), (["again"], {}), ([DATA], {"side": "both"}), ([DATA], {"carrier": True}),
                                            ([DATA], {"side": "design", "exact": {"period_cycles": 5}}), ([DATA], {"on_level": 2})])
def test_what_cannot_be_judged(signals, config):
    with pytest.raises(ConfigError):
        codes(frame(FRAME), signals, **config)
