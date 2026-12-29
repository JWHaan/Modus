"""The PS/2 checker on waveforms made without it: clean ones pass, each fault is found under its own code. And the host."""
import random

import pytest

from oracle.check import ConfigError
from oracle.judge import judge
from oracle.ps2_device import Ps2Host
from oracle.tests.ps2_wave import CLK, DATA, HALF, QUARTER, ask, frame, levels, receive, send
from oracle.trace import PinTrace

IDLE = [(3600, "")]
C, D = f"uio[{CLK}]", f"uio[{DATA}]"
A, ED = frame(0x1C), frame(0xED)
SEND, RECEIVE = [{"send": 0x1C}], [{"receive": 0xED}]
SENT = [*IDLE, *send(A), *IDLE]
GOT = [*IDLE, *ask(), *receive(ED), *IDLE]
EXACT = {"low_cycles": HALF, "high_cycles": HALF, "data_cycles": HALF - QUARTER, "lead_cycles": QUARTER}


def codes(wave, transfers, **config):
    if isinstance(wave, list):
        wave = levels(wave)
    check = {"id": "c", "protocol": "ps2", "pins": {"clk": C, "data": D}, "config": {"clock_hz": 60_000_000, **config},
             "expect": {"transfers": transfers}}
    return [f["code"] for f in judge({"name": "t", "checks": [check]}, PinTrace.from_levels(wave))]


def test_the_example_of_the_sheet():
    assert A == "0" "00111000" "0" "1" and ED == "0" "10110111" "1" "1"


def test_clean():
    assert codes(SENT, SEND) == codes(GOT, RECEIVE) == []
    assert codes(SENT, SEND, exact=EXACT) == codes(GOT, RECEIVE, exact=EXACT) == []
    both = [*IDLE, *send(A), (3000, ""), *send(ED), *ask(), *receive(A), (3000, ""), *send(A), *IDLE]
    assert codes(both, [*SEND, {"send": 0xED}, {"receive": 0x1C}, *SEND], exact=EXACT) == []


@pytest.mark.parametrize("byte", range(0, 256, 5))
def test_all_kinds_of_bytes(byte):
    assert codes([*IDLE, *send(frame(byte)), *ask(), *receive(frame(byte)), *IDLE], [{"send": byte}, {"receive": byte}]) == []


@pytest.mark.parametrize("low, high", [(1800, 1800), (3000, 3000), (1800, 3000), (3000, 1800)])
def test_both_ends_of_the_clock(low, high):
    assert codes([*IDLE, *send(A, low, high), *IDLE], SEND) == []
    assert codes([*IDLE, *ask(), *receive(ED, low=low, high=high), *IDLE], RECEIVE) == []


@pytest.mark.parametrize("low, high", [(1799, 2400), (3001, 2400), (2400, 1799), (2400, 3001)])
def test_the_clock_one_cycle_off(low, high):
    assert codes([*IDLE, *send(A, low, high), *IDLE], SEND) == ["PS2_TIME"]
    assert codes([*IDLE, *ask(), *receive(ED, low=low, high=high), *IDLE], RECEIVE) == ["PS2_TIME"]


@pytest.mark.parametrize("setup, high, good", [(300, 2400, True), (299, 2400, False), (1500, 2400, True), (1501, 2400, False), (1500, 1800, True), (1501, 1800, False)])
def test_when_data_may_move(setup, high, good):
    """At least 5 us after the rise, 5 to 25 us before the fall."""
    want = [] if good else ["PS2_DATA_TIME"]
    assert codes([*IDLE, *send(A, high=high, setup=setup), *IDLE], SEND) == want
    assert codes([*IDLE, *ask(), *receive(ED, high=high, setup=setup), *IDLE], RECEIVE) == want


