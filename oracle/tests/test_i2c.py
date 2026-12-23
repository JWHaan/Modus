from dataclasses import replace

import pytest

from oracle.check import ConfigError
from oracle.i2c import min_cycles
from oracle.judge import judge
from oracle.trace import PinTrace, TraceError
from oracle.wavegen import I2C_DEFECTS, I2C_EXACT_DEFECTS, I2cTiming, i2c, random_words, unsettled

PINS = {"scl": "uio[2]", "sda": "uio[3]"}
WRITE = {"address": 0x50, "rw": "write", "data": [0x12, 0xC3], "acks": [True, True, True], "end": "stop"}
SET_POINTER = {"address": 0x2D, "rw": "write", "data": [0x07], "acks": [True, True], "end": "restart"}
READ = {"address": 0x2D, "rw": "read", "data": [0xA5, 0x3C], "acks": [True, True, False], "end": "stop"}
ALL = [SET_POINTER, READ, WRITE]

# Table values of UM10204 times the clock, worked out by hand. The period needs more than tLOW + tHIGH, and
# data must be valid 207, 54, 43 or 27 cycles after SCL falls, which leaves more than the minimum setup time.
SLOWEST_LEGAL = {  # (clock_hz, speed)
    (60_000_000, "standard"): I2cTiming(low=282, high=318, hold_start=240, setup_start=282, setup_stop=240,
                                        bus_free=282, setup_data=75),
    (60_000_000, "fast"): I2cTiming(low=78, high=72, hold_start=36, setup_start=36, setup_stop=36, bus_free=78,
                                    setup_data=24),
    (48_000_000, "fast"): I2cTiming(low=63, high=57, hold_start=29, setup_start=29, setup_stop=29, bus_free=63,
                                    setup_data=20),
    (60_000_000, "fast_plus"): I2cTiming(low=30, high=30, hold_start=16, setup_start=16, setup_stop=16, bus_free=30,
                                         setup_data=3),
}


def scenario(transactions, pins=PINS, **config):
    return {"name": "t", "checks": [{"id": "bus", "protocol": "i2c", "pins": pins,
                                     "config": {"clock_hz": 60_000_000, "speed": "fast", **config},
                                     "expect": {"transactions": transactions}}]}


def codes(transactions, levels, pins=PINS, **config):
    return [f["code"] for f in judge(scenario(transactions, pins, **config), PinTrace.from_levels(levels))]


FAST = SLOWEST_LEGAL[60_000_000, "fast"]


def test_minimum_cycles_round_up():
    names = ("tHD;STA", "tLOW", "tHIGH", "tSU;STA", "tSU;DAT", "tSU;STO", "tBUF", "1/fSCL")
    assert [min_cycles(n, "standard", 60_000_000) for n in names] == [240, 282, 240, 282, 15, 240, 282, 600]
    assert [min_cycles(n, "fast", 60_000_000) for n in names] == [36, 78, 36, 36, 6, 36, 78, 150]
    assert [min_cycles(n, "fast_plus", 60_000_000) for n in names] == [16, 30, 16, 16, 3, 16, 30, 60]
    assert min_cycles("tLOW", "fast", 48_000_000) == 63  # 62.4
    assert min_cycles("tSU;DAT", "standard", 1_000_000) == 1


def test_golden_start_0xa0_ack_stop():
    # At 1 MHz fast mode needs: tLOW 2, tHIGH 1, period 3, tHD;STA 1, tSU;STO 1, tSU;DAT 1 cycles.
    # Address 0x50, write: 1 0 1 0 0 0 0 0, then ACK = 0. Each bit: SCL low low high.
    scl = "111" "1" + "001" * 9 + "001" "1" "111"
    sda = "111" "0" "111" "000" "111" "000" "000" "000" "000" "000" + "000" + "000" "1" "111"
    assert len(scl) == len(sda)
    levels = {"uio[2]": "11" + scl, "uio[3]": "11" + sda, "rst_n": "00" + "1" * len(scl)}
    want = {"address": 0x50, "rw": "write", "data": [], "acks": [True], "end": "stop"}
    config = {"clock_hz": 1_000_000}
    assert codes([want], levels, **config) == []
    assert codes([{**want, "acks": [False]}], levels, **config) == ["I2C_ACK"]
    assert codes([{**want, "rw": "read"}], levels, **config) == ["I2C_ADDRESS"]
    assert codes([{**want, "address": 0x51}], levels, **config) == ["I2C_ADDRESS"]


