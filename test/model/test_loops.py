"""The four hand-written loops of ISA section 8 on the model: UART, SPI, I2C and low-speed USB.

The words are the listings of ISA section 8. The waveforms are worked out from the listing's deadlines
and from the public protocols: UART 8N1 frames, SPI modes 0 to 3, the START, STOP and acknowledge rules
of the I2C specification (UM10204), and NRZI coding, bit stuffing and end of packet of USB 2.0
(sections 7.1.7 to 7.1.9). Every pin change must be in its exact cycle, and no other may exist.
"""
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from w2_bench import CFG, HALT, first_slot, ldw, pin, pin_records, run, same, start, started  # noqa: E402

UART = """3014 3827 4a09 4b02 b008 0080 8706 b008 0040 1940 8909 0180 870f 0140 8009 0100 8006
 3503 3907 3a01 4a09 4b02 4c04 4d01 b008 2440 2040 0200 4008 8b18 0100 6000 0500 9020 8b24 8018 7900 c008 2040 801b"""
SPI_02 = "3019 350a 321b 3318 3837 3937 3a01 4a0f 4b00 b008 0046 870b b008 1841 0108 6000 1d44 0108 8f10 0504 0102 0100 800b"
SPI_13 = "3019 350a 321b 3318 3837 3937 3a01 4a0f 4b00 b008 0046 870b b008 0001 1948 0104 6000 1d48 0104 8f11 0502 0100 800b"
I2C = """301b 340b 321a 360a 3838 3938 4a28 4b00 4c1e 4d00 4e32 4f00 4830 4975 870e b008 0040 0200 0204 1bc0 7101 6948
 d506 010c 24a0 8347 0200 0204 7b00 8913 8525 8229 8e13 8721 b008 0000 8013 d508 8236 d506 801f d504 8236 8e2f 872c b008 0000
 03c0 010c 24a0 8347 0200 0240 8011 0340 010c 24a0 8347 0200 02c0 0100 0300 d504 8245 8740 7800 7101 6948 803e 3838 800e 7d00"""
USB = """301c 311d 3827 4a28 4b00 8705 4006 b008 0060 7a00 850f 09f0 4006 8f09 8014 0100 9013 09f0 4006 8f09
 0150 0100 0160 01f0 8005"""
UART, SPI_02, SPI_13, I2C, USB = ([int(w, 16) for w in text.split()] for text in (UART, SPI_02, SPI_13, I2C, USB))
UART_RX = 0x11  # entry of the receiver


def patched(words: list[int], changes: dict[int, list[int]]) -> list[int]:
    """Other values in the LDW and CFG words, which ISA section 7.1 allows before the start."""
    words = list(words)
    for address, new in changes.items():
        words[address : address + len(new)] = new
    return words


def moved(words: list[int], base: int) -> list[int]:
    """The same program for another base: JMP (8) and DJNZ, JAL (9) hold absolute addresses."""
    return [w & 0xFF00 | (w & 0xFF) + base if w >> 12 in (8, 9) else w for w in words]


def tx(thread: int, words: list[int], cycle: int) -> list[str]:
    return [f"{cycle + 2 * i} tx {thread} {w:04x}" for i, w in enumerate(words)]


def rx(thread: int, words: list[int], cycle: int) -> tuple[list[str], list[str]]:
    """Reads one word more than expected: an extra word would be wrong too. An empty RX gives 0000."""
    cycles = [cycle + 2 * i for i in range(len(words) + 1)]
    return [f"{c} rx {thread}" for c in cycles], [f"H {c} rx {thread} {w:04x}" for c, w in zip(cycles, [*words, 0])]


def no_faults(trace, threads: list[int]) -> None:
    for line in trace.I:
        assert line.endswith(" 00") or int(line.split()[3]) not in threads, f"{trace.about}: {line!r} has a fault"


