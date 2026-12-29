"""The checker of low-speed USB packets on waveforms made without it: clean ones pass, each fault is found under its own code."""
import random

import pytest

from oracle.check import ConfigError
from oracle.judge import judge
from oracle.tests.usb_wave import DM, DP, bits_of, check_bits, data, levels, on_wire, pid, pieces, stuff, token
from oracle.trace import PinTrace, TraceError

GAP = [(200, "-")]
ACK, DATA0, DATA1, SETUP = 0b0010, 0b0011, 0b1011, 0b1101
REQUEST = [0x80, 0x06, 0x00, 0x01, 0x00, 0x00, 0x40, 0x00]
P = data(DATA0, REQUEST)
WIRE = on_wire(P)
WAVE = [*GAP, *pieces(WIRE), *GAP]
ONE = [{"data": {"pid": "data0", "bytes": REQUEST}}]


def codes(wave, packets=ONE, **config):
    if isinstance(wave, list):
        wave = levels(wave)
    check = {"id": "c", "protocol": "usb", "pins": {"dp": f"uio[{DP}]", "dm": f"uio[{DM}]"},
             "config": {"clock_hz": 60_000_000, "bit_cycles": 40, **config}, "expect": {"packets": packets}}
    return [f["code"] for f in judge({"name": "t", "checks": [check]}, PinTrace.from_levels(wave))]


def sent(wire, packets=ONE, **how):
    return codes([*GAP, *pieces(wire, **how), *GAP], packets)


def test_the_examples_of_the_sheet():
    """Check bits that are published in many places."""
    assert check_bits(bits_of(0x15, 7) + bits_of(0xE, 4), 5) == "10111"
    assert check_bits(bits_of(0, 11), 5) == "01000"
    assert check_bits("".join(bits_of(b, 8) for b in (0, 1, 2, 3)), 16) == "1111011101011110"
    assert P[-16:] == bits_of(0xDD, 8) + bits_of(0x94, 8)
    assert pid(ACK) == bits_of(0xD2, 8) and pid(SETUP) == bits_of(0x2D, 8)


def test_clean():
    assert codes(WAVE) == []
    three = [*GAP, *pieces(on_wire(token(SETUP, 0, 0))), (40, "-"), *pieces(WIRE), (40, "-"), *pieces(on_wire(pid(ACK))), *GAP]
    want = [{"token": {"pid": "setup", "address": 0, "endpoint": 0}}, *ONE, {"handshake": "ack"}]
    assert codes(three, want) == []


def test_all_kinds_of_packets():
    for name, code in {"out": 1, "in": 9, "setup": 13}.items():
        for address, endpoint in ((0, 0), (127, 15), (0x3A, 0xA), (1, 1)):
            assert sent(on_wire(token(code, address, endpoint)), [{"token": {"pid": name, "address": address, "endpoint": endpoint}}]) == []
    for name, code in {"ack": 2, "nak": 10, "stall": 14}.items():
        assert sent(on_wire(pid(code)), [{"handshake": name}]) == []


def test_random_data():
    random.seed(5)
    for n in range(60):
        values = [random.choice([0xFF, random.getrandbits(8)]) for _ in range(n % 9)]
        name, code = random.choice([("data0", DATA0), ("data1", DATA1)])
        assert sent(on_wire(data(code, values)), [{"data": {"pid": name, "bytes": values}}]) == [], values


@pytest.mark.parametrize("rest, code", [(0, []), (1, []), (80, []), (81, ["USB_REST"])])
def test_the_idle_level_before_a_packet(rest, code):
    assert sent(WIRE, rest=rest) == code


# -- faults -------------------------------------------------------------------

def test_every_wrong_bit():
    """Each bit turned over, also the stuffed ones. The levels after it are the inverse ones, which NRZI does not mind."""
    for k in range(len(WIRE)):
        wrong = WIRE[:k] + str(1 - int(WIRE[k])) + WIRE[k + 1:]
        want = "USB_SYNC" if k < 8 else "USB_PID" if k < 16 else "USB_DATA" if k < 80 else "USB_CRC"
        assert sent(wrong) == [want], k


