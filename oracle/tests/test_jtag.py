"""The JTAG checker on waveforms made without it: clean ones pass, each fault is found under its own code. And the device."""
import random

import pytest

from oracle.check import ConfigError
from oracle.judge import judge
from oracle.jtag_device import TAP, JtagChain
from oracle.tests.jtag_wave import RESET, TCK, TDI, TDO, TMS, idle, levels, scan
from oracle.trace import PinTrace

ID = 0x4BA00477
READ_ID = scan(False, 32, 0xFFFFFFFF, ID)
WAVE = RESET + READ_ID + idle(3) + scan(True, 4, 0b1110, 0b0001) + scan(False, 17, 0x1A5C3, 0x14B86)
DR32 = {"dr": {"bits": 32, "tdi": [0xFFFF, 0xFFFF], "tdo": [0x0477, 0x4BA0]}}
SEQUENCE = [{"reset": 5}, DR32, {"idle": 3}, {"ir": {"bits": 4, "tdi": [0xE], "tdo": [1]}},
            {"dr": {"bits": 17, "tdi": [0xA5C3, 1], "tdo": [0x4B86, 1]}}]
SMALL, ONE = RESET + READ_ID, [{"reset": 5}, DR32]
PINS = {"tck": TCK, "tms": TMS, "tdi": TDI, "tdo": TDO}


def codes(wave, sequence=SEQUENCE, half=10, settle=30, **config):
    if isinstance(wave, list):
        wave = levels(wave, half)
    check = {"id": "c", "protocol": "jtag", "pins": PINS, "config": {"clock_hz": 60_000_000, "half_period_cycles": half, **config},
             "expect": {"sequence": sequence}}
    if settle is not None:
        check["settle_cycles"] = settle
    return [f["code"] for f in judge({"name": "t", "checks": [check]}, PinTrace.from_levels(wave))]


@pytest.mark.parametrize("half", [2, 10, 15, 30])
def test_clean(half):
    assert codes(WAVE, half=half) == []


@pytest.mark.parametrize("delay", [0, 1, 8, 9])
def test_tdo_at_both_ends(delay):
    assert codes(levels(WAVE, delay=delay)) == []


def test_tdo_with_the_rising_edge():
    assert codes(levels(WAVE, delay=10)) != []
    found = levels(SMALL, delay=9)
    rise = rises(found)[10]
    found[TDO][rise - 1] = 1 - found[TDO][rise]
    assert codes(found, ONE) == ["JTAG_TDO_SETUP"]


@pytest.mark.parametrize("n", [1, 2, 15, 16, 17, 31, 32, 33, 48, 100])
def test_any_length(n):
    random.seed(n)
    out, back = random.getrandbits(n), random.getrandbits(n)
    split = lambda v: [v >> k & 0xFFFF for k in range(0, n, 16)]  # noqa: E731
    for kind in ("ir", "dr"):
        wave = RESET + scan(kind == "ir", n, out, back, rest=50)
        assert codes(wave, [{"reset": 5}, {kind: {"bits": n, "tdi": split(out), "tdo": split(back)}}]) == []
        other = "dr" if kind == "ir" else "ir"
        assert codes(wave, [{"reset": 5}, {other: {"bits": n, "tdi": split(out), "tdo": split(back)}}]) == ["JTAG_TMS"]


def rises(wave):
    return [n for n in range(5, len(wave[TCK])) if wave[TCK][n] and not wave[TCK][n - 1]]


# -- faults -------------------------------------------------------------------

def change(clocks, k, tms=None, tdi=None, tdo=None, rest=None):
    out = list(clocks)
    old = out[k]
    out[k] = tuple(o if n is None else n for o, n in zip(old, (tms, tdi, tdo, rest)))
    return out


BIT0 = 6 + 3  # the clock of the first bit of the scan


