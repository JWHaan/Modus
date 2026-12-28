"""The CAN judge on waveforms made without it: clean ones pass, each fault is found under its own code.

Then the device of the scenarios. The scenarios themselves are tried in test/surprise/test_can_scenarios.py.
"""
from __future__ import annotations

import pytest

from oracle import can, can_device
from oracle.can_device import CanNode
from oracle.check import ConfigError
from oracle.judge import judge
from oracle.peers import KINDS
from oracle.tests import can_wave as wave
from oracle.tests.can_wave import RESET, RX, TX, Bus
from oracle.tests.test_peers import HERE, drive, simulate
from oracle.trace import PinTrace

ID, DATA = 0x123, [0x11, 0x22]
AT = 2000


def codes(levels, frames, **config):
    check = {"id": "c", "protocol": "can", "pins": {"tx": TX, "rx": RX},
             "config": {"clock_hz": 60_000_000, **config}, "expect": {"frames": frames}}
    return [f["code"] for f in judge({"name": "t", "checks": [check]}, PinTrace.from_levels(levels))]


def sent(outcome="ack", identifier=ID, data=DATA):
    return {"send": {"id": identifier, "data": data}, "outcome": outcome}


def received(outcome="ack", identifier=ID, data=DATA):
    return {"receive": {"id": identifier, "data": data}, "outcome": outcome}


def one_send(at=AT, loop=8, **how):
    bus = Bus(loop)
    bus.send(at, ID, DATA, **how)
    return bus.levels()


def one_receive(at=AT, **how):
    bus = Bus()
    bus.receive(at, ID, DATA, **how)
    return bus.levels()


def low(levels, begin, end, pin=TX, value=0):
    """Set `pin` in [begin, end), cycles after reset. A change of TX shows on RX as well, one loop delay later."""
    out = {name: list(line) for name, line in levels.items()}
    for c in range(begin, end):
        out[pin][RESET + c] = value
        if pin == TX:
            out[RX][RESET + c + 8] = value
    return out


# ---------------------------------------------------------------- the sheet


def test_the_checksum_of_the_catalogue():
    bits = [byte >> k & 1 for byte in b"123456789" for k in range(7, -1, -1)]
    assert can.crc15(bits) == 0x059E
    assert can_device.checksum(bits) == 0x059E
    assert wave.crc("".join(map(str, bits))) == format(0x059E, "015b")


def test_the_example_of_the_sheet():
    assert wave.plain(ID, DATA) == "0" "00100100011" "000" "0010" "00010001" "00100010"
    assert wave.crc(wave.plain(ID, DATA)) == format(0x4B7, "015b")
    assert wave.on_wire(ID, DATA) == "0001001000110000011000010001001000100000110010110111"


def test_three_ways_to_stuff_agree():
    for identifier in (0, 0x7FF, 0x123, 0x555, 0x0F0):
        for data in ([], [0], [255] * 8, [0] * 8, [0xF0, 0x0F, 0xAA]):
            text = wave.on_wire(identifier, data)
            assert "".join(str(b) for b, _, _ in can.frame(identifier, data)) == text
            assert "".join(map(str, can_device.wire(identifier, data)[0])) == text


# ---------------------------------------------------------------- clean traces


@pytest.mark.parametrize("period", ["fast", 120, "slow"])
@pytest.mark.parametrize("loop", [3, 15])
def test_clean_send_at_both_ends(period, loop):
    for data in ([], [0] * 8, [255] * 8, DATA):
        bus = Bus(loop)
        end = bus.send(AT, ID, data, period)
        bus.send(end + 600, 0x7FF, data, period, ack=None)
        assert codes(bus.levels(), [sent(data=data), sent("no_ack", 0x7FF, data)]) == [], (period, loop, data)


@pytest.mark.parametrize("ack", [(24, -12), (-12, 24), (0, 0), (24, 24)])
def test_clean_ack_of_another_node(ack):
    assert codes(one_send(ack=ack), [sent()]) == []