@pytest.mark.parametrize("clock_hz, speed", SLOWEST_LEGAL)
@pytest.mark.parametrize("stretch", [0, 1, 500])
@pytest.mark.parametrize("seed", range(4))
def test_clean_is_accepted(clock_hz, speed, stretch, seed):
    timing = SLOWEST_LEGAL[clock_hz, speed]
    a, b, *data = random_words(seed, 8, 7)
    data = [v * 2 + 1 for v in data]
    transactions = [
        {"address": a, "rw": "write", "data": data[:3], "acks": [True] * 3 + [False], "end": "stop"},
        {"address": b, "rw": "write", "data": data[3:4], "acks": [True, True], "end": "restart"},
        {"address": b, "rw": "read", "data": data[4:], "acks": [True, True, False], "end": "stop"},
        {"address": 0x7F, "rw": "read", "data": [], "acks": [False], "end": "stop"},
        {"address": 0, "rw": "write", "data": [0x00, 0xFF], "acks": [True] * 3, "end": "stop"},
    ]
    levels = i2c(2, 3, transactions, timing, stretch=stretch)
    assert codes(transactions, levels, clock_hz=clock_hz, speed=speed) == []


@pytest.mark.parametrize("field, code", {
    "low": "I2C_TLOW", "high": "I2C_CLOCK_RATE", "hold_start": "I2C_THD_STA", "setup_start": "I2C_TSU_STA",
    "setup_stop": "I2C_TSU_STO", "bus_free": "I2C_TBUF", "setup_data": "I2C_TVD_DAT"}.items())
@pytest.mark.parametrize("clock_hz, speed", SLOWEST_LEGAL)
def test_one_cycle_too_short_is_rejected(clock_hz, speed, field, code):
    timing = SLOWEST_LEGAL[clock_hz, speed]
    timing = replace(timing, **{field: getattr(timing, field) - 1})
    if (field, speed) == ("setup_data", "fast_plus"):
        code = "I2C_TSU_DAT"  # both limits are reached at once, and SCL rises before the bit ends
    if field == "low":
        timing = replace(timing, high=timing.high + 1)
    levels = i2c(2, 3, [WRITE, *ALL], timing)
    assert codes([WRITE, *ALL], levels, clock_hz=clock_hz, speed=speed) == [code]


def test_high_time():
    ok = replace(FAST, low=120, high=36, setup_data=66)
    short = replace(ok, high=35)
    assert codes(ALL, i2c(2, 3, ALL, ok)) == []
    assert codes(ALL, i2c(2, 3, ALL, short)) == ["I2C_THIGH"]


def held_by_target(levels, after, enables=("uio_oe[2]",)):
    """The same wires, but from `after` cycles after each SCL fall the target holds SCL and the controller lets go."""
    low, wave = 0, list(levels["uio_oe[2]"])
    peer = [0] * len(wave)
    for cycle, scl in enumerate(levels["uio[2]"]):
        low = 0 if scl else low + 1
        if low > after:
            wave[cycle], peer[cycle] = 0, 1
    changed = {"uio_oe[2]": wave, "peer_oe[2]": peer}
    return {**levels, "peer_oe[2]": [0] * len(wave), **{name: changed[name] for name in enables}}


@pytest.mark.parametrize("clock_hz, speed, least, latest", [
    (60_000_000, "standard", 15, 207), (60_000_000, "fast", 6, 54), (48_000_000, "fast", 5, 43),
    (60_000_000, "fast_plus", 3, 27)])
def test_data_must_be_valid_in_time_unless_the_clock_is_stretched(clock_hz, speed, least, latest):
    def run(offset, setup, change=lambda levels: levels):
        timing = replace(SLOWEST_LEGAL[clock_hz, speed], low=offset + setup, setup_data=setup)
        return codes(ALL, change(i2c(2, 3, ALL, timing)), clock_hz=clock_hz, speed=speed)

    assert run(latest, 100) == []
    assert run(latest + 1, 100) == run(400, 100) == ["I2C_TVD_DAT"]
    for enables in (["uio_oe[2]"], ["peer_oe[2]"], ["uio_oe[2]", "peer_oe[2]"]):  # who holds SCL shows in either
        assert run(400, least, lambda w: held_by_target(w, latest, enables)) == []
        assert run(400, least - 1, lambda w: held_by_target(w, latest, enables)) == ["I2C_TSU_DAT"]
        assert run(400, 100, lambda w: held_by_target(w, 401, enables)) == ["I2C_TVD_DAT"]  # held only afterwards