@pytest.mark.parametrize("speedup", [2, 10])
def test_speedup(speedup):
    wave = [(n // speedup, who) for n, who in [*SENT, *ask(), *receive(ED), *IDLE]]
    assert codes(wave, SEND + RECEIVE, speedup=speedup) == []
    assert codes(wave, SEND + RECEIVE) == ["PS2_TIME"] or codes(wave, SEND + RECEIVE)


def test_exact():
    for change, code in (({"low": 2401}, "PS2_EXACT"), ({"high": 2399}, "PS2_EXACT"), ({"setup": 1201}, "PS2_EXACT")):
        assert codes([*IDLE, *send(A, **change), *IDLE], SEND, exact=EXACT) == [code]
        assert codes([*IDLE, *send(A, **change), *IDLE], SEND, exact={**EXACT, "tolerance_cycles": 1}) == []
        assert codes([*IDLE, *ask(), *receive(ED, **change), *IDLE], RECEIVE, exact=EXACT) == [code]


# -- faults of a sender -------------------------------------------------------

@pytest.mark.parametrize("bits, code", [
    (frame(0x1D), "PS2_DATA"), (frame(0x9C), "PS2_DATA"), (frame(0x38), "PS2_DATA"), (frame(0x1C, 1), "PS2_PARITY"), (frame(0x1C, stop="0"), "PS2_STOP"),
    (A[1:] + "1", "PS2_DATA")])
def test_wrong_bits(bits, code):
    assert codes([*IDLE, *send(bits), *IDLE], SEND) == [code]


def test_every_wrong_bit():
    for byte in (0x00, 0xFF, 0x1C):
        good = frame(byte)
        for k in range(1, 11):
            bad = good[:k] + str(1 - int(good[k])) + good[k + 1:]
            assert codes([*IDLE, *send(bad), *IDLE], [{"send": byte}]) == ["PS2_PARITY" if k == 9 else "PS2_STOP" if k == 10 else "PS2_DATA"]


def test_the_number_of_clocks():
    assert codes([*IDLE, *send(A, clocks=10), (6000, "")], SEND) == ["PS2_MISSING_CLOCK"]
    assert codes([*IDLE, *send(A + "1", clocks=12), *IDLE], SEND) == ["PS2_EXTRA"]
    assert codes([*IDLE, *send(A[1:], clocks=10), (2400, ""), (2400, "c"), *IDLE], SEND) != []  # no start bit


def test_the_clock_before_the_start_bit():
    assert codes([*IDLE, (2400, "c"), (2400, ""), *send(A), *IDLE], SEND) == ["PS2_START"]


@pytest.mark.parametrize("idle, code", [(3000, []), (2999, ["PS2_NOT_IDLE"])])
def test_the_time_before_a_frame(idle, code):
    assert codes([(idle, ""), *send(A), *IDLE], SEND) == code
    assert codes([*IDLE, *send(A), (idle, ""), *send(A), *IDLE], SEND * 2) == code
    assert codes([*IDLE, (6000, "C"), (idle, ""), *send(A), *IDLE], SEND) == code


def test_data_moves_while_the_clock_is_low():
    wave = levels(SENT)
    fall = 3 + 3600 + 1200 + 3 * 4800
    for n in range(fall + 50, fall + 60):
        wave["uio_oe[3]"][n] = 1 - wave["uio_oe[3]"][n]
        wave[D][n] = 1 - wave[D][n]
    assert codes(wave, SEND) == ["PS2_DATA_TIME"]


def test_a_spike_on_data_while_the_clock_is_high():
    wave = levels(SENT)
    at = 3 + 3600 + 1200 + 3 * 4800 - 700
    wave["uio_oe[3]"][at] = 1 - wave["uio_oe[3]"][at]
    assert codes(wave, SEND) == ["PS2_DATA_TIME"]


@pytest.mark.parametrize("pin", [CLK, DATA])
def test_the_design_drives_a_one(pin):
    wave = levels(SENT)
    wave[f"uio_oe[{pin}]"][100] = wave[f"uio_out[{pin}]"][100] = 1
    assert codes(wave, SEND) == ["PS2_DRIVES_HIGH"]


def test_the_lines_at_the_start():
    assert codes([(10, "d"), *IDLE, *send(A), *IDLE], SEND) == ["PS2_IDLE_LEVEL"]
    assert codes([(10, "c"), *IDLE, *send(A), *IDLE], SEND) == ["PS2_IDLE_LEVEL"]


def test_too_few_and_too_many():
    assert codes(IDLE, SEND) == ["PS2_MISSING"] and codes([*SENT, *send(A), *IDLE], SEND) == ["PS2_EXTRA"]
    assert codes([*SENT, (100, "d"), *IDLE], SEND) == ["PS2_EXTRA"] and codes([*GOT, (100, "c"), *IDLE], RECEIVE) == ["PS2_EXTRA"]


def test_every_cut_trace_is_refused():
    """With all times divided by 10, so that many cuts are quick."""
    for pieces, want in (([*IDLE, *send(A)], SEND), ([*IDLE, *ask(), *receive(ED)], RECEIVE)):
        wave = levels([(n // 10, who) for n, who in pieces])
        n = len(wave["rst_n"])
        for end in [*range(10, n - 10, 37), n - 250, n - 121, n - 1]:
            assert codes({p: line[:end] for p, line in wave.items()}, want, speedup=10), end
        whole = {p: [*line, *[int(p in ("rst_n", C, D))] * 5] for p, line in wave.items()}
        assert codes(whole, want, speedup=10) == []


# -- the host stops the device ------------------------------------------------

def stopped(bits, clocks, late, length=6000, more=0, let_go=None):
    """The host pulls CLK low `late` cycles after the rise of the last clock. `more` clocks follow all the same."""
    pieces = [*IDLE, *send(bits, clocks=clocks)]
    line = "d" if bits[clocks - 1] == "0" else ""
    pieces += [(late, line)]
    left = length
    for _ in range(more):
        pieces += [(2400 - late, "C" + line), (2400, "Cc" + line)]
        left -= 4800 - late
        late = 0
    hold = 1200 if let_go is None else let_go
    return [*pieces, (hold, "C" + line), (left - hold, "C")]


STOPPED = [{"send": 0x1C, "stopped": True}, {"send": 0x1C}]
AGAIN = [*IDLE, *send(A), *IDLE]


@pytest.mark.parametrize("clocks", range(1, 11))
def test_a_stopped_frame_comes_again(clocks):
    for late in (0, 600, 1199):
        assert codes([*stopped(A, clocks, late), *AGAIN], STOPPED) == []
        assert codes([*stopped(A, clocks, late), *AGAIN], [{**STOPPED[0], "clocks": clocks}, SEND[0]]) == []
        assert codes([*stopped(A, clocks, late), *AGAIN], [{**STOPPED[0], "clocks": clocks % 10 + 1}, SEND[0]]) == ["PS2_CLOCKS"]
    assert codes([*stopped(A, clocks, 600), *AGAIN], SEND * 2) == ["PS2_OUTCOME"]


def test_the_design_does_not_notice_the_host():
    assert codes([*stopped(A, 4, 899, more=1), *AGAIN], STOPPED) == ["PS2_INHIBIT_IGNORED"]  # its next clock begins 1,501 cycles after the host
    assert codes([*stopped(A, 4, 900, more=1), *AGAIN], STOPPED) == []  # 1,500 cycles: 25 us


def test_the_design_does_not_let_go():
    assert codes([*stopped(A, 1, 600, length=8000, let_go=6000), *AGAIN], STOPPED) == []
    assert codes([*stopped(A, 1, 600, length=8000, let_go=6001), *AGAIN], STOPPED) == ["PS2_LET_GO"]


def test_the_frame_does_not_come_again():
    assert codes([*stopped(A, 4, 600), *IDLE], STOPPED) == ["PS2_MISSING"]
    assert codes([*stopped(A, 4, 600), *IDLE, *send(ED), *IDLE], STOPPED) == ["PS2_DATA"]
    rest = send(A)[8:]  # it goes on where it was stopped
    assert codes([*stopped(A, 4, 600), *IDLE, *rest, *IDLE], STOPPED)


def test_a_wrong_bit_before_the_stop():
    assert codes([*stopped(frame(0x1D), 4, 600), *AGAIN], STOPPED) == ["PS2_DATA"]


def test_a_stop_after_the_last_falling_edge_changes_nothing():
    pieces = send(A)
    pieces[-1:] = [(1, "c"), (2399, "cC"), (6000, "C")]
    assert codes([*IDLE, *pieces, *IDLE], SEND) == []


def test_the_host_stops_too_shortly():
    assert codes([*IDLE, (6000, "C"), *IDLE, *send(A), *IDLE], SEND) == []
    assert codes([*IDLE, (5999, "C"), *IDLE, *send(A), *IDLE], SEND) == ["PS2_HOST"]


@pytest.mark.parametrize("speedup", [1, 10])
@pytest.mark.parametrize("late, code", [(0, []), (1, []), (5, []), (11, []), (12, ["PS2_NOT_IDLE"]), (60, ["PS2_NOT_IDLE"])])
def test_the_host_pulls_right_before_the_start_bit(speedup, late, code):
    """Up to 11 cycles no program can hold the start bit back (ps2.md). They are cycles of the chip: `speedup` does not divide them."""
    want = [{"send": 0x1C, "stopped": True, "clocks": 0}, *SEND]
    again = [(n // speedup, who) for n, who in AGAIN]
    stop = lambda late: [(late, "C"), (300, "Cd"), (6000 // speedup - 300 - late, "C")]  # noqa: E731
    assert codes([(3600 // speedup, ""), *stop(late), *again], want, speedup=speedup) == code
    if not code:
        assert codes([(3600 // speedup, ""), *stop(late), *again], SEND * 2, speedup=speedup) == ["PS2_OUTCOME"]
        # the 50 us of quiet still hold: they count to the start bit, as without the stop
        for quiet, found in ((3000 // speedup - late, []), (3000 // speedup - late - 1, ["PS2_NOT_IDLE"])):
            assert codes([(3600 // speedup, ""), (6000 // speedup, "C"), (quiet, ""), *stop(late), *again], want, speedup=speedup) == found
        # and the design notices the stop like any other
        assert codes([(3600 // speedup, ""), (late, "C"), (6000 // speedup + 1, "Cd"), (600, "C"), *again], want, speedup=speedup) == ["PS2_LET_GO"]


# -- the host sends -----------------------------------------------------------

@pytest.mark.parametrize("length, wait, code", [
    (7200, 300, []), (7200, 299, ["PS2_TIME"]), (7200, 892_800, []), (7200, 892_801, ["PS2_TIME"]), (840_000, 60_000, []), (840_000, 60_001, ["PS2_TIME"]),
    (899_700, 300, []), (899_701, 300, ["PS2_HOST"])])
def test_the_time_to_the_first_clock(length, wait, code):
    """At least 5 us after the host lets CLK go, at most 15 ms after it pulled CLK low."""
    assert codes([*IDLE, *ask(length), *receive(ED, wait=wait), *IDLE], RECEIVE) == code


def test_the_answer_counts_from_the_stop_that_asks():
    """Not from an earlier stop, and also when the stop hits a frame of the device."""
    assert codes([*IDLE, (500_000, "C"), *IDLE, *ask(), *receive(ED, wait=892_800), *IDLE], RECEIVE) == []
    pieces = [*IDLE, *send(A, clocks=4), (600, ""), (1200, "C"), *ask(7200)]
    want = [{"send": 0x1C, "stopped": True}, *RECEIVE]
    assert codes([*pieces, *receive(ED, wait=891_600), *IDLE], want) == [] and codes([*pieces, *receive(ED, wait=891_601), *IDLE], want) == ["PS2_TIME"]


@pytest.mark.parametrize("length, code", [(5999, ["PS2_HOST"]), (6000, []), (6001, []), (7200, [])])
@pytest.mark.parametrize("speedup", [1, 10])
def test_the_shortest_stop_may_end_in_a_request(speedup, length, code):
    """At least 100 us, whether the stop hits a frame of the device, a frame of the host or an idle device."""
    length = length if speedup == 1 else 600 + (length > 6000) - (length < 6000)
    cases = [([], "", [])]
    for k in range(1, 11):  # the device holds DATA into the stop if its last bit was 0
        line = "d" if A[k - 1] == "0" else ""
        cases.append(([*send(A, clocks=k), (600, line)], line, [{"send": 0x1C, "stopped": True, "clocks": k}]))
    for k in (1, 5, 9):
        cases.append(([*ask(), *receive(ED)[:1 + 3 * k]], "", [{"receive": 0xED, "stopped": True, "clocks": k}]))
    for before, line, first in cases:
        wave = [*[(n // speedup, who) for n, who in [*IDLE, *before]], (120, "C" + line), (length - 126, "C"), (6, "CD"),
                *[(n // speedup, who) for n, who in [*receive(A), *IDLE]]]
        assert codes(wave, [*first, {"receive": 0x1C}], speedup=speedup) == code, first


@pytest.mark.parametrize("over, code", [(0, []), (1, ["PS2_MISSING_CLOCK"]), (800_000, ["PS2_MISSING_CLOCK"])])
def test_a_clock_that_stalls_before_the_host_stops(over, code):
    """The next clock is due 50 us after the one before, and 25 us after the start bit. A stop after that does not excuse the device."""
    line = "d" if A[3] == "0" else ""
    sent = [*IDLE, *send(A, clocks=4), (3000 + over, line), (300, "C" + line), (6900, "C"), *IDLE, *send(A), *IDLE]
    assert codes(sent, [{"send": 0x1C, "stopped": True, "clocks": 4}, *SEND]) == code
    started = [*IDLE, (1500 + over, "d"), (300, "Cd"), (6900, "C"), *IDLE, *send(A), *IDLE]
    assert codes(started, [{"send": 0x1C, "stopped": True, "clocks": 0}, *SEND]) == code
    line = "D" if ED[4] == "0" else ""
    asked = [*IDLE, *ask(), *receive(ED)[:12], (3000 + over, line), (7200, "C"), *IDLE, *send(A), *IDLE]
    assert codes(asked, [{"receive": 0xED, "stopped": True, "clocks": 4}, *SEND]) == code


@pytest.mark.parametrize("held, code", [(6000, []), (6001, ["PS2_LET_GO"])])
def test_the_design_lets_go_before_the_shortest_stop_ends_in_a_request(held, code):
    wave = levels([*IDLE, *send(A, clocks=1), (600, "d"), (5940, "Cd"), (60, "CDd"), *receive(ED), *IDLE])
    begin = wave["peer_oe[2]"].index(1)
    wave["uio_oe[3]"][begin:begin + held] = [1] * held
    assert codes(wave, [{"send": 0x1C, "stopped": True}, *RECEIVE]) == code


@pytest.mark.parametrize("hold, code", [(2399, []), (2400, []), (2401, []), (2460, []), (2461, ["PS2_HOST_BIT"])])
def test_the_host_moves_data_up_to_a_microsecond_after_the_rise(hold, code):
    assert codes([*IDLE, *ask(), *receive(ED, hold=hold), *IDLE], RECEIVE, exact=EXACT) == code


@pytest.mark.parametrize("late, code", [(60, []), (61, ["PS2_HOST"]), (700, ["PS2_HOST"])])
def test_the_host_moves_data_in_the_high_half(late, code):
    """A bit that is right 1 us after the rise and moves afterwards: a spike of one cycle."""
    wave = levels(GOT)
    at = wave["uio_oe[2]"].index(1) + 2400 + late  # in the high half of the first bit
    wave["peer_oe[3]"][at], wave[D][at] = 1, 0
    assert codes(wave, RECEIVE) == ([] if late < 60 else ["PS2_HOST_BIT"] if late == 60 else code)


def low(clocks, byte=0xED):
    """A frame of the host with DATA low for so many clocks more, where the stop bit belongs."""
    return frame(byte, stop="0" * clocks + "1")


@pytest.mark.parametrize("clocks", [1, 2, 3, 20])
def test_data_low_at_the_stop_bit(clocks):
    want = [{"receive": 0xED, "low_stop": clocks}]
    good = [*IDLE, *ask(), *receive(low(clocks)), *IDLE]
    assert codes(good, want, exact=EXACT) == []
    assert codes(good, RECEIVE) == ["PS2_HOST_BIT"] and codes(GOT, want) == ["PS2_MISSING_CLOCK"]
    assert codes(good, [{"receive": 0xED, "low_stop": clocks + 1}]) == ["PS2_MISSING_CLOCK"]
    for more in (clocks - 1, clocks + 1):  # the design acknowledges one clock too early or too late, whatever the host does
        bad = [(n, who.replace("D", "") + ("D" if "D" in was else "")) for (n, who), (_, was) in zip(receive(low(more)), [*receive(low(clocks)), *[(0, "")] * 9])]
        assert codes([*IDLE, *ask(), *bad, *IDLE], want), more


def test_the_design_acknowledges_against_the_host():
    """It makes 11 clocks and pulls DATA in the last one as always, although the host still holds it."""
    pieces = [(n, who + ("D" if k >= len(receive(ED)) - 5 and "D" not in who else "")) for k, (n, who) in enumerate(receive(ED))]
    assert codes([*IDLE, *ask(), *pieces, (9000, "D"), *IDLE], [{"receive": 0xED, "low_stop": 2}]) == ["PS2_MISSING_CLOCK"]
    more = [(1200, "d"), (1200, ""), (2400, "c"), (2400, "")]  # the host lets DATA go in the 11th clock, and the design makes a 12th one
    assert codes([*IDLE, *ask(), *pieces[:-1], *more, *IDLE], [{"receive": 0xED, "low_stop": 1}]) == ["PS2_DRIVER"]


@pytest.mark.parametrize("clocks", [10, 11, 13])
def test_the_host_stops_while_data_is_low_at_the_stop_bit(clocks):
    part = receive(low(4))[:1 + 3 * clocks]
    wave = [*IDLE, *ask(), *part, (6000, "C"), *IDLE, *ask(), *receive(A), *IDLE]
    assert codes(wave, [{"receive": 0xED, "low_stop": 4, "stopped": True, "clocks": clocks}, {"receive": 0x1C}]) == []


def test_the_design_does_not_answer():
    assert codes([*IDLE, *ask(), (9000, "D")], RECEIVE) == ["PS2_NO_ANSWER"]
    assert codes([*IDLE], RECEIVE) == ["PS2_HOST"]
    assert codes([*IDLE, *send(A), *IDLE], RECEIVE) == ["PS2_HOST"]


def test_the_acknowledge():
    def got(change):
        pieces = receive(ED)
        change(pieces)
        return codes([*IDLE, *ask(), *pieces, *IDLE], RECEIVE)

    def none(p):
        p[-3:] = [(1200, ""), (2400, "c"), (1200, "")]

    def short(p):
        p[-2:] = [(2399, "cd"), (1, "c"), (1200, "")]

    def early(p):
        p[-5:-3] = [(2300, "c"), (40, "cd"), (1200, "d")]

    assert got(none) == ["PS2_ACK_MISSING"] and got(short) == ["PS2_ACK_SHORT"]
    assert got(early)[0] in ("PS2_DRIVER", "PS2_HOST_BIT")
    assert codes([*IDLE, *ask(), *receive(ED, release=3000), *IDLE], RECEIVE) == []
    assert codes([*IDLE, *ask(), *receive(ED, release=3001), *IDLE], RECEIVE) == ["PS2_ACK_LONG"]


def test_the_design_pulls_data_in_a_bit_of_the_host():
    wave = levels(GOT)
    at = wave["uio_oe[2]"].index(1) + 2400 + 100  # the high half of the first bit, which is 1
    for n in range(at, at + 5):
        wave["uio_oe[3]"][n], wave[D][n] = 1, 0
    assert codes(wave, RECEIVE) == ["PS2_DRIVER"]


def test_the_begin_of_an_acknowledge_that_the_host_stops():
    """The 10th clock is over, the design has begun to acknowledge, and the host stops it before the 11th. All times divided by 10."""
    want = [{"receive": 0xED, "stopped": True, "clocks": 10}, {"receive": 0x1C}]
    exact = {"exact": {k: v // 10 for k, v in EXACT.items()}}
    head = [(n // 10, who) for n, who in [*IDLE, *ask(), *receive(ED)[:1 + 3 * 10 - 1]]]  # up to the 10th rising edge
    tail = [(120, "Cd"), (480, "C"), *[(n // 10, who) for n, who in [*IDLE, *ask(), *receive(A), *IDLE]]]
    for pull, code, code_exact in ((0, "PS2_DATA_TIME", "PS2_EXACT"), (1, "PS2_DATA_TIME", "PS2_EXACT"), (29, "PS2_DATA_TIME", "PS2_EXACT"), (30, None, "PS2_EXACT"),
                                   (119, None, "PS2_EXACT"), (120, None, None), (121, None, "PS2_EXACT")):
        wave = [*head, (pull, ""), (180 - pull, "d"), *tail]
        assert codes(wave, want, speedup=10) == [c for c in [code] if c], pull
        assert codes(wave, want, speedup=10, **exact) == [c for c in [code_exact] if c], pull
    assert codes([*head, (120, ""), (20, "d"), (40, ""), (600, "C"), *tail[2:]], want, speedup=10) == ["PS2_ACK_SHORT"]
    # the stop comes too late to be noticed, and an 11th clock follows: the acknowledge is 5 to 25 us before its falling edge
    for setup, code in ((29, ["PS2_DATA_TIME"]), (30, []), (150, []), (151, ["PS2_DATA_TIME"])):
        wave = [*head, (240 - setup, ""), (setup - 10, "d"), (10, "Cd"), (240, "Ccd"), (350, "C"), *tail[2:]]
        assert codes(wave, [{"receive": 0xED, "stopped": True}, want[1]], speedup=10) == code, setup


@pytest.mark.parametrize("given_up, code", [(80_000, []), (90_000, []), (90_001, ["PS2_NO_ANSWER"]), (200_000, ["PS2_NO_ANSWER"])])
def test_the_host_gives_up(given_up, code):
    """No clock at all. The design has 15 ms from the pull on, here 90,000 cycles; until then a host that stops leaves it no fault."""
    again = [(n // 10, who) for n, who in [*IDLE, *ask(), *receive(A), *IDLE]]
    wave = [(360, ""), (660, "C"), (60, "CD"), (given_up - 720, "D"), (600, "C"), *again]
    assert codes(wave, [{"receive": 0xED, "stopped": True, "clocks": 0}, {"receive": 0x1C}], speedup=10) == code


@pytest.mark.parametrize("early, code", [(0, []), (1, ["PS2_HOST"]), (1600, ["PS2_HOST"]), (3599, ["PS2_HOST"])])
@pytest.mark.parametrize("byte", [0x12, 0x13])
def test_the_host_holds_its_start_bit_until_the_first_clock(byte, early, code):
    pieces = receive(frame(byte))
    pieces[0:1] = [(pieces[0][0] - early, "D"), (early, "")]
    if not early:  # DATA goes in the cycle of the falling edge
        pieces[2] = (pieces[2][0], "c" + ("D" if not byte & 1 else ""))
    assert codes([*IDLE, *ask(), *pieces, *IDLE], [{"receive": byte}]) == code
    # the same with a host that stops: without a start bit nobody can blame the design for making no clock
    alone = [*IDLE, *ask(), (3600 - early, "D"), (900_000 + early, ""), (6000, "C"), *IDLE]
    if early:
        assert codes(alone, [{"receive": byte, "stopped": True}]) == ["PS2_HOST"]


def test_a_spike_on_the_start_bit_of_the_host():
    wave = levels(GOT)
    at = wave["uio_oe[2]"].index(1) - 100
    wave["peer_oe[3]"][at], wave[D][at] = 0, 1
    assert codes(wave, RECEIVE) == ["PS2_HOST"]


def test_what_the_host_sends():
    assert codes(GOT, [{"receive": 0xEC}]) == ["PS2_HOST_BIT"]
    wrong = [*IDLE, *ask(), *receive(frame(0xED, 0)), *IDLE]
    assert codes(wrong, [{"receive": 0xED, "wrong_parity": True}]) == [] and codes(wrong, RECEIVE) == ["PS2_HOST_BIT"]


def test_a_missing_clock_in_a_reception():
    pieces = receive(ED)
    del pieces[4:7]
    assert codes([*IDLE, *ask(), *pieces, (6000, "")], RECEIVE) != []


@pytest.mark.parametrize("clocks", [1, 5, 9])
def test_the_host_stops_its_own_byte(clocks):
    part = receive(ED)[:1 + 3 * clocks]
    wave = [*IDLE, *ask(), *part, (6000, "C"), *IDLE, *ask(), *receive(A), *IDLE]
    want = [{"receive": 0xED, "stopped": True, "clocks": clocks}, {"receive": 0x1C}]
    assert codes(wave, want) == []
    assert codes(wave, [{"receive": 0xED}, {"receive": 0x1C}]) == ["PS2_OUTCOME"]
    acknowledged = [*IDLE, *ask(), *part, (1000, "C"), (4000, "Cd"), (1000, "C"), *IDLE, *ask(), *receive(A), *IDLE]
    assert codes(acknowledged, want) == ["PS2_DRIVER"]


def test_the_design_sends_although_the_host_asks():
    assert codes([*IDLE, *ask(), (4000, "D"), *[(n, w + "D") for n, w in send(A)], *IDLE], SEND) == ["PS2_NOT_IDLE"]


@pytest.mark.parametrize("transfers, config", [
    ([], {}), ([{"send": 256}], {}), ([{"send": 1, "clocks": 3}], {}), ([{"send": 1, "wrong_parity": True}], {}), ([{"ack": 1}], {}),
    ([{"send": 1, "stopped": True, "clocks": 11}], {}), ([{"send": 1, "low_stop": 1}], {}), ([{"receive": 1, "low_stop": -1}], {}),
    ([{"receive": 1, "low_stop": 2, "stopped": True, "clocks": 13}], {}), (SEND, {"exact": {"low": 3}}), (SEND, {"speedup": 0})])
def test_what_cannot_be_judged(transfers, config):
    with pytest.raises(ConfigError):
        codes(SENT, transfers, **config)


def test_needs_to_know_who_pulls():
    for pin in ("uio_oe[2]", "peer_oe[3]", "uio_out[3]", "peer_out[2]"):
        wave = levels(SENT)
        del wave[pin]
        with pytest.raises(ConfigError):
            codes(wave, SEND)


# -- the host -----------------------------------------------------------------

def played(script, pieces, **config):
    """The device of `pieces` (only its own "c" and "d") beside the host of oracle/ps2_device.py."""
    host = Ps2Host({"script": script, **config})
    device = levels(pieces)
    n = len(device["rst_n"])
    peer = {CLK: [0] * n, DATA: [0] * n}
    drives = host.rest()
    for k in range(3, n):
        for pin, role in ((CLK, "clk"), (DATA, "data")):
            peer[pin][k] = int(drives[role] == 0)
            device[f"uio[{pin}]"][k] = 1 - (device[f"uio_oe[{pin}]"][k] | peer[pin][k])
        drives = host.step({"clk": device[C][k]})
    for pin in (CLK, DATA):
        device[f"peer_oe[{pin}]"] = peer[pin]
    return device


def only_device(pieces):
    return [(n, "".join(c for c in who if c in "cd")) for n, who in pieces]


def test_the_host_sends():
    pieces = only_device([*IDLE, *ask(), *receive(ED), *IDLE])
    for extra in ({}, {"hold_cycles": 1}, {"hold_cycles": 2300}, {"hold_cycles": 2450}):
        wave = played([{"until": 3599}, {"send": {"byte": 0xED, "length": 7200}}], pieces, **extra)
        assert codes(wave, RECEIVE) == [], extra
    wave = played([{"until": 3599}, {"send": {"byte": 0xED, "length": 7200, "wrong_parity": True}}], pieces)
    assert codes(wave, [{"receive": 0xED, "wrong_parity": True}]) == []
    pieces = only_device([*IDLE, *ask(), *receive(low(3)), *IDLE])
    wave = played([{"until": 3599}, {"send": {"byte": 0xED, "length": 7200, "low_stop": 3}}], pieces)
    assert codes(wave, [{"receive": 0xED, "low_stop": 3}]) == []


def test_the_host_stops_a_frame():
    pieces = only_device([*stopped(A, 4, 600), *AGAIN])
    wave = played([{"stop": {"falls": 4, "delay": 3000, "length": 6000}}, {"take": 1}], pieces)
    assert codes(wave, [{**STOPPED[0], "clocks": 4}, SEND[0]]) == []


def test_the_host_stops_its_own_byte_in_the_device():
    part = receive(ED)[:1 + 3 * 5]
    pieces = only_device([*IDLE, *ask(), *part, (6000, ""), *IDLE, *ask(), *receive(A), *IDLE])
    script = [{"until": 3599}, {"send": {"byte": 0xED, "length": 7200, "stop_falls": 5, "stop_delay": 4000, "stop_length": 6000}},
              {"wait": 4400}, {"send": {"byte": 0x1C, "length": 7200}}]
    assert codes(played(script, pieces), [{"receive": 0xED, "stopped": True}, {"receive": 0x1C}]) == []


@pytest.mark.parametrize("script", [
    [], [{"wait": 0}], [{"ring": 1}], [{"stop": {"falls": 1}}], [{"send": {"byte": 256, "length": 6000}}], [{"send": {"byte": 1, "length": 60}}],
    [{"send": {"byte": 1, "length": 6000, "stop_falls": 3}}], [{"send": {"byte": 1, "length": 6000, "low_stop": -1}}], [{"stop": {"length": 0}}]])
def test_the_host_refuses(script):
    with pytest.raises(ConfigError):
        Ps2Host({"script": script})


# -- any other disturbance ----------------------------------------------------

def disturbed(wave, pin, begin, length, level):
    """The device pulls `pin` low (1) or lets it go (0) for `length` cycles, whatever it did before; the line follows."""
    out = {p: list(line) for p, line in wave.items()}
    out[f"uio_oe[{pin}]"][begin:begin + length] = [level] * length
    out[f"uio[{pin}]"] = [1 - (a | b) for a, b in zip(out[f"uio_oe[{pin}]"], out[f"peer_oe[{pin}]"])]
    return out


def test_with_exact_times_every_disturbance_is_found():
    """Sampled: 400 random ones, one cycle to a bit time long, on each line, in both directions of a transfer. All times divided by 10."""
    random.seed(20)
    wave = levels([(n // 10, who) for n, who in [*IDLE, *send(A), *ask(), *receive(ED), *IDLE]])
    config = {"speedup": 10, "exact": {k: v // 10 for k, v in EXACT.items()}}
    assert codes(wave, SEND + RECEIVE, **config) == []
    last = max(n for n, v in enumerate(wave["uio_oe[3]"]) if v)
    first = wave["uio_oe[3]"].index(1)
    tried = 0
    while tried < 400:
        pin, length, level = random.choice((CLK, DATA)), random.choice((1, 2, 5, 30, 120, 480)), random.randrange(2)
        begin = random.randrange(first, last - length)
        bad = disturbed(wave, pin, begin, length, level)
        if bad == wave:
            continue
        tried += 1
        found = codes(bad, SEND + RECEIVE, **config)
        assert found, (pin, begin, length, level)