def test_a_missing_and_an_extra_bit():
    for k in range(8, len(WIRE)):
        assert sent(WIRE[:k] + WIRE[k + 1:]) != [], k
        for bit in "01":
            assert sent(WIRE[:k] + bit + WIRE[k:]) != [], k
    assert sent(WIRE + "1") == ["USB_LENGTH"] and sent(WIRE[:-1]) == ["USB_LENGTH"]
    assert sent(WIRE[1:]) == ["USB_SYNC"] and sent("00" + WIRE) == ["USB_SYNC"]


ONES = [0xFF, 0xFF]


def test_stuffed_bits():
    want = [{"data": {"pid": "data0", "bytes": ONES}}]
    plain = "00000001" + data(DATA0, ONES)
    assert sent(stuff(plain), want) == []
    assert sent(plain, want) == ["USB_STUFF"]
    seven = "".join(b + ("0" if plain[:k + 1].endswith("1111111") else "") for k, b in enumerate(plain))
    assert sent(seven, want) == ["USB_STUFF"]
    five, run = "", 0
    for b in plain:
        five += b
        run = run + 1 if b == "1" else 0
        if run == 5:
            five, run = five + "0", 0
    assert sent(five, want) == ["USB_DATA"]


def ends_in_six_ones():
    for a in range(65536):
        values = [a & 255, a >> 8]
        plain = "00000001" + data(DATA0, values)
        if stuff(plain).endswith("1111110") and not plain.endswith("1111110"):
            return values, stuff(plain)
    raise AssertionError


def test_the_stuffed_bit_right_before_the_end():
    values, wire = ends_in_six_ones()
    want = [{"data": {"pid": "data0", "bytes": values}}]
    assert sent(wire, want) == []
    assert sent(wire[:-1], want) == ["USB_STUFF"]


def test_the_last_one_of_sync_counts_for_stuffing():
    """No PID of ours begins with five ones, so only the counter could show it: SYNC and a wrong PID with 11111."""
    assert stuff("00000001" + "11111").endswith("1111110")


@pytest.mark.parametrize("edge", [0, 1, 7, 20, -5, -4])
@pytest.mark.parametrize("shift", [-1, 1])
def test_an_edge_one_cycle_off(edge, shift):
    wave = [list(p) for p in WAVE]
    first = 2 if edge >= 0 else 0
    moved = merged(wave)
    k = first + edge if edge >= 0 else len(moved) + edge
    moved[k][0] += shift
    moved[k + 1][0] -= shift
    assert codes([tuple(p) for p in moved]) in (["USB_BIT_TIME"], ["USB_EOP"])
    assert codes([tuple(p) for p in moved], tolerance_cycles=1) == []


def merged(wave):
    out = []
    for cycles, state in wave:
        if out and out[-1][1] == state:
            out[-1][0] += cycles
        else:
            out.append([cycles, state])
    return out


@pytest.mark.parametrize("bit", [39, 41])
def test_a_wrong_bit_time(bit):
    assert sent(WIRE, bit=bit, se0=2 * bit, last=bit) == ["USB_BIT_TIME"]
    assert codes([*GAP, *pieces(WIRE, bit=40), *GAP], bit_cycles=40, tolerance_cycles=9) == []


@pytest.mark.parametrize("how, code", [
    ({"se0": 40}, "USB_EOP"), ({"se0": 79}, "USB_EOP"), ({"se0": 81}, "USB_EOP"), ({"se0": 120}, "USB_EOP"), ({"last": 39}, "USB_EOP"), ({"last": 41}, "USB_EOP"),
    ({"last": 0}, "USB_EOP"), ({"se0": 0}, "USB_EOP")])
def test_the_end_of_a_packet(how, code):
    found = sent(WIRE, **how)
    assert found == [code] or (how == {"se0": 0} and found)