@pytest.mark.parametrize("period", [119.4, 120, 120.6])
@pytest.mark.parametrize("begin, end", [(-6, -6), (0, 0), (16, 16)])
def test_clean_receive_at_both_ends(period, begin, end):
    for data in ([], [0] * 8, [255] * 8, DATA):
        bus = Bus()
        stop = bus.receive(AT, 0, data, period, (begin, end))
        bus.receive(stop + 3 * 120, 0x7FF, data, period, (begin, end), late=30)
        assert codes(bus.levels(), [received(identifier=0, data=data), received(identifier=0x7FF, data=data)]) == []


@pytest.mark.parametrize("begin, end", [(-12, -12), (-12, 24), (24, -12), (24, 24)])
def test_clean_receive_at_the_ends_of_the_ack(begin, end):
    assert codes(one_receive(ack=(begin, end)), [received()]) == []


def test_clean_lost_crc_error_stuff_error_and_noise():
    bus = Bus()
    bus.send(AT, 0x300, DATA, stop_after=lost_bit(0x300, 0x100))
    end = bus.rival(AT + 30 + 8, 0x100, [1])
    end = bus.send(end + 1400, 0x300, DATA)
    end = bus.receive(end + 600, ID, DATA, crc_xor=1)
    bits = list(wave.on_wire(0, DATA))
    bits[5] = "0"  # the first stuff bit
    end = bus.receive(end + 600, 0, DATA, ack=None, bits="".join(bits))
    bus.other += [(end + 1500, end + 1560), (end + 1700, end + 1701)]
    bus.receive(end + 2000, ID, DATA)
    frames = [sent("lost", 0x300), sent(identifier=0x300), received("crc_error"), received("stuff_error", 0), received()]
    assert codes(bus.levels(), frames) == []


def lost_bit(ours, theirs):
    a, b = wave.on_wire(ours, DATA), wave.on_wire(theirs, [1])
    k = next(k for k in range(len(a)) if a[k] != b[k])
    assert a[k] == "1"
    return k + 1  # the design stops after the bit that it lost


# ---------------------------------------------------------------- the wait before a start of frame


@pytest.mark.parametrize("bits, found", [(11, ["CAN_BUS_BUSY"]), (16, ["CAN_BUS_BUSY"]), (17, [])])
def test_the_intermission_after_a_frame_that_nobody_acknowledged(bits, found):
    """Sending rule 1. The CRC ends in four recessive bits, so 11 recessive bits are over inside the end of frame: the next
    start of frame must wait until 3 bits after it, 17 bits after the last dominant one."""
    tail = wave.on_wire(0x153, [], 1)
    assert tail.endswith("01111")
    bus = Bus()
    bus.receive(AT, 0x153, [], crc_xor=1)
    last = AT + 120 * len(tail[:-4])  # where the last dominant bit ends
    bus.send(last + 120 * bits, ID, DATA)
    assert codes(bus.levels(), [received("crc_error", 0x153, []), sent()]) == found


# ---------------------------------------------------------------- faults of the design as a sender


def boundary(k, identifier=ID, data=DATA):
    """The cycle of bit k of a clean send at 120 cycles."""
    assert k < len(wave.whole(identifier, data))
    return AT + 120 * k


def wrong(k, value):
    return low(one_send(), boundary(k), boundary(k + 1), value=value)


@pytest.mark.parametrize("k, value, code", [
    (3, 0, "CAN_ID"),
    (12, 1, "CAN_RTR"),
    (13, 1, "CAN_CONTROL"),
    (18, 0, "CAN_DLC"),
    (23, 0, "CAN_DATA"),
    (41, 0, "CAN_CRC"),
    (40, 0, "CAN_STUFF"),  # the stuff bit inside the CRC is left out
    (52, 0, "CAN_FORM"),  # CRC delimiter
    (53, 0, "CAN_ACK_DRIVEN"),
    (57, 0, "CAN_FORM"),  # end of frame
])
def test_a_wrong_bit(k, value, code):
    assert wave.whole(ID, DATA)[k] == str(1 - value)
    assert codes(wrong(k, value), [sent()]) == [code]


