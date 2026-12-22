"""Reference waveforms for the oracle's own tests, clean or with one named defect.

Written from the protocol specifications without using any code of the checkers, so that a mistake in
one of the two shows up as a disagreement. Generators return levels for `PinTrace.from_levels`.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

Levels = dict[str, list[int | str]]

RESET_CYCLES = 3
IDLE_CYCLES = 20

UART_DEFECTS = ("slow_by_one", "fast_by_one", "slow_2_percent", "fast_2_percent", "late_edge", "missing_stop",
                "short_stop", "bad_parity", "glitch", "short_start", "x_bit", "wrong_bit", "reversed_bits",
                "extra_byte", "missing_byte", "stops_mid_byte", "trace_cut", "idle_low", "inverted")
SPI_DEFECTS = ("wrong_edge", "early_data", "slow_clock", "one_long_half", "extra_clock", "missing_clock", "cs_early",
               "cs_with_clock", "clock_while_deselected", "wrong_idle", "x_bit", "wrong_mosi", "wrong_miso",
               "miso_late", "miso_unstable", "extra_word", "missing_word", "extra_frame", "missing_frame",
               "trace_cut", "cs_low_at_start")
I2C_DEFECTS = ("sda_change_while_high", "missing_ack", "unexpected_ack", "missing_stop", "drives_high", "contention",
               "extra_byte", "missing_byte", "wrong_address", "wrong_data", "extra_clock_when_idle", "stop_mid_byte",
               "extra_transfer", "missing_transfer", "wrong_end", "trace_cut", "x_bit", "bus_low_at_start")
# These keep every minimum time and every bit, so only exact timing tells them from a clean bus.
I2C_EXACT_DEFECTS = ("long_low", "long_low_while_stretched", "pulls_scl_while_stretched", "long_high", "late_data",
                     "early_data", "late_ack_release", "keeps_ack_low", "sda_pulse_while_acked", "sda_twice",
                     "long_start_hold", "long_restart_setup", "long_restart_hold", "long_stop_setup", "long_bus_free",
                     "late_first_start")
SETTLE_DEFECTS = ("late", "wiggles", "never")


def uart(pin: str, data: list[int], *, cycles_per_bit: int | float, data_bits: int = 8, parity: str = "none",
         stop_bits: int = 1, lsb_first: bool = True, gap: int = 0, defect: str | None = None) -> Levels:
    """Frames separated by `gap` idle cycles. Defects sit in the first byte unless that makes no sense."""
    _known(defect, UART_DEFECTS)
    period = Decimal(str(cycles_per_bit))
    period = {"slow_by_one": period + 1, "fast_by_one": period - 1, "slow_2_percent": period * Decimal("1.02"),
              "fast_2_percent": period * Decimal("0.98")}.get(defect, period)
    data = list(data)
    if defect == "extra_byte":
        data.append(data[-1])
    elif defect == "missing_byte":
        data.pop()
    elif defect == "wrong_bit":
        data[0] ^= 1 << (data_bits // 2)
    if defect == "reversed_bits":
        lsb_first = not lsb_first

    line: list[int | str] = [1] * IDLE_CYCLES
    for n, value in enumerate(data):
        frame: list[int] = [0]
        order = range(data_bits) if lsb_first else reversed(range(data_bits))
        frame += [value >> i & 1 for i in order]
        if parity != "none":
            odd_ones = bin(value).count("1") % 2 == 1
            bit = int(odd_ones) if parity == "even" else int(not odd_ones)
            frame.append(1 - bit if defect == "bad_parity" and n == 0 else bit)
        frame += [0 if defect == "missing_stop" and n == 0 else 1] * stop_bits
        cells = [[bit] * (_nearest(period * (k + 1)) - _nearest(period * k)) for k, bit in enumerate(frame)]
        if n == 0:
            _damage_uart_frame(cells, defect)
        line += [level for cell in cells for level in cell]
        if n == 0 and defect == "stops_mid_byte":
            break
        line += [1] * gap
    if defect == "trace_cut":
        line = line[:len(line) - gap - int(period * (stop_bits + 2))]
    else:
        line += [1] * (IDLE_CYCLES + int(12 * period))
    if defect == "inverted":
        line = [1 - level for level in line]
    if defect == "idle_low":
        line[:IDLE_CYCLES // 2] = [0] * (IDLE_CYCLES // 2)
    return _with_reset({pin: line}, idle={pin: line[0]})


def _damage_uart_frame(cells: list[list[int | str]], defect: str | None) -> None:
    middle = len(cells[2]) // 2
    if defect == "late_edge":  # stretch the bit before the first level change by one cycle
        k = next(i for i in range(1, len(cells)) if cells[i][0] != cells[i - 1][0])
        cells[k][0] = cells[k - 1][0]
    elif defect == "short_stop":
        cells[-1].pop()
    elif defect == "glitch":
        cells[2][middle] = 1 - cells[2][middle]
    elif defect == "short_start":  # a spike instead of a start bit
        cells[:] = [[0] + [1] * sum(map(len, cells))]
    elif defect == "x_bit":
        cells[2][middle] = "x"
    elif defect == "stops_mid_byte":
        del cells[4:]


def spi(pins: dict[str, str], frames: list[dict[str, list[int]]], *, mode: int, half_period: int, bits: int = 8,
        msb_first: bool = True, miso_delay: int = 0, gap: int = 9, defect: str | None = None) -> Levels:
    """`pins` maps cs, sck, mosi and miso to pin names. MISO appears `miso_delay` cycles after its edge."""
    _known(defect, SPI_DEFECTS)
    rest, active = (0, 1) if mode in (0, 1) else (1, 0)
    late_phase = mode in (1, 3)
    frames = [{k: list(v) for k, v in frame.items()} for frame in frames]
    if defect == "extra_frame":
        frames.append(frames[-1])
    elif defect == "missing_frame":
        frames.pop()
    elif defect in ("wrong_mosi", "wrong_miso"):
        frames[0][defect[-4:]][0] ^= 1
    elif defect == "extra_word":
        frames[0] = {k: v + v[-1:] for k, v in frames[0].items()}
    elif defect == "missing_word":
        frames[0] = {k: v[:-1] for k, v in frames[0].items()}

    cs, sck, mosi, miso = _Line(1), _Line(rest), _Line(0), _Line(1)
    lines = (cs, sck, mosi, miso)

    def hold(cycles: int) -> None:
        for one in lines:
            one.hold(cycles)

    hold(IDLE_CYCLES)
    if defect == "clock_while_deselected":
        sck.now = active
        hold(half_period)
        sck.now = rest
        hold(half_period)
    if defect == "wrong_idle":
        for i in range(IDLE_CYCLES):
            sck.past[i] = active
        sck.now = active
        hold(1)
    for n, frame in enumerate(frames):
        out = _serial(frame["mosi"], bits, msb_first)
        back = _serial(frame["miso"], bits, msb_first)
        first = n == 0
        if first and defect == "missing_clock":
            out, back = out[:-1], back[:-1]
        elif first and defect == "extra_clock":
            out, back = out + [0], back + [0]
        cs.now = 0
        if late_phase or (first and defect == "cs_with_clock"):
            # With CPHA 1 the first clock edge shifts out the first bit, so CS leads by half a period.
            hold(0 if first and defect == "cs_with_clock" else half_period)
        for i, (a, b) in enumerate(zip(out, back)):
            halves = (active, rest) if late_phase else (rest, active)
            if first and defect == "cs_with_clock" and not late_phase and i == 0:
                halves = (active,)
            mosi.now, miso.now = a, b
            for level in halves:
                sck.now = level
                hold(half_period + (defect == "slow_clock" or (first and defect == "one_long_half" and i == 2)))
            if first and defect == "cs_early" and i == len(out) - 2:
                cs.now = 1
        sck.now = rest
        if not late_phase:
            hold(half_period)
        cs.now = 1
        mosi.now, miso.now = 0, 1
        hold(gap)
    hold(IDLE_CYCLES)

    waves = {"cs": cs.past, "sck": sck.past, "mosi": mosi.past, "miso": miso.past}
    waves["miso"] = _delayed(waves["miso"], miso_delay)
    if defect == "wrong_edge":  # data moves on the edge on which it is sampled
        waves["mosi"] = _delayed(waves["mosi"], half_period)
    elif defect == "early_data":
        waves["mosi"] = waves["mosi"][1:] + [0]
    elif defect == "miso_late":
        waves["miso"] = _delayed(waves["miso"], half_period - miso_delay)
    elif defect == "miso_unstable":  # changes in the very cycle of the first sampling edge
        at = [i for i in range(1, len(sck.past)) if sck.past[i] != sck.past[i - 1]][1 if late_phase else 0]
        waves["miso"][at] = 1 - waves["miso"][at - 1]
    elif defect == "x_bit":
        waves["mosi"][waves["cs"].index(0) + 2 * half_period] = "x"
    elif defect == "cs_low_at_start":
        waves["cs"][:IDLE_CYCLES // 2] = [0] * (IDLE_CYCLES // 2)
    elif defect == "trace_cut":
        end = len(cs.past) - IDLE_CYCLES - gap - 2 * half_period
        waves = {k: v[:end] for k, v in waves.items()}
    levels = {pin: waves[role] for role, pin in pins.items()}
    return _with_reset(levels, idle={pin: wave[0] for pin, wave in levels.items()})


@dataclass(frozen=True)
class I2cTiming:
    """Durations in clock cycles."""

    low: int
    high: int
    hold_start: int
    setup_start: int
    setup_stop: int
    bus_free: int
    setup_data: int  # from the SDA change to the rising SCL edge


def i2c(scl_bit: int, sda_bit: int, transfers: list[dict], timing: I2cTiming, *, stretch: int = 0,
        defect: str | None = None) -> Levels:
    """Transfers as in a scenario. Bits are pads uio[n]; the design under test is the controller.

    `stretch` keeps SCL low for that long after the controller let go of it, once after each byte.
    """
    _known(defect, I2C_DEFECTS + I2C_EXACT_DEFECTS)
    transfers = [{**t, "data": list(t["data"]), "acks": list(t["acks"])} for t in transfers]
    head = transfers[0]
    if defect == "missing_ack":
        head["acks"][0] = False
    elif defect == "unexpected_ack":
        head["acks"][-1] = not head["acks"][-1]
    elif defect == "extra_byte":
        head["data"].append(0x3C)
        head["acks"].append(True)
    elif defect == "missing_byte":
        head["data"].pop()
        head["acks"].pop()
    elif defect == "wrong_address":
        head["address"] ^= 0x04
    elif defect == "wrong_data":
        head["data"][0] ^= 0x10
    elif defect == "wrong_end":
        head["end"] = {"stop": "restart", "restart": "stop"}[head["end"]]
    elif defect == "extra_transfer":
        transfers.append(transfers[-1])
    elif defect == "missing_transfer":
        transfers.pop()
        transfers[-1]["end"] = "stop"

    bus = _I2cBus(timing, defect)
    bus.hold(IDLE_CYCLES + (defect == "late_first_start"))
    if defect == "extra_clock_when_idle":
        bus.scl = 0
        bus.hold(timing.low)
        bus.scl = 1
        bus.hold(timing.high)
    fresh = True
    for t, transfer in enumerate(transfers):
        if fresh:
            bus.start()
        reading = transfer["rw"] == "read"
        for i, byte in enumerate([transfer["address"] * 2 + int(reading), *transfer["data"]]):
            from_target = reading and i > 0
            for place in range(7, -1, -1):
                bus.special = {(0, 1, 6): "sda_change_while_high", (0, 1, 5): "x_bit",
                               (0, 1, 3): "stop_mid_byte", (0, 0, 6): "bit", (0, 0, 3): "same_bit"}.get((t, i, place), "")
                bus.bit(byte // 2**place % 2, by_target=from_target)
                if bus.stopped:
                    return bus.levels(scl_bit, sda_bit)
            bus.special = "ack" if (t, i) == (0, 0) else ""
            bus.bit(0 if transfer["acks"][i] else 1, by_target=not from_target)
            bus.special = ""
            bus.stretch = stretch
        if t == len(transfers) - 1 and defect == "missing_stop":
            bus.hold(timing.low)
            break
        fresh = transfer["end"] == "stop"
        if fresh:
            bus.stop()
        else:
            bus.restart()
    bus.hold(IDLE_CYCLES + timing.bus_free)
    levels = bus.levels(scl_bit, sda_bit)
    if defect == "trace_cut":
        end = len(levels["rst_n"]) - IDLE_CYCLES - 2 * timing.bus_free - 12 * (timing.low + timing.high)
        levels = {pin: wave[:end] for pin, wave in levels.items()}
    elif defect == "bus_low_at_start":
        pad = levels[f"uio[{scl_bit}]"]
        pad[:IDLE_CYCLES // 2] = [0] * (IDLE_CYCLES // 2)
    return levels


class _I2cBus:
    """Open-drain bus: each side pulls low or lets go; the pad is low if anyone pulls."""

    def __init__(self, timing: I2cTiming, defect: str | None) -> None:
        self.timing, self.defect = timing, defect
        self.scl, self.sda, self.sda_by_target = 1, 1, False
        self.stretch = 0
        self.special = ""
        self.stopped = False
        self.rows: list[tuple] = []  # pad scl, pad sda, oe scl, oe sda, out sda, conflict sda

    def hold(self, cycles: int, scl_by_target: bool = False, pad_sda: str | None = None, push: bool = False,
             fight: bool = False, pull_sda: int | None = None) -> None:
        """`pull_sda` overrides whether the controller pulls SDA."""
        if pull_sda is None:
            pull_sda = int(self.sda == 0 and not self.sda_by_target)
        row = (self.scl, self.sda if pad_sda is None else pad_sda, int(self.scl == 0 and not scl_by_target),
               int(pull_sda or push or fight), int(push or fight), int(fight))
        self.rows += [row] * cycles

    def _low_phase(self, level: int, by_target: bool) -> None:
        t = self.timing
        here = self._defect_here
        before = t.low - t.setup_data + here("bit", "late_data") - here("bit", "early_data")
        self.scl = 0
        self.hold(before)
        self.sda, self.sda_by_target = level, by_target
        if here("ack", "late_ack_release"):  # the target pulls already, so SDA stays low on the wire
            self.hold(1, pull_sda=1)
            before += 1
        elif here("same_bit", "sda_twice"):
            self.sda = 1 - level
            self.hold(1)
            self.sda = level
            before += 1
        self.hold(t.low - before + here("bit", "long_low"), pull_sda=1 if here("ack", "keeps_ack_low") else None)
        if self.stretch:
            late = self.defect == "long_low_while_stretched"
            self.hold(late)
            self.hold(self.stretch // 2, scl_by_target=True)
            self.hold(self.defect == "pulls_scl_while_stretched")
            self.hold(self.stretch - self.stretch // 2 - late, scl_by_target=True)
            self.stretch = 0

    def _defect_here(self, place: str, defect: str) -> bool:
        return self.special == place and self.defect == defect

    def start(self, defect: str = "long_start_hold") -> None:
        self.sda, self.sda_by_target = 0, False
        self.hold(self.timing.hold_start + (self.defect == defect))

    def bit(self, level: int, by_target: bool) -> None:
        t = self.timing
        special = self.special if self.special == self.defect else ""
        self._low_phase(level, by_target)
        self.scl = 1
        if special == "sda_change_while_high":
            self.hold(t.high // 2)
            self.sda = 1 - self.sda
            self.hold(t.high - t.high // 2)
        elif special == "stop_mid_byte":
            self.sda = 0
            self.rows[-t.setup_data:] = [(0, 0, 1, 1, 0, 0)] * t.setup_data
            self.hold(t.setup_stop)
            self.sda = 1
            self.hold(IDLE_CYCLES + t.bus_free)
            self.stopped = True
        elif special == "x_bit":
            self.hold(1)
            self.hold(1, pad_sda="x")
            self.hold(t.high - 2)
        elif self._defect_here("ack", "sda_pulse_while_acked"):
            self.hold(t.high // 2)
            self.hold(1, pull_sda=1)
            self.hold(t.high - t.high // 2 - 1)
        else:
            # The design pushes a 1 instead of letting go; against an ACK that is a fight.
            push = self.defect == "drives_high" and level == 1 and not by_target
            self.hold(t.high + self._defect_here("bit", "long_high"), push=push,
                      fight=self._defect_here("ack", "contention"),
                      pull_sda=1 if self._defect_here("ack", "keeps_ack_low") else None)

    def restart(self) -> None:
        self._low_phase(1, by_target=False)
        self.scl = 1
        self.hold(self.timing.setup_start + (self.defect == "long_restart_setup"))
        self.start("long_restart_hold")

    def stop(self) -> None:
        self._low_phase(0, by_target=False)
        self.scl = 1
        self.hold(self.timing.setup_stop + (self.defect == "long_stop_setup"))
        self.sda = 1
        self.hold(self.timing.bus_free + (self.defect == "long_bus_free"))

    def levels(self, scl_bit: int, sda_bit: int) -> Levels:
        pad_scl, pad_sda, oe_scl, oe_sda, out_sda, conflict = map(list, zip(*self.rows))
        zeros = [0] * len(pad_scl)
        waves = {f"uio[{scl_bit}]": pad_scl, f"uio[{sda_bit}]": pad_sda,
                 f"uio_oe[{scl_bit}]": oe_scl, f"uio_oe[{sda_bit}]": oe_sda,
                 f"uio_out[{scl_bit}]": zeros, f"uio_out[{sda_bit}]": out_sda,
                 f"conflict[{scl_bit}]": zeros, f"conflict[{sda_bit}]": conflict}
        return _with_reset(waves, idle={pin: wave[0] for pin, wave in waves.items()})


def unsettled(levels: Levels, pin: str, idle: int, cycles: int, defect: str | None = None) -> Levels:
    """The same waveform, but `pin` has the wrong level for `cycles` cycles after reset.

    late: for one cycle more; wiggles: it falls back once after two good cycles; never: for ever.
    """
    _known(defect, SETTLE_DEFECTS)
    wave = list(levels[pin])
    start = levels["rst_n"].index(1)
    length = {"late": cycles + 1, "never": len(wave) - start}.get(defect, cycles)
    wave[:start + length] = [1 - idle] * (start + length)
    if defect == "wiggles":
        wave[start + length + 2] = 1 - idle
    return {**levels, pin: wave}


def random_words(seed: int, count: int, bits: int) -> list[int]:
    rng = random.Random(seed)
    return [rng.randrange(1 << bits) for _ in range(count)]


def write_vcd(path: Path, levels: Levels, *, half_clock: int = 5, timescale: str = "1ns", output_delay: int = 0,
              glitch: tuple[str, int] | None = None) -> None:
    """Write the test bench signals as a VCD. `glitch` inverts a pin for a moment inside one cycle.

    Times count in units of `timescale`. Every change comes `output_delay` after its clock edge.
    """
    n_cycles = len(levels["rst_n"])
    vectors = ("ui_in", "uo_out", "uio_in", "uio_out", "uio_oe", "pad", "peer_oe", "peer_out", "conflict")
    names = {"clk": "!", "rst_n": '"', **{name: chr(ord("#") + i) for i, name in enumerate(vectors)}}

    def value(name: str, cycle: int, inverted: str | None = None) -> str:
        if name == "rst_n":
            return f"{levels[name][cycle]}{names[name]}"
        text = ""
        for i in range(7, -1, -1):
            pin = f"{'uio' if name == 'pad' else name}[{i}]"
            level = str(levels[pin][cycle]) if pin in levels else "0"
            text += str(1 - int(level)) if pin == inverted else level
        return f"b{text} {names[name]}"

    signals = ["rst_n", *vectors]
    with open(path, "w") as f:
        f.write(f"$timescale {timescale} $end\n$scope module tb $end\n")
        f.write("".join(f"$var wire {1 if n in ('clk', 'rst_n') else 8} {i} {n}"
                        f"{'' if n in ('clk', 'rst_n') else ' [7:0]'} $end\n" for n, i in names.items()))
        f.write("$upscope $end\n$enddefinitions $end\n#0\n$dumpvars\n0!\n")
        previous = {name: value(name, 0) for name in signals}
        f.write("\n".join(previous.values()) + "\n$end\n")
        for cycle in range(n_cycles + 1):  # one more edge completes the last cycle
            time = (2 * cycle + 1) * half_clock
            f.write(f"#{time}\n1!\n#{time + output_delay}\n")
            if cycle < n_cycles:
                for name in signals:
                    if (now := value(name, cycle)) != previous[name]:
                        f.write(now + "\n")
                        previous[name] = now
                if glitch and glitch[1] == cycle:
                    name = "pad" if glitch[0].startswith("uio[") else glitch[0].partition("[")[0]
                    at = time + output_delay
                    f.write(f"#{at + 1}\n{value(name, cycle, glitch[0])}\n#{at + 2}\n{value(name, cycle)}\n")
            f.write(f"#{time + half_clock}\n0!\n")


class _Line:
    def __init__(self, level: int) -> None:
        self.now = level
        self.past: list[int | str] = []

    def hold(self, cycles: int) -> None:
        self.past += [self.now] * cycles


def _known(defect: str | None, allowed: tuple[str, ...]) -> None:
    if defect is not None and defect not in allowed:
        raise ValueError(f"unknown defect {defect}")


def _nearest(value: Decimal) -> int:
    return int(value.to_integral_value(ROUND_HALF_UP))


def _serial(values: list[int], bits: int, msb_first: bool) -> list[int]:
    out: list[int] = []
    for value in values:
        text = format(value, f"0{bits}b")
        out += [int(c) for c in (text if msb_first else reversed(text))]
    return out


def _delayed(wave: list, cycles: int) -> list:
    return wave[:1] * cycles + wave[:len(wave) - cycles]


def _with_reset(levels: Levels, idle: dict[str, int | str]) -> Levels:
    """Prefix a reset during which every pin already has its first level."""
    length = len(next(iter(levels.values())))
    out: Levels = {pin: [idle[pin]] * RESET_CYCLES + list(wave) for pin, wave in levels.items()}
    out["rst_n"] = [0] * RESET_CYCLES + [1] * length
    return out
