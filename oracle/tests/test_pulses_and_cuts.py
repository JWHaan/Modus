"""Pulses and cuts on clean waves. A judge must refuse each one that its sheet does not allow.

Each judge gets a clean wave from the helpers beside its tests, which the judge accepts. From it two kinds of damage
are made, one at a time:

- A pulse: one output of the design is inverted for one cycle, or for a quarter bit. It is placed at three cycles of
  each chosen bit (after its first cycle, in the middle, and at the last cycle that fits), and only where the wave
  stays level around it, so the pulse adds two changes instead of moving one. The bits are the first, the middle and
  the last of each frame. Only cycles where the design drives the pin are used: a pin that the design shares with a
  peer is taken from its output enable. NEC has no output of the design, so it gets no pulses.
- A cut: the trace ends after n cycles. Every n inside the last frame is refused, up to the last cycle that the sheet
  needs of the design. When there are more than CUTS such n, they are spread evenly and both ends are kept. Where the
  sheet says that a shorter trace is legal, `after` is the shortest such trace, and it must be accepted.

A judge that cannot judge (exit code 2) counts as a refusal. Only an accepted damaged trace is a miss.

Only the entries of ALLOWED may be accepted. Each one names the sheet sentence that allows it. An entry that no mutant
uses fails the test, so the list cannot grow stale.
"""
from __future__ import annotations

import functools
from dataclasses import dataclass

import pytest

from oracle.judge import judge
from oracle.tests import can_wave, dali_wave, mdio_wave, mil1553_wave, nec_wave, onewire_wave, swd_wave
from oracle.tests import test_can, test_dali, test_i2c, test_mdio, test_mil1553, test_spi, test_swd
from oracle.trace import OracleError, PinTrace
from oracle.wavegen import IDLE_CYCLES, RESET_CYCLES, i2c, spi, uart

CUTS = 60  # cuts per judge, see the module docstring
CLOCK_HZ = 60_000_000


@dataclass(frozen=True)
class Case:
    name: str
    scenario: dict
    levels: dict  # the clean wave, every pin the judge reads
    drive: dict  # pin -> one 0 or 1 per cycle: 1 where the design drives the pin
    bits: tuple  # (begin, end) windows where pulses are placed
    frame: int  # first cycle of the last frame
    last: int  # last cycle that the sheet needs of the design: a cut that drops it must be refused
    legal: object = None  # (pin, cycle) -> bool: cycles where a change is no protocol error (I2C, SPI)
    after: int | None = None  # the shortest trace that the sheet allows, when the sheet says so


@dataclass(frozen=True)
class Allowed:
    case: str
    what: str  # the pin that the pulse is on, or "cut"
    first: int  # cycle range; a pulse must lie inside it, a cut must end inside it
    last: int
    reason: str
    source: str


ALLOWED: list[Allowed] = []  # empty: no accepted damage was legal by its sheet (see work/REPORT.md)


def scenario(check_id: str, protocol: str, pins: dict, config: dict, expect: dict) -> dict:
    return {"name": "t", "checks": [{"id": check_id, "protocol": protocol, "pins": pins, "config": config,
                                     "expect": expect}]}


def ones(n: int) -> list[int]:
    return [1] * n


