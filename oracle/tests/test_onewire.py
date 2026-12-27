"""The 1-Wire checker on waveforms made without it: clean ones pass, each fault is found under its own code."""
import pytest

from oracle.check import ConfigError
from oracle.judge import judge
from oracle.tests.onewire_wave import US, crc8, levels, steps
from oracle.trace import PinTrace

ROM = [0x28, 0x1C, 0xB8, 0x01, 0x00, 0x00, 0x00, 0xC6]
WAVE = [{"presence": True, "ops": [("w", [0x33]), ("r", ROM)]},
        {"presence": True, "ops": [("w", [0xCC, 0x44]), ("s", "0001")]}]
EXPECT = [{"presence": True, "ops": [{"write": [0x33]}, {"read": ROM}]},
          {"presence": True, "ops": [{"write": [0xCC, 0x44]}, {"poll": {"max_slots": 4, "min_busy": 1}}]}]
EXACT = {"reset_low_cycles": 30000, "write_one_low_cycles": 360, "write_zero_low_cycles": 3600, "read_low_cycles": 360,
         "slot_cycles": 4200}


def codes(wave, expect=EXPECT, **config):
    if isinstance(wave, list):
        wave = levels(wave)
    check = {"id": "c", "protocol": "onewire", "pins": {"dq": "uio[4]"}, "config": {"clock_hz": 60_000_000, **config},
             "expect": {"transactions": expect}}
    return [f["code"] for f in judge({"name": "t", "checks": [check]}, PinTrace.from_levels(wave))]


def test_the_crc_of_the_sheet():
    assert crc8([0x02, 0x1C, 0xB8, 0x01, 0, 0, 0]) == 0xA2  # the example of application note 27
    assert crc8([0x91, 0x01, 0x4B, 0x46, 0x7F, 0xFF, 0x0C, 0x10]) == 0x70  # the example of the sheet
    assert crc8(ROM) == 0


def test_clean():
    assert codes(steps(WAVE)) == []
    assert codes(steps(WAVE), exact=EXACT) == []


def test_every_limit_is_legal_up_to_its_last_cycle():
    assert codes(steps(WAVE, reset=28800, wait=900, presence=3600, after=24300, one=60, zero=3600, read=60, hold=900,
                       slot=3660)) == []
    assert codes(steps(WAVE, reset=57600, wait=3600, presence=14400, after=10800, one=900, zero=7200, read=899,
                       hold=3600, slot=7260)) == []


@pytest.mark.parametrize("changed, code", [
    ({"reset": 28799}, "ONEWIRE_TRSTL"),
    ({"reset": 57601}, "ONEWIRE_TRSTL"),
    ({"wait": 899}, "ONEWIRE_PRESENCE"),
    ({"wait": 3601}, "ONEWIRE_PRESENCE"),
    ({"presence": 3599}, "ONEWIRE_PRESENCE"),
    ({"presence": 14401}, "ONEWIRE_PRESENCE"),
    ({"wait": 1800, "presence": 7200, "after": 19799}, "ONEWIRE_TRSTH"),
    ({"one": 59}, "ONEWIRE_LOW_TIME"),
    ({"one": 901}, "ONEWIRE_LOW_TIME"),
    ({"zero": 3599}, "ONEWIRE_LOW_TIME"),
    ({"zero": 7201, "slot": 7300}, "ONEWIRE_LOW_TIME"),
    ({"read": 59}, "ONEWIRE_LOW_TIME"),
    ({"read": 900}, "ONEWIRE_READ_WINDOW"),
    ({"read": 901}, "ONEWIRE_LOW_TIME"),
    ({"hold": 899}, "ONEWIRE_DATA"),  # a 0 that ends before tRDV is no valid 0
    ({"hold": 3601}, "ONEWIRE_DEVICE_HOLD"),
    ({"slot": 3659}, "ONEWIRE_TREC"),
])
def test_one_cycle_outside_a_limit(changed, code):
    assert codes(steps(WAVE, **changed)) == [code]


