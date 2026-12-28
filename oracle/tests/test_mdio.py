"""The MDIO checker on waveforms made without it: clean ones pass, each fault is found under its own code. And the device."""
import pytest

from oracle.check import ConfigError
from oracle.judge import judge
from oracle.mdio_device import MdioController
from oracle.tests.mdio_wave import MDC, PREAMBLE, bits, levels, other, read, rises, silent, write
from oracle.trace import PinTrace

OWN = 5
BMSR, BMCR = 0x786D, 0x1200
READ, WRITE = read(OWN, 1, BMSR), write(OWN, 0, BMCR)
OTHER = other(3, 1, 0x1234)
WAVE = READ + WRITE + OTHER + "...."
SEQUENCE = [{"read": {"phy": OWN, "reg": 1, "data": BMSR}}, {"write": {"phy": OWN, "reg": 0, "data": BMCR}},
            {"read": {"phy": 3, "reg": 1, "data": 0x1234}}, {"idle": 4}]
ONE_READ = [SEQUENCE[0], {"idle": 4}]
SMALL = READ + "...."


def codes(wave, sequence=SEQUENCE, **config):
    if isinstance(wave, str):
        wave = levels(wave)
    check = {"id": "c", "protocol": "mdio", "pins": {"mdc": MDC, "mdio": "uio[6]"},
             "config": {"clock_hz": 60_000_000, "phy_address": OWN, **config}, "expect": {"sequence": sequence}}
    return [f["code"] for f in judge({"name": "t", "checks": [check]}, PinTrace.from_levels(wave))]


def test_the_example_of_the_sheet():
    assert READ[32:46] == "01100010100001"
    assert "".join("0" if c == "a" else "1" for c in READ[47:]) == "0" + "0111100001101101"
    assert WRITE[32:] == "01" "01" "00101" "00000" "10" "0001001000000000"


def test_clean():
    assert codes(WAVE) == []


@pytest.mark.parametrize("low, high", [(10, 14), (14, 10), (12, 12), (50, 10), (10, 300), (400, 400)])
def test_both_ends_of_the_clock(low, high):
    assert codes(levels(WAVE, low, high)) == []


@pytest.mark.parametrize("delay", [0, 1, 11, 17, 18])
def test_both_ends_of_the_output_delay(delay):
    for period in ((10, 14), (30, 30)):
        assert codes(levels(WAVE, *period, delay=delay)) == []


@pytest.mark.parametrize("setup, hold", [(1, 1), (1, None), (None, 1), (2, 2)])
def test_both_ends_of_setup_and_hold(setup, hold):
    assert codes(levels(WAVE, 10, 14, setup=setup, hold=hold)) == []
    for phy_delay in (1, 18):
        assert codes(levels(WAVE, setup=setup, hold=hold, phy_delay=phy_delay)) == []


def test_mdc_may_stop_anywhere():
    for clock in (0, 20, 40, 46, 47, 55, 63, 64, 80, 110):
        assert codes(levels(WAVE, longer={clock: 20_000})) == [], clock


def test_a_long_preamble_and_junk_before_a_frame():
    junk = "0000" + "1" * 32 + "00" + PREAMBLE  # ST 00 is not clause 22
    sequence = [{"bits": junk[:-32]}, SEQUENCE[0], {"idle": 4}]
    assert codes(junk[:-32] + SMALL, sequence) == []
    long = [{"read": {"phy": OWN, "reg": 1, "data": BMSR, "preamble": 100}}, {"idle": 4}]
    assert codes(read(OWN, 1, BMSR, "1" * 100) + "....", long) == []


def test_nobody_answers():
    sequence = [{"read": {"phy": 9, "reg": 2, "data": None}}, {"read": {"phy": OWN, "reg": 2, "data": None}}]
    assert codes(silent(9, 2) + silent(OWN, 2), sequence) == []


def test_a_short_preamble_is_ignored():
    short = write(OWN, 0, 0, "1" * 32) + silent(OWN, 1, "1" * 31)
    sequence = [{"write": {"phy": OWN, "reg": 0, "data": 0}},
                {"read": {"phy": OWN, "reg": 1, "data": None, "preamble": 31}}]
    assert codes(short, sequence) == []
    answered = write(OWN, 0, 0) + read(OWN, 1, BMSR, "1" * 31)
    assert codes(answered, sequence) == ["MDIO_DRIVE"]


