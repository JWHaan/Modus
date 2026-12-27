"""Faulty traces for the four judges of the surprise protocols, written by a second person who tried to get them accepted.

Each case differs from the ones in test_onewire.py, test_swd.py, test_dali.py and test_nec.py. The waves come from the same *_wave.py files.
"""
import pytest

from oracle.check import ConfigError
from oracle.tests import dali_wave, nec_wave, swd_wave
from oracle.tests import test_dali as dali
from oracle.tests import test_nec as nec
from oracle.tests import test_onewire as ow
from oracle.tests import test_swd as swd
from oracle.tests.onewire_wave import NOMINAL, slot, steps

# ---------------------------------------------------------------- 1-Wire
RESET = [("-", 200), ("h", 30000), ("-", 1800), ("d", 7200), ("-", 21000)]
SHORT = [{"presence": True, "ops": [{"write": [0x33]}]}]


def bits(text, kind="w"):
    return [s for b in text for s in slot(kind, b, NOMINAL)]


BYTE = bits("11001100")  # 0x33, bit 0 first
END = [("-", 6000)]


@pytest.mark.parametrize("wave, expect, code", [
    (RESET + BYTE[:-2] + END, SHORT, "ONEWIRE_MISSING_SLOT"),  # 7 bits
    (RESET + BYTE + bits("1") + END, SHORT, "ONEWIRE_EXTRA"),  # 9 bits
    ([("-", 200), ("h", 15000), ("-", 1), ("h", 15000), *RESET[2:]] + BYTE + END, SHORT, "ONEWIRE_TRSTL"),  # one cycle high in the middle of the reset pulse
    ([*RESET[:3], ("d", 3000), ("b", 360), ("d", 3840), ("-", 21000)] + BYTE + END, SHORT, "ONEWIRE_PRESENCE"),  # a slot hidden inside the presence pulse
    (RESET + bits("1100110") + [("h", 3600), ("d", 200), ("-", 6000)], SHORT, "ONEWIRE_DEVICE_LOW"),  # somebody lengthens a written 0
    (RESET + bits("110") + [("h", 360), ("-", 60), ("h", 360), ("-", 3420)] + bits("1100") + END, SHORT, "ONEWIRE_DATA"),  # a 0 as two short pulses
    ([*RESET[:4], ("-", 3000), ("d", 3600), ("-", 14400)] + BYTE + END, SHORT, "ONEWIRE_DEVICE_LOW"),  # two presence pulses
    ([("-", 200), ("h", 30000), ("-", 1800), ("d", 7200), ("-", 21000), ("h", 30000), *RESET[2:]] + BYTE + END, SHORT, "ONEWIRE_EARLY_RESET"),  # the reset twice
    (RESET + bits("00010100", "r") + END, [{"presence": True, "ops": [{"read": [0x14]}]}], "ONEWIRE_DATA"),  # 0x28, most significant bit first
])
def test_onewire(wave, expect, code):
    assert ow.codes(wave, expect) == [code]


# ---------------------------------------------------------------- SWD
C, REQ, W = swd_wave.CONNECT, swd_wave.byte(0xA5), swd_wave.word(swd.ID)
T = swd_wave.by_target(W)
READ = [{"ones": 50}, {"zeros": 2}, {"read": {"address": 0, "data": swd.ID}}, {"zeros": 2}]
WRITE = [{"ones": 50}, {"zeros": 2}, {"read": {"address": 0, "data": swd.ID}}, {"write": {"address": 4, "data": 0x50000001}}, {"zeros": 2}]
DATA = swd_wave.word(0x50000001)
WREQ = swd_wave.byte(0xA9)