@pytest.mark.parametrize("cycle", [119, 121])
def test_one_cycle_outside_the_first_bit(cycle):
    """Identifier 0x400 has its first edge at bit 1, which may begin at cycle 120 only."""
    bus = Bus()
    bus.send(AT, 0x400, DATA)
    levels = bus.levels()
    assert codes(levels, [sent(identifier=0x400)]) == []
    changed = low(levels, AT + min(cycle, 120), AT + max(cycle, 120), value=int(cycle < 120))
    assert codes(changed, [sent(identifier=0x400)]) == ["CAN_BIT_TIME"]


@pytest.mark.parametrize("by", [-1, 1])
def test_one_cycle_outside_a_late_bit(by):
    """Bit 40 may begin one cycle early or late: 1 cycle of room on 1 bit since the edge before. Not two."""
    assert wave.whole(ID, DATA)[39:41] == "01"
    edge = boundary(40)
    for cycles, want in ((1, []), (2, ["CAN_BIT_TIME"])):
        if by < 0:
            changed = low(one_send(), edge - cycles, edge, value=1)
        else:
            changed = low(one_send(), edge, edge + cycles, value=0)
        assert codes(changed, [sent()]) == want, cycles


def test_an_exact_time_and_a_tolerance():
    edge = boundary(10)
    assert wave.whole(ID, DATA)[9:11] == "01"
    levels = low(one_send(), edge, edge + 1, value=0)
    assert codes(levels, [sent()]) == []
    assert codes(levels, [sent()], bit_cycles=120) == ["CAN_EXACT"]
    assert codes(levels, [sent()], bit_cycles=120, tolerance_cycles=1) == []


def test_a_pulse_of_the_design_inside_a_bit():
    assert codes(low(one_send(), boundary(3) + 40, boundary(3) + 44, value=0), [sent()]) == ["CAN_BIT_TIME"]


def test_a_short_pulse_late_in_a_frame():
    """At bit 40 the legal window of the bit time is wider than the pulse, which must still be found."""
    assert wave.whole(ID, DATA)[39:41] == "01"
    assert codes(low(one_send(), boundary(40) + 2, boundary(40) + 4, value=0), [sent()]) == ["CAN_BIT_TIME"]


def test_the_bus_must_be_idle_before_a_start_of_frame():
    for gap, want in ((1314, []), (1313, ["CAN_BUS_BUSY"])):
        bus = Bus()
        bus.other.append((500, 700))
        bus.end = 700
        bus.send(700 + gap, ID, DATA)
        assert codes(bus.levels(), [sent()]) == want, gap


def test_the_pause_after_the_frame_before():
    """A frame without ACK ends recessive, so the pause counts from its end of frame: 3 more bits."""
    for bits, want in ((3, []), (2, ["CAN_BUS_BUSY"])):
        bus = Bus()
        end = bus.send(AT, ID, DATA, ack=None)
        bus.send(end + bits * 120, ID, DATA)
        assert codes(bus.levels(), [sent("no_ack"), sent()]) == want, bits


def test_driving_after_lost_arbitration():
    bus = Bus()
    bus.send(AT, 0x300, DATA)  # does not stop
    bus.rival(AT + 8, 0x100, [1])
    bus.other = [s for s in bus.other]
    assert codes(bus.levels(), [sent("lost", 0x300)]) == ["CAN_ARBITRATION"]


@pytest.mark.parametrize("length", [1, 60, 120])
@pytest.mark.parametrize("bits_later", [0, 1, 2, 20])
def test_dominant_again_after_lost_arbitration(bits_later, length):
    k = lost_bit(0x300, 0x100) + bits_later
    bus = Bus()
    bus.send(AT, 0x300, DATA, stop_after=lost_bit(0x300, 0x100))
    bus.rival(AT + 8, 0x100, [1])
    bus.tx.append((AT + 120 * k, AT + 120 * k + length))
    assert codes(bus.levels(), [sent("lost", 0x300)]) == ["CAN_ARBITRATION"]