# -- faults -------------------------------------------------------------------

EDGE = rises(len(WAVE))
TA1 = 46  # clock of the first turnaround bit of the first frame
LINES = ("uio[6]", "uio_oe[6]", "uio_out[6]", "peer_oe[6]")


def edited(change, wave=SMALL, **how):
    lines = {pin: list(line) for pin, line in levels(wave, **how).items()}
    change(lines)
    return lines


def design(begin, end, level):
    """The design drives `level` (None: not at all) in the cycles [begin, end); the line follows."""
    def change(lines):
        for n in range(begin, end):
            lines["uio_oe[6]"][n] = int(level is not None)
            lines["uio_out[6]"][n] = level or 0
            lines["uio[6]"][n] = 1 if level is None else level
    return change


def small(change, **how):
    return codes(edited(change, **how), ONE_READ)


def test_one_cycle_too_late():
    assert codes(levels(SMALL, delay=18), ONE_READ) == []
    assert codes(levels(SMALL, delay=19), ONE_READ) == ["MDIO_DELAY"]


def test_one_data_bit_one_cycle_too_late_or_before_the_edge():
    k = TA1 + 3  # the second data bit: BMSR starts 0111, so D14 changes the line
    at = EDGE[k - 1]
    assert small(design(at + 12, at + 19, 0)) == ["MDIO_DELAY"]
    assert small(design(at - 1, at + 12, 1)) == ["MDIO_DATA"]


def test_the_release_one_cycle_too_late():
    last = EDGE[len(READ) - 1]
    assert small(design(last + 12, last + 18, 1)) == []
    assert small(design(last + 12, last + 19, 1)) == ["MDIO_DELAY"]


def test_the_release_before_the_last_edge():
    last = EDGE[len(READ) - 1]
    assert small(design(last - 1, last + 12, None)) == ["MDIO_DRIVE"]


def test_the_release_is_forgotten():
    last = EDGE[len(READ) - 1]

    def change(lines):
        design(last + 12, len(lines["rst_n"]), 1)(lines)
        lines["peer_oe[6]"][last + 12:] = [0] * (len(lines["rst_n"]) - last - 12)
    assert small(change) == ["MDIO_DRIVE"]


@pytest.mark.parametrize("wave, code", [
    (READ[:TA1] + "a" + READ[TA1 + 1:], "MDIO_DRIVE"),  # drives in the first turnaround bit
    (READ[:TA1 + 1] + "b" + READ[TA1 + 2:], "MDIO_TA"),  # second turnaround bit is 1
    (READ[:TA1 + 1] + "." + READ[TA1 + 2:], "MDIO_DRIVE"),  # no second turnaround bit
    (read(OWN, 1, BMSR ^ 1), "MDIO_DATA"),  # D0 wrong
    (read(OWN, 1, BMSR ^ 0x8000), "MDIO_DATA"),  # D15 wrong
    (read(OWN, 1, int(bits(BMSR, 16)[::-1], 2)), "MDIO_DATA"),  # least significant bit first
    (READ.replace("b", "."), "MDIO_DRIVE"),  # open drain: a 1 is not driven
    (silent(OWN, 1), "MDIO_DRIVE"),  # does not answer
])
def test_wrong_reads(wave, code):
    assert codes(wave + "....", ONE_READ) == [code]


def test_a_right_bit_that_turns_wrong_again_before_the_next_edge():
    at = EDGE[TA1 + 2]  # D15 is taken here; D14 is 1 and comes 12 cycles later
    assert small(design(at + 16, EDGE[TA1 + 3] + 12, 0)) == ["MDIO_DATA"]


def test_the_trace_may_end_with_the_frame():
    assert codes(READ, ONE_READ[:1]) == []
    last = EDGE[len(READ) - 1]

    def held(lines):
        design(last + 12, len(lines["rst_n"]), 1)(lines)
    assert codes(edited(held, READ), ONE_READ[:1]) == ["MDIO_DRIVE"]
    short = {pin: line[:last + 10] for pin, line in levels(READ).items()}
    assert codes(short, ONE_READ[:1]) == ["MDIO_TRUNCATED"]