def test_what_comes_after_both_lines_were_low():
    body = pieces(WIRE)[:-1]
    assert codes([*GAP, *body, (40, "K"), *GAP]) == ["USB_EOP"]
    assert codes([*GAP, *body, (40, "J"), (40, "K"), *GAP]) == ["USB_EOP"]
    assert codes([*GAP, *body, (5000, "J")]) == ["USB_EOP"]


def test_undriven_levels():
    """The pads look right in each of these, because the bench or the other line gives the level. Only the driver tells."""
    for pin in (DP, DM):
        wave = levels(WAVE)
        wave[f"uio_oe[{pin}]"] = [0] * len(wave["rst_n"])
        assert codes(wave) == ["USB_HALF_DRIVEN"]
        wave = levels(WAVE)
        wave[f"uio_oe[{pin}]"][400] = 0
        assert codes(wave) == ["USB_HALF_DRIVEN"]
    gone = merged([list(p) for p in WAVE])
    gone[4][1] = "-"  # both lines are let go for one state in the middle
    assert codes([tuple(p) for p in gone]) in (["USB_EOP"], ["USB_SYNC"])


def test_one_line_a_cycle_later_than_the_other():
    wave = levels(WAVE)
    line = wave[f"uio_out[{DP}]"]
    k = next(n for n in range(3, len(line)) if line[n] != line[n - 1])
    line[k] = line[k - 1]
    assert codes(wave) != []


def test_both_lines_high():
    wave = levels(WAVE)
    wave[f"uio_out[{DP}]"][600] = wave[f"uio_out[{DM}]"][600] = 1
    assert "USB_SE1" in codes(wave) or codes(wave) == ["USB_BIT_TIME"]


def test_the_levels_exchanged():
    """Full speed has J and K the other way round."""
    other = [(n, {"J": "K", "K": "J"}.get(s, s)) for n, s in WAVE]
    assert codes(other) != []


def test_gap_and_number_of_packets():
    two = lambda gap: [*GAP, *pieces(WIRE), (gap, "-"), *pieces(WIRE, rest=20), *GAP]  # noqa: E731
    assert codes(two(20), ONE * 2) == [] and codes(two(19), ONE * 2) == ["USB_GAP"]
    assert codes(two(100)) == ["USB_EXTRA"] and codes(WAVE, ONE * 2) == ["USB_MISSING"]
    assert codes([*WAVE, (10, "J"), *GAP]) == ["USB_EXTRA"]
    assert codes(GAP) == ["USB_MISSING"]


def test_every_cut_trace_is_refused():
    wave = levels([*GAP, *pieces(WIRE)])
    n = len(wave["rst_n"])
    for end in [*range(10, n, 13), n - 1, n]:
        assert codes({p: line[:end] for p, line in wave.items()}), end
    assert codes([*GAP, *pieces(WIRE), (1, "-")]) == []


@pytest.mark.parametrize("tolerance", [0, 1, 2, 9])
def test_a_trace_that_ends_in_the_last_j_after_a_short_end(tolerance):
    """The end of the last J counts from the first edge of the packet, not from its own begin."""
    for se0 in range(75, 85):
        for last in range(38, 52):
            wave = [*GAP, *pieces(WIRE, se0=se0, last=last)]
            assert wave[-1] == (last, "J")
            found = codes(wave, tolerance_cycles=tolerance)
            assert found == (["USB_TRUNCATED"] if abs(se0 - 80) <= tolerance and se0 + last <= 120 + tolerance else ["USB_EOP"]), (se0, last)


def timed(wave, ppm):
    """The same levels with a recorded clock that is so many ppm too fast, in steps of 1 fs."""
    trace = PinTrace.from_levels(levels(wave))
    period = 1e15 / 60e6 / (1 + ppm / 1e6)
    return PinTrace(trace._levels, trace._unclean, [round(k * period) for k in range(trace.n_cycles)], 1e-15)


@pytest.mark.parametrize("ppm, clock, host", [
    (0, 60_000_000, True), (499, 60_000_000, True), (-499, 60_000_000, True), (501, 60_000_000, False), (-501, 60_000_000, False), (600, 60_000_000, False), (900, 60_000_000, False),
    (900, 60_030_000, False), (-900, 59_970_000, False), (-100, 60_030_000, True)])
