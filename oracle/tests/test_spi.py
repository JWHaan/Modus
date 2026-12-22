import itertools

import pytest

from oracle.check import ConfigError
from oracle.judge import judge
from oracle.trace import PinTrace
from oracle.wavegen import SPI_DEFECTS, random_words, spi, unsettled

PINS = {"cs": "uio[0]", "mosi": "uio[1]", "miso": "uio[2]", "sck": "uio[3]"}
FRAMES = [{"mosi": [0xA5, 0x3C], "miso": [0x5A, 0xC1]}, {"mosi": [0x96], "miso": [0x0F]}]


def scenario(frames, pins=PINS, **config):
    return {"name": "t", "checks": [{"id": "bus", "protocol": "spi", "pins": pins, "config": config,
                                     "expect": {"frames": frames}}]}


def codes(frames, levels, pins=PINS, **config):
    return [f["code"] for f in judge(scenario(frames, pins, **config), PinTrace.from_levels(levels))]


def typed(cs, sck, mosi):
    assert len(cs) == len(sck) == len(mosi)
    n = len(cs)
    return {"uio[0]": "11" + cs, "uio[3]": sck[0] * 2 + sck, "uio[1]": mosi[0] * 2 + mosi, "rst_n": "00" + "1" * n}


WRITE_ONLY = {k: PINS[k] for k in ("cs", "sck", "mosi")}


def golden(frames, wave, mode):
    return codes(frames, typed(*wave), WRITE_ONLY, mode=mode, half_period_cycles=1)


# 0xA5 = 1010_0101, MSB first, one cycle per half period.
MODE_0 = ("11" "0000000000000000" "0" "11",
          "00" "0101010101010101" "0" "00",
          "00" "1100110000110011" "0" "00")
MODE_3 = ("11" "0" "0000000000000000" "11",
          "11" "1" "0101010101010101" "11",
          "00" "0" "1100110000110011" "00")


def test_golden_0xa5():
    want = [{"mosi": [0xA5]}]
    assert golden(want, MODE_0, 0) == []
    assert golden(want, MODE_3, 3) == []
    assert golden([{"mosi": [0xA4]}], MODE_0, 0) == ["SPI_MOSI_DATA"]
    # Read with the wrong mode, the same wires are wrong.
    assert golden(want, MODE_0, 3) == ["SPI_IDLE_LEVEL"]
    assert golden(want, MODE_3, 0) == ["SPI_IDLE_LEVEL"]
    assert golden(want, MODE_0, 1) == ["SPI_DATA_EDGE"]
    assert golden(want, MODE_3, 2) == ["SPI_DATA_EDGE"]


@pytest.mark.parametrize("mode, half, bits, msb_first", itertools.product(
    range(4), [1, 2, 5, 30], [4, 8, 16], [True, False]))
def test_clean_is_accepted(mode, half, bits, msb_first):
    config = dict(mode=mode, bits=bits, msb_first=msb_first)
    for seed, delay in ((1, 0), (2, half - 1)):
        w = random_words(seed, 8, bits)
        frames = [{"mosi": w[0:3], "miso": w[3:6]}, {"mosi": w[6:7], "miso": w[7:8]}]
        levels = spi(PINS, frames, half_period=half, miso_delay=delay, **config)
        assert codes(frames, levels, half_period_cycles=half, **config) == []


EXPECTED = {
    "wrong_edge": "SPI_DATA_EDGE", "early_data": "SPI_DATA_EDGE", "slow_clock": "SPI_HALF_PERIOD",
    "one_long_half": "SPI_HALF_PERIOD", "extra_clock": "SPI_BIT_COUNT", "missing_clock": "SPI_BIT_COUNT",
    "cs_early": "SPI_BIT_COUNT", "cs_with_clock": "SPI_CS_TIMING",
    "clock_while_deselected": "SPI_CLOCK_WHILE_DESELECTED", "wrong_idle": "SPI_IDLE_LEVEL", "x_bit": "PIN_UNDEFINED",
    "wrong_mosi": "SPI_MOSI_DATA", "wrong_miso": "SPI_MISO_DATA", "miso_late": "SPI_SETUP",
    "miso_unstable": "SPI_SETUP", "extra_word": "SPI_BIT_COUNT", "missing_word": "SPI_BIT_COUNT",
    "extra_frame": "SPI_EXTRA_FRAME", "missing_frame": "SPI_MISSING_FRAME", "trace_cut": "SPI_TRUNCATED",
    "cs_low_at_start": "SPI_CS_ACTIVE_AT_START",
}