def test_no_frame_and_more_than_expected():
    empty = Bus()
    empty.end = 5000
    assert codes(empty.levels(), [sent()]) == ["CAN_MISSING_FRAME"]
    assert codes(empty.levels(), [received()]) == ["CAN_MISSING_FRAME"]
    two = Bus()
    end = two.send(AT, ID, DATA)
    two.send(end + 600, ID, DATA)
    assert codes(two.levels(), [sent()]) == ["CAN_EXTRA"]


def test_outcomes_that_do_not_fit():
    assert codes(one_send(ack=None), [sent()]) == ["CAN_OUTCOME"]
    assert codes(one_send(), [sent("no_ack")]) == ["CAN_OUTCOME"]
    assert codes(one_send(), [sent("lost")]) == ["CAN_OUTCOME"]
    assert codes(one_receive(), [received("crc_error")]) == ["CAN_OUTCOME"]
    assert codes(one_receive(), [received(data=[0x11, 0x23])]) == ["CAN_FRAME"]


def test_the_sample_window_of_the_bus():
    """A dominant pulse on a recessive identifier bit counts only if it covers cycles 72 to 105 of the bit."""
    assert wave.whole(ID, DATA)[3] == "1"
    for begin, end, want in ((0, 72, []), (106, 120, []), (0, 73, ["CAN_BUS_UNSTABLE"]), (105, 120, ["CAN_BUS_UNSTABLE"])):
        bus = Bus()
        bus.send(AT, ID, DATA)
        bus.other.append((boundary(3) + begin, boundary(3) + end))
        assert codes(bus.levels(), [sent()]) == want, (begin, end)


def test_a_trace_that_ends_early():
    levels = one_send()
    assert codes({k: v[:RESET + boundary(20)] for k, v in levels.items()}, [sent()]) == ["CAN_TRUNCATED"]
    levels = one_receive()
    assert codes({k: v[:RESET + boundary(20)] for k, v in levels.items()}, [received()]) == ["CAN_TRUNCATED"]


def test_levels_at_rest():
    levels = one_send()
    assert codes(low(levels, 0, 1), [sent()]) == ["CAN_IDLE_LEVEL"]
    assert codes(low(levels, 100, 101, value="x"), [sent()]) == ["PIN_UNDEFINED"] * 2  # TX and its echo on RX


# ---------------------------------------------------------------- the findings of the review


def lost_then_send(gap, acked=False):
    """The design loses to 0x100 and sends again `gap` cycles after the winner's end of frame."""
    bus = Bus()
    bus.send(AT, 0x300, DATA, stop_after=lost_bit(0x300, 0x100))
    end = bus.rival(AT + 8, 0x100, [1])
    if acked:
        slot = end - 9 * 120
        bus.other.append((slot, slot + 120))
    bus.send(end + gap, 0x300, DATA)
    return bus.levels()


@pytest.mark.parametrize("acked", [False, True])
def test_the_intermission_after_the_frame_that_won(acked):
    frames = [sent("lost", 0x300), sent(identifier=0x300)]
    assert codes(lost_then_send(360, acked), frames) == []
    for gap in (120, 240):
        # acknowledged, the winner leaves a bus that is not idle before then: the design still has to be silent
        want = "CAN_ARBITRATION" if acked else "CAN_BUS_BUSY"
        assert codes(lost_then_send(gap, acked), frames) == [want], gap


@pytest.mark.parametrize("begin", [61, 80, 99])
def test_dominant_again_inside_the_lost_bit(begin):
    """A short pulse in the second half of the bit that was lost: it is no edge of a bit."""
    lost = lost_bit(0x300, 0x100) - 1
    bus = Bus()
    bus.send(AT, 0x300, DATA, stop_after=lost + 1)
    bus.rival(AT + 8, 0x100, [1])
    bus.tx.append((AT + 120 * lost + begin, AT + 120 * lost + begin + 19))
    assert codes(bus.levels(), [sent("lost", 0x300)]) == ["CAN_ARBITRATION"]