def test_the_controller_keeps_the_line_in_a_read_that_nobody_answers():
    sequence = [{"read": {"phy": 9, "reg": 1, "data": None}}, {"idle": 4}]
    wave = silent(9, 1) + "...."
    assert codes(wave[:TA1] + "1" + wave[TA1 + 1:], sequence) == ["MDIO_TURNAROUND"]


def test_one_clock_missing_or_too_many():
    assert codes(SMALL, [*ONE_READ, {"idle": 1}]) == ["MDIO_MISSING_CLOCK"]
    assert codes(SMALL + ".", ONE_READ) == ["MDIO_EXTRA_CLOCK"]


def test_the_design_answers_for_another_phy():
    sequence = [{"read": {"phy": 3, "reg": 1, "data": None}}, {"idle": 4}]
    assert codes(silent(3, 1) + "....", sequence) == []
    assert codes(read(3, 1, BMSR) + "....", sequence) == ["MDIO_DRIVE"]


def test_the_design_drives_in_a_write():
    at = EDGE[46]  # the turnaround of a write
    lines = edited(design(at + 12, at + 36, 0), WRITE + "....")
    lines["peer_oe[6]"][at + 12:at + 36] = [0] * 24
    assert codes(lines, [SEQUENCE[1], {"idle": 4}]) == ["MDIO_DRIVE"]


def test_both_drive():
    def change(lines):
        lines["peer_oe[6]"][EDGE[TA1 + 4] + 3] = 1
    assert small(change) == ["MDIO_BOTH_DRIVE"]


def test_a_spike_of_the_design():
    at = EDGE[TA1 + 5] + 20

    def change(lines):
        level = lines["uio_out[6]"][at]
        lines["uio_out[6]"][at] = lines["uio[6]"][at] = 1 - level
    assert small(change) == ["MDIO_DATA"]


def test_the_design_drives_before_the_first_clock():
    def change(lines):
        design(20, 30, 1)(lines)
        lines["peer_oe[6]"][20:30] = [0] * 10
    assert small(change) == ["MDIO_DRIVE"]


def test_a_wrong_bit_of_the_controller():
    wave = write(OWN, 0, BMCR ^ 4) + "...."
    assert codes(wave, [SEQUENCE[1], {"idle": 4}]) == ["MDIO_BIT"]


def test_setup_one_cycle_short():
    assert codes(levels(SMALL, setup=1), ONE_READ) == []
    assert codes(levels(SMALL, setup=0), ONE_READ) == ["MDIO_SETUP"]


def test_hold_one_cycle_short():
    assert codes(levels(SMALL, hold=1), ONE_READ) == []
    assert codes(levels(SMALL, hold=0), ONE_READ) == ["MDIO_HOLD"]


@pytest.mark.parametrize("low, high", [(15, 9), (9, 15), (13, 10), (10, 13)])
def test_the_clock_one_cycle_short(low, high):
    """High 9, low 9, or a period of 23."""
    assert codes(levels(SMALL, low, high), ONE_READ) == ["MDIO_CLOCK"]
    assert codes(levels(SMALL, low, high), ONE_READ, judge_controller=False) == []


def test_the_controller_keeps_the_line_in_the_turnaround():
    def change(lines):
        for n in range(EDGE[TA1 - 1] + 12, EDGE[TA1] + 1):
            lines["peer_oe[6]"][n] = 1
            lines["uio[6]"][n] = 1
    assert small(change) == ["MDIO_TURNAROUND"]


def test_the_design_drives_mdc():
    wave = levels(SMALL)
    wave["uio[2]"] = wave.pop(MDC)
    wave["uio_oe[2]"] = [0] * len(wave["rst_n"])
    wave["uio_oe[2]"][100] = 1
    check = {"id": "c", "protocol": "mdio", "pins": {"mdc": "uio[2]", "mdio": "uio[6]"},
             "config": {"clock_hz": 60_000_000, "phy_address": OWN}, "expect": {"sequence": ONE_READ}}
    found = judge({"name": "t", "checks": [check]}, PinTrace.from_levels(wave))
    assert [f["code"] for f in found] == ["MDIO_MDC_DRIVEN"]


