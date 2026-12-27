"""The SWD checker on waveforms made without it: clean ones pass, each fault is found under its own code."""
import pytest

from oracle.check import ConfigError
from oracle.judge import judge
from oracle.swd import request
from oracle.tests.swd_wave import CONNECT, byte, levels, read, word, write
from oracle.trace import PinTrace

ID = 0x2BA01477
WAVE = CONNECT + read(0xA5, ID) + "00000000" + write(0xA9, 0x50000000) + "00"
EXPECT = [{"ones": 50}, {"zeros": 2}, {"read": {"address": 0, "data": ID}}, {"zeros": 8},
          {"write": {"address": 4, "data": 0x50000000}}, {"zeros": 2}]
HERE = 3 + 40  # cycle of the first falling edge


def codes(wave, expect=EXPECT, **config):
    if isinstance(wave, str):
        wave = levels(wave)
    check = {"id": "c", "protocol": "swd", "pins": {"swclk": "uio[5]", "swdio": "uio[6]"},
             "config": {"clock_hz": 60_000_000, **config}, "expect": {"sequence": expect}}
    return [f["code"] for f in judge({"name": "t", "checks": [check]}, PinTrace.from_levels(wave))]


def test_the_requests_of_the_sheet():
    table = {(0, 1, 0): 0xA5, (0, 0, 0): 0x81, (0, 1, 4): 0x8D, (0, 0, 4): 0xA9, (0, 0, 8): 0xB1, (0, 1, 12): 0xBD}
    for key, value in table.items():
        assert request(*key) == byte(value), hex(value)


def test_the_example_of_the_sheet():
    assert word(ID) == "1110111000101000" + "0000010111010100" + "0"


def test_clean():
    assert codes(WAVE) == []
    assert codes(WAVE, half_period_cycles=10) == []
    for half in (2, 3, 30):
        for delay in (1, 2 * half - 1):
            assert codes(levels(WAVE, half, delay), half_period_cycles=half) == [], (half, delay)


@pytest.mark.parametrize("off", [-1, 1])
def test_the_half_period_is_exact(off):
    assert codes(WAVE, half_period_cycles=10 + off) == ["SWD_CLOCK"]
    assert codes(WAVE, half_period_cycles=10 + off, tolerance_cycles=1) == []


def edited(change, wave=WAVE, half=10):
    lines = {pin: list(line) for pin, line in levels(wave, half).items()}
    change(lines)
    return lines


def longer(at, cycles):
    """The levels of cycle `at` last `cycles` longer."""
    def change(lines):
        for line in lines.values():
            line[at:at] = [line[at]] * cycles
    return change


def test_one_cycle_more_in_one_half():
    low, high = HERE + 20 * 60 + 5, HERE + 20 * 60 + 15  # in the request
    for at in (low, high):
        assert codes(edited(longer(at, 1)), half_period_cycles=10) == ["SWD_CLOCK"]
        assert codes(edited(longer(at, 1))) == []  # without an exact time any length up to 500 us is legal
        assert codes(edited(longer(at, 29_990))) == []
        assert codes(edited(longer(at, 29_991))) == ["SWD_CLOCK"]


def test_the_clock_may_rest_between_two_operations():
    before_request = HERE + 20 * 52 - 3
    assert codes(edited(longer(before_request, 100_000)), half_period_cycles=10) == []


def shift(pin, at, by):
    """Move the edge of `pin` that is at cycle `at` by one cycle."""
    def change(lines):
        for name in pin:
            line = lines[name]
            assert line[at] != line[at - 1]
            if by > 0:
                line[at] = line[at - 1]
            else:
                line[at - 1] = line[at]
    return change


@pytest.mark.parametrize("by", [-1, 1])
def test_the_host_moves_swdio_away_from_the_falling_edge(by):
    second = HERE + 20 * 53  # from the start bit to the bit after it
    assert codes(edited(shift(("uio[6]", "uio_out[6]"), second, by))) == ["SWD_DATA_EDGE"]
    release = HERE + 20 * 60
    assert codes(edited(shift(("uio_oe[6]",), release, by))) == ["SWD_DATA_EDGE"]


def test_the_target_changes_at_the_rising_edge():
    rise = HERE + 20 * 61 + 10  # ACK, from bit 0 to bit 1

    def change(lines):
        assert lines["uio[6]"][rise + 1] != lines["uio[6]"][rise]
        lines["uio[6]"][rise] = lines["uio[6]"][rise + 1]
    assert codes(edited(change)) == ["SWD_SETUP"]


def replaced(place, text, wave=WAVE):
    return wave[:place] + text + wave[place + len(text):]


REQUEST = len(CONNECT)