def test_dominant_in_the_last_bit_of_an_own_short_frame():
    last = AT + 120 * (len(wave.whole(ID, [])) - 1)
    bus = Bus()
    bus.send(AT, ID, [])
    assert codes(low(bus.levels(), last + 61, last + 93), [sent(data=[])]) == ["CAN_EXTRA"]


def test_dominant_at_the_start_of_a_recessive_bit_of_a_received_frame():
    """The pulse comes back on RX and moves the receiver's time base; TX must be looked at before the new one too."""
    bits = wave.on_wire(ID, DATA)
    k = next(k for k in range(20, len(bits)) if bits[k - 1:k + 1] == "11")
    bus = Bus()
    bus.receive(AT, ID, DATA)
    bus.tx.append((AT + 120 * k, AT + 120 * k + 8))
    assert codes(bus.levels(), [received()]) == ["CAN_TX_UNEXPECTED"]


def test_dominant_for_one_cycle_between_two_bits_of_a_slow_sender():
    """One cycle before an edge to dominant, after some recessive bits: more than 120 cycles after the bit before began."""
    bits = wave.on_wire(ID, [0x1E, 0x3C])
    starts = wave.edges(120.6, len(bits))
    k = next(k for k in range(20, len(bits)) if bits[k - 3:k + 1] == "1110")
    bus = Bus()
    bus.receive(AT, ID, [0x1E, 0x3C], 120.6)
    bus.tx.append((AT + starts[k] - 1, AT + starts[k]))
    assert codes(bus.levels(), [received(data=[0x1E, 0x3C])]) == ["CAN_TX_UNEXPECTED"]


@pytest.mark.parametrize("period", [119.4, 120.6])
@pytest.mark.parametrize("identifier", [0x000, 0x074, 0x123, 0x7EF])
def test_the_ack_counts_from_the_boundaries_of_the_sender(period, identifier):
    for ack, want in (((-12, -12), []), ((24, 24), []), ((-13, 0), ["CAN_ACK_EARLY"]), ((25, 0), ["CAN_ACK_LATE"]),
                      ((0, -13), ["CAN_ACK_SHORT"]), ((0, 25), ["CAN_ACK_LONG"])):
        bus = Bus()
        bus.receive(AT, identifier, [], period, ack)
        assert codes(bus.levels(), [received(identifier=identifier, data=[])]) == want, ack


def test_the_intermission_after_an_own_frame_counts_at_its_own_bit_time():
    for gap, want in ((360, []), (359, ["CAN_BUS_BUSY"]), (332, ["CAN_BUS_BUSY"])):
        bus = Bus()
        end = bus.send(AT, ID, DATA, ack=None)
        bus.send(end + gap, ID, DATA)
        assert codes(bus.levels(), [sent("no_ack"), sent()]) == want, gap


def test_one_edge_that_is_far_from_its_neighbours():
    """Legal by the distance from the start of frame: bit 40 may begin up to 4,824. Its neighbours say otherwise."""
    assert codes(low(one_send(), boundary(40), boundary(40) + 24, value=0), [sent()]) == ["CAN_BIT_TIME"]


def test_an_own_frame_ends_at_its_own_bit_time():
    bus = Bus()
    bus.send(AT, ID, [])
    end = AT + (597 * len(wave.whole(ID, [])) + 4) // 5  # 119.4 cycles a bit
    levels = {name: line[:RESET + end + 1] for name, line in bus.levels().items()}
    assert codes(levels, [sent(data=[])]) == ["CAN_TRUNCATED"]


def test_the_frame_with_a_wrong_stuff_bit_is_the_expected_one():
    bits = list(wave.on_wire(0x2A5, [0, 0]))
    stuffed = next(k for k in range(20, len(bits)) if "".join(bits[k - 5:k]) in ("00000", "11111"))
    bits[stuffed] = bits[stuffed - 1]
    bus = Bus()
    bus.receive(AT, 0x2A5, [0, 0], ack=None, bits="".join(bits))
    assert codes(bus.levels(), [received("stuff_error", 0x2A5, [0, 0])]) == []
    assert codes(bus.levels(), [received("stuff_error", 0x7FF, [1, 2, 3])]) == ["CAN_FRAME"]