def test_the_data_valid_time_is_for_bits_and_not_for_a_stop():
    refused = [{**WRITE, "acks": [True, True, False]}]
    levels = i2c(2, 3, refused, FAST)
    scl = levels["uio[2]"]
    fall = max(c for c in range(1, len(scl)) if (scl[c - 1], scl[c]) == (1, 0))
    assert levels["uio[3]"][fall + 53:fall + 55] == [1, 0]
    for cycle in range(fall + 54, fall + 70):
        levels["uio[3]"][cycle], levels["uio_oe[3]"][cycle] = 1, 0
    assert codes(refused, levels) == []


EXPECTED = {
    "sda_change_while_high": ["I2C_DATA_WHILE_SCL_HIGH"], "missing_ack": ["I2C_ACK"], "unexpected_ack": ["I2C_ACK"],
    "missing_stop": ["I2C_MISSING_STOP"], "drives_high": ["I2C_DRIVES_HIGH"],
    "contention": ["PIN_CONTENTION", "I2C_DRIVES_HIGH"], "extra_byte": ["I2C_EXTRA_BYTE"],
    "missing_byte": ["I2C_MISSING_BYTE"], "wrong_address": ["I2C_ADDRESS"], "wrong_data": ["I2C_DATA"],
    "extra_clock_when_idle": ["I2C_CLOCK_WHILE_IDLE"], "stop_mid_byte": ["I2C_DATA_WHILE_SCL_HIGH"],
    "extra_transfer": ["I2C_EXTRA_TRANSFER"], "missing_transfer": ["I2C_MISSING_TRANSFER"],
    "wrong_end": ["I2C_END"], "trace_cut": ["I2C_TRUNCATED"], "x_bit": ["PIN_UNDEFINED"],
    "bus_low_at_start": ["I2C_BUS_NOT_IDLE"],
}


def test_every_defect_has_an_expected_code():
    assert set(EXPECTED) == set(I2C_DEFECTS)


@pytest.mark.parametrize("defect", I2C_DEFECTS)
@pytest.mark.parametrize("first", [WRITE, READ], ids=["write", "read"])
def test_defect_is_rejected_with_its_first_cause(defect, first):
    transactions = [first, *ALL]
    levels = i2c(2, 3, transactions, FAST, defect=defect)
    assert codes(transactions, levels) == EXPECTED[defect]


def test_every_single_flipped_data_cycle_is_rejected():
    want = [{**WRITE, "data": [0x12], "acks": [True, True]}]
    # At 3 MHz fast mode needs data 1 cycle before SCL rises and at most 2 cycles after it falls.
    timing = I2cTiming(low=4, high=4, hold_start=2, setup_start=2, setup_stop=2, bus_free=4, setup_data=2)
    clean = i2c(2, 3, want, timing)
    assert codes(want, clean, clock_hz=3_000_000) == []
    scl, sda = clean["uio[2]"], clean["uio[3]"]
    falls = [c for c in range(1, len(scl)) if (scl[c - 1], scl[c]) == (1, 0)]
    # START one cycle earlier and STOP one cycle later are legal. SDA may be anything in the first two low
    # cycles, and in the third one before the STOP, where it is no data.
    legal = {sda.index(0) - 1, len(sda) - sda[::-1].index(0), falls[-1] + 2, *falls, *(f + 1 for f in falls)}
    for cycle in range(4, len(scl)):
        broken = {**clean, "uio[3]": list(clean["uio[3]"])}
        broken["uio[3]"][cycle] ^= 1
        assert (codes(want, broken, clock_hz=3_000_000) == []) == (cycle in legal), cycle


def test_push_pull_pins_and_other_configs_are_refused():
    levels = i2c(2, 3, ALL, FAST)
    for bad in ({"speed": "turbo"}, {"clock_hz": 0}, {"open_drain": False}, {"tolerance_cycles": 1}, {"exact": None}):
        with pytest.raises(ConfigError):
            codes(ALL, levels, **bad)
    with pytest.raises(ConfigError):
        codes(ALL, {**levels, "uo_out[0]": levels["uio[2]"]}, {**PINS, "scl": "uo_out[0]"})