def test_a_trace_that_ends_before_the_release():
    end = EDGE[len(READ) - 1] + 10
    wave = {pin: line[:end] for pin, line in levels(READ, tail=60).items()}
    assert codes(wave, [SEQUENCE[0]]) == ["MDIO_TRUNCATED"]


def test_the_finding_names_cycle_and_reason():
    check = {"id": "c", "protocol": "mdio", "pins": {"mdc": MDC, "mdio": "uio[6]"},
             "config": {"clock_hz": 60_000_000, "phy_address": OWN}, "expect": {"sequence": ONE_READ}}
    found, = judge({"name": "t", "checks": [check]}, PinTrace.from_levels(levels(SMALL, delay=19)))
    assert found["cycle"] == EDGE[TA1] + 19
    assert "300 ns" in found["message"] and "TA0" in found["message"]


@pytest.mark.parametrize("sequence, config", [
    ([], {}), ([{"idle": 0}], {}), ([{"bits": "012"}], {}), ([{"poll": 1}], {}), ([{"read": {"phy": 32, "reg": 0, "data": 0}}], {}),
    ([{"write": {"phy": 1, "reg": 0, "data": None}}], {}), ([{"read": {"phy": OWN, "reg": 0, "data": 1, "preamble": 31}}], {}),
    ([{"bits": "1111"}, {"read": {"phy": 1, "reg": 0, "data": None, "preamble": 30}}], {}),  # 34 ones: not specified
    (ONE_READ, {"phy_address": 32}), (ONE_READ, {"speedup": 2})])
def test_what_cannot_be_judged(sequence, config):
    with pytest.raises(ConfigError):
        codes(SMALL, sequence, **config)


def test_needs_the_output_enables():
    for pin in ("uio_oe[6]", "peer_oe[6]", "uio_out[6]"):
        wave = levels(SMALL)
        del wave[pin]
        with pytest.raises(ConfigError):
            codes(wave, ONE_READ)


# -- the findings of the review ------------------------------------------------

def driven_by_the_controller(begin, end, sequence):
    """An unanswered read in which the controller drives 1 in [begin, end); the line is at 1 anyway."""
    wave = levels(silent(9, 1) + "....")
    wave["peer_oe[6]"][begin:end] = [1] * (end - begin)
    return codes(wave, sequence)


@pytest.mark.parametrize("first, last", [(TA1, TA1 + 1), (TA1 + 4, TA1 + 5), (TA1 + 17, TA1 + 17)])
def test_the_controller_drives_again_in_a_read_that_nobody_answers(first, last):
    sequence = [{"read": {"phy": 9, "reg": 1, "data": None}}, {"idle": 4}]
    edge = rises(len(WAVE))
    assert driven_by_the_controller(0, 0, sequence) == []
    assert driven_by_the_controller(edge[first - 1] + 20, edge[last] - 2, sequence) == ["MDIO_TURNAROUND"]


def test_the_controller_drives_again_in_the_turnaround_and_lets_go_at_the_edge():
    sequence = [{"read": {"phy": 9, "reg": 1, "data": None}}, {"idle": 4}]
    edge = rises(len(WAVE))
    assert driven_by_the_controller(edge[TA1 - 1] + 20, edge[TA1], sequence) == ["MDIO_TURNAROUND"]


@pytest.mark.parametrize("data", [0x1234, 0x0000, 0xFFFF, 0xAAAA])
def test_another_phy_may_drive_0_ns_after_the_edge(data):
    sequence = [{"read": {"phy": 3, "reg": 1, "data": data}}, SEQUENCE[1]]
    wave = other(3, 1, data) + write(OWN, 0, BMCR)  # no idle clocks: this generator lets go early there
    for delay in (0, 1, 18):
        assert codes(levels(wave, phy_delay=delay), sequence) == [], delay
    wrong = [{"read": {"phy": 3, "reg": 1, "data": data ^ 1}}, SEQUENCE[1]]
    assert codes(levels(wave, phy_delay=0), wrong) == ["MDIO_BIT"]


# -- the device ---------------------------------------------------------------