@pytest.mark.parametrize("join, acked", [({}, True), ({"ack": False}, False)])
def test_the_device_acknowledges_the_frame_that_won(join, acked):
    k = lost_bit(0x300, 0x100)
    node = CanNode({"join": [{"sof": 0, "id": 0x100, "data": [1], **join}]})
    _, rx = play(node, 9000, design(0x300, DATA, loses_at=k))
    slot = 108 + 120 * (len(wave.on_wire(0x100, [1])) + 1)
    assert [c for c in range(slot, slot + 120) if not rx[c]] == (list(range(slot, slot + 120)) if acked else [])


# ---------------------------------------------------------------- faults of the design as a receiver


@pytest.mark.parametrize("ack, code", [
    (None, "CAN_ACK_MISSING"),
    ((-13, 0), "CAN_ACK_EARLY"),
    ((25, 0), "CAN_ACK_LATE"),
    ((0, -13), "CAN_ACK_SHORT"),
    ((0, 25), "CAN_ACK_LONG"),
    ((-120, -120), "CAN_ACK_EARLY"),  # in the CRC delimiter
    ((120, 120), "CAN_ACK_MISSING"),  # in the ACK delimiter
])
def test_a_wrong_ack(ack, code):
    assert codes(one_receive(ack=ack), [received()]) == [code]


def test_an_ack_although_the_checksum_is_wrong():
    bus = Bus()
    bus.receive(AT, ID, DATA, crc_xor=1)
    slot = AT + 120 * (len(wave.on_wire(ID, DATA, 1)) + 1)
    bus.tx.append((slot, slot + 120))
    assert codes(bus.levels(), [received("crc_error")]) == ["CAN_ACK_FORBIDDEN"]


def test_an_ack_although_a_stuff_bit_is_wrong():
    bits = list(wave.on_wire(0, DATA))
    bits[5] = "0"
    bus = Bus()
    bus.receive(AT, 0, DATA, ack=None, bits="".join(bits))
    slot = AT + 120 * (len(bits) + 1)
    bus.tx.append((slot, slot + 120))
    assert codes(bus.levels(), [received("stuff_error", 0)]) == ["CAN_ACK_FORBIDDEN"]


def test_a_frame_on_the_bus_that_breaks_the_form():
    bits = wave.on_wire(ID, DATA)
    bus = Bus()
    bus.receive(AT, ID, DATA)
    delimiter = AT + 120 * len(bits)
    bus.other.append((delimiter, delimiter + 120))
    assert codes(bus.levels(), [received()]) == ["CAN_FORM"]
    bad = list(wave.on_wire(0, DATA))
    bad[5] = "0"
    bus = Bus()
    bus.receive(AT, 0, DATA, ack=None, bits="".join(bad))
    assert codes(bus.levels(), [received(identifier=0)]) == ["CAN_OUTCOME"]


def test_dominant_where_nothing_is_due():
    levels = one_receive()
    assert codes(low(levels, 1000, 1001), [received()]) == ["CAN_TX_UNEXPECTED"]
    assert codes(low(levels, AT + 600, AT + 601), [received()]) == ["CAN_TX_UNEXPECTED"]
    assert codes(low(levels, len(levels[TX]) - 200, len(levels[TX]) - 190), [received()]) == ["CAN_EXTRA"]


def test_a_pulse_on_the_idle_bus():
    for length, want in ((60, []), (61, ["CAN_BUS_UNSTABLE"])):
        bus = Bus()
        bus.other.append((1000, 1000 + length))
        bus.receive(AT, ID, DATA)
        assert codes(bus.levels(), [received()]) == want, length