def test_every_defect_has_an_expected_code():
    assert set(EXPECTED) == set(SPI_DEFECTS)


@pytest.mark.parametrize("defect", SPI_DEFECTS)
@pytest.mark.parametrize("mode", range(4))
@pytest.mark.parametrize("half", [4, 30])
def test_defect_is_rejected_with_one_first_cause(defect, mode, half):
    levels = spi(PINS, FRAMES, mode=mode, half_period=half, miso_delay=1, defect=defect)
    assert codes(FRAMES, levels, mode=mode, half_period_cycles=half) == [EXPECTED[defect]]


@pytest.mark.parametrize("mode", range(4))
def test_every_single_flipped_clock_or_select_cycle_is_rejected(mode):
    frames = [{"mosi": [0xA5], "miso": [0x5A]}]
    clean = spi(PINS, frames, mode=mode, half_period=3)
    config = dict(mode=mode, half_period_cycles=3)
    assert codes(frames, clean, **config) == []
    cs = clean["uio[0]"]
    # Legal: CS leads or trails SCK by one cycle more or less.
    legal = {("cs", c + d) for c in range(1, len(cs)) if cs[c] != cs[c - 1] for d in (-1, 0)}
    for role, cycle in itertools.product(("cs", "sck"), range(3, len(cs))):
        if (role, cycle) in legal:
            continue
        broken = {**clean, PINS[role]: list(clean[PINS[role]])}
        broken[PINS[role]][cycle] ^= 1
        assert codes(frames, broken, **config), (role, cycle)


def test_setup_and_hold_limits():
    frames = [{"mosi": [0xA5], "miso": [0x5A]}]
    levels = spi(PINS, frames, mode=0, half_period=10, miso_delay=6)
    assert codes(frames, levels, mode=0, half_period_cycles=10, min_setup_cycles=4) == []
    assert codes(frames, levels, mode=0, half_period_cycles=10, min_setup_cycles=5) == ["SPI_SETUP"]
    # MISO that lets go 3 cycles after the sampling edge: 13 cycles behind the edge before it.
    early = spi(PINS, frames, mode=0, half_period=10)
    early["uio[2]"] = early["uio[2]"][7:] + [1] * 7
    assert codes(frames, early, mode=0, half_period_cycles=10, min_hold_cycles=3) == []
    assert codes(frames, early, mode=0, half_period_cycles=10, min_hold_cycles=4) == ["SPI_HOLD"]


@pytest.mark.parametrize("mode", range(4))
def test_mosi_is_free_before_the_first_and_after_the_last_sampling_edge(mode):
    frames = [{"mosi": [0xA5], "miso": [0x5A]}]
    levels = spi(PINS, frames, mode=mode, half_period=10)
    mosi, cs = levels["uio[1]"], levels["uio[0]"]
    fall, rise = cs.index(0), max(c for c in range(1, len(cs)) if cs[c - 1:c + 1] == [0, 1])
    mosi[fall + 3] ^= 1
    mosi[rise - 3] ^= 1
    assert codes(frames, levels, mode=mode, half_period_cycles=10) == []


@pytest.mark.parametrize("mode", range(4))
def test_cs_must_outlast_the_last_clock_edge(mode):
    frames = [{"mosi": [0xA5], "miso": [0x5A]}]
    levels = spi(PINS, frames, mode=mode, half_period=10)
    cs = levels["uio[0]"]
    rise = max(c for c in range(1, len(cs)) if cs[c - 1:c + 1] == [0, 1])  # 10 cycles after the last edge
    cs[rise - 6:rise] = [1] * 6
    assert codes(frames, levels, mode=mode, half_period_cycles=10, min_hold_cycles=4) == []
    assert codes(frames, levels, mode=mode, half_period_cycles=10, min_hold_cycles=5) == ["SPI_CS_TIMING"]


def exact(mode, half):
    """The times of the generator: CS leads and trails by half a period, and MOSI moves with CS in modes 0 and 2."""
    return {"mode": mode, "half_period_cycles": half, "lead_cycles": half, "lag_cycles": half, "idle_cycles": [20, 9],
            **({} if mode & 1 else {"first_data_cycles": 0})}