def test_a_slot_one_cycle_too_short():
    ones = [{"presence": True, "ops": [("w", [0xFF])]}]
    expect = [{"presence": True, "ops": [{"write": [0xFF]}]}]
    assert codes(steps(ones, slot=3600), expect) == []
    assert codes(steps(ones, slot=3599), expect) == ["ONEWIRE_TSLOT"]


@pytest.mark.parametrize("key, code", [
    ("reset_low_cycles", "ONEWIRE_EXACT_RESET"), ("write_one_low_cycles", "ONEWIRE_EXACT_LOW"),
    ("write_zero_low_cycles", "ONEWIRE_EXACT_LOW"), ("read_low_cycles", "ONEWIRE_EXACT_LOW"),
    ("slot_cycles", "ONEWIRE_EXACT_SLOT")])
@pytest.mark.parametrize("off", [-1, 1])
def test_exact_times(key, code, off):
    exact = {**EXACT, key: EXACT[key] + off}
    assert codes(steps(WAVE), exact=exact) == [code]
    assert codes(steps(WAVE), exact={**exact, "tolerance_cycles": 1}) == []


def ops(*given, presence=True):
    return [{"presence": presence, "ops": list(given)}]


@pytest.mark.parametrize("wave, expect, code", [
    # what the host sends or leaves out
    (ops(("w", [0x32])), ops({"write": [0x33]}), "ONEWIRE_DATA"),
    (ops(("w", [0xCC])), ops({"write": [0x33]}), "ONEWIRE_DATA"),  # most significant bit first
    (ops(("w", [0x33, 0x33])), ops({"write": [0x33]}), "ONEWIRE_EXTRA"),
    (ops(("w", [0x33])), ops({"write": [0x33, 0x44]}), "ONEWIRE_MISSING_SLOT"),
    (ops(("w", [0x33])) * 2, ops({"write": [0x33, 0x44]}) * 2, "ONEWIRE_EARLY_RESET"),
    (ops(("w", [0x33])), ops({"write": [0x33]}) * 2, "ONEWIRE_MISSING_RESET"),
    (ops(("w", [0x33])), ops(presence=True), "ONEWIRE_EXTRA"),
    (ops(("w", [0x33])) * 2, ops(presence=True) * 2, "ONEWIRE_EXTRA_SLOT"),
    # what the device does
    (ops(presence=False), ops(), "ONEWIRE_NO_PRESENCE"),
    (ops(), ops(presence=False), "ONEWIRE_UNEXPECTED_PRESENCE"),
    (ops(("r", [0x28])), ops({"read": [0x29]}), "ONEWIRE_DATA"),
    (ops(("s", "00000")), ops({"poll": {"max_slots": 5}}), "ONEWIRE_NOT_READY"),
    (ops(("s", "01")), ops({"poll": {"max_slots": 5, "min_busy": 2}}), "ONEWIRE_DATA"),
    (ops(("s", "0001")), ops({"poll": {"max_slots": 3, "ready": False}}), "ONEWIRE_EXTRA"),
])
def test_wrong_exchange(wave, expect, code):
    assert codes(steps(wave), expect) == [code]


def test_a_poll_that_gives_up():
    assert codes(steps(ops(("s", "000"))), ops({"poll": {"max_slots": 3, "ready": False}})) == []


def test_a_wrong_checksum_is_what_the_scenario_says_it_is():
    bad = [*ROM[:7], ROM[7] ^ 0x10]
    assert codes(steps(ops(("r", bad))), ops({"read": bad})) == []
    assert codes(steps(ops(("r", bad))), ops({"read": ROM})) == ["ONEWIRE_DATA"]


def spoiled(change):
    wave = levels(steps(WAVE))
    begin = 3 + 200 + 30000 + 1800 + 7200 + 21000  # the first slot: a 1
    change(wave, begin)
    return wave