@pytest.mark.parametrize("expect", [
    [], [{"outcome": "ack"}], [{**sent(), "receive": {"id": 1, "data": []}}], [sent("crc_error")], [received("lost")],
    [sent(identifier=0x800)], [sent(data=[0] * 9)], [sent(data=[256])]])
def test_what_cannot_be_judged(expect):
    with pytest.raises(ConfigError):
        codes(one_send(), expect)


# ---------------------------------------------------------------- the device


def play(node, cycles, tx=lambda cycle, rx: 1):
    """RX per cycle; `tx` gets the RX of the cycles before."""
    rx, out = [1], []
    for cycle in range(cycles):
        level = tx(cycle, rx)
        out.append(level)
        rx.append(node.step({"tx": level})["rx"])
    return out, rx[:-1]


def test_the_transceiver():
    for delay in (3, 15):
        _, rx = play(CanNode({"loop_delay_cycles": delay}), 100, lambda c, rx: int(not 20 <= c < 30))
        assert [c for c, level in enumerate(rx) if not level] == list(range(20 + delay, 30 + delay))


def test_the_frames_and_the_noise_of_the_device():
    node = CanNode({"frames": [{"at": 200, "id": ID, "data": DATA}], "pulses": [[50, 60]]})
    _, rx = play(node, 8000)
    bus = Bus()
    bus.other.append((50, 110))
    bus.receive(200, ID, DATA, ack=None)
    want = bus.levels(8000)[RX][RESET:]
    assert rx == want[:8000]


def test_the_slow_edges_of_the_device():
    _, rx = play(CanNode({"frames": [{"at": 200, "id": 0, "data": [0x0F], "recessive_late_cycles": 30}]}), 8000)
    bus = Bus()
    bus.receive(200, 0, [0x0F], ack=None, late=30)
    assert rx == bus.levels(8000)[RX][RESET:][:8000]
    assert rx.count(0) > 30 * 3


def design(identifier, data, at=100, loses_at=None):
    bits = wave.whole(identifier, data)[:loses_at]

    def tx(cycle, rx):
        k = (cycle - at) // 120
        return int(bits[k]) if 0 <= k < len(bits) else 1
    return tx


@pytest.mark.parametrize("config, begin, end", [
    ({}, 0, 120), ({"ack_begin_cycles": 24, "ack_end_cycles": -12}, 24, 108),
    ({"ack_begin_cycles": -12, "ack_end_cycles": 24}, -12, 144), ({"ack": False}, None, None)])
def test_the_device_acknowledges(config, begin, end):
    _, rx = play(CanNode(config), 9000, design(ID, DATA))
    slot = 100 + 8 + 120 * (len(wave.on_wire(ID, DATA)) + 1)
    low_ = [c for c in range(slot - 30, slot + 200) if not rx[c]]
    assert low_ == ([] if begin is None else list(range(slot + begin, slot + end)))