@pytest.mark.parametrize("change", [
    {"address": 0x80}, {"rw": "w"}, {"data": [256, 0]}, {"data": None}, {"acks": True}, {"acks": [True]}, {"acks": [0, 0, 0]}, {"end": "restart"},
    {"end": None}, {"stretch": 1},
])
def test_bad_expectation_raises(change):
    with pytest.raises(ConfigError):
        codes([{**WRITE, **change}], i2c(2, 3, [WRITE], FAST))
    with pytest.raises(ConfigError):
        codes([], i2c(2, 3, [WRITE], FAST))


# All times differ from their minimum, so that one cycle less is only an error of the exact time.
ROOMY = I2cTiming(low=100, high=80, hold_start=80, setup_start=80, setup_stop=80, bus_free=90, setup_data=50)
# Idle cycles before the first START: 20 from the generator. Then bus free time after each STOP.
EXACT = {"low_cycles": 100, "high_cycles": 80, "data_offset_cycles": 50, "idle_cycles": [20, 90]}
EXACT_CODES = {
    "long_low": "LOW", "long_low_while_stretched": "LOW", "pulls_scl_while_stretched": "LOW", "long_high": "HIGH",
    "late_data": "DATA", "early_data": "DATA", "late_ack_release": "DATA", "keeps_ack_low": "DRIVER",
    "sda_pulse_while_acked": "DATA", "sda_twice": "DATA", "long_start_hold": "START_HOLD",
    "long_restart_setup": "START_SETUP", "long_restart_hold": "START_HOLD", "long_stop_setup": "STOP_SETUP",
    "long_bus_free": "IDLE", "late_first_start": "IDLE",
}


@pytest.mark.parametrize("stretch", [0, 1, 500])
def test_exact_accepts_a_clean_bus(stretch):
    levels = i2c(2, 3, [WRITE, *ALL[:2]], ROOMY, stretch=stretch)
    assert codes([WRITE, *ALL[:2]], levels, exact=EXACT) == []
    assert codes([WRITE, *ALL[:2]], levels, exact={**EXACT, "idle_cycles": [None, 90]}) == []
    slow = replace(ROOMY, setup_data=ROOMY.low)  # SDA changes together with SCL
    assert codes(ALL, i2c(2, 3, ALL, slow, stretch=stretch), exact={**EXACT, "data_offset_cycles": 0}) == []


def test_every_exact_defect_has_an_expected_code():
    assert set(EXACT_CODES) == set(I2C_EXACT_DEFECTS)


@pytest.mark.parametrize("defect", I2C_EXACT_DEFECTS)
def test_only_exact_timing_sees_these_defects(defect):
    transactions = [WRITE, *ALL[:2]]
    levels = i2c(2, 3, transactions, ROOMY, stretch=30, defect=defect)
    assert codes(transactions, levels) == []
    assert codes(transactions, levels, exact=EXACT) == ["I2C_EXACT_" + EXACT_CODES[defect]]
    # A tolerance of one cycle forgives an event that is one cycle off, but not one that should not exist.
    needless = defect in ("pulls_scl_while_stretched", "keeps_ack_low", "sda_pulse_while_acked", "sda_twice")
    assert codes(transactions, levels, exact={**EXACT, "tolerance_cycles": 1}) \
        == ["I2C_EXACT_" + EXACT_CODES[defect]] * needless


@pytest.mark.parametrize("key", ["low_cycles", "high_cycles", "data_offset_cycles"])
@pytest.mark.parametrize("off", [-1, 1])
def test_exact_rejects_both_directions(key, off):
    assert codes(ALL, i2c(2, 3, ALL, ROOMY), exact={**EXACT, key: EXACT[key] + off})
    for idle in ([20 + off, 90], [20, 90 + off]):
        assert codes(ALL, i2c(2, 3, ALL, ROOMY), exact={**EXACT, "idle_cycles": idle}) == ["I2C_EXACT_IDLE"]


def test_exact_does_not_hide_the_other_rules():
    for defect in I2C_DEFECTS:
        assert codes(ALL, i2c(2, 3, ALL, ROOMY, defect=defect), exact=EXACT), defect
    short = replace(ROOMY, low=77, setup_data=27)
    assert codes(ALL, i2c(2, 3, ALL, short), exact={**EXACT, "low_cycles": 77}) == ["I2C_TLOW"]