@pytest.mark.parametrize("wave, code", [
    (change(SMALL, BIT0 + 5, tdi=0), "JTAG_TDI"),
    (change(SMALL, BIT0 + 5, tdo=0), "JTAG_TDO"),
    (change(SMALL, BIT0 + 5, tms=1), "JTAG_TMS"),
    (change(SMALL, BIT0 + 31, tms=0), "JTAG_TMS"),  # does not leave the shift state
    (RESET + scan(False, 31, 0x7FFFFFFF, ID % 2**31), "JTAG_TMS"),  # one bit too few
    (RESET + scan(False, 33, 2**33 - 1, ID), "JTAG_TMS"),  # one too many
    (RESET + scan(True, 32, 2**32 - 1, ID), "JTAG_TMS"),  # the other register
    (RESET[1:] + READ_ID, "JTAG_TMS"),  # four clocks of reset
    (RESET[:5] + READ_ID, "JTAG_TMS"),  # not through Run-Test/Idle
    (RESET + scan(False, 32, 2**32 - 1, int(f"{ID:032b}"[::-1], 2)), "JTAG_TDO"),  # highest bit first
    (SMALL[:-1], "JTAG_MISSING_CLOCK"), (SMALL + idle(1), "JTAG_EXTRA_CLOCK"),
    (change(SMALL, BIT0 + 5, rest=1), "JTAG_CLOCK"),  # a rest inside a word
    (change(SMALL, BIT0 + 1, rest=-1), "JTAG_CLOCK"), (change(SMALL, BIT0 + 16, rest=-1), "JTAG_CLOCK"),
    (change(SMALL, 6, rest=-1), "JTAG_DATA_EDGE"),  # TMS moves there, so it is too late as well
    (change(SMALL, len(SMALL) - 1, rest=5), "JTAG_CLOCK"),
])
def test_wrong_clocks(wave, code):
    assert codes(wave, ONE) == [code]


@pytest.mark.parametrize("k", [6, BIT0, BIT0 + 16, BIT0 + 32])
def test_the_clock_may_rest_low_before_a_word(k):
    assert codes(change(SMALL, k, rest=5000), ONE) == []


def test_every_single_wrong_bit_of_the_design_is_found():
    for k, (tms, tdi, _, _) in enumerate(SMALL):
        assert codes(change(SMALL, k, tms=1 - tms), ONE) == ["JTAG_TMS"], k
        shifting = BIT0 <= k < BIT0 + 32
        assert codes(change(SMALL, k, tdi=1 - tdi), ONE) == (["JTAG_TDI"] if shifting else []), k


def test_the_high_time():
    for more, code in ((-1, "JTAG_CLOCK"), (1, "JTAG_CLOCK")):
        wave = levels(SMALL)
        at = rises(wave)[12]
        for line in wave.values():
            if more > 0:
                line.insert(at + 3, line[at + 3])
            else:
                del line[at + 3]
        assert codes(wave, ONE) == [code]
        assert codes(wave, ONE, tolerance_cycles=1) == []


@pytest.mark.parametrize("pin", [TMS, TDI])
@pytest.mark.parametrize("shift", [-1, 1])
def test_data_one_cycle_off(pin, shift):
    """The design moves a line one cycle before the falling edge, or one after it."""
    wave = levels(change(SMALL, BIT0 + 5, tdi=0) if pin == TDI else SMALL)
    sequence = [{"reset": 5}, {"dr": {**DR32["dr"], "tdi": [0xFFDF, 0xFFFF]}}] if pin == TDI else ONE
    assert codes(wave, sequence) == []
    line = wave[pin]
    k = next(n for n in range(100, len(line)) if line[n] != line[n - 1])
    line[k - 1 if shift < 0 else k] = line[k] if shift < 0 else line[k - 1]
    assert codes(wave, sequence) == ["JTAG_DATA_EDGE"]


def test_a_spike():
    for pin, at in ((TMS, 3), (TDI, 3), (TMS, -5), (TDI, -5)):  # while TCK is high, and while it is low
        wave = levels(SMALL)
        n = rises(wave)[12] + at
        wave[pin][n] = 1 - wave[pin][n]
        assert codes(wave, ONE) == ["JTAG_DATA_EDGE"]
    wave = levels(SMALL)
    wave[TCK][rises(wave)[12] + 3] = 0
    assert codes(wave, ONE) == ["JTAG_CLOCK"]


def test_two_changes_while_the_clock_rests():
    wave = levels(change(SMALL, 6, rest=100))
    n = rises(wave)[6] - 60
    wave[TDI][n:n + 20] = [0] * 20
    assert codes(wave, ONE) == ["JTAG_DATA_EDGE"]


def test_lines_that_are_not_driven():
    for k in (5, 6, 7):
        wave = levels(SMALL)
        wave[f"uio_oe[{k}]"] = [0] * len(wave["rst_n"])
        assert "PIN_NOT_DRIVEN" in codes(wave, ONE)
        wave = levels(SMALL)
        wave[f"uio_oe[{k}]"][300] = 0
        assert "PIN_NOT_DRIVEN" in codes(wave, ONE)
        wave = levels(SMALL)
        wave[(TCK, TMS, TDI)[k - 5]][300] = "x"
        assert "PIN_UNDEFINED" in codes(wave, ONE)