@pytest.mark.parametrize("mode", range(4))
@pytest.mark.parametrize("key, code", {
    "lead_cycles": "SPI_CS_TIMING", "lag_cycles": "SPI_CS_TIMING", "first_data_cycles": "SPI_DATA_EDGE",
    "idle_cycles": "SPI_IDLE_TIME"}.items())
def test_exact_times(mode, key, code):
    levels, config = spi(PINS, FRAMES, mode=mode, half_period=10), exact(mode, 10)
    assert codes(FRAMES, levels, **config) == []
    if key not in config:
        return
    wrong = [[20, 8], [20, 10], [19, 9], [21, 9]] if key == "idle_cycles" else [config[key] + d for d in (-1, 1)]
    for value in (v for v in wrong if v != -1):
        assert codes(FRAMES, levels, **{**config, key: value}) == [code]
        assert codes(FRAMES, levels, **{**config, key: value}, tolerance_cycles=1) == []
    assert codes(FRAMES, levels, mode=mode, half_period_cycles=10, **{key: config[key]}) \
        == (["SPI_DATA_EDGE"] if mode in (0, 2) and key in ("lead_cycles", "lag_cycles") else [])


@pytest.mark.parametrize("mode", range(4))
def test_with_exact_times_no_flip_is_accepted_but_mosi_while_cs_is_high(mode):
    clean = spi(PINS, FRAMES, mode=mode, half_period=3)
    assert codes(FRAMES, clean, **exact(mode, 3)) == []
    cs = clean["uio[0]"]
    for role, cycle in itertools.product(("cs", "sck", "mosi"), range(3, len(cs))):
        broken = {**clean, PINS[role]: list(clean[PINS[role]])}
        broken[PINS[role]][cycle] ^= 1
        if codes(FRAMES, broken, **exact(mode, 3)) == []:
            assert role == "mosi" and cs[cycle] == 1, (role, cycle)


def test_the_first_bit_may_come_some_cycles_after_cs_or_be_there_before():
    late = spi(PINS, FRAMES, mode=0, half_period=10)
    falls = [c for c in range(1, len(late["uio[0]"])) if late["uio[0]"][c - 1:c + 1] == [1, 0]]
    early = {**late, "uio[1]": list(late["uio[1]"])}
    for fall in falls:
        late["uio[1]"][fall:fall + 4] = [0] * 4
        early["uio[1]"][fall - 2:fall] = [1] * 2
    config = exact(0, 10)
    assert codes(FRAMES, late, **{**config, "first_data_cycles": 4}) == []
    assert codes(FRAMES, late, **{**config, "first_data_cycles": 3}) == ["SPI_DATA_EDGE"]
    without = {k: v for k, v in config.items() if k != "first_data_cycles"}
    assert codes(FRAMES, late, **without) == ["SPI_DATA_EDGE"]
    assert codes(FRAMES, early, **without) == codes(FRAMES, early, **config) == []


@pytest.mark.parametrize("role, cycle", [("cs", 3), ("sck", 3), ("mosi", 23)])
def test_outputs_must_not_rely_on_the_pull_up(role, cycle):
    """Mode 3 with CS, SCK and MOSI that are only ever pulled low. MOSI counts from the first CS low."""
    levels = spi(PINS, FRAMES, mode=3, half_period=4)
    n = len(levels["rst_n"])
    enables = {"uio_oe" + PINS[r][3:]: [1] * n for r in ("cs", "sck", "mosi")}
    levels["uio[1]"] = [m if cs == 0 else 1 for m, cs in zip(levels["uio[1]"], levels["uio[0]"])]
    released = {**enables, "uio_oe[1]": [1 - cs for cs in levels["uio[0]"]]}
    assert codes(FRAMES, {**levels, **released}, mode=3, half_period_cycles=4) == []
    enables["uio_oe" + PINS[role][3:]] = [1 - level for level in levels[PINS[role]]]
    found = judge(scenario(FRAMES, mode=3, half_period_cycles=4), PinTrace.from_levels({**levels, **enables}))
    assert [f["code"] for f in found] == ["PIN_NOT_DRIVEN"] and found[0]["cycle"] >= cycle


def test_pins_may_move_while_reset_ends():
    levels = spi(PINS, FRAMES, mode=0, half_period=4)
    levels["uio[0]"][:3], levels["uio[3]"][:3] = [0] * 3, [1] * 3
    assert codes(FRAMES, levels, mode=0, half_period_cycles=4) == []