def test_no_ack_for_a_wrong_checksum_of_the_design():
    bits = list(wave.whole(ID, DATA))
    bits[20] = str(1 - int(bits[20]))
    _, rx = play(CanNode({}), 9000, lambda c, rx: int(bits[(c - 100) // 120]) if 0 <= (c - 100) // 120 < len(bits) else 1)
    slot = 100 + 8 + 120 * (len(bits) - 9)
    assert all(rx[slot:slot + 120])


def test_a_rival_that_wins_and_one_that_loses():
    k = lost_bit(0x300, 0x100)
    node = CanNode({"join": [{"sof": 0, "id": 0x100, "data": [1], "delay_cycles": 30}]})
    _, rx = play(node, 9000, design(0x300, DATA, loses_at=k))
    bus = Bus()
    bus.send(100, 0x300, DATA, stop_after=k)
    bus.rival(138, 0x100, [1])
    slot = 138 + 120 * (len(wave.on_wire(0x100, [1])) + 1)
    bus.other.append((slot, slot + 120))  # the winner is acknowledged
    assert rx == bus.levels(9000)[RX][RESET:][:9000]
    node = CanNode({"join": [{"sof": 0, "id": 0x700, "data": [1]}]})
    _, rx = play(node, 9000, design(0x300, DATA))
    bus = Bus()
    bus.send(100, 0x300, DATA)
    assert rx == bus.levels(9000)[RX][RESET:][:9000]


def test_the_frame_after_a_lost_one_is_acknowledged():
    k = lost_bit(0x300, 0x100)
    first, again = design(0x300, DATA, loses_at=k), design(0x300, DATA, at=12_000)
    node = CanNode({"join": [{"sof": 0, "id": 0x100, "data": [1]}]})
    _, rx = play(node, 20_000, lambda c, rx: first(c, rx) & again(c, rx))
    slot = 12_000 + 8 + 120 * (len(wave.on_wire(0x300, DATA)) + 1)
    assert not any(rx[slot:slot + 120])


def test_pulses_inside_a_frame_of_the_design():
    node = CanNode({"ack": False, "bit_pulses": [[0, 3, 5, 40]]})
    _, rx = play(node, 1000, design(ID, DATA))
    assert [c for c in range(100 + 8 + 360, 100 + 8 + 480) if not rx[c]] == list(range(473, 513))


@pytest.mark.parametrize("config", [
    {"frames": [{"at": 1, "id": 2048, "data": []}]}, {"frames": [{"at": 1, "id": 1, "data": [0] * 9}]},
    {"frames": [{"at": 1, "id": 0x555, "data": [], "stuff_error": True, "crc_error": 1}]}, {"ack": []},
    {"loop_delay_cycles": 0}, {"pulses": [[1]]}, {"nonsense": 1}])
def test_a_device_that_makes_no_sense(config):
    with pytest.raises(ConfigError):
        CanNode(config)


def test_the_wrong_stuff_bit_can_be_chosen():
    bits, stuffed = can_device.wire(0, [0])
    for number in (0, 2):
        node = CanNode({"frames": [{"at": 100, "id": 0, "data": [0], "stuff_error": True, "stuff_bit": number}]})
        _, rx = play(node, 100 + 120 * len(bits))
        seen = [rx[100 + 120 * k + 60] for k in range(len(bits))]
        assert [k for k in range(len(bits)) if seen[k] != bits[k]] == [stuffed[number]]
    with pytest.raises(ConfigError):
        CanNode({"frames": [{"at": 100, "id": 0, "data": [0], "stuff_error": True, "stuff_bit": len(stuffed)}]})


def test_the_device_is_a_peer():
    assert KINDS["can_node"][1:] == (("tx",), ("rx",))


@pytest.fixture(scope="module")
def icarus(tmp_path_factory):
    build = tmp_path_factory.mktemp("can")
    code, output = drive(build, simulator="icarus", action="build", build_dir=build, bench=HERE / "peer_bench.v")
    assert code == 0, output
    return "icarus", build


def test_the_peer_in_a_simulator(icarus, tmp_path):
    """The design is played on uio[0]; the peer must give it a bus with an echo and an ACK that the judge accepts."""
    tx = Bus()
    tx.send(AT, ID, DATA)
    levels = tx.levels()[TX][RESET:]
    peer = {"kind": "can_node", "pins": {"tx": "uio[0]", "rx": "ui_in[7]"}, "config": {}}
    case = {"peers": [peer], "uio_oe": [1] * len(levels), "uio_out": levels, "tail": 10}
    passed, output, dump = simulate(icarus, tmp_path, "play", case)
    assert passed, output
    check = {"id": "c", "protocol": "can", "pins": {"tx": "uio[0]", "rx": "ui_in[7]"},
             "config": {"clock_hz": 60_000_000, "bit_cycles": 120}, "expect": {"frames": [sent()]}}
    signals = ["clk", "rst_n", "ui_in", "uo_out", "uio_out", "uio_oe", "pad", "peer_oe", "peer_out", "conflict"]
    assert judge({"name": "t", "checks": [check]}, PinTrace.from_vcd(dump, signals=signals)) == []