def test_the_start():
    assert "PIN_NOT_DRIVEN" in codes(levels(SMALL, begin=31), ONE, settle=30)
    assert codes(levels(SMALL, begin=30), ONE, settle=30) == []
    assert codes(levels(SMALL, begin=0), ONE, settle=None) == []
    wave = levels(SMALL)
    assert set(codes(wave, ONE, settle=None)) == {"PIN_NOT_DRIVEN"}
    for k in (5, 6, 7):
        wave[f"uio_oe[{k}]"] = [1] * len(wave["rst_n"])
    assert codes(wave, ONE, settle=None) == ["JTAG_IDLE_LEVEL"]  # TCK is 1 at the start
    assert codes(levels(SMALL, begin=20, rest=9), ONE) != []


@pytest.mark.parametrize("begins, good", [((100, 100, 100), True), ((100, 2900, 2900), False), ((2900, 100, 100), False), ((100, 101, 100), False), ((100, 100, 101), False),
                                          ((3000, 3000, 3000), True)])
def test_the_design_takes_its_lines_over_in_one_change(begins, good):
    wave = levels(SMALL, begin=3000)
    for k, begin in zip((5, 6, 7), begins):
        wave[f"uio_oe[{k}]"] = [int(n >= 3 + begin) for n in range(len(wave["rst_n"]))]
    wave[TCK][3 + begins[0]:3 + 3000] = [0] * (3000 - begins[0])
    assert codes(wave, ONE, settle=3000) == ([] if good else ["JTAG_READY"])


@pytest.mark.parametrize("pin, wrong", [(TCK, 1), (TMS, 0), (TDI, 0)])
def test_a_line_that_first_has_another_level(pin, wrong):
    wave = levels(SMALL, begin=20)
    wave[pin][23:28] = [wrong] * 5
    assert codes(wave, ONE, settle=30) == ["JTAG_READY"]


def test_a_dead_design():
    n = 2000
    wave = {"rst_n": [0] * 3 + [1] * n, **{p: [1] * (n + 3) for p in PINS.values()}, **{f"uio_oe[{k}]": [0] * (n + 3) for k in (5, 6, 7)}}
    assert codes(wave, ONE)


def test_every_cut_trace_is_refused():
    wave = levels(SMALL, tail=10)
    n = len(wave["rst_n"])
    assert codes(wave, ONE) == []
    for end in range(40, n, 7):
        assert codes({p: line[:end] for p, line in wave.items()}, ONE), end
    assert codes({p: line[:n - 1] for p, line in wave.items()}, ONE) == ["JTAG_TRUNCATED"]


def test_a_device_that_the_scenario_disturbs():
    wave = change(SMALL, BIT0 + 5, tdo=0)
    assert codes(wave, ONE, judge_device=False) == []


@pytest.mark.parametrize("sequence, config", [
    ([], {}), ([{"reset": 4}], {}), ([DR32], {}), ([{"reset": 5}, {"idle": 0}], {}), ([{"reset": 5}, {"pause": 1}], {}),
    ([{"reset": 5}, {"dr": {"bits": 4, "tdi": [0x1F], "tdo": [0]}}], {}), ([{"reset": 5}, {"dr": {"bits": 17, "tdi": [0], "tdo": [0, 0]}}], {}),
    ([{"reset": 5}, {"dr": {"bits": 4, "tdi": [1]}}], {}), ([{"reset": 5}, {"dr": {"bits": 0, "tdi": [1], "tdo": [1]}}], {}),
    (ONE, {"tolerance_cycles": 10}), (ONE, {"speedup": 2}), (ONE, {"judge_device": 1})])
def test_what_cannot_be_judged(sequence, config):
    with pytest.raises(ConfigError):
        codes(SMALL, sequence, **config)


# -- the device ---------------------------------------------------------------

def played(clocks, config, half=10):
    """The clocks of a wave given to the device; returns the wave with the TDO of the device."""
    wave = levels(clocks, half)
    device = JtagChain(config)
    tdo = [1] * 3
    for n in range(3, len(wave["rst_n"])):
        got = device.step({"tck": wave[TCK][n], "tms": wave[TMS][n], "tdi": wave[TDI][n]})["tdo"]
        tdo.append(1 if got is None else got)
    wave[TDO] = tdo[:3] + [1] + tdo[3:-1]  # it answers in the next cycle
    return wave


ONE_DEVICE = {"devices": [{"ir_bits": 4, "idcode": ID, "idcode_ir": 0xE, "user_ir": 0x8, "user_bits": 12, "user_value": 0xABC}]}


def dr(n, tdi, tdo):
    return {"dr": {"bits": n, "tdi": tdi, "tdo": tdo}}