def played(config, answers=None, delay=12, extra=200):
    """Run the controller beside a small PHY written here: it is told which clocks to drive, as `answers` {clock: level}."""
    answers = answers or {}
    device = MdioController({"dut_phy": OWN, **config})
    n = device.end() + extra
    wave = {pin: [] for pin in ("rst_n", MDC, *LINES)}
    now, mdc, peer, own, clocks, plan, before = [device.rest()[k] for k in ("mdio",)], 0, None, None, 0, {}, 0
    for cycle in range(-3, n):
        if mdc and not before:
            clocks += 1
            plan[cycle + delay] = answers.get(clocks)
        if cycle >= 0:
            own = plan.get(cycle, own)
        line = own if own is not None else peer if peer is not None else 1
        for pin, level in (("rst_n", int(cycle >= 0)), (MDC, mdc), ("uio[6]", line), ("uio_oe[6]", int(own is not None)),
                           ("uio_out[6]", own or 0), ("peer_oe[6]", int(peer is not None))):
            wave[pin].append(level)
        before = mdc
        if cycle >= 0:
            wanted = device.step({})
            mdc, peer = wanted["mdc"], wanted["mdio"]
    return wave


def answer(first, data):
    """The clocks of the PHY for a read whose first preamble bit is clock number `first`: TA0 and 16 data bits."""
    return {first + TA1 + 1 + k: int(b) for k, b in enumerate("0" + bits(data, 16))}


PLAYED = {"sequence": [*SEQUENCE]}


@pytest.mark.parametrize("config", [
    {}, {"low_cycles": 10, "high_cycles": 14}, {"low_cycles": 14, "high_cycles": 10}, {"hold_cycles": 1},
    {"setup_cycles": 1, "hold_cycles": 1}, {"setup_cycles": 1}, {"phy_delay_cycles": 1}, {"phy_delay_cycles": 18},
    {"low_cycles": 30, "high_cycles": 30}])
def test_the_device_at_its_legal_ends(config):
    for delay in (0, 18):
        wave = played({**PLAYED, **config}, answer(0, BMSR), delay)
        assert codes(wave) == [], delay


def test_the_device_pauses_and_glitches():
    sequence = [{"read": {"phy": OWN, "reg": 1, "data": BMSR, "pauses": [[20, 5000], [55, 3000]]}}, {"idle": 4}]
    glitches = [[5, 3, 2], [38, 5, 4]]
    wave = played({"sequence": sequence, "glitches": glitches}, answer(0, BMSR))
    plain = [{"read": {"phy": OWN, "reg": 1, "data": BMSR}}, {"idle": 4}]
    assert codes(wave, plain) == []
    assert "0" in "".join(str(v) for v in wave["uio[6]"][100:100 + 24 * 8])


@pytest.mark.parametrize("config, code", [
    ({"low_cycles": 9, "high_cycles": 15}, "MDIO_CLOCK"), ({"low_cycles": 15, "high_cycles": 9}, "MDIO_CLOCK"),
    ({"hold_cycles": 0}, "MDIO_HOLD"), ({"setup_cycles": 0}, "MDIO_SETUP")])
def test_the_faults_of_the_device(config, code):
    assert codes(played({"sequence": ONE_READ, **config}, answer(0, BMSR)), ONE_READ) == [code]


def test_the_device_sends_what_the_scenario_says():
    short = [{"read": {"phy": OWN, "reg": 1, "data": None, "preamble": 31}}]
    assert codes(played({"sequence": short}), short) == []
    wrong = [{"write": {"phy": OWN, "reg": 0, "data": BMCR ^ 1}}]
    assert codes(played({"sequence": wrong}), [SEQUENCE[1]]) == ["MDIO_BIT"]


@pytest.mark.parametrize("config", [
    {"sequence": []}, {"sequence": [{"read": {"phy": 1, "reg": 0}}]}, {"sequence": [{"bits": "2"}]},
    {"sequence": ONE_READ, "low_cycles": 0}, {"sequence": ONE_READ, "hold_cycles": 24},
    {"sequence": ONE_READ, "glitches": [[5, 20, 10]]}, {"sequence": ONE_READ, "glitches": [[50, 3, 1]]},
    {"sequence": ONE_READ, "phy_delay_cycles": 0}])
def test_the_device_refuses(config):
    with pytest.raises(ConfigError):
        MdioController({"dut_phy": OWN, **config})