@pytest.mark.parametrize("wave, expect, code", [
    ("." * 50 + "00" + REQ + ".baa" + T + ".00", READ, "SWD_DRIVER"),  # the pull-up alone makes the ones
    (C + REQ + "abaa" + T + ".00", READ, "SWD_BOTH_DRIVE"),  # the target drives in the turnaround
    (C + REQ + "..baa" + T + ".00", READ, "SWD_DRIVER"),  # two turnaround clocks
    (C + REQ + ".baa." + T + ".00", READ, "SWD_DRIVER"),  # a turnaround before the data of a read
    (C + REQ + ".baa" + T + "a00", READ, "SWD_DRIVER"),  # the target does not let go
    (C + WREQ + ".baa." + DATA[31::-1] + DATA[32] + "00", WRITE, "SWD_DATA"),  # most significant bit first
    (C + WREQ + ".baa" + DATA + "00", WRITE, "SWD_DRIVER"),  # no turnaround before the data of a write
    (C + WREQ + ".baa." + "." * 33 + "00", WRITE, "SWD_DRIVER"),  # the host sends no data
    (C + WREQ + ".baa." + DATA + "0", WRITE, "SWD_MISSING_CLOCK"),
    (C + swd_wave.byte(0xB1) + ".baa." + DATA + "00", WRITE, "SWD_DATA"),  # A[3] and A[2] exchanged and right parity
])
def test_swd(wave, expect, code):
    if expect is WRITE:
        wave = C + REQ + ".baa" + T + "." + wave.removeprefix(C)
    assert swd.codes(wave, expect) == [code]


def test_swd_spikes_of_the_host():
    good = C + REQ + ".baa" + T + ".00"
    assert swd.codes(good, READ) == []

    def data(lines):  # one cycle at the wrong level in the middle of a bit, never at an edge
        lines["uio_out[6]"][swd.HERE + 20 * 53 + 3] ^= 1
        lines["uio[6]"][swd.HERE + 20 * 53 + 3] ^= 1
    assert swd.codes(swd.edited(data, good), READ) == ["SWD_DATA_EDGE"]

    def clock(lines):  # one cycle high in the low half of a clock
        lines["uio[5]"][swd.HERE + 20 * 53 + 3] = 1
    assert swd.codes(swd.edited(clock, good), READ) != []

    def drives(lines):  # drives for one cycle in the turnaround
        lines["uio_oe[6]"][swd.HERE + 20 * 60 + 3] = 1
    assert swd.codes(swd.edited(drives, good), READ) == ["SWD_DATA_EDGE"]


@pytest.mark.parametrize("sequence", [
    [{"ones": 50}, {"zeros": 2}, {"read": {"address": 4, "data": 0}}],  # the first transfer after a line reset must read DPIDR
    [{"ones": 50}, {"zeros": 2}, {"read": {"address": 0, "ack": "none"}}, {"read": {"address": 0, "data": 1}}],  # no line reset after silence
])
def test_swd_what_the_sheet_forbids_cannot_be_expected(sequence):
    with pytest.raises(ConfigError):
        swd.codes(C, sequence)


# ---------------------------------------------------------------- DALI
TE, Q = dali_wave.TE, dali.QUERY
F, A, O = dali_wave.drawn(Q, 16), dali_wave.drawn(dali.ANSWER, 8), dali_wave.drawn(dali.OFF, 16)
FULL = 16200  # 13.5 ms


def tx(text):
    return ("tx", text, [TE])


def rx(text, half=TE):
    return ("rx", text, [half])


ONE = dali.EXPECT[:1]


@pytest.mark.parametrize("parts, expect, code", [
    ([tx(F), ("gap", 9000), rx(A)], [{"forward": Q, "answer": "damaged"}], "DALI_NOT_DAMAGED"),  # a perfect answer
    ([tx(F), ("gap", 9000), rx(A), ("gap", 2880), tx(O)], dali.EXPECT, "DALI_GAP"),  # 2.4 ms: too early for any gear that keeps 22 Te or 13.5 ms
    ([tx(F), ("gap", 12600), tx(O)], [{"forward": Q, "answer": "none"}, dali.EXPECT[1]], "DALI_GAP"),
    ([tx(dali_wave.drawn(0x9003, 16)), ("gap", 9000), rx(A)], ONE, "DALI_DATA"),  # the bytes exchanged
    ([tx(dali_wave.drawn(Q << 8, 24)), ("gap", 9000), rx(A)], ONE, "DALI_STOP"),  # 24 bits
    ([tx(F), ("gap", FULL), tx(F), ("gap", 9000), rx(A)], ONE, "DALI_NO_ANSWER"),  # sent twice, answered once
    ([tx(F), ("gap", 9000), rx("-_" + A[2:])], ONE, "DALI_ANSWER_TIME"),  # the start bit is a 0, so the first edge comes half a bit late
    ([tx(F), ("gap", 9000), rx(A), ("gap", 3000), rx(A)], ONE, "DALI_BUS"),  # two gears, one after the other
    ([tx(F), ("gap", 9000), rx(A[:-2])], ONE, "DALI_LENGTH"),  # 7 bits
    ([tx(F), ("gap", 9000), tx(A)], ONE, "DALI_NO_ANSWER"),  # the design sends the answer itself
])
def test_dali(parts, expect, code):
    if code == "DALI_ANSWER_TIME":
        parts = [parts[0], ("gap", 12400), parts[2]]
    assert dali.codes(parts, expect) == [code]