def right_only_at(samples: list[tuple[int, int]], half: int) -> dict[int, int]:
    """Levels of an input line, {cycle: new level}, for bits [(cycle of the sample, level)]. Each bit is on the line in the
    cycle of its sample only. For `half` - 1 cycles after the sample it has the opposite level, and from then on the opposite of
    the next bit, up to the cycle before the next sample. Before the first sample it has the opposite of the first bit. So a sample
    that is too early reads the wrong bit unless it is less than `half` cycles after the sample before, and one that is late by
    1 to `half` - 1 cycles always does, whatever the neighbouring bits are."""
    levels = {0: 1 - samples[0][1]}
    for i, (cycle, level) in enumerate(samples):
        assert i == 0 or cycle > samples[i - 1][0] + half > samples[i - 1][0] + 1, "bad test: the samples are too close"
        levels |= {cycle: level, cycle + 1: 1 - level}
        if i + 1 < len(samples):
            levels[cycle + half] = 1 - samples[i + 1][1]
    return levels


# --- UART -----------------------------------------------------------------------------------------


def uart_frames(first: int, data: list[int], bit: int, name: str) -> list[tuple[int, dict]]:
    """8N1: start bit 0, eight bits LSB first, stop bit 1; the next frame follows without a gap."""
    levels = [level for byte in data for level in (0, *((byte >> i) & 1 for i in range(8)), 1)]
    return [(first + i * bit, {name: level}) for i, level in enumerate(levels)]


@pytest.mark.parametrize("bit", [521, 60, 8])  # 115,200 baud, 1 Mbaud, the least certified step
@pytest.mark.parametrize("thread", [0, 1, 2, 3])
def test_uart_sends(tmp_path, thread, bit):
    """Bug: bit times that depend on the loop, a wrong bit order, a gap between frames, a start bit that
    is not 12 cycles after the poll that sees the word."""
    data, late = [0x55, 0x00, 0xFF, 0xA6], 0x31
    s0 = started(thread, 19)
    # Six instructions, then idle: JMP TXE. If it falls through in slot c, NOW 8 in c + 4 gives D = c + 12.
    poll = s0 + 24
    # The later byte comes when the thread polls again, so its frame begins 12 cycles after that slot.
    first = poll + 12
    end = first + 40 * bit
    again = end + 3 * bit + 1
    slot = first_slot(thread, again)
    changes = uart_frames(first, data, bit, "uo4") + uart_frames(slot + 12, [late], bit, "uo4")
    host = [*tx(thread, data, 1), *start({thread: 0}, 19), f"{again} tx {thread} {late:04x}"]
    # Bits above the threshold of 8 are not sent.
    host[0] = f"1 tx {thread} aa55"
    trace = run(tmp_path, patched(UART, {2: ldw(5, bit)}), host, again + 12 * bit + 40)
    same(trace.P, pin_records(changes), f"UART, thread {thread}, {bit} cycles per bit, bytes {data}, later {late}")
    no_faults(trace, [thread])


