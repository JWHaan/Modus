"""A stand-in for the chip with its programs, to try the scenarios of W13 before the programs exist.

It behaves as spec/architecture.md section 7 (host link) and test/surprise/README.md (programs) ask, but it is written in Python, cycle by
cycle, and proves nothing about the chip. A scenario that it cannot pass is wrong. `bug` gives it a known mistake, which the scenarios must notice.
`simulate` needs no simulator; test_standin.py also plays one scenario of each protocol in Icarus and Verilator, with the real benches and peers.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Generator, Iterator
from pathlib import Path

from oracle import devices
from oracle.trace import PinTrace

DEVICES = {"onewire_device": "OneWireDevice", "swd_target": "SwdTarget", "dali_gear": "DaliGear", "nec_remote": "NecRemote"}
THREAD = 2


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
        return 0x40 | counts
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


PROGRAMS = {"onewire": _onewire, "swd": _swd, "dali": _dali, "nec": _nec, "nec_send": _nec_send}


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
            peers.append((getattr(devices, DEVICES[p["kind"]])(p["config"]), p["pins"]))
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