def test_every_single_change_of_what_the_controller_drives_is_rejected():
    want = [{**WRITE, "data": [0x12], "acks": [True, True]}]
    timing = I2cTiming(low=4, high=4, hold_start=4, setup_start=4, setup_stop=4, bus_free=5, setup_data=2)
    exact = {"low_cycles": 4, "high_cycles": 4, "data_offset_cycles": 2, "idle_cycles": [20]}
    clean = i2c(2, 3, want, timing)
    assert codes(want, clean, clock_hz=3_000_000, exact=exact) == []
    for pin in ("uio_oe[2]", "uio_oe[3]"):
        other = "uio[2]" if pin == "uio_oe[2]" else "uio[3]"
        for cycle in range(4, len(clean[pin])):
            target_pulls = clean[pin][cycle] == 0 and clean[other][cycle] == 0
            broken = {**clean, pin: list(clean[pin]), other: list(clean[other])}
            broken[pin][cycle] ^= 1
            broken[other][cycle] = 0 if target_pulls else 1 - broken[pin][cycle]
            assert codes(want, broken, clock_hz=3_000_000, exact=exact), (pin, cycle)


@pytest.mark.parametrize("change", [
    {"low_cycles": 0}, {"low_cycles": None}, {"high_cycles": 80.0}, {"data_offset_cycles": -1},
    {"data_offset_cycles": 100}, {"tolerance_cycles": 25}, {"tolerance_cycles": 40}, {"tolerance_cycles": -1},
    {"idle_cycles": None}, {"idle_cycles": 20}, {"idle_cycles": []}, {"idle_cycles": [20]}, {"idle_cycles": [20, 90, 90]},
    {"idle_cycles": [0, 90]}, {"idle_cycles": ["20", 90]}, {"hold_cycles": 80},
])
def test_bad_exact_raises(change):
    with pytest.raises(ConfigError):
        codes(ALL, i2c(2, 3, ALL, ROOMY), exact={**EXACT, **change})


def test_idle_cycles_may_be_left_out_only_when_no_start_follows_a_stop():
    short = {k: v for k, v in EXACT.items() if k != "idle_cycles"}
    with pytest.raises(ConfigError, match="idle_cycles"):
        codes(ALL, i2c(2, 3, ALL, ROOMY), exact=short)
    for defect, want in ((None, []), ("late_first_start", []), ("long_stop_setup", ["I2C_EXACT_STOP_SETUP"])):
        assert codes([WRITE], i2c(2, 3, [WRITE], ROOMY, defect=defect), exact=short) == want


def test_exact_needs_the_output_enables():
    levels = i2c(2, 3, ALL, ROOMY)
    del levels["uio_oe[3]"]
    with pytest.raises(TraceError):
        codes(ALL, levels, exact=EXACT)


def test_settling():
    def settle(levels, cycles, exact=EXACT):
        s = scenario(ALL, exact=exact)
        s["checks"][0]["settle_cycles"] = cycles
        return [f["code"] for f in judge(s, PinTrace.from_levels(levels))]

    clean = i2c(2, 3, ALL, ROOMY)
    both = unsettled(unsettled(clean, "uio[2]", 1, 4), "uio[3]", 1, 6)
    for enable, cycles in (("uio_oe[2]", 4), ("uio_oe[3]", 6)):  # the design itself pulls low
        both = unsettled(both, enable, 0, cycles)
    assert codes(ALL, both) == ["I2C_BUS_NOT_IDLE"]
    assert settle(clean, 6) == settle(both, 6) == []  # idle_cycles still count from the end of reset
    assert settle(both, 5) == ["PIN_NOT_SETTLED"]
    assert settle(unsettled(clean, "uio[2]", 1, 4, "wiggles"), 9) == ["I2C_CLOCK_WHILE_IDLE"]
    # SCL is idle first and moves again before SDA is.
    early = unsettled(unsettled(clean, "uio[2]", 1, 2, "wiggles"), "uio[3]", 1, 9)
    assert settle(early, 9) == ["PIN_SETTLES_TWICE"]
    late = i2c(2, 3, ALL, ROOMY, defect="long_bus_free")
    assert settle(late, 6) == ["I2C_EXACT_IDLE"]
    pushed = {**clean, "uio_oe[2]": list(both["uio_oe[2]"]), "uio_out[2]": [1] * len(both["uio_oe[2]"])}
    assert settle(pushed, 6) == ["I2C_DRIVES_HIGH"]