def test_tolerance():
    levels = spi(PINS, FRAMES, mode=0, half_period=6, defect="one_long_half")
    assert codes(FRAMES, levels, mode=0, half_period_cycles=6, tolerance_cycles=2) == []
    assert codes(FRAMES, levels, mode=0, half_period_cycles=6, tolerance_cycles=1) == ["SPI_HALF_PERIOD"]


@pytest.mark.parametrize("role, moves", [("cs", "SPI_BIT_COUNT"), ("sck", "SPI_CLOCK_WHILE_DESELECTED")])
@pytest.mark.parametrize("mode", range(4))
def test_settling(mode, role, moves):
    clean = spi(PINS, FRAMES, mode=mode, half_period=4)
    idle = 1 if role == "cs" else mode >> 1

    def settle(levels, cycles):
        check = {"id": "bus", "protocol": "spi", "pins": PINS, "config": {"mode": mode, "half_period_cycles": 4},
                 "expect": {"frames": FRAMES}, "settle_cycles": cycles}
        return [f["code"] for f in judge({"name": "t", "checks": [check]}, PinTrace.from_levels(levels))]

    levels = unsettled(clean, PINS[role], idle, 5)
    assert codes(FRAMES, levels, mode=mode, half_period_cycles=4) \
        == [{"cs": "SPI_CS_ACTIVE_AT_START", "sck": "SPI_IDLE_LEVEL"}[role]]
    assert settle(clean, 5) == settle(levels, 5) == settle(levels, 6) == []
    assert settle(levels, 4) == settle(levels, 0) == ["PIN_NOT_SETTLED"]
    assert settle(unsettled(clean, PINS[role], idle, 5, "wiggles"), 9) == [moves]


def test_dead_design_is_rejected():
    n = 200
    levels = {"uio[0]": [1] * n, "uio[1]": [1] * n, "uio[2]": [1] * n, "uio[3]": [0] * n, "rst_n": [0] + [1] * (n - 1)}
    assert codes(FRAMES, levels, mode=0, half_period_cycles=4) == ["SPI_MISSING_FRAME"]


GOOD = {"mode": 0, "half_period_cycles": 4}


@pytest.mark.parametrize("config", [
    {}, {"mode": 0}, {**GOOD, "mode": 4}, {**GOOD, "mode": True}, {**GOOD, "half_period_cycles": 0},
    {**GOOD, "half_period_cycles": 2.5}, {**GOOD, "bits": 0}, {**GOOD, "bits": 65}, {**GOOD, "min_setup_cycles": 5},
    {**GOOD, "min_hold_cycles": 0}, {**GOOD, "tolerance_cycles": 2}, {**GOOD, "cpol": 0},
    {**GOOD, "lead_cycles": 0}, {**GOOD, "lead_cycles": None}, {**GOOD, "lag_cycles": 0}, {**GOOD, "lag_cycles": 1.5},
    {**GOOD, "min_setup_cycles": 4, "lead_cycles": 3}, {**GOOD, "min_hold_cycles": 4, "lag_cycles": 3},
    {**GOOD, "first_data_cycles": -1}, {**GOOD, "mode": 1, "first_data_cycles": 0}, {**GOOD, "idle_cycles": None},
    {**GOOD, "idle_cycles": [20]}, {**GOOD, "idle_cycles": [20, 0]}, {**GOOD, "idle_cycles": [20, 9, 9]},
])
def test_bad_config_raises(config):
    with pytest.raises(ConfigError):
        codes(FRAMES, spi(PINS, FRAMES, mode=0, half_period=4), **config)


@pytest.mark.parametrize("frames", [
    [], [{}], [{"mosi": [1]}], [{"mosi": [1], "miso": [1, 2]}], [{"mosi": [256], "miso": [0]}],
    [{"mosi": [], "miso": []}], [{"mosi": [1], "miso": [1], "cs": 0}],
])
def test_bad_expectation_raises(frames):
    with pytest.raises(ConfigError):
        codes(frames, spi(PINS, FRAMES, mode=0, half_period=4), **GOOD)


@pytest.mark.parametrize("drop", [("cs",), ("sck",), ("mosi", "miso")])
def test_missing_pins_raise(drop):
    pins = {k: v for k, v in PINS.items() if k not in drop}
    with pytest.raises(ConfigError):
        codes(FRAMES, spi(PINS, FRAMES, mode=0, half_period=4), pins, **GOOD)