@pytest.mark.parametrize("bit,sender", [(521, 521), (521, 511), (521, 531), (60, 60), (40, 40)])
def test_uart_receives(tmp_path, bit, sender):
    """Bug: a sample that is not in the middle of the bit, bits in the wrong order, a word that is not
    right-aligned. The other three frames follow without a gap; senders 2 % fast and slow (ARCH 10.2)."""
    data = [0x55, 0x80, 0x01, 0xC9]
    fall = 401  # not a multiple of 4, so that the edge lies inside a slot period
    host, expected = rx(1, data, fall + 41 * sender)
    pins = ["0 ff ff"] + [f"{c} {0xFF if p['x3'] else 0xF7:02x} ff" for c, p in uart_frames(fall, data, sender, "x3")]
    trace = run(tmp_path, patched(UART, {0x14: ldw(5, bit) + ldw(6, bit // 2)}), start({1: UART_RX}) + host, fall + 41 * sender + 40, pins)
    same(trace.H, expected, f"UART receiver, {bit} cycles per bit, sender {sender}, bytes {data}")
    # 1a finds the first start edge itself, 26 those of the frames that follow; 1b looks half a bit later,
    # 1e one bit after that, and the eight rounds of 20 one bit each.
    starts = [fall + 10 * sender * n for n in range(4)]
    assert [r["d"] for r in trace.at(0x1A, 1)] == starts[:1], f"start edge at {starts[0]}: got {trace.at(0x1A, 1)}"
    assert [r["d"] for r in trace.at(0x26, 1)] == [s % 65536 for s in starts[1:]], f"start edges {starts[1:]}: got {trace.at(0x26, 1)}"
    samples = [(s + bit // 2 + bit * n) % 65536 for s in starts for n in range(2, 10)]
    assert [r["d"] for r in trace.at(0x20, 1)] == samples, f"middle of the bits {samples[:9]}...: got {trace.at(0x20, 1)[:9]}"
    no_faults(trace, [1])


def test_uart_drops_a_short_pulse_and_a_framing_error(tmp_path):
    """ISA section 8.1: both are dropped without a sign, and the next frame is received.
    Bug: a snapshot in the wrong cycle, JMP P1 on the wrong lane."""
    bit = 60
    levels = [(400, 0), (429, 1)]  # over one cycle before the middle of the start bit (400 + 30)
    levels += [(c, p["x3"]) for c, p in uart_frames(600, [0x3C], bit, "x3")]
    levels[-1] = (levels[-1][0], 0)  # the stop bit is 0
    levels.append((600 + 10 * bit, 1))
    levels += [(c, p["x3"]) for c, p in uart_frames(1400, [0xB2], bit, "x3")]
    host, expected = rx(1, [0xB2], 2100)
    pins = [f"{c} {0xFF if level else 0xF7:02x} ff" for c, level in levels]
    trace = run(tmp_path, patched(UART, {0x14: ldw(5, bit) + ldw(6, bit // 2)}), start({1: UART_RX}) + host, 2140, pins)
    same(trace.H, expected, f"UART receiver, levels of ui3 {levels}")
    no_faults(trace, [1])


# --- SPI ------------------------------------------------------------------------------------------


def spi(mode: int, half: int) -> list[int]:
    """Modes 2 and 3 exchange 0 and 1 of SCK, which is lane 2, in every SET and OUT (ISA 8.2 and 8.3)."""
    words = patched(SPI_13 if mode % 2 else SPI_02, {7: ldw(5, half)})
    if mode >= 2:
        words = [w ^ 0b1100 if w >> 12 < 2 and w >> 2 & 3 in (1, 2) else w for w in words]
    return words


def bits_of(words: list[int], width: int) -> list[int]:
    return [w >> width - 1 - i & 1 for w in words for i in range(width)]


@pytest.mark.parametrize("half", [15, 8])
@pytest.mark.parametrize("mode", [0, 1, 2, 3])
def test_spi_transfers_in_both_directions(tmp_path, mode, half):
    """Bug: MOSI and SCK that do not move together, a sample one cycle off, a gap between two words, a
    lost or extra word. MISO has the right level only in the one cycle of each sampling edge (right_only_at)."""
    out_words, in_words = [0xA5, 0x00, 0xFE, 0x3C], [0x81, 0x7E, 0x2B, 0xD4]
    s0 = started(0, 19)
    idle_level = mode // 2
    setup, poll = s0 + 44, s0 + 44  # SET at 0a starts in s0 + 40 with D = s0 + 36 + 8; the poll is next
    first = poll + 12
    changes = [(setup, {"uio0": 1, "uio1": 0, "uio3": idle_level}), (first, {"uio0": 0})]
    mosi, miso = bits_of(out_words, 8), bits_of(in_words, 8)
    if mode % 2 == 0:  # the first bit comes with CS, sampled at the first edge of each period
        samples = [first + half * (2 * i + 1) for i in range(32)]
        shifts = [first + half * 2 * i for i in range(32)]
        last = first + 64 * half
        changes += [(c, {"uio3": 1 - idle_level}) for c in samples] + [(c, {"uio3": idle_level}) for c in [*shifts[1:], last]]
        end = last + half
    else:  # MOSI changes with the first edge, sampled at the second
        shifts = [first + half * (2 * i + 1) for i in range(32)]
        samples = [first + half * (2 * i + 2) for i in range(32)]
        changes += [(c, {"uio3": 1 - idle_level}) for c in shifts] + [(c, {"uio3": idle_level}) for c in samples]
        end = samples[-1] + half
    changes += [(c, {"uio1": b}) for c, b in zip(shifts, mosi)] + [(end, {"uio0": 1})]
    pins = [f"{c} ff {0xFB | bit << 2:02x}" for c, bit in right_only_at(list(zip(samples, miso)), half).items()]
    host, expected = rx(0, in_words, end + 60)
    trace = run(tmp_path, spi(mode, half), [*tx(0, out_words, 1), *start({0: 0}, 19), *host], end + 120, pins)
    about = f"SPI mode {mode}, half period {half}, MOSI {out_words}, MISO {in_words}"
    same(trace.P, pin_records(changes), about)
    same(trace.H, expected, about)
    no_faults(trace, [0])


# --- I2C ------------------------------------------------------------------------------------------

OFS, LOW, HIGH = 50, 90, 60  # cycles: SDA moves after SCL falls, SCL low, SCL high
RESTART, STOP, MUST_ACK = 1 << 9, 1 << 10, 1 << 11  # bits of a word from the host, ISA section 8.4


class Bus:
    """The waveform that ISA section 8.4 promises, and a target that pulls lines low.

    SDA from the outside has the level of a bit only in the cycle in which the controller looks, the middle of the high time.
    It has the opposite level in the rest of that high time and in the whole low time before it, with any stretching.
    """

    def __init__(self, start_cycle: int):
        self.changes = [(start_cycle, {"uio3": 0}), (start_cycle + HIGH, {"uio2": 0})]
        self.fall, self.received = start_cycle + HIGH, []
        self.low: list[tuple[int, int]] = []  # SCL held low by the target, from and to
        self.sda: list[tuple[int, int]] = []  # (cycle of the sample, level from the outside)

    def rise(self, stretch: int) -> int:
        """SCL is released LOW after it fell; the high time counts from the cycle in which it is really 1."""
        released = self.fall + LOW
        self.changes.append((released, {"uio2": "z"}))
        if stretch:
            self.low.append((released - 5, released + stretch))
        return released + stretch

    def word(self, word: int, target: int, stretch: dict[int, int]) -> None:
        """Nine bits, bit 8 first. `target` has the levels of the other side; the line is the AND of both."""
        for i in range(9):
            mine, other = word >> 8 - i & 1, target >> 8 - i & 1
            self.changes.append((self.fall + OFS, {"uio3": "z" if mine else 0}))
            high = self.rise(stretch.get(i, 0))
            self.sda.append((high + HIGH // 2, other))
            self.fall = high + HIGH
            self.changes.append((self.fall, {"uio2": 0}))
        self.received.append(word & target & 0x1FF)

    def restart(self, stretch: int = 0) -> None:
        self.changes.append((self.fall + OFS, {"uio3": "z"}))
        high = self.rise(stretch)
        self.changes += [(high + HIGH, {"uio3": 0}), (high + 2 * HIGH, {"uio2": 0})]
        self.fall = high + 2 * HIGH

    def stop(self, stretch: int = 0) -> int:
        self.changes.append((self.fall + OFS, {"uio3": 0}))
        high = self.rise(stretch)
        self.changes.append((high + HIGH, {"uio3": "z"}))
        return high + HIGH

    def pins(self, *later: "Bus") -> list[str]:
        """The pins file for this transfer and the ones after it."""
        low = [pair for bus in (self, *later) for pair in bus.low]
        # From the end of the high time on, HIGH // 2 after a sample, the line has the opposite of the next bit.
        sda = right_only_at([sample for bus in (self, *later) for sample in bus.sda], HIGH // 2)
        lines, level = [], 0
        for c in sorted(set(sda) | {c for pair in low for c in pair}):
            level = sda.get(c, level)
            scl = 0 if any(a <= c < b for a, b in low) else 1
            lines.append(f"{c} ff {0xF3 | scl << 2 | level << 3:02x}")
        return lines


def i2c_word(byte: int, flags: int, release_ack: bool = True) -> int:
    return byte << 1 | int(release_ack) | flags


def i2c_poll(run_cycle: int, thread: int = 0) -> int:
    return started(thread, run_cycle) + 14 * 4  # fourteen instructions before `idle`


def test_i2c_write_restart_read_stop_with_stretching(tmp_path):
    """Address, data, repeated START, address, read byte with NACK, STOP; three stretched clocks.
    Bug: a high time that counts from the release and not from the real edge, SDA sampled in the wrong
    cycle, a line driven to 1, a wrong repeated START or STOP."""
    words = [i2c_word(0xA0, MUST_ACK), i2c_word(0x5A, MUST_ACK | RESTART), i2c_word(0xA1, MUST_ACK), i2c_word(0xFF, STOP)]
    bus = Bus(i2c_poll(19) + 12)
    bus.word(words[0], 0x1FE, {0: 1, 8: 400})  # the target pulls the ninth bit low: acknowledge
    bus.word(words[1], 0x1FE, {4: 37})
    bus.restart(stretch=6)
    bus.word(words[2], 0x1FE, {})
    bus.word(words[3], 0xC6 << 1 | 1, {})  # data from the target, and nobody acknowledges the last byte
    end = bus.stop(stretch=3)
    host, expected = rx(0, bus.received, end + 200)
    assert bus.received == [0x140, 0x0B4, 0x142, 0x18D], "bad test: these nine-bit values are worked out by hand"
    trace = run(tmp_path, I2C, [*tx(0, words, 1), *start({0: 0}, 19), *host], end + 240, bus.pins())
    same(trace.P, pin_records(bus.changes), f"I2C, words {[f'{w:03x}' for w in words]}")
    same(trace.H, expected, "I2C, the nine bits seen on SDA")
    no_faults(trace, [0])


def test_i2c_refused_byte_stops_and_drops_the_rest(tmp_path):
    """ISA section 8.4: after a refused word with [11] comes a STOP, and all words up to the next one with
    [10] are dropped. Then a new transfer begins. Bug: JMP LB, TSTI, PULL or CFG OSR that do not work."""
    words = [i2c_word(0x46, MUST_ACK), i2c_word(0x11, MUST_ACK), i2c_word(0x22, STOP), i2c_word(0x90, MUST_ACK | STOP)]
    bus = Bus(i2c_poll(19) + 12)
    bus.word(words[0], 0x1FF, {})
    stopped = bus.stop()
    # From the slot in which SET SDA=z ends: SET +A, SET +C, then the rest of the way back to idle.
    # D of SET +C is stopped + 40 + 50. It ends in the first slot from D - 5 on. Then: TSTI, JMP NZ (not
    # taken), JMP TXE, PULL, GET, SWAP, JMP for the first dropped word, the same for the second one, then
    # TSTI, JMP NZ (taken), CFG, JMP idle, JMP TXE: 7 + 7 + 5 = 19 instructions, the last one 19 slots later.
    poll = first_slot(0, stopped + 90 - 5) + 19 * 4
    second = Bus(poll + 12)
    second.word(words[3], 0x1FE, {})
    end = second.stop()
    received = bus.received + second.received
    host, expected = rx(0, received, end + 200)
    pins = bus.pins(second)
    trace = run(tmp_path, I2C, [*tx(0, words, 1), *start({0: 0}, 19), *host], end + 240, pins)
    same(trace.P, pin_records(bus.changes + second.changes), f"I2C, words {[f'{w:03x}' for w in words]}, first one refused")
    same(trace.H, expected, "I2C, the nine bits seen on SDA")
    no_faults(trace, [0])


def test_i2c_gives_up_when_the_clock_stays_low(tmp_path):
    """The limit of 30,000 cycles ends the WAIT, and the thread halts with its pins as they are.
    Bug: a limit counted from the slot and not from D', TO not set, HALT that releases the pins."""
    bus = Bus(i2c_poll(9 + 2) + 12)
    released = bus.fall + LOW
    changes = [*bus.changes, (bus.fall + OFS, {"uio3": 0}), (released, {"uio2": "z"})]
    host = ["1 tx 0 0801", *start({0: 0}, 11), f"{released + 30100} stat 0"]
    trace = run(tmp_path, I2C, host, released + 30200, [f"{released - 1} ff fb"])
    same(trace.P, pin_records(changes), "I2C with SCL held low for ever")
    assert trace.I[-1].split()[4:6] == ["47", "7d00"], f"expected HALT at 47 as the last instruction, got {trace.I[-1]!r}"
    found = trace.at(0x18)
    assert [r["d"] for r in found] == [released + 30000], f"expected D = {released + 30000} after WAIT, got {found}"
    same(trace.H, [f"H {released + 30100} stat 0 0060"], "STAT after HALT: halted and RUN")


# --- low-speed USB --------------------------------------------------------------------------------


def usb_changes(first: int, data: list[int], bit: int, dp: str, dm: str) -> list[tuple[int, dict]]:
    """USB 2.0: a 0 changes the line, a 1 does not, a 0 is stuffed in after six ones, then SE0 for two
    bits and J for one. J of low speed is D+ = 0, D- = 1. `first` is the cycle in which J is driven."""
    changes, level, ones, cycle = [(first, {dp: 0, dm: 1})], 0, 0, first
    for value in (byte >> i & 1 for byte in data for i in range(8)):
        for symbol in (value, 0) if value and ones == 5 else (value,):
            cycle += bit
            ones = ones + 1 if symbol else 0
            if not symbol:
                level = 1 - level
                changes.append((cycle, {dp: level, dm: 1 - level}))
    changes += [(cycle + bit, {dp: 0, dm: 0}), (cycle + 3 * bit, {dp: 0, dm: 1}), (cycle + 4 * bit, {dp: "z", dm: "z"})]
    return changes


@pytest.mark.parametrize("bit", [40, 20])
@pytest.mark.parametrize(
    "data",
    [
        [0x80, 0xD2],  # sync and an ACK handshake packet
        [0x80, 0xFF, 0xFF, 0x7F, 0x00, 0xFC],  # stuffed bits inside, over byte limits
        [0x80, 0x4B, 0x12, 0xFC],  # six ones at the very end: the stuffed 0 still comes
        [0x80, 0xC3, 0x3F, 0x01, 0xF8, 0x07, 0x55],
    ],
    ids=["ack", "ones", "end", "mixed"],
)
def test_usb_sends_a_packet(tmp_path, data, bit):
    """Bug: both lines not changing together, a stuffed bit missing or in the wrong place, a wrong end of
    packet, lines that stay driven afterwards. Two packets, one after the other."""
    s0 = started(0, 19)
    poll = s0 + 20
    first = poll + 16  # falls through in c, LDI c + 4, NOW 8 in c + 8
    more = [f"{first + 8 * bit * (i + 1)} tx 0 {b:04x}" for i, b in enumerate(data[4:])]
    changes = usb_changes(first, data, bit, "uio4", "uio5")
    again = changes[-1][0] + 101
    changes += usb_changes(first_slot(0, again) + 16, [0x80, 0x5A], bit, "uio4", "uio5")
    host = [*tx(0, data[:4], 1), *start({0: 0}, 19), *more, *tx(0, [0x80, 0x5A], again)]
    trace = run(tmp_path, patched(USB, {3: ldw(5, bit)}), host, again + 30 * bit, ["0 ff cf"])
    same(trace.P, pin_records(changes), f"USB packet {[f'{b:02x}' for b in data]}, {bit} cycles per bit")
    no_faults(trace, [0])


# --- all of them ----------------------------------------------------------------------------------


def test_four_loops_run_side_by_side(tmp_path):
    """ARCH section 4.3: a thread cannot change the timing of another. UART, SPI, I2C and USB in the four
    threads at once, moved to other addresses, with seeded random data; I2C uses uio6 and uio7 here.
    Bug: a stall of one that delays the others, pin records that are not merged, or some of the state
    that threads share; test_every_thread_has_its_own_state looks for the rest."""
    rng = random.Random(2)
    uart, usb = [rng.randrange(256) for _ in range(4)], [0x80, *(rng.randrange(256) for _ in range(3))]
    spi_out = [rng.randrange(256) for _ in range(4)]
    k = 49
    bases = {3: 0, 1: 40, 0: 63, 2: 135}
    i2c_moved = patched(I2C, {0: [CFG("OUT0", 16 + pin("uio7")), CFG("IN0", pin("uio7")), CFG("OUT2", 16 + pin("uio6")), CFG("IN2", pin("uio6"))]})
    programs = {0: moved(patched(UART, {2: ldw(5, 60)}), 0), 40: moved(spi(3, 15), 40), 63: moved(i2c_moved, 63), 135: moved(USB, 135)}

    changes = uart_frames(started(3, k) + 24 + 12, uart, 60, "uo4")
    setup = started(1, k) + 44
    first = setup + 12
    changes += [(setup, {"uio0": 1, "uio1": 0, "uio3": 1}), (first, {"uio0": 0}), (first + 65 * 15, {"uio0": 1})]
    for i, b in enumerate(bits_of(spi_out, 8)):
        changes += [(first + 15 * (2 * i + 1), {"uio1": b, "uio3": 0}), (first + 15 * (2 * i + 2), {"uio3": 1})]
    word = i2c_word(0xB4, MUST_ACK | STOP)
    bus = Bus(i2c_poll(k, 0) + 12)
    bus.word(word, 0x1FF, {})  # nobody pulls SDA low: refused, which ends in the same STOP
    bus.stop()
    changes += [(c, {{"uio2": "uio6", "uio3": "uio7"}[n]: v for n, v in p.items()}) for c, p in bus.changes]
    changes += usb_changes(started(2, k) + 20 + 16, usb, 40, "uio4", "uio5")

    host = [*tx(3, uart, 1), *tx(1, spi_out, 9), *tx(0, [word], 17), *tx(2, usb, 19), *start(bases, k)]
    trace = run(tmp_path, programs, host, 3500)
    same(trace.P, pin_records(changes), f"four loops at once: UART {uart}, SPI {spi_out}, I2C {word:03x}, USB {usb}")
    no_faults(trace, [0, 1, 2, 3])


def test_a_halted_loop_leaves_its_words_alone(tmp_path):
    """The program memory behind a file is ffff, which is illegal (ARCH "Trace", "Program").
    Bug: memory that starts as 0000, which is a legal SET."""
    trace = run(tmp_path, [HALT, HALT], start({0: 1, 1: 2}), 40)
    same(trace.I, [f"I {started(0, 9)} 12 0 01 7d00 - 0000 00", f"I {started(1, 9)} 13 1 02 ffff - 0000 02"], trace.about)