@pytest.mark.parametrize("state", TAP)
def test_a_reset_from_every_state(state):
    assert codes(played(SMALL, {**ONE_DEVICE, "state": state}), ONE) == []


def test_four_clocks_do_not_reset_from_the_shift_state():
    short = [(1, 1, 1, 0)] * 4 + [(0, 1, 1, 0)] + READ_ID
    wave = played(short, {**ONE_DEVICE, "state": "shift_dr"})
    k = rises(wave)[5 + 3]
    assert sum(wave[TDO][k + 20 * i] << i for i in range(32)) != ID


@pytest.mark.parametrize("delay", [1, 5, 9])
def test_the_registers_of_a_device(delay):
    clocks = (RESET + READ_ID + scan(True, 4, 0xF, 1) + scan(False, 9, 0x155, 0) + scan(True, 4, 0x8, 1) + scan(False, 12, 0x123, 0)
              + scan(False, 12, 0, 0) + scan(True, 4, 0xE, 1) + READ_ID + RESET + READ_ID)
    sequence = [{"reset": 5}, DR32, {"ir": {"bits": 4, "tdi": [0xF], "tdo": [1]}}, dr(9, [0x155], [0xAA]), {"ir": {"bits": 4, "tdi": [8], "tdo": [1]}},
                dr(12, [0x123], [0xABC]), dr(12, [0], [0x123]), {"ir": {"bits": 4, "tdi": [0xE], "tdo": [1]}}, DR32, {"reset": 5}, DR32]
    assert codes(played(clocks, {**ONE_DEVICE, "delay_cycles": delay}), sequence) == []
    assert codes(played(clocks, {**ONE_DEVICE, "delay_cycles": delay, "hold_cycles": 1}), sequence) == []


def test_a_chain():
    """The last device of the list is the one at TDO: its bits come first."""
    chain = {"devices": [{"ir_bits": 4, "idcode": 0x11111111}, {"ir_bits": 5}, {"ir_bits": 8, "idcode": 0x33333333}]}
    clocks = RESET + scan(False, 65, 0, 0) + scan(True, 17, 2**17 - 1, 0) + scan(False, 8, 1, 0)
    first = 0x33333333 | 0 << 32 | 0x11111111 << 33
    capture = 1 | 1 << 8 | 1 << 13
    words = lambda v, n: [v >> k & 0xFFFF for k in range(0, n, 16)]  # noqa: E731
    sequence = [{"reset": 5}, dr(65, [0] * 5, words(first, 65)), {"ir": {"bits": 17, "tdi": [0xFFFF, 1], "tdo": words(capture, 17)}}, dr(8, [1], [8])]
    assert codes(played(clocks, chain), sequence) == []


def test_nobody_there():
    assert codes(played(SMALL, {"devices": []}), [{"reset": 5}, dr(32, [0xFFFF] * 2, [0xFFFF] * 2)]) == []


def test_a_spike_of_the_device():
    wave = played(SMALL, {**ONE_DEVICE, "spikes": [[12, 3, 4]]})
    assert codes(wave, ONE) == []
    assert wave[TDO] != played(SMALL, ONE_DEVICE)[TDO]


@pytest.mark.parametrize("config", [
    {}, {"devices": [{}]}, {"devices": [{"ir_bits": 1}]}, {"devices": [{"ir_bits": 4, "idcode": 2}]}, {"devices": [{"ir_bits": 4, "capture_ir": 2}]},
    {"devices": [], "state": "shift"}, {"devices": [], "delay_cycles": 0}, {"devices": [], "hold_cycles": 2}, {"devices": [], "spikes": [[1, 2]]}])
def test_the_device_refuses(config):
    with pytest.raises(ConfigError):
        JtagChain(config)


# -- any other disturbance ----------------------------------------------------

def test_every_disturbance_is_found():
    """Sampled: 500 random ones, one cycle to a whole clock long, on each line of the design after it has settled."""
    random.seed(21)
    good = levels(WAVE)
    tried = 0
    while tried < 500:
        pin, length, level = random.choice((TCK, TMS, TDI)), random.choice((1, 2, 5, 10, 20)), random.randrange(2)
        begin = random.randrange(30, len(good["rst_n"]) - 40 - length)  # the last 40 cycles are at rest
        bad = {p: list(line) for p, line in good.items()}
        bad[pin][begin:begin + length] = [level] * length
        if bad == good:
            continue
        tried += 1
        # TDI alone may differ in clocks without a shift. Then a whole clock of it moves, at the legal times.
        assert codes(bad) or pin == TDI and length == 20, (pin, begin, length, level)
