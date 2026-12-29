"""A stand-in for the chip with its programs, to try the scenarios of W13 before the programs exist.

It behaves as spec/architecture.md section 7 (host link) and test/surprise/README.md (programs) ask, but it is written in Python, cycle by
cycle, and proves nothing about the chip. A scenario that it cannot pass is wrong. `bug` gives it a known mistake, which the scenarios must notice.
`simulate` needs no simulator; test_standin.py also plays one scenario of each protocol in Icarus and Verilator, with the real benches and peers.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Generator, Iterator
from pathlib import Path

from oracle import can_device, devices, jtag_device, mdio_device, mil1553_device, ps2_device
from oracle.trace import PinTrace

DEVICES = {"onewire_device": devices.OneWireDevice, "swd_target": devices.SwdTarget, "dali_gear": devices.DaliGear, "nec_remote": devices.NecRemote,
           "mdio_controller": mdio_device.MdioController, "mil1553_controller": mil1553_device.Mil1553Controller, "can_node": can_device.CanNode,
           "jtag_chain": jtag_device.JtagChain, "ps2_host": ps2_device.Ps2Host}
THREAD = 2
SLOW = "slow_but_legal"  # no mistake: a program that takes the longest times that jtag.md, ps2.md and usb.md allow. Every scenario must accept it


class Chip:
    """`step(n, ui, pad)` gets the settled levels of cycle n (lists of 8) and returns uo, uio_out, uio_oe of cycle n + 1."""

    def __init__(self, protocol: str, speed: int, bug: str | None = None) -> None:
        self.uo, self.out, self.oe = [1] * 8, [0] * 8, [0] * 8
        self.later: dict[int, list[tuple]] = {}  # cycle -> actions
        self.tx: deque[int] = deque()
        self.rx: deque[int] = deque()
        self.now = 0
        self.ui = self.pad = [1] * 8
        self.running = False
        self.protocol, self.speed, self.bug = protocol, speed, bug
        self.herr = 0
        self.over = 0
        self.task: Generator | None = None
        self.echo: Generator | None = None
        self.link = _link(self)
        next(self.link)

    # what a program uses
    def pin(self, cycle: int, name: str, level: int | None) -> None:
        """The pin `uo4` or `uio3` takes this level in `cycle`; None releases it."""
        assert cycle > self.now, f"{name} should change in {cycle}, but it is {self.now}"
        self.later.setdefault(cycle, []).append((name, level))

    def push(self, word: int) -> None:
        if len(self.rx) < 4:
            self.rx.append(word)
        else:
            self.over = 1

    # what the simulation uses
    def after(self, cycle: int, action) -> None:
        self.later.setdefault(cycle, []).append((action, None))

    def step(self, n: int, ui: list[int], pad: list[int]) -> tuple[list[int], list[int], list[int]]:
        self.now, self.ui, self.pad = n, ui, pad
        self.link.send(None)
        if self.running:
            for name in ("task", "echo"):
                task = getattr(self, name)
                if task:
                    next(task)
        for what, level in self.later.pop(n + 1, ()):
            if callable(what):
                what()
            elif what.startswith("uio"):
                k = int(what[3:])
                self.oe[k], self.out[k] = int(level is not None), level or 0
            else:
                self.uo[int(what[2:])] = 1 if level is None else level
        return self.uo, self.out, self.oe

    def run(self, mask: int) -> None:
        if mask >> THREAD & 1 and not self.running:
            self.running = True
            self.task = _timed(self, PROGRAMS[self.protocol](self))
            next(self.task)
            if mask & 3 == 3:
                self.echo = _timed(self, _echo(self))
                next(self.echo)


def _timed(chip: Chip, program: Generator) -> Iterator[None]:
    """A program yields the cycle in which it wants to go on, or a function that must become true."""
    want = next(program)
    yield
    while True:
        while chip.now >= want if isinstance(want, int) else want():
            try:
                want = program.send(None)
            except StopIteration:
                want = lambda: False  # noqa: E731
        yield


def _link(chip: Chip) -> Generator:
    """The host link: ui[4] HCS_N, ui[5] HSCK, ui[6] HMOSI, uo[5] HMISO. Effects come 4 cycles after the edge."""
    was, bits, shift, out, command = 0, 0, 0, [], 0
    yield
    while True:
        cs, sck, mosi = chip.ui[4], chip.ui[5], chip.ui[6]
        at = chip.now + 4
        if cs:
            if bits:
                chip.after(at, lambda: chip.uo.__setitem__(5, 1))
            bits, shift, out = 0, 0, []
        elif sck and not was:
            bits += 1
            shift = (shift << 1 | mosi) & 0xFFFF
            if bits == 8:
                command = shift & 0xFF
            elif bits > 8 and command & 0x80 and (bits - 9) % 24 == 0:
                box: list[int] = []
                chip.after(at, lambda box=box, r=command & 0x7F: box.append(_read(chip, r)))
                out = [box, 0]
            elif bits > 8 and not command & 0x80 and (bits - 8) % 16 == 0:
                chip.after(at, lambda r=command, w=shift: _write(chip, r, w))
        elif was and not sck and command & 0x80 and bits >= 8:
            place = (bits - 8) % 24
            if bits >= 16 and (place >= 8 or place == 0) and out and not (bits - 8) % 24 < 8:
                k = 15 - (place - 8)
                chip.after(at, lambda box=out[0], k=k: chip.uo.__setitem__(5, box[0] >> k & 1))
            else:
                chip.after(at, lambda: chip.uo.__setitem__(5, 1))
        was = sck
        yield


def _read(chip: Chip, register: int) -> int:
    if register == 0x1C + THREAD:
        if chip.rx:
            return chip.rx.popleft()
        chip.herr |= 4
        return 0
    if register == 0x02:
        return chip.herr
    if 0x10 <= register < 0x14:
        mine = register == 0x10 + THREAD
        counts = len(chip.tx) << 7 | len(chip.rx) << 10 | chip.over << 3 if mine else 0
        runs = chip.running if mine else chip.echo is not None and register < 0x12
        return 0x40 * runs | counts
    raise ValueError(f"the stand-in has no register {register:#x}")


def _write(chip: Chip, register: int, word: int) -> None:
    if register == 0x01:
        chip.run(word)
    elif register == 0x18 + THREAD:
        if len(chip.tx) < 4:
            chip.tx.append(word)
        else:
            chip.herr |= 2


def _echo(chip: Chip) -> Generator:
    """uart.asm as test/programs/README.md describes it: each byte again, 12 bit times after its start edge."""
    bit, free = 521, 0
    yield lambda: chip.ui[3] == 1
    while True:
        yield lambda: chip.ui[3] == 0
        start = chip.now
        value = []
        for k in range(1, 9):
            yield start + k * bit + bit // 2
            value.append(chip.ui[3])
        yield start + 9 * bit + bit // 2
        begin = max(start + 12 * bit, free)
        for k, level in enumerate([0, *value, 1]):
            chip.pin(begin + k * bit, "uo4", level)
        free = begin + 10 * bit


def _word(chip: Chip):
    return lambda: bool(chip.tx)


def _onewire(chip: Chip) -> Generator:
    s, bug, dq = chip.speed, chip.bug, "uio4"
    sample = {"looks_too_early": 420, "looks_too_late": 960}.get(bug, 780) // s
    crc = 0
    free = 0

    def slot(low: int) -> int:
        nonlocal free
        begin = max(free, chip.now + 12)
        chip.pin(begin, dq, 0)
        chip.pin(begin + low // s, dq, None)
        free = begin + 4200 // s
        return begin

    while True:
        yield _word(chip)
        word = chip.tx.popleft()
        op, n = word >> 8, word & 0xFF
        if op == 0:
            for k in range(8):
                bit = n >> (7 - k if bug == "msb_first" else k) & 1
                slot(360 if bit else 3600)
                yield free - 60 // s
        elif op == 1:
            value = 0
            for k in range(n):
                begin = slot(360)
                yield begin + sample
                bit = chip.pad[4]
                value |= bit << k
                crc = crc >> 1 ^ (0x8C if (crc ^ bit) & 1 else 0)
                yield free - 60 // s
            chip.push(value)
        elif op == 2:
            begin = max(free, chip.now + 12)
            chip.pin(begin, dq, 0)
            low = {"short_reset": 28000}.get(bug, 30000) // s
            chip.pin(begin + low, dq, None)
            seen_low = False
            while bug == "takes_any_low_for_presence" and chip.now < begin + low + 4000 // s:
                yield max(chip.now + 1, begin + low)
                seen_low |= not chip.pad[4]
            yield begin + low + {"looks_for_presence_too_early": 600, "looks_for_presence_too_late": 6000}.get(bug, 4200) // s
            chip.push(int(seen_low or not chip.pad[4]))
            free = begin + low + 28800 // s
            crc = crc if bug == "never_clears_the_crc" else 0
        elif op == 3:
            ready = 0
            while n and not ready:
                begin = slot(360)
                yield begin + sample
                ready = chip.pad[4]
                n -= 1
                if bug == "does_not_poll":
                    ready = 1
                yield free - 60 // s
            chip.push(ready)
        elif op == 4:
            chip.push(0 if bug == "ignores_the_crc" else crc)


def _swd(chip: Chip) -> Generator:
    half, bug, clk, dio = 30 // chip.speed, chip.bug, "uio5", "uio6"
    chip.pin(chip.now + 20, clk, 1)
    free = chip.now + 100
    old: int | str | None = None

    def clock(level: int | None) -> int:
        """One clock pulse; returns the cycle in which to look at SWDIO."""
        nonlocal free, old
        fall = max(free, chip.now + 12)
        chip.pin(fall, clk, 0)
        chip.pin(fall + half, clk, 1)
        if level != old:
            chip.pin(fall + (1 if bug == "swdio_late" else 0), dio, level)
            old = level
        free = fall + 2 * half
        return fall + {"looks_too_early": 0, "looks_too_late": half + 2}.get(bug, half)

    def send(bits: list[int | None]) -> Iterator[int]:
        for bit in bits:
            clock(bit)
            yield free - 12

    def receive(count: int) -> Generator:
        got = []
        for _ in range(count):
            yield clock(None)
            got.append(chip.pad[6])
            yield free - 12
        return got

    while True:
        yield _word(chip)
        word = chip.tx.popleft()
        op, n = word >> 8, word & 0xFF
        if op in (0, 1):
            yield from send([1 - op] * n)
        elif op == 2:
            yield _word(chip)
            value = chip.tx.popleft()
            yield from send([value >> k & 1 for k in range(16)])
        else:
            data = 0
            if op == 4:
                for k in (0, 16):
                    yield _word(chip)
                    data |= chip.tx.popleft() << k
            yield from send([n >> k & 1 for k in range(8)])
            if bug != "no_turnaround":
                yield from send([None])
            ack = yield from receive(3)
            status = ack[0] | ack[1] << 1 | ack[2] << 2
            if status == 1 or (bug == "data_after_wait" and status == 2):
                if op == 3:
                    bits = yield from receive(33)
                    yield from send([None])
                    if bug == "msb_first":
                        bits[:32] = bits[31::-1]
                    status |= (sum(bits) % 2) << 3 if bug != "ignores_the_parity" else 0
                    chip.push(status)
                    chip.push(sum(b << k for k, b in enumerate(bits[:16])))
                    chip.push(sum(b << k for k, b in enumerate(bits[16:32])))
                    continue
                bits = [data >> k & 1 for k in range(32)]
                yield from send([None, *bits, (sum(bits) + (bug == "odd_parity")) % 2])
            elif status in (2, 4) and not (bug == "knows_no_fault" and status == 4):
                yield from send([None])
            else:
                yield from send([None] * (1 if bug == "gives_up_early" else 34))
            chip.push(status)


def _dali(chip: Chip) -> Generator:
    s, bug, tx = chip.speed, chip.bug, "uo6"
    te, free = 25000 // s, 0
    one, two = (27000 if bug == "narrow_limits" else 35000) // s, 66000 // s

    def rx_is(level: int, until: int):
        return lambda: chip.ui[7] == level or chip.now >= until

    while True:
        yield _word(chip)
        word = chip.tx.popleft()
        bits = [1, *(word >> (k if bug == "lsb_first" else 15 - k) & 1 for k in range(16))]
        begin = max(free, chip.now + 12)
        for k, bit in enumerate(bits):
            first = 1 - bit if bug != "levels_exchanged" else bit
            chip.pin(begin + 2 * k * te, tx, first)
            chip.pin(begin + (2 * k + 1) * te + (k == 9 and bug == "one_cycle_late"), tx, 1 - first)
        end = begin + 34 * te
        chip.pin(end, tx, 1)
        limit = end + (450000 if bug == "gives_up_early" else 650000) // s
        yield end + 3000 // s
        while True:  # look for a start bit
            yield rx_is(0, limit)
            edge = chip.now
            if edge >= limit or bug == "takes_a_pulse":
                break
            yield edge + 7500 // s
            if chip.ui[7] == 0:
                break
            if bug == "a_pulse_moves_the_window":
                limit = chip.now + 650000 // s
        if edge >= limit:
            chip.push(0)
            free = end - (bits[-1] * te) + 855000 // s if bug != "sends_too_early" else 0
            continue
        halves, level, good = "", 0, True
        while True:
            yield rx_is(1 - level, edge + 144000 // s)
            run = chip.now - edge
            if run >= 144000 // s:
                if level:
                    break
                good = False
                yield rx_is(1, chip.now + 10**9)
                run = chip.now - edge
            good &= run <= two or bug == "no_upper_limit"
            halves += str(level) * (1 if run <= one else 2)
            edge, level = edge + run, 1 - level
        if len(halves) % 2:
            halves += "1"
        pairs = [halves[k:k + 2] for k in range(0, len(halves), 2)]
        good &= (len(pairs) == 9 or bug == "any_length") and (pairs[0] == "01") and ({"01", "10"} >= set(pairs) or bug == "ignores_the_code")
        chip.push(0x100 | int("".join(p[1] for p in pairs[1:9]) or "0", 2) if good else 0x200)
        free = edge + (180000 if bug == "sends_too_early" else 855000) // s


def _nec(chip: Chip) -> Generator:
    us, bug = 60 / chip.speed, chip.bug

    def lasts(level: int, most: float) -> Generator:
        """How long the line stays at `level` from now on, in us; not more than `most`."""
        begin = chip.now
        yield lambda: chip.ui[2] != level or chip.now >= begin + most * us
        return (chip.now - begin) / us

    def rest() -> Generator:
        """What follows a leader burst: a result, or None for something illegal."""
        space = yield from lasts(1, 6000 if bug != "waits_for_ever" else 10**9)
        if not (0 if bug == "takes_any_leader_space" else 1500) < space < 6000:
            return None
        repeat = space < 3300 and bug != "knows_no_repeat"
        bits: list[int] = []
        while True:
            most = 1000 if bug != "takes_a_long_burst" else 5000
            burst = yield from lasts(0, most)
            if not (450 if bug == "narrow_limits" else 300) < burst < most:
                return None
            if repeat:
                return [2]
            if len(bits) == 32:
                break
            space = yield from lasts(1, 2500 if bug != "waits_for_ever" else 10**9)
            if not (0 if bug == "takes_any_short_space" else 300) < space < 2500:
                return None
            bits.append(int(space > {"splits_too_low": 680, "splits_too_high": 1500}.get(bug, 1100)))
        data = [int("".join(map(str, bits[k:k + 8]))[::1 if bug == "msb_first" else -1], 2) for k in range(0, 32, 8)]
        good = (data[2] ^ data[3] == 0xFF or bug == "ignores_the_inverse") and (data[0] ^ data[1] == 0xFF or bug != "checks_the_address")
        return [1 if good else 3, data[0] | data[1] << 8, data[2] | data[3] << 8]

    while True:
        yield lambda: chip.ui[2] == 0
        leader = yield from lasts(0, 20000)
        if (leader > 7500 or bug == "takes_any_burst") and leader < 12000:
            for word in (yield from rest()) or [4]:
                chip.push(word)


def _nec_send(chip: Chip) -> Generator:
    s, bug, ir, free = chip.speed, chip.bug, "uo7", 0

    def burst(at: int, periods: int) -> int:
        for k in range(periods - (bug == "one_flash_less" and periods < 100)):
            begin = at + k * 1580 // s
            chip.pin(begin, ir, 0)
            chip.pin(begin + (520 if bug != "half_the_period" else 780) // s, ir, 1)
        return at + periods * 1580 // s

    while True:
        yield _word(chip)
        op, data = chip.tx.popleft(), 0
        if op == 1:
            for k in (0, 16):
                yield _word(chip)
                data |= chip.tx.popleft() << k
        at = max(free, chip.now + 12)
        free = at + 6_480_000 // s
        end = burst(at, 342)
        at += (810_000 if op == 1 else 675_000) // s
        for k in range(32 if op == 1 else 0):
            burst(at, 21)
            at += (135_000 if data >> (31 - k if bug == "msb_first" else k) & 1 else 67_500) // s
        end = burst(at, 21)
        if bug == "counts_from_the_end":
            free = end + 2_500_000 // s
        yield end
        chip.push(op)


def _mdio(chip: Chip) -> Generator:
    """MDC ui[2], MDIO uio[6]. What it drives changes 15 cycles after a rising edge of MDC (mdio.md: 11 or 15; 18 at most)."""
    bug, dio = chip.bug, "uio6"
    out = 19 if bug == "drives_too_late" else 15

    def clock() -> Generator:
        """Wait for a rising edge of MDC; the level of MDIO that goes with it."""
        if bug == "looks_at_the_falling_edge":
            yield lambda: chip.ui[2] == 1
            yield lambda: chip.ui[2] == 0
        else:
            yield lambda: chip.ui[2] == 0
            yield lambda: chip.ui[2] == 1
        if bug == "looks_too_late":
            yield chip.now + 4
        return chip.pad[6]

    def take(count: int) -> Generator:
        value = 0
        for _ in range(count):
            value = value << 1 | (yield from clock())
        return value

    def order(value: int) -> int:
        return int(f"{value:016b}"[::-1], 2) if bug == "lsb_first" else value

    yield _word(chip)
    own = chip.tx.popleft() & 31
    ones = 0
    while True:
        if (yield from clock()):
            ones += 1
            continue
        short, ones = ones < (31 if bug == "takes_31_ones" else 32), 0
        if short or not ((yield from clock()) or bug == "ignores_the_start"):
            continue
        op = yield from take(2)
        if op not in (1, 2) and bug != "ignores_the_opcode":
            continue
        read = op >= 2
        header = yield from take(10)
        mask = {"compares_four_bits": 15, "answers_any_address": 0}.get(bug, 31)
        ours = header >> 5 & mask == own & mask
        result = (0x800 if read else 0x400) | header
        if not ours:
            if bug == "reports_other_phys":
                chip.push(result)
            elif bug == "takes_a_value_for_others" and read and chip.tx:
                chip.tx.popleft()
            continue
        if not read:
            yield from take(2)
            data = yield from take(16)
            chip.push(result)
            chip.push(order(data))
        else:
            value = order(chip.tx.popleft()) if chip.tx else 0 if bug == "answers_without_a_value" else None
            if value is None:
                yield from take(18)
            else:
                levels: list[int | None] = [0, *(value >> k & 1 for k in range(15, -1, -1)), None]
                if bug == "no_turnaround_zero":
                    levels = [*levels[1:], None]
                elif bug == "releases_late":
                    levels = [*levels[:-1], levels[-2], None]
                if bug == "drives_the_first_turnaround_bit":
                    chip.pin(chip.now + out, dio, 0)
                for level in levels:  # the first one follows the first turnaround bit, in which nobody drives
                    begin = chip.now
                    if bug == "gives_up_when_the_clock_stops":
                        yield lambda: chip.ui[2] == 0
                        yield lambda: chip.ui[2] == 1 or chip.now >= begin + 3000
                        if not chip.ui[2]:
                            chip.pin(chip.now + 12, dio, None)
                            break
                    else:
                        yield from clock()
                    chip.pin(chip.now + out, dio, None if bug == "releases_for_a_one" and level else level)
            chip.push(result)
        if bug == "loses_a_clock_after_its_frame":
            yield from clock()


SCRATCH = "uio7"


def _constant(chip: Chip, value: int, count: int) -> Generator:
    """`count` bits for the host, first the highest. The chip sends only what it sampled from pins: it puts each bit on
    uio[7] and reads it back."""
    out = 0
    for k in range(count - 1, -1, -1):
        bit = value >> k & 1
        chip.pin(chip.now + 4, SCRATCH, bit)
        yield chip.now + 12
        if chip.bug == "takes_constants_from_the_host_link":  # HCS_N rests at 1, HSCK at 0
            seen = chip.ui[4 if bit else 5]
        else:
            seen = chip.pad[7]
        out = out << 1 | seen
    return out


def _mil1553(chip: Chip) -> Generator:
    """A remote terminal: RXP ui[2], RXN ui[7], TXP uo[6], TXN uo[7]. It looks a quarter and three quarters into each bit."""
    bug = chip.bug
    early, late = {"looks_too_early": (3, 33), "looks_too_late": (27, 57)}.get(bug, (15, 45))
    measures = bug != "does_not_measure_the_sync"
    for name in ("uo6", "uo7", SCRATCH):
        chip.pin(chip.now + 20, name, 0)

    def deaf(what: str) -> Generator:
        """A mistake: busy for a while after a message that gets no answer."""
        if bug == f"deaf_after_{what}":
            yield lambda: not chip.ui[2] and not chip.ui[7]
            yield chip.now + 200

    def command() -> Generator:
        """The mid-sync crossing of the next command sync after a quiet bus."""
        while bug == "takes_a_data_sync_for_a_command":  # any 1.5 us on one line, at any time
            yield lambda: chip.ui[2] or chip.ui[7]
            line, start = 2 if chip.ui[2] else 7, chip.now
            yield lambda: not chip.ui[line]
            if chip.now >= start + 80:
                return chip.now
        while True:
            if bug != "needs_no_quiet_bus":
                yield lambda: not chip.ui[2] and not chip.ui[7]
            yield lambda: chip.ui[2] == 0
            yield lambda: chip.ui[2] == 1
            start = chip.now
            if measures:  # two looks: a spike is over at the first, and only the second sees that a first half is broken
                looks = (75,) if bug == "one_look_at_75" else (45, 70)
                yield start + looks[0]
                if chip.ui[2] and len(looks) > 1:
                    yield start + looks[1]
                if not chip.ui[2]:
                    continue
            yield lambda: not chip.ui[2] or chip.now >= start + 130
            if chip.ui[2] or (measures and chip.now < start + 80):
                continue
            return chip.now

    def word(mid: int) -> Generator:
        """The 16 bits after the sync whose middle was at `mid`, or None if the word is not valid."""
        bits, good = [], True
        for k in range(17):
            yield mid + 90 + 60 * k + early
            first = chip.ui[2]
            if bug != "one_look_for_each_bit":
                yield mid + 90 + 60 * k + late
                good &= chip.ui[2] != first
            bits.append(first)
        good &= sum(bits) % 2 == 1 or bug == "ignores_the_parity"
        return int("".join(map(str, bits[:16]))[::-1 if bug == "lsb_first" else 1], 2) if good else None

    def data_word(before: int, expected: int) -> Generator:
        """The next word of the message: its mid-sync crossing and its value, None if there is none or it is not valid."""
        if bug == "allows_a_gap_between_words":  # waits for the next data sync and does not measure when it came
            yield before + 1150  # the word before is over
            yield lambda: chip.ui[7] == 1 or chip.now >= before + 1450
            if not chip.ui[7]:
                return before, None
            yield lambda: chip.ui[2] == 1
            return chip.now, (yield from word(chip.now))
        yield before + 1150
        if not chip.ui[7]:
            if bug != "waits_for_ever_for_a_word":
                return before, None
            yield lambda: chip.ui[7] == 1
        yield lambda: chip.ui[2] == 1 or chip.now >= before + 1230
        mid = chip.now
        if (not chip.ui[2] or (measures and abs(mid - before - 1200) > 15)) and bug != "waits_for_ever_for_a_word":
            return before, None
        if bug == "one_time_base_for_a_message":
            mid = expected
        return mid, (yield from word(mid))

    def answer(mid: int, status: int, count: int) -> Generator:
        response = {"answers_too_early": 200, "answers_too_late": 760}.get(bug, 360)
        begin, level = mid + 1080 + response - 90, "."
        for k in range(count + 1):
            value = status
            if k:
                yield _word(chip)
                value = chip.tx.popleft()
            parity = (value.bit_count() + (bug != "sends_even_parity")) % 2
            bits = [value >> (j if bug == "lsb_first" else 15 - j) & 1 for j in range(16)]
            halves = ("PPPNNN" if not k or bug == "command_sync_for_data" else "NNNPPP") + "".join("PN" if b else "NP" for b in [*bits, parity])
            for h, new in enumerate(halves):
                if new != level:
                    chip.pin(begin + 30 * h, "uo6", int(new == "P"))
                    chip.pin(begin + 30 * h, "uo7", int(new == "N"))
                    level = new
            begin += 1200
            if k < count:
                yield begin - 40
        chip.pin(begin, "uo6", 0)
        chip.pin(begin, "uo7", 0)
        yield begin

    yield _word(chip)
    own, noted = chip.tx.popleft(), 0
    if bug == "knows_only_terminal_5":
        own = 5 << 11
    while True:
        mid = yield from command()
        order = yield from word(mid)
        if order is None:
            continue
        address, count = order >> 11, order & 31 or 32
        mask = 15 if bug == "compares_four_bits" else 31
        broadcast = address == 31 and bug != "knows_no_broadcast"
        if address & mask != own >> 11 & mask and not broadcast:
            yield from deaf("another_terminal")
            continue
        if order & 0x400:
            if not broadcast:
                chip.push(order)
                chip.push((yield from _constant(chip, noted >> 10 & 1, 2)))
                yield from answer(mid, own | noted, count)
            continue
        chip.push(order)
        error, first = False, mid
        for k in range(count):
            mid, value = yield from data_word(mid, first + 1200 * (k + 1))
            if value is None:
                error = True
                break
            chip.push(value)
        if not error and bug != "answers_before_the_message_ends":
            yield mid + 1150  # 40 cycles after the end of the word
            error = bool(chip.ui[2] or chip.ui[7])
        status = own | noted | error << 10 | broadcast << 4
        if bug == "keeps_the_error_bit":
            noted |= error << 10
        code = bool(status & 0x400) | broadcast << 1
        answers = (not error or bug == "answers_a_bad_message") and (not broadcast or bug == "answers_a_broadcast")
        chip.push((yield from _constant(chip, code, 2)))  # 24 cycles, before the answer is due
        if answers:
            yield from answer(mid, status, 0)
        else:
            if broadcast:
                yield from deaf("a_broadcast")
            if error:
                yield from deaf("a_void_message")


def _bits(value: int, count: int) -> list[int]:
    return [value >> k & 1 for k in range(count - 1, -1, -1)]


def _crc15(bits: list[int]) -> int:
    register = 0
    for bit in bits:
        step = bit ^ register >> 14
        register = register << 1 & 0x7FFF
        if step:
            register ^= 0x4599
    return register


def _idle(chip: Chip, cycles: int) -> Generator:
    """Wait until RX (ui[7]) has been recessive for `cycles`."""
    while True:
        yield lambda: chip.ui[7] == 1
        begin = chip.now
        yield lambda: chip.ui[7] == 0 or chip.now >= begin + cycles
        if chip.ui[7]:
            return


def _can_send(chip: Chip) -> Generator:
    """TX uo[6], RX ui[7]. 120 cycles a bit; it looks at RX in cycle 90 of each."""
    bug, tx = chip.bug, "uo6"
    look = {"looks_too_early": 45, "looks_too_late": 112}.get(bug, 90)
    chip.pin(chip.now + 20, SCRATCH, 0)
    wait = {"starts_too_soon": 360, "takes_11_recessive_bits_for_the_end_of_a_frame": 1320}.get(bug, 17 * 120)
    while True:
        yield _word(chip)
        first = chip.tx.popleft()
        yield _word(chip)
        second = chip.tx.popleft()
        count = (second >> 8 & 0x7F) // 8
        data_end, taken = 19 + 8 * count, 0
        plain = _bits(first, 16) + _bits(second & 7, 3)
        for attempt in range(2):
            yield from _idle(chip, wait)
            sof = chip.now + 12
            i, k, run, last, lost = 0, 0, 0, None, False
            moved = 0  # a mistake: where the next edge of TX goes after a resynchronisation

            def send(level: int) -> Generator:
                nonlocal k, sof, moved
                chip.pin(moved or sof + 120 * k, tx, level)
                moved = 0
                yield sof + 120 * k + look
                seen = chip.ui[7]
                k += 1
                if bug == "resynchronises_while_sending" and level:
                    yield lambda: chip.ui[7] == 0 or chip.now >= sof + 120 * k - 2
                    if not chip.ui[7]:  # a falling edge is taken for the begin of a bit
                        sof, moved = chip.now - 120 * k, chip.now + 12
                return seen

            while i < data_end + 15 or (run == 5 and bug != "no_stuff_bit_after_the_crc"):
                if run == 5:
                    bit, run = 1 - last, 0
                else:
                    if i == len(plain) and i < data_end:
                        word = chip.tx.popleft() if chip.tx else 0  # empty only if words of a lost frame were taken for a header
                        taken += 1
                        if data_end - i >= 16:
                            plain += _bits(word, 16)
                        else:
                            plain += _bits(word if bug == "odd_byte_from_the_low_half" else word >> 8, 8)
                        if bug == "lsb_first":
                            plain[i:] = [b for j in range(i, len(plain), 8) for b in plain[j:j + 8][::-1]]
                    if i == data_end and len(plain) == data_end:
                        covered = [b for j, b in enumerate(plain) if bug != "crc_without_the_data" or j < 19]
                        plain = plain + _bits(_crc15(covered), 15)
                    bit = plain[i]
                    i += 1
                stuffed = run == 0 and last is not None
                run = run + 1 if bit == last else 1
                last = bit
                if stuffed and bug == "a_stuff_bit_does_not_count":
                    run = 0
                seen = yield from send(bit)
                if i <= 13 and bit and not seen and bug != "goes_on_after_lost_arbitration":
                    lost = True
                    if bug == "stops_one_bit_late":
                        yield from send(0)
                        chip.pin(sof + 120 * k, tx, 1)
                    break
            if lost:
                while taken < (count + 1) // 2 and bug != "leaves_the_words_in_tx":
                    yield _word(chip)
                    chip.tx.popleft()
                    taken += 1
                chip.push((yield from _constant(chip, 3, 2)))
                break
            yield from send(1)  # CRC delimiter
            seen = yield from send(0 if bug == "drives_the_ack_slot" else 1)
            if bug == "drives_the_ack_slot":
                chip.pin(sof + 120 * k, tx, 1)
            acked = not seen or bug == "takes_every_frame_as_acknowledged"
            if not acked and not attempt and bug == "sends_again_without_an_ack":
                continue
            end = sof + 120 * k
            chip.push((yield from _constant(chip, 1 if acked else 2, 2)))
            yield end
            break


def _can_receive(chip: Chip) -> Generator:
    """TX uo[6], RX ui[7]. Hard synchronisation at SOF, then at each falling edge after a recessive look; it looks in cycle 90."""
    bug, tx = chip.bug, "uo6"
    look = {"looks_too_early": 25, "looks_too_late": 114}.get(bug, 90)
    begin, level = 0, 1

    def next_bit() -> Generator:
        nonlocal begin, level
        expected = begin + 120
        if level and bug != "no_resynchronisation":
            yield lambda: chip.ui[7] == 0 or chip.now >= expected + 8
            begin = chip.now if not chip.ui[7] else expected
        else:
            begin = expected
        yield begin + look
        level = chip.ui[7]
        return level

    chip.pin(chip.now + 20, SCRATCH, 0)
    idle = 1317 if bug == "waits_1317_for_an_idle_bus" else 1200
    yield from _idle(chip, idle)  # 10 bit times: more than the 8 inside a good frame, less than the 11 before the next one
    while True:
        yield lambda: chip.ui[7] == 0
        begin = sof = chip.now
        yield begin + look
        level = chip.ui[7]
        if level and bug != "takes_a_pulse":
            continue
        plain, run, last, size, dlc, wire = [0], 1, 0, None, 0, 0
        held: list[int] = []

        def report(word: int) -> None:
            (held.append if bug == "reports_a_word_after_the_next_bit" else chip.push)(word)

        while True:
            bit = yield from next_bit()
            wire += 1
            if run == 5:
                if bit == last and bug != "ignores_a_stuff_error":
                    plain = None
                    break
                run, last = 1, bit
                for word in held:
                    chip.push(word)
                held.clear()
                if len(plain) == size:
                    break
                continue
            run = run + 1 if bit == last else 1
            last = bit
            plain.append(bit)
            for word in held:
                chip.push(word)
            held.clear()
            n, data = len(plain), 8 * dlc
            if n == 12:
                report(int("".join(map(str, plain[1:12]))[::-1 if bug == "lsb_first" else 1], 2))
            if n == 19:
                dlc = min(int("".join(map(str, plain[15:19])), 2), 8)
                size = 34 + 8 * dlc
                report(dlc)
            elif 19 < n <= 19 + data and ((n - 19) % 16 == 0 or n == 19 + data):
                part = plain[n - ((n - 19) % 16 or 16):n]
                value = int("".join(map(str, part))[::-1 if bug == "lsb_first" else 1], 2)
                report(value << 8 if bug == "odd_byte_in_the_high_half" and len(part) == 8 else value)
            if n == size and (run < 5 or bug == "no_stuff_bit_after_the_crc"):
                break
        if plain is None:
            chip.push((yield from _constant(chip, 3, 2)))
            if bug != "listens_at_once_after_a_stuff_error":
                yield from _idle(chip, idle)
            continue
        good = _crc15(plain[:-15]) == int("".join(map(str, plain[-15:])), 2)
        yield from next_bit()  # CRC delimiter
        slot = max(chip.now + 12, sof + 120 * (wire + 2)) if bug == "counts_the_ack_from_the_start" else begin + 126
        if (good or bug == "acks_a_wrong_crc") and bug != "never_acknowledges":
            chip.pin(slot, tx, 0)
            chip.pin(slot + (240 if bug == "holds_the_ack_too_long" else 120), tx, 1)
        yield begin + 214
        chip.push((yield from _constant(chip, 1 if good else 2, 2)))
        yield begin + 370
        yield from _idle(chip, 1440 if bug == "not_ready_for_the_next_frame" else 720)


def _look(chip: Chip, cycle: int, view: str, k: int) -> list[int]:
    """A list that gets the level of a pin in this cycle, now or later, while the program goes on."""
    box: list[int] = []
    chip.after(cycle + 1, lambda: box.append(getattr(chip, view)[k]))
    return box


def _jtag(chip: Chip) -> Generator:
    """The controller: TCK uio[5], TMS uio[6], TDI uio[7], TDO ui[2] (jtag.md)."""
    bug, half = chip.bug, 30 // chip.speed
    for k, (name, level) in enumerate((("uio5", 0), ("uio6", 1), ("uio7", 1))):
        chip.pin(chip.now + 20 + (4 * k if bug == "takes_its_pins_one_by_one" else 0), name, level)
    low = chip.now + 20  # TCK is 0 from here on; the next rising edge is `half` later or more

    def clock(tms: int, tdi: int = 1, rest: bool = False) -> Generator:
        """One clock from a falling edge to the next one. Where TCK may rest, TMS and TDI move only after it. Returns the look at TDO."""
        nonlocal low
        at = max(low, chip.now + (212 if bug == SLOW else 12)) if rest else low
        delay = half if bug == "moves_at_the_rising_edge" else 0
        chip.pin(at + delay, "uio6", tms)
        chip.pin(at + delay, "uio7", tdi)
        chip.pin(at + half, "uio5", 1)
        low = at + 2 * half
        chip.pin(low, "uio5", 0)
        seen = _look(chip, at + half + {"looks_too_early": -2, "looks_at_the_falling_edge": half, "looks_too_late": half + 1}.get(bug, 0), "ui", 2)
        yield low - 13
        return seen

    while True:
        yield lambda: chip.tx and chip.now >= low
        word = chip.tx.popleft()
        op, n = word >> 12, word & (0xFF if bug == "counts_to_255" else 0xFFF)
        if op == 0:
            ones = 4 if bug == "four_ones" else 5
            for k in range(ones):
                yield from clock(1, rest=k == 0)
            yield from clock(0)
        elif op == 3:
            for k in range(n):
                yield from clock(0, rest=k == 0)
        else:
            way = (1, 1, 0, 0) if op == 1 and bug != "knows_only_data_registers" else (1, 0, 0)
            for k, tms in enumerate(way):
                yield from clock(tms, rest=k == 0)
            seen: list[list[int]] = []
            last = n + (bug == "one_bit_more")

            def store() -> Generator:
                """The word so far, when the last look is done and there is room."""
                yield lambda: all(seen) and (len(chip.rx) < 4 or bug == "loses_a_word")
                levels = [0] * (16 - len(seen)) * (bug == "result_in_the_high_bits") + [box[0] for box in seen]
                chip.push(sum(level << k for k, level in enumerate(levels[::-1] if bug == "result_backwards" else levels)))
                seen.clear()

            data = 0
            for k in range(last):
                if k % 16 == 0:
                    if k:
                        yield from store()
                    if bug != "goes_on_without_a_word":
                        yield _word(chip)
                    data = chip.tx.popleft() if chip.tx else 0
                bit = data >> (15 - k % 16 if bug == "msb_first" else k % 16) & 1
                seen.append((yield from clock(int(k == last - 1 and bug != "shifts_once_more"), bit, rest=k % 16 == 0)))
            yield from store()
            if bug == "shifts_once_more":
                yield from clock(1, rest=True)
            yield from clock(1, rest=True)
            yield from clock(0)


def _ps2(chip: Chip) -> Generator:
    """The device: CLK uio[2], DATA uio[3], both only pulled low or released (ps2.md)."""
    bug, quarter = chip.bug, 1200 // chip.speed
    look = 5 * quarter // 6
    free = 1 if bug == "drives_a_one" else None
    waiting: int | None = None  # the byte that is still to be sent

    def stopped(rise: int) -> Generator:
        """Look at CLK in the high half after `rise`; True and both lines free if the host holds it."""
        yield rise + look
        if chip.pad[2] or bug == "ignores_the_host":
            return False
        chip.pin(chip.now + 12, "uio3", free)
        return True

    def send(byte: int) -> Generator:
        """True when the 11th falling edge was made."""
        order = range(7, -1, -1) if bug == "msb_first" else range(8)
        bits = [0, *(byte >> k & 1 for k in order), 1 - byte.bit_count() % 2 ^ int(bug == "even_parity"), 1]
        fall, seen = chip.now + 12 + quarter, 0
        for k, bit in enumerate(bits):
            chip.pin(fall - quarter, "uio3", free if bit else 0)
            chip.pin(fall, "uio2", 0)
            chip.pin(fall + 2 * quarter, "uio2", free)
            yield fall
            seen |= chip.pad[3] << k
            yield fall + 2 * quarter
            if k < 10:
                if (yield from stopped(fall + 2 * quarter)):
                    if bug == "reports_a_stopped_byte":
                        chip.push(seen)
                    return bug == "ten_clocks_are_enough" and k == 9 or bug == "forgets_a_stopped_byte"
            fall += 4 * quarter
        yield chip.now + (5 * quarter if bug == SLOW else 4)
        if bug == "sends_again_after_the_last_edge" and not chip.pad[2]:
            return False
        chip.push(seen)
        return True

    def receive() -> Generator:
        fall = chip.now + (10 if bug == SLOW else 1) * quarter - (chip.now - high if bug == SLOW else 0)
        seen = [_look(chip, chip.now + 1, "pad", 3)]
        # looks at DATA, from the rising edge: the program decides after the one at the stop bit whether to acknowledge, so that one comes earlier
        after = {"looks_too_early": 4 - 2 * quarter, "looks_at_the_rising_edge": 1, "looks_too_late": 2 * quarter + 30, SLOW: quarter}.get(bug, quarter // 2)
        at_stop = after if bug == "looks_too_late" else min(after, look)
        odd = lambda: sum(box[0] for box in seen[1:10]) % 2  # noqa: E731
        rise = 0

        def clock() -> Generator:
            nonlocal fall, rise
            rise = fall + 2 * quarter
            chip.pin(fall, "uio2", 0)
            chip.pin(rise, "uio2", free)
            yield fall
            fall += 4 * quarter

        for k in range(1, 11):
            yield from clock()
            seen.append(_look(chip, rise + (after if k < 10 else at_stop), "pad", 3))
            if (yield from stopped(rise)):
                if bug == "reports_a_stopped_byte":
                    chip.push(sum(box[0] << i for i, box in enumerate(seen) if box))
                return
        data = [chip.pad[3]]  # DATA at the stop bit
        while not data[0] and bug != "acknowledges_a_low_stop_bit":
            yield from clock()
            if (yield from stopped(rise)) and bug != "ignores_the_host_in_added_clocks":
                return
            data = [chip.pad[3]]
        if bug == "hides_a_low_stop_bit":
            seen[10] = data  # the look that showed 1
        if bug != "no_acknowledge" and (bug != "refuses_wrong_parity" or odd()):
            chip.pin(rise + quarter, "uio3", 0)
        yield from clock()
        hold = quarter * (4 if bug == "acknowledges_too_long" else 1)
        yield rise
        chip.pin(rise + hold, "uio3", free)
        seen.append(_look(chip, rise + hold + quarter // 2, "pad", 3))
        yield lambda: all(seen)
        if bug != "refuses_wrong_parity" or odd():
            chip.push(sum(box[0] << i for i, box in enumerate(seen)))

    def ready() -> bool:
        return waiting is not None or bool(chip.tx)

    if bug == "drives_a_one":
        chip.pin(chip.now + 20, "uio2", 1)
        chip.pin(chip.now + 20, "uio3", 1)
        yield chip.now + 21
    while True:
        yield lambda: chip.pad[2] == 1
        high = chip.now
        idle = high + {"sends_too_soon": 2, SLOW: 7}.get(bug, 3) * quarter
        if bug == "forty_microseconds_and_its_instructions":
            idle = high + 2 * quarter + 200
        if bug != "sees_no_stop_while_idle":
            yield lambda: not chip.pad[2] or not chip.pad[3] or ready() and chip.now >= idle
        else:
            yield lambda: not chip.pad[3] and chip.pad[2] or ready() and chip.now >= idle
        if not chip.pad[2] and bug != "sees_no_stop_while_idle":
            continue
        if not chip.pad[3] and not (bug == "sends_before_a_request" and ready()):
            yield from receive()
        else:
            waiting = chip.tx.popleft() if waiting is None else waiting
            if (yield from send(waiting)):
                waiting = None


def _usb(chip: Chip) -> Generator:
    """The sender: D+ uio[4], D- uio[5] (usb.md). It works out the PID, the check bits and the stuffed bits."""
    bug = chip.bug
    free = 0
    full_speed = bug == "levels_of_full_speed"

    def lines(at: int, dp: int | None, dm: int | None) -> None:
        chip.pin(at, "uio4", dp)
        chip.pin(at + (4 if bug == "one_line_late" else 0), "uio5", dm)

    while True:
        yield _word(chip)
        if bug == SLOW:
            yield chip.now + 690
        head = chip.tx.popleft()
        pid, count = head & 15, head >> 8 & 0x7F
        at = max(free, chip.now + (300 if bug == SLOW else 20))
        j, ones = True, 0

        def bit(value: int, last: bool = False) -> None:
            nonlocal at, j, ones, check
            stuffs = value and ones == (4 if bug == "stuffs_after_five" else 5) and bug != "never_stuffs"
            for level in (value, 0) if stuffs and not (last and bug == "no_stuffed_bit_at_the_end") else (value,):
                if not level:
                    j = not j
                ones = ones + 1 if level else 0
                lines(at, int(j == full_speed), int(j != full_speed))
                at += 40
            if stuffs and bug == "check_bits_over_stuffed_bits":
                check = check >> 1 ^ (polynomial if check & 1 else 0)

        inverse = pid if bug == "pid_without_inverse" else 15 - pid
        width, polynomial = {1: (5, 0x14), 3: (16, 0xA001)}.get(pid & 3, (0, 0))
        check = 0 if bug == "check_bits_start_at_zero" else (1 << width) - 1
        for k in range(16):
            bit((0x80 | (pid | inverse << 4) << 8) >> k & 1)
        word = 0
        for k in range(count):
            if k % 16 == 0:
                yield at - 30
                word = chip.tx.popleft() if chip.tx else 0
                if bug == "odd_byte_from_the_high_half" and count - k == 8:
                    word >>= 8
            value = word >> (15 - k % 16 if bug == "msb_first" else k % 16) & 1
            check = check >> 1 ^ (polynomial if (check ^ value) & 1 else 0)
            bit(value)
        ones = 0 if bug == "counts_ones_in_each_field" else ones
        for k in range(width):
            bit((check if bug == "check_bits_not_inverted" else ~check) >> k & 1, k == width - 1)
        lines(at, 0, 0)
        at += 40 if bug == "short_end" else 80
        lines(at, int(full_speed), int(not full_speed))
        yield at + 20
        seen = chip.pad[4] | chip.pad[5] << 1
        if bug != "never_lets_go":
            lines(at + 40, None, None)
        if bug == SLOW:
            yield at + 390
        chip.push(seen)
        free = at + (60 if bug == "next_packet_too_soon" else 80)


PROGRAMS = {"onewire": _onewire, "swd": _swd, "dali": _dali, "nec": _nec, "nec_send": _nec_send, "mdio": _mdio, "mil1553": _mil1553,
            "can_send": _can_send, "can_receive": _can_receive, "jtag": _jtag, "ps2": _ps2, "usb": _usb}


def simulate(scenario: dict, host, bug: str | None = None, alive: bool = True) -> PinTrace:
    """Run the stand-in against the peers of `scenario` in plain Python. `host` is a SurpriseHost. Ends after `max_cycles`."""
    protocol = Path(scenario["program"]).stem
    chip = Chip(protocol, host.speed, bug)
    ui = [0xDD >> k & 1 for k in range(8)]  # REST of the loader
    before = 3
    names = [f"{v}[{k}]" for v in ("ui_in", "uo_out", "uio_oe", "uio_out", "peer_oe", "peer_out", "conflict", "uio") for k in range(8)]
    log = {name: bytearray() for name in names}
    peers = []
    for p in scenario.get("peers", ()):
        if p["kind"] == "uart_sender":
            peers.append((_Uart(p["config"]), p["pins"]))
        else:
            peers.append((DEVICES[p["kind"]](p["config"]), p["pins"]))
    drive: dict[str, int | None] = {pins[role]: level for d, pins in peers for role, level in d.rest().items()}
    uo, out, oe = [1] * 8, [0] * 8, [0] * 8
    levels = host.levels
    shown, same = (0,) * 48, 0

    def flush() -> None:
        """Write the levels that held for the last `same` cycles."""
        ui, uo, oe, out, poe, pout = (shown[k:k + 8] for k in range(0, 48, 8))
        conflict = [int(a and b and c != d) for a, b, c, d in zip(oe, poe, out, pout)]
        pad = [o if e else p if q else 1 for o, e, p, q in zip(out, oe, pout, poe)]
        for name, level in zip(names, (*shown, *conflict, *pad)):
            log[name].extend(b"01"[level:level + 1] * same)

    for n in range(-before, scenario["max_cycles"] + 1):
        if n >= 0:
            for k, level in levels.get(n - 2, {}).items():
                ui[k] = level
        pad, poe, pout = [1] * 8, [0] * 8, [0] * 8
        for pin, level in drive.items():
            k = int(pin[-2])
            if pin.startswith("ui_in"):
                ui[k] = 1 if level is None else level
            elif level is not None:
                poe[k], pout[k] = 1, level
        for k in range(8):
            pad[k] = out[k] if oe[k] else pout[k] if poe[k] else 1
        state = (*ui, *uo, *oe, *out, *poe, *pout)
        if state == shown:
            same += 1
        else:
            flush()
            shown, same = state, 1
        if n < 0:
            continue
        views = {"ui_in": ui, "uo_out": uo, "uio": pad}
        for d, pins in peers:
            seen = {role: views[pins[role].split("[")[0]][int(pins[role][-2])] for role in d.reads}
            for role, level in d.step(seen).items():
                drive[pins[role]] = level
        if alive:
            uo, out, oe = (list(v) for v in chip.step(n, ui, pad))
    flush()
    text = {name: line.decode() for name, line in log.items()}
    text["rst_n"] = "0" * before + "1" * (len(text["uio[0]"]) - before)
    return PinTrace.from_levels(text)


class _Uart:
    """The uart_sender of oracle/peers.py for 8N1 and a whole number of cycles per bit, without a simulator."""

    reads = ()

    def __init__(self, config: dict) -> None:
        self.line, self.now, self.level = {}, 0, 1
        at = config["delay_cycles"] + 1  # as test/programs/README.md: the peer pulls the line low delay + 1 cycles after the end of reset
        for byte in config["bytes"]:
            for level in [0, *(byte >> i & 1 for i in range(8)), 1]:
                self.line[at] = level
                at += config["cycles_per_bit"]

    def rest(self) -> dict:
        return {"data": 1}

    def step(self, _levels: dict) -> dict:
        self.now += 1
        self.level = self.line.get(self.now, self.level)
        return {"data": self.level}