def windows(begin: int, end: int, length: int) -> list[tuple[int, int]]:
    return [(begin + k * length, begin + (k + 1) * length) for k in range((end - begin) // length)]


def picks(per_frame: list[list[tuple[int, int]]]) -> tuple:
    """The first, the middle and the last window of each frame."""
    out = []
    for bits in per_frame:
        out += [bits[k] for k in sorted({0, len(bits) // 2, len(bits) - 1})]
    return tuple(out)


def change(wave: list[int], at: int, width: int) -> list[int]:
    return wave[:at] + [1 - v for v in wave[at:at + width]] + wave[at + width:]


def falls(wave: list[int]) -> list[int]:
    return [n for n in range(1, len(wave)) if wave[n - 1] == 1 and wave[n] == 0]


def rises(wave: list[int]) -> list[int]:
    return [n for n in range(1, len(wave)) if wave[n - 1] == 0 and wave[n] == 1]


# ------------------------------------------------------------------ the clean waves

def uart_case(name: str, data: list[int], config: dict) -> Case:
    pin = "uo_out[4]"
    levels = uart(pin, data, **config)
    bit = config["cycles_per_bit"]
    frame = int(bit * (1 + config.get("data_bits", 8) + (config.get("parity", "none") != "none")
                       + config.get("stop_bits", 1)))
    frames = [(RESET_CYCLES + IDLE_CYCLES + k * frame, RESET_CYCLES + IDLE_CYCLES + (k + 1) * frame)
              for k in range(len(data))]
    # The start bit, the middle bit and the stop bit of each frame.
    bits = [(b + k * bit, b + (k + 1) * bit) for b, e in frames for k in (0, frame // bit // 2, frame // bit - 1)]
    scen = scenario("tx", "uart", {"data": pin}, config, {"bytes": data})  # the trace must hold the last stop bit whole
    return Case(name, scen, levels, {pin: ones(len(levels[pin]))}, tuple(bits), frames[-1][0], frames[-1][1] - 1)


def spi_case(mode: int) -> Case:
    pins = test_spi.PINS
    half = 2
    levels = spi(pins, test_spi.FRAMES, mode=mode, half_period=half)
    cs, sck, mosi = levels[pins["cs"]], levels[pins["sck"]], levels[pins["mosi"]]
    fall, rise = falls(cs), rises(cs)
    per_frame = [windows(f, r, 2 * half) for f, r in zip(fall, rise)]
    config = {"mode": mode, "half_period_cycles": half, "bits": 8}
    # MOSI is the design's only while CS is low: the README does not check it while CS is high.
    drive = {pins["cs"]: ones(len(cs)), pins["sck"]: ones(len(sck)), pins["mosi"]: [1 - v for v in cs]}
    return Case(f"spi mode {mode}", scenario("bus", "spi", pins, config, {"frames": test_spi.FRAMES}), levels,
                drive, picks(per_frame), fall[-1], rise[-1])  # the last CS rise ends the frame


def i2c_case() -> Case:
    pins = test_i2c.PINS
    levels = i2c(2, 3, test_i2c.ALL, test_i2c.FAST)
    scl, sda = levels["uio[2]"], levels["uio[3]"]
    starts = [n for n in range(1, len(sda)) if sda[n - 1] == 1 and sda[n] == 0 and scl[n] == 1]
    stops = [n for n in range(1, len(sda)) if sda[n - 1] == 0 and sda[n] == 1 and scl[n] == 1]
    bounds = sorted(starts + stops)
    frames = [(s, next(b for b in bounds if b > s)) for s in starts]
    per_frame = []
    for b, e in frames:
        edges = [r for r in rises(scl) if b <= r < e]
        per_frame.append([(r, nxt) for r, nxt in zip([b] + edges, edges + [e])])
    # SDA may change while SCL is low, outside the setup time, which the spec allows. Pulses go where SCL is high
    # or within tSU;DAT before a rising SCL.
    setup = {c for r in rises(scl) for c in range(r - test_i2c.FAST.setup_data, r)}
    config = {"clock_hz": CLOCK_HZ, "speed": "fast"}
    return Case("i2c three transfers, fast", scenario("bus", "i2c", pins, config, {"transactions": test_i2c.ALL}),
                levels, {"uio[2]": levels["uio_oe[2]"], "uio[3]": levels["uio_oe[3]"]}, picks(per_frame), frames[-1][0],
                stops[-1], lambda pin, c: pin != "uio[3]" or scl[c] == 1 or c in setup)  # the last STOP ends it


def onewire_case() -> Case:
    wave = onewire_wave.steps([{"presence": True, "ops": [("w", [0x33])]}])
    levels = onewire_wave.levels(wave)
    pin = f"uio[{onewire_wave.PIN}]"
    host = levels[f"uio_oe[{onewire_wave.PIN}]"]
    start = 3 + onewire_wave.NOMINAL["idle"]  # the reset pulse of the host begins
    end = len(host) - onewire_wave.NOMINAL["tail"]
    slots = _runs(host, start, end)
    config = {"clock_hz": CLOCK_HZ}
    expect = {"transactions": [{"presence": True, "ops": [{"write": [0x33]}]}]}
    # The last slot is over 60 us after it began (tSLOT, the minimum); the trace need not show the rest of it.
    last_slot = slots[-1][0] + 60 * onewire_wave.US - 1
    return Case("1-wire, one write", scenario("c", "onewire", {"dq": pin}, config, expect), levels,
                {pin: host}, picks([slots]), start, last_slot)


def _runs(wave: list[int], begin: int, end: int) -> list[tuple[int, int]]:
    out, at = [], None
    for c in range(begin, end + 1):
        if c < end and wave[c]:
            at = c if at is None else at
        elif at is not None:
            out.append((at, c))
            at = None
    return out


def swd_case() -> Case:
    pins = {"swclk": f"uio[{swd_wave.CLK}]", "swdio": f"uio[{swd_wave.DIO}]"}
    clocks = test_swd.WAVE
    levels = swd_wave.levels(clocks, 10, 1)
    half = 10

    def at(k: int) -> int:  # first cycle of clock k
        return 3 + 40 + 2 * half * k

    # CONNECT (52 clocks), the read with its zeros (46 + 8), the write (46) and its two zeros.
    parts = [0, 52, 52 + 46 + 8, len(clocks)]
    per_frame = [windows(at(parts[k]), at(parts[k + 1]), 2 * half) for k in range(3)]
    drive = {pins["swclk"]: levels[f"uio_oe[{swd_wave.CLK}]"], pins["swdio"]: levels[f"uio_oe[{swd_wave.DIO}]"]}
    config = {"clock_hz": CLOCK_HZ, "half_period_cycles": half}
    return Case("swd connect, read and write", scenario("c", "swd", pins, config, {"sequence": test_swd.EXPECT}),
                levels, drive, picks(per_frame), at(parts[2]), at(len(clocks)) - 1)


def dali_case() -> Case:
    levels = dali_wave.levels(test_dali.bus())
    tx = "uo_out[6]"
    # Frames of 34 half bits (17 bits of 2 Te each); the second one is the off frame, answered by nobody.
    second = 3 + 300 + 34 * 500 + 9000 + 18 * 500 + 17000
    frames = [(3 + 300, 3 + 300 + 34 * 500), (second, second + 34 * 500)]
    per_frame = [windows(b, e, 2 * dali_wave.TE) for b, e in frames]
    # No answer: the line must stay high until 10.5 ms after the forward frame (dali.md, "No answer"), at speed 50.
    silence = 10500 * CLOCK_HZ // (dali_wave.SPEEDUP * 1_000_000)
    config = {"clock_hz": CLOCK_HZ, "speedup": dali_wave.SPEEDUP}
    return Case("dali query and off", scenario("c", "dali", {"tx": tx, "rx": "ui_in[7]"}, config,
                                                {"frames": test_dali.EXPECT}),
                levels, {tx: ones(len(levels[tx]))}, picks(per_frame), second, frames[1][1] + silence - 1)


def nec_case() -> Case:
    data = [0x59, 0xA6, 0x16, 0xE9]
    shape = nec_wave.scaled(nec_wave.units(data))
    frame = 1000 + 3  # the first cycle of the frame, after the reset cycles
    end = frame + sum(shape)
    levels = nec_wave.line([(1000, shape)], 1000 + sum(shape) + 5000)
    # The judge takes the frame to be over once the dark is longer than the longest space of a 1, which the sheet
    # gives as 1903.5 us at a receiver, divided by the speedup.
    longest = int(1903.5 * CLOCK_HZ / (nec_wave.SPEEDUP * 1_000_000))
    config = {"clock_hz": CLOCK_HZ, "side": "peer", "speedup": nec_wave.SPEEDUP}
    check = scenario("c", "nec", {"ir": "ui_in[2]"}, config, {"signals": [data]})
    # A receiver: nothing of the design to pulse. The frame is over once the dark lasts longer than the longest space
    # of a 1, so a trace that shows more dark is legal (nec.md, "space of a 1", receiver column).
    return Case("nec one frame", check, levels, {}, (), frame, end + longest, after=end + longest + 1)


def mdio_case() -> Case:
    clocks = test_mdio.WAVE
    levels = mdio_wave.levels(clocks)
    pins = {"mdc": mdio_wave.MDC, "mdio": f"uio[{mdio_wave.MDIO}]"}
    config = {"clock_hz": CLOCK_HZ, "phy_address": test_mdio.OWN}
    edge = mdio_wave.rises(len(clocks))  # the rising edge that ends each clock period
    start = [edge[k] - 24 for k in range(len(clocks))]  # the period of clock k
    # READ (64 clocks), WRITE (64), the read of another PHY (64) and four idle clocks. The PHY drives from the second
    # turnaround bit (clock 47) to D0 (clock 63) of its own read.
    frames = [(start[47], start[63] + 24), (start[64], start[127]), (start[128], start[-1])]
    per_frame = [windows(b, e, 24) for b, e in frames]
    oe = levels[f"uio_oe[{mdio_wave.MDIO}]"]
    return Case("mdio read, write and another phy", scenario("c", "mdio", pins, config,
                                                              {"sequence": test_mdio.SEQUENCE}),
                levels, {pins["mdio"]: oe}, picks(per_frame), start[128], edge[-1])


def mil1553_case() -> Case:
    levels = test_mil1553.scene()
    pins = test_mil1553.PINS
    txp, txn = mil1553_wave.TXP, mil1553_wave.TXN
    active = [c for c in range(len(levels[txp])) if levels[txp][c] or levels[txn][c]]
    answers = []
    for c in active:
        if answers and c - answers[-1][1] <= 200:
            answers[-1][1] = c + 1
        else:
            answers.append([c, c + 1])
    per_frame = [windows(b, e, 2 * mil1553_wave.HALF) for b, e in answers]
    config = {"clock_hz": CLOCK_HZ}
    expect = {"replies": test_mil1553.REPLIES}
    return Case("mil-std-1553 two messages, two answers", scenario("c", "mil1553", pins, config, expect), levels,
                {txp: ones(len(levels[txp])), txn: ones(len(levels[txn]))}, picks(per_frame), answers[-1][0],
                answers[-1][1] - 1)


def can_case(sends: bool) -> Case:
    bus = can_wave.Bus()
    if sends:
        bus.send(test_can.AT, test_can.ID, test_can.DATA)
        frame = [test_can.sent()]
    else:
        bus.receive(test_can.AT, test_can.ID, test_can.DATA)
        frame = [test_can.received()]
    levels = bus.levels(tail=120)
    sof = can_wave.RESET + test_can.AT
    count = len(can_wave.whole(test_can.ID, test_can.DATA))
    bit = 120
    # SOF, the first and the middle bit, the CRC delimiter, the ACK slot and delimiter, the first and the last of EOF.
    picked = [0, 1, count // 2, count - 10, count - 9, count - 8, count - 7, count - 1]
    bits = tuple((sof + i * bit, sof + (i + 1) * bit) for i in picked)
    if sends:
        last = sof + count * bit - 1  # the last bit of EOF
    else:
        # The receiver's ACK may release up to 400 ns (24 cycles) after the slot ends (can.md, Tack).
        last = sof + (count - 8) * bit + 24
    name = "can send" if sends else "can receive"
    config = {"clock_hz": CLOCK_HZ, "bit_cycles": bit}
    check = scenario("c", "can", {"tx": can_wave.TX, "rx": can_wave.RX}, config, {"frames": frame})
    return Case(name, check, levels, {can_wave.TX: ones(len(levels[can_wave.TX]))}, bits, sof, last,
                after=last + 1)


CASES: list[Case] = [
    uart_case("uart 8N1 at 8 cycles", [0x41, 0x5A], {"cycles_per_bit": 8}),
    uart_case("uart 7E2 at 6 cycles, msb first", [0x2B, 0x7F],
              {"cycles_per_bit": 6, "data_bits": 7, "parity": "even", "stop_bits": 2, "lsb_first": False}),
    *[spi_case(mode) for mode in range(4)],
    i2c_case(),
    onewire_case(),
    swd_case(),
    dali_case(),
    nec_case(),
    mdio_case(),
    mil1553_case(),
    can_case(True),
    can_case(False),
]
CASE_BY_NAME = {c.name: c for c in CASES}
NAMES = [c.name for c in CASES]


# ------------------------------------------------------------------ the damage

def cut(levels: dict, n: int) -> dict:
    return {pin: wave[:n] for pin, wave in levels.items()}


def refused(case: Case, levels: dict) -> bool:
    """True when the judge finds something, or cannot judge at all. Only acceptance is a miss."""
    try:
        return bool(judge(case.scenario, PinTrace.from_levels(levels)))
    except OracleError:
        return True


def damaged(case: Case, pin: str, width: int, at: int) -> dict:
    """The clean wave with one design output inverted. A bidirectional pin has its output register too, and the pad
    follows that register while the design drives the pin, so both change."""
    levels = {**case.levels, pin: change(list(case.levels[pin]), at, width)}
    out = f"uio_out{pin[3:]}"
    if pin.startswith("uio[") and out in case.levels:
        levels[out] = change(list(case.levels[out]), at, width)
    return levels


def pulses(case: Case):
    """(pin, width, first cycle) of each place where the design can be pulsed. The clean wave stays level around a
    pulse, so that it adds two changes. A pulse on an existing change would only move that change."""
    for pin, drive in case.drive.items():
        wave = case.levels[pin]
        for begin, end in case.bits:
            for width in sorted({1, max(1, (end - begin) // 4)}):
                for at in sorted({begin + 1, (begin + end) // 2 - width // 2, end - 1 - width}):
                    flat = all(drive[c] and wave[c] == wave[at] for c in range(at - 1, at + width + 1))
                    if flat and (case.legal is None or all(case.legal(pin, c) for c in range(at, at + width))):
                        yield pin, width, at


def cuts(case: Case) -> list[int]:
    lo, hi = case.frame + 1, case.last
    if hi - lo + 1 <= CUTS:
        return list(range(lo, hi + 1))
    return sorted({lo + round(k * (hi - lo) / (CUTS - 1)) for k in range(CUTS)})


@functools.cache
def accepted(name: str) -> tuple[tuple, tuple]:
    """The mutants that the judge accepts: pulses as (pin, width, cycle), and cut lengths."""
    case = CASE_BY_NAME[name]
    found_p = []
    for pin, width, at in pulses(case):
        if not refused(case, damaged(case, pin, width, at)):
            found_p.append((pin, width, at))
    found_c = [n for n in cuts(case) if not refused(case, cut(case.levels, n))]
    return tuple(found_p), tuple(found_c)


def listed(name: str, what: str, first: int, last: int) -> bool:
    return any(a.case == name and a.what == what and a.first <= first and last <= a.last for a in ALLOWED)


@pytest.mark.parametrize("case", CASES, ids=NAMES)
def test_clean_wave_is_accepted(case):
    assert judge(case.scenario, PinTrace.from_levels(case.levels)) == []


@pytest.mark.parametrize("case", [c for c in CASES if c.after is not None], ids=[c.name for c in CASES if c.after])
def test_a_trace_that_the_sheet_allows_to_end_there_is_accepted(case):
    assert judge(case.scenario, PinTrace.from_levels(cut(case.levels, case.after))) == []


@pytest.mark.parametrize("case", [c for c in CASES if c.drive], ids=[c.name for c in CASES if c.drive])
def test_a_pulse_on_a_design_output_is_refused(case):
    found, _ = accepted(case.name)
    unlisted = [m for m in found if not listed(case.name, m[0], m[2], m[2] + m[1] - 1)]
    assert unlisted == [], f"accepted pulses (pin, width, first cycle): {unlisted[:10]}"


@pytest.mark.parametrize("case", CASES, ids=NAMES)
def test_a_cut_inside_the_last_frame_is_refused(case):
    _, found = accepted(case.name)
    unlisted = [n for n in found if not listed(case.name, "cut", n, n)]
    assert unlisted == [], f"accepted cuts (trace length, the sheet needs cycle {case.last}): {unlisted[:10]}"


def test_every_allowed_entry_is_used():
    used = set()
    for case in CASES:
        found_p, found_c = accepted(case.name)
        for pin, width, at in found_p:
            used |= {a for a in ALLOWED if a.case == case.name and a.what == pin and a.first <= at
                     and at + width - 1 <= a.last}
        for n in found_c:
            used |= {a for a in ALLOWED if a.case == case.name and a.what == "cut" and a.first <= n <= a.last}
    assert set(ALLOWED) - used == set(), "allowed entries that no mutant uses"