def test_dali_a_bus_that_stays_low():
    wave = dali_wave.levels([tx(F), ("gap", 9000), rx(A)])
    wave["ui_in[7]"][-8000:] = [0] * 8000
    assert dali.codes(wave, ONE) == ["DALI_BUS"]
    wave = dali_wave.levels([tx(F), ("gap", 9000), rx("_-_")])
    wave["ui_in[7]"][303 + 34 * TE + 9000 + 2 * TE:] = [0] * (len(wave["ui_in[7]"]) - 303 - 34 * TE - 9000 - 2 * TE)
    assert dali.codes(wave, [{"forward": Q, "answer": "damaged"}]) != []


# ---------------------------------------------------------------- NEC
D = nec.DATA


def shape(units):
    return nec.frame(nec_wave.scaled(units), 90000)


FRAME = nec_wave.units(D)


@pytest.mark.parametrize("wave, signals, code", [
    (shape([16, 4, *FRAME[2:]]), [D], "NEC_SPACE"),  # the space of a repeat code before a frame
    (shape(FRAME[:2] + FRAME[4:]), [D], "NEC_DATA"),  # the first bit is missing
    (shape([16, 8, 1]), ["repeat"], "NEC_SPACE"),
    (shape(FRAME[:2] + [1, 2] + FRAME[4:]), [D], "NEC_SPACE"),  # between a 0 and a 1
    (shape([8, 8, *FRAME[2:]]), [D], "NEC_BURST"),  # the short leader of other protocols
    (shape(FRAME[:2] + [3, 1] + FRAME[4:]), [D], "NEC_BURST"),  # a 1 as a long burst
    (nec_wave.line([(1000, nec.FRAME), (60000, nec_wave.scaled([16, 4, 1]))], 160000), [D, "repeat"], "NEC_EXTRA"),
    (nec_wave.line([(1000, nec.FRAME), (100000, nec_wave.scaled([16, 4, 1]))], 160000), [D, "repeat"], "NEC_PERIOD"),
    (nec_wave.line([(1000, nec.FRAME), (1000 + 81675 + 129600, nec_wave.scaled([16, 4, 1]))], 300000), [D, "repeat"], "NEC_PERIOD"),  # 108 ms from the end
])
def test_nec(wave, signals, code):
    if code == "NEC_EXTRA":
        wave = nec_wave.line([(1000, nec.FRAME), (100000, [50]), (130600, nec_wave.scaled([16, 4, 1]))], 160000)
        signals = [D]
    assert nec.codes(wave, signals) == [code]


def test_nec_a_burst_with_a_hole():
    wave = nec.frame(nec.FRAME)
    wave["ui_in[2]"][1003 + 5000] = 1  # one dark cycle in the leader
    assert nec.codes(wave) == ["NEC_BURST"]


def test_nec_the_trace_must_show_that_the_light_stays_off():
    assert nec.codes(nec.frame(nec.FRAME, 1000 + sum(nec.FRAME) + 1)) == ["NEC_TRUNCATED"]


def test_nec_the_last_flash_of_a_burst():
    """Without exact times every flash must be lit for 1/4 to 1/3 of the period, the last one too."""
    wave = nec.shine()
    at = 1003 + 341 * 79  # the last flash of the leader
    wave["uo_out[7]"][at:at + 60] = [0] * 60
    assert nec.lit(wave, {}) == ["NEC_DUTY"]


def test_nec_flashes_missing():
    for k in (100, 200):
        wave = nec.shine()
        at = 1003 + k * 79
        wave["uo_out[7]"][at:at + 26] = [1] * 26
        assert nec.lit(wave, {}) == ["NEC_CARRIER"]