@pytest.mark.parametrize("wave, code", [
    (replaced(0, "0"), "SWD_DATA"),  # 49 ones
    (replaced(50, "1"), "SWD_DATA"),  # one idle clock
    (replaced(REQUEST + 5, "0"), "SWD_PARITY"),
    (replaced(REQUEST + 6, "1"), "SWD_DATA"),  # stop bit
    (replaced(REQUEST + 7, "0"), "SWD_DATA"),  # park bit
    (replaced(REQUEST + 7, "."), "SWD_DRIVER"),  # lets go too early
    (replaced(REQUEST + 8, "1"), "SWD_DRIVER"),  # no turnaround
    (replaced(REQUEST + 9, "abab"), "SWD_ACK"),
    (replaced(REQUEST + 9, "..."), "SWD_DRIVER"),
    (replaced(REQUEST + 13, "a"), "SWD_DATA"),
    (replaced(REQUEST + 44, "b"), "SWD_PARITY"),
    (WAVE[:REQUEST + 45] + "0" + WAVE[REQUEST + 45:], "SWD_DRIVER"),
    (WAVE[:REQUEST + 45] + WAVE[REQUEST + 46:], "SWD_DRIVER"),  # no turnaround after the data
    (WAVE[:-3] + "1" + WAVE[-2:], "SWD_PARITY"),  # the parity of the data of the write
    (WAVE + "0", "SWD_EXTRA_CLOCK"),
    (WAVE[:-1], "SWD_MISSING_CLOCK"),
    (CONNECT, "SWD_MISSING_CLOCK"),
    ("1" + WAVE, "SWD_DATA"),  # 51 ones where 50 are announced
])
def test_wrong_clocks(wave, code):
    assert codes(wave) == [code]


def connected(*sequence):
    return [{"ones": 50}, {"zeros": 2}, *sequence]


def test_other_answers():
    for name, ack in (("wait", "aba"), ("fault", "aab")):
        wave = CONNECT + byte(0xA5) + "." + ack + "." + "00"
        expect = connected({"read": {"address": 0, "ack": name}}, {"zeros": 2})
        assert codes(wave, expect) == []
        assert codes(CONNECT + byte(0xA5) + ".baa.00", expect) == ["SWD_ACK"]
    silent = CONNECT + byte(0xA5) + "." * 38
    expect = connected({"read": {"address": 0, "ack": "none"}}, {"zeros": 2})
    assert codes(silent + "00", expect) == []
    assert codes(silent[:-1] + "00", expect) == ["SWD_DRIVER"]  # one clock too early


def test_wrong_parity_that_is_expected():
    wave = CONNECT + read(0xA5, ID, flip=True)
    assert codes(wave, connected({"read": {"address": 0, "data": ID, "wrong_parity": True}})) == []
    assert codes(wave, connected({"read": {"address": 0, "data": ID}})) == ["SWD_PARITY"]
    bad = replaced(REQUEST + 5, "0", silent := CONNECT + byte(0xA5) + "." * 38)
    assert codes(bad, connected({"read": {"address": 0, "ack": "none", "wrong_request_parity": True}})) == []
    assert codes(silent, connected({"read": {"address": 0, "ack": "none", "wrong_request_parity": True}})) == ["SWD_PARITY"]


def test_the_jtag_sequence():
    wave = "1" * 50 + "0111100111100111" + WAVE
    assert codes(wave, [{"ones": 50}, {"select": 0xE79E}, *EXPECT]) == []
    assert codes(wave, [{"ones": 50}, {"select": 0x79E7}, *EXPECT]) == ["SWD_DATA"]


def test_two_drivers_undriven_clock_and_levels_at_rest():
    def both(lines):
        lines["peer_oe[6]"][HERE + 20 * 55] = 1
    assert codes(edited(both)) == ["SWD_BOTH_DRIVE"]

    def floating(lines):
        lines["uio_oe[5]"][HERE + 100] = 0
    assert codes(edited(floating)) == ["PIN_NOT_DRIVEN"]

    def low(lines):
        lines["uio[5]"][:20] = [0] * 20
    assert codes(edited(low)) == ["SWD_IDLE_LEVEL"]

    def x(lines):
        lines["uio[6]"][HERE + 100] = "x"
    assert codes(edited(x)) == ["PIN_UNDEFINED"]


def test_a_trace_that_ends_early():
    end = HERE + 20 * 100 + 5
    assert codes({k: v[:end] for k, v in levels(WAVE).items()}) == ["SWD_TRUNCATED"]
    end = HERE + 20 * len(WAVE) - 3
    assert codes({k: v[:end] for k, v in levels(WAVE).items()}, half_period_cycles=10) == ["SWD_TRUNCATED"]


@pytest.mark.parametrize("expect", [
    [], [{"ones": 0}], [{"ones": 50, "zeros": 2}], [{"flip": 2}], [{"read": {"address": 0, "data": 1}}],
    [{"ones": 49}, {"zeros": 2}, {"read": {"address": 0, "data": 1}}],
    [{"ones": 50}, {"zeros": 1}, {"read": {"address": 0, "data": 1}}],
    connected({"read": {"address": 0}}), connected({"read": {"address": 1, "data": 1}}),
    connected({"read": {"address": 0, "ack": "wait", "data": 1}}), connected({"write": {"address": 4, "data": 1, "wrong_parity": True}})])
def test_what_cannot_be_judged(expect):
    with pytest.raises(ConfigError):
        codes(WAVE, expect)


def test_needs_the_output_enables():
    for pin in ("uio_oe[6]", "peer_oe[6]"):
        wave = levels(WAVE)
        del wave[pin]
        with pytest.raises(ConfigError):
            codes(wave)