def low(wave, begin, cycles, who="peer_oe[4]"):
    for n in range(begin, begin + cycles):
        wave[who][n] = 1
        wave["uio[4]"][n] = 0


def test_glitches_of_another_side():
    in_slot = spoiled(lambda w, at: low(w, at + 2000, 30))
    assert codes(in_slot) == ["ONEWIRE_DEVICE_LOW"]
    assert codes(in_slot, judge_device=False) == []
    idle = spoiled(lambda w, at: low(w, 50, 5))
    assert codes(idle) == ["ONEWIRE_DEVICE_LOW"]
    assert codes(idle, judge_device=False) == []
    late = spoiled(lambda w, at: low(w, at + 4190, 5))  # the line is not high for tREC before the next slot
    assert codes(late, judge_device=False) == ["ONEWIRE_TREC"]


def test_a_glitch_of_the_host_is_never_legal():
    assert codes(spoiled(lambda w, at: low(w, at + 2000, 1, "uio_oe[4]"))) == ["ONEWIRE_TSLOT"]  # it looks like a new slot
    assert codes(spoiled(lambda w, at: low(w, 50, 1, "uio_oe[4]"))) == ["ONEWIRE_EXTRA_SLOT"]


def test_the_host_never_drives_a_1():
    def strong(wave, at):
        wave["uio_oe[4]"][at + 400] = wave["uio_out[4]"][at + 400] = 1
    assert codes(spoiled(strong)) == ["ONEWIRE_DRIVES_HIGH"]


def test_undefined_level_and_line_low_at_the_start():
    def x(wave, at):
        wave["uio[4]"][at + 400] = "x"
    assert codes(spoiled(x)) == ["PIN_UNDEFINED"]
    assert codes(spoiled(lambda w, at: low(w, 0, 20))) == ["ONEWIRE_BUS_NOT_IDLE"]


@pytest.mark.parametrize("cut, code", [
    (100, "ONEWIRE_MISSING_RESET"), (20000, "ONEWIRE_TRUNCATED"), (31000, "ONEWIRE_NO_PRESENCE"),
    (45000, "ONEWIRE_TRUNCATED"), (60203 + 2000, "ONEWIRE_TRUNCATED"), (60203 + 4000, "ONEWIRE_MISSING_SLOT")])
def test_a_trace_that_ends_early(cut, code):
    assert codes({pin: line[:cut] for pin, line in levels(steps(WAVE)).items()}) == [code]


def test_a_dead_design():
    assert codes([("-", 200000)]) == ["ONEWIRE_MISSING_RESET"]


def test_speedup_divides_every_limit():
    fast = {k: v // 4 for k, v in {"reset": 28800, "wait": 900, "presence": 3600, "after": 24300, "one": 60, "zero": 3600,
                                   "read": 60, "hold": 900, "slot": 3660}.items()}
    assert codes(steps(WAVE, **fast), speedup=4) == []
    assert codes(steps(WAVE, **fast)) == ["ONEWIRE_EXTRA_SLOT"]  # 120 us are no reset pulse
    assert codes(steps(WAVE, **{**fast, "one": 14}), speedup=4) == ["ONEWIRE_LOW_TIME"]


@pytest.mark.parametrize("config, expect", [
    ({"speed": 2}, EXPECT), ({"exact": {"slot": 3}}, EXPECT), ({"exact": {"slot_cycles": 0}}, EXPECT), ({}, []),
    ({}, [{"presence": 1}]), ({}, ops({"write": []})), ({}, ops({"send": [1]})), ({}, ops({"poll": {}})),
    ({"judge_device": 0}, EXPECT), ({"speedup": 0}, EXPECT)])
def test_what_cannot_be_judged(config, expect):
    with pytest.raises(ConfigError):
        codes(steps(WAVE), expect, **config)


def test_needs_the_output_enable():
    wave = levels(steps(WAVE))
    del wave["uio_oe[4]"]
    with pytest.raises(ConfigError):
        codes(wave)
    assert US == 60