def test_the_recorded_clock_of_a_host(ppm, clock, host):
    """The 500 ppm hold for the clock that ran, not only for the number in the config."""
    in_token = [*GAP, *pieces(on_wire(token(9, 0x15, 0xE))), *GAP]
    for wave, expect, good in ((in_token, {"token": {"pid": "in", "address": 0x15, "endpoint": 0xE}}, host), (WAVE, ONE[0], True)):
        check = {"id": "c", "protocol": "usb", "pins": {"dp": f"uio[{DP}]", "dm": f"uio[{DM}]"}, "config": {"clock_hz": clock, "bit_cycles": 40}, "expect": {"packets": [expect]}}
        scenario = {"name": "t", "checks": [check]}
        if good:
            assert judge(scenario, timed(wave, ppm)) == []
        else:
            with pytest.raises(TraceError, match="recorded clock"):
                judge(scenario, timed(wave, ppm))


def test_somebody_else_drives():
    wave = levels(WAVE)
    wave[f"peer_oe[{DM}]"][500] = 1
    assert codes(wave) == ["USB_BOTH_DRIVE"]


@pytest.mark.parametrize("packets, config", [
    ([], {}), ([{"handshake": "nyet"}], {}), ([{"data": {"pid": "data0", "bytes": [0] * 9}}], {}), ([{"data": {"pid": "ack", "bytes": []}}], {}),
    ([{"token": {"pid": "in", "address": 128, "endpoint": 0}}], {}), ([{"token": {"pid": "sof", "address": 1, "endpoint": 0}}], {}), ([{"raw": "01"}], {}),
    (ONE, {"bit_cycles": 42}), (ONE, {"bit_cycles": 39}), (ONE, {"tolerance_cycles": 10}), (ONE, {"speedup": 2})])
def test_what_cannot_be_judged(packets, config):
    with pytest.raises(ConfigError):
        codes(WAVE, packets, **config)


@pytest.mark.parametrize("clock, host, device", [
    (60_000_000, True, True), (60_030_000, True, True), (60_030_001, False, True), (59_970_000, True, True), (59_969_999, False, True),
    (60_840_000, False, True), (60_900_000, False, True), (60_900_001, False, False), (59_100_000, False, True), (59_099_999, False, False)])
def test_the_bit_rate_of_a_host_and_of_a_device(clock, host, device):
    """0.05 percent for a host, 1.5 percent for a low-speed device. A token shows that the design plays the host."""
    token_and_data = [*GAP, *pieces(on_wire(token(SETUP, 0, 0))), (40, "-"), *pieces(WIRE), *GAP]
    want = [{"token": {"pid": "setup", "address": 0, "endpoint": 0}}, *ONE]
    for wave, packets, good in ((token_and_data, want, host), (WAVE, ONE, device)):
        if good:
            assert codes(wave, packets, clock_hz=clock) == []
        else:
            with pytest.raises(ConfigError):
                codes(wave, packets, clock_hz=clock)


def test_needs_to_know_who_drives():
    for pin in ("uio_oe[4]", "uio_out[5]", "peer_oe[4]"):
        wave = levels(WAVE)
        del wave[pin]
        with pytest.raises(ConfigError):
            codes(wave)


def test_every_disturbance_is_found():
    """Sampled: 500 random ones, one cycle to two bit times long, on the levels and the enables of the design."""
    random.seed(22)
    good = levels(WAVE)
    begin, end = good["uio_oe[4]"].index(1), len(good["rst_n"]) - 200
    tried = 0
    while tried < 500:
        pin, length, level = random.choice(("uio_oe[4]", "uio_oe[5]", "uio_out[4]", "uio_out[5]")), random.choice((1, 2, 5, 40, 80)), random.randrange(2)
        at = random.randrange(begin, end - length)
        bad = {p: list(line) for p, line in good.items()}
        bad[pin][at:at + length] = [level] * length
        if bad == good:
            continue
        tried += 1
        assert codes(bad), (pin, at, length, level)
