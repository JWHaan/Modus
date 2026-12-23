"""SPI checker, seen from a wire tap between controller and target.

CPOL (mode bit 1) is the idle level of SCK. CPHA (mode bit 0) selects the edges: with CPHA 0 data is
sampled on the leading edge of each clock pulse and shifted on the trailing edge, with CPHA 1 the other
way round. CS is active low. Inside a frame SCK has no pauses: edge k lies at first + k * half_period.

MOSI may change only on a shifting edge. Before the first sampling edge (the first bit must be set up)
and after the last one it is free, unless the config has `lead_cycles`, `lag_cycles` or `first_data_cycles`:
then every edge of CS, SCK and MOSI in a frame has one legal time. MISO comes from the other chip with an
unknown delay, so only setup and hold around the sampling edge are checked.
"""
from __future__ import annotations

from bisect import bisect_left

from oracle.check import ConfigError, Violation, choice, fields, hexes, idle_times, integer, items, settled, words
from oracle.trace import PinTrace

DATA_PINS = ("mosi", "miso")


def check(trace: PinTrace, start: int, pins: dict[str, str], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    c = fields(config, "spi config", ("mode", "half_period_cycles"), {
        "bits": 8, "msb_first": True, "min_setup_cycles": 1, "min_hold_cycles": 1, "tolerance_cycles": 0,
        "idle_cycles": None, "lead_cycles": None, "lag_cycles": None, "first_data_cycles": None})
    integer(c["mode"], "mode", 0, 3)
    integer(c["bits"], "bits", 1, 64)
    choice(c["msb_first"], "msb_first", (True, False))
    half = integer(c["half_period_cycles"], "half_period_cycles", 1)
    integer(c["min_setup_cycles"], "min_setup_cycles", 1, half)
    integer(c["min_hold_cycles"], "min_hold_cycles", 1, half)
    if 2 * integer(c["tolerance_cycles"], "tolerance_cycles", 0) >= half:
        raise ConfigError("tolerance_cycles must be below half of half_period_cycles")
    data_pins = {name: pins[name] for name in DATA_PINS if name in pins}
    if not data_pins:
        raise ConfigError("spi needs a mosi pin, a miso pin or both")
    expected = _expected(expect, tuple(data_pins), c["bits"])
    idle_before = idle_times(c["idle_cycles"], len(expected)) if "idle_cycles" in config else [None] * len(expected)
    for key, low in (("lead_cycles", c["min_setup_cycles"]), ("lag_cycles", c["min_hold_cycles"]), ("first_data_cycles", 0)):
        if key in config:
            integer(c[key], key, low)
    if "first_data_cycles" in config and (c["mode"] & 1 or "mosi" not in data_pins):
        raise ConfigError("first_data_cycles needs a mosi pin and mode 0 or 2; in the others SCK shifts out the first bit")
    free_from = start  # the end of reset, then the end of each frame

    cs, sck = pins["cs"], pins["sck"]
    idle = str(c["mode"] >> 1)
    start = settled(trace, start, {cs: "1", sck: idle}, settle_cycles)
    if trace.level(cs, start) != "1":
        raise Violation("SPI_CS_ACTIVE_AT_START", "CS is active when reset ends", start, cs, "1", trace.level(cs, start))
    if trace.level(sck, start) != idle:
        raise Violation("SPI_IDLE_LEVEL", "SCK is not at its idle level when reset ends", start, sck, idle,
                        trace.level(sck, start))
    cs_edges = [e.cycle for e in trace.edges(cs) if e.cycle > start]
    clock = [e.cycle for e in trace.edges(sck) if e.cycle > start]

    selects = list(zip(cs_edges[0::2], [*cs_edges[1::2], None]))
    for i, (fall, rise) in enumerate(selects):
        _deselected(trace, sck, clock, idle, free_from, fall)
        if i == len(expected):
            raise Violation("SPI_EXTRA_FRAME", f"CS falls again after the {len(expected)} expected frames", fall, cs,
                            f"{len(expected)} frames", "one more")
        gap = idle_before[i]
        if gap is not None and abs(fall - free_from - gap) > c["tolerance_cycles"]:
            raise Violation("SPI_IDLE_TIME", f"the idle time before frame {i} is off", fall, cs, f"{gap} cycles",
                            f"{fall - free_from} cycles")
        _Frame(trace, cs, sck, data_pins, c, fall, rise, clock).check(expected[i], i)
        free_from = rise
    _deselected(trace, sck, clock, idle, free_from, trace.n_cycles)
    if len(selects) < len(expected):
        raise Violation("SPI_MISSING_FRAME", f"only {len(selects)} of {len(expected)} frames were sent",
                        trace.n_cycles - 1, cs, f"{len(expected)} frames", f"{len(selects)} frames")


def _expected(expect: object, names: tuple[str, ...], bits: int) -> list[dict[str, list[int]]]:
    out = []
    for i, frame in enumerate(items(fields(expect, "spi expect", ("frames",), {})["frames"], "frames")):
        fields(frame, f"frames[{i}]", names, {})
        frame = {name: words(frame[name], f"frames[{i}].{name}", bits) for name in names}
        if len({len(v) for v in frame.values()}) != 1:
            raise ConfigError(f"frames[{i}] has mosi and miso of different length")
        out.append(frame)
    return out


def _deselected(trace: PinTrace, sck: str, clock: list[int], idle: str, begin: int, end: int) -> None:
    """SCK must not leave its idle level while CS is high."""
    for edge in clock:
        if begin <= edge < end and trace.level(sck, edge) != idle:
            raise Violation("SPI_CLOCK_WHILE_DESELECTED", "SCK leaves its idle level while CS is high", edge, sck,
                            f"SCK stays {idle}", f"SCK goes to {trace.level(sck, edge)}")


class _Frame:
    """One CS-low interval, from `fall` to `rise` (None when the trace ends first)."""

    def __init__(self, trace: PinTrace, cs: str, sck: str, data_pins: dict[str, str], config: dict,
                 fall: int, rise: int | None, clock: list[int]) -> None:
        self.trace, self.cs, self.sck, self.data_pins, self.config = trace, cs, sck, data_pins, config
        self.fall, self.rise = fall, rise
        self.end = trace.n_cycles if rise is None else rise
        self.clock = [e for e in clock if fall <= e < self.end]
        cpha = config["mode"] & 1
        self.sampling, self.shifting = self.clock[cpha::2], self.clock[1 - cpha::2]

    def check(self, expected: dict[str, list[int]], index: int) -> None:
        """Collect what is wrong and raise the earliest: that is the cause, the rest may follow from it."""
        n_words = len(next(iter(expected.values())))
        found = [*self._clock_timing(), *self._clock_count(n_words, index)]
        for name, pin in self.data_pins.items():
            found += self._stability(name, pin)
            found += self._values(name, pin, expected[name], index)
        if self.rise is None:
            found.append(Violation("SPI_TRUNCATED", f"the trace ends inside frame {index}", self.end - 1, self.cs,
                                   "CS rises", "CS is still low"))
        if found:
            raise min(found, key=lambda v: v.cycle)

    def _clock_timing(self) -> list[Violation]:
        if not self.clock:
            return []
        found = []
        first, last = self.clock[0], self.clock[-1]
        half, tolerance = self.config["half_period_cycles"], self.config["tolerance_cycles"]
        setup, hold = self.config["min_setup_cycles"], self.config["min_hold_cycles"]
        if first - self.fall < setup:
            found.append(Violation("SPI_CS_TIMING", "SCK starts too soon after CS falls", first, self.sck,
                                   f"at least {setup} cycles", f"{first - self.fall} cycles"))
        lead, lag = self.config["lead_cycles"], self.config["lag_cycles"]
        if lead is not None and abs(first - self.fall - lead) > tolerance:
            found.append(Violation("SPI_CS_TIMING", "the time from CS falling to the first SCK edge is off", first,
                                   self.sck, f"{lead} cycles", f"{first - self.fall} cycles"))
        if lag is not None and self.rise is not None and abs(self.rise - last - lag) > tolerance:
            found.append(Violation("SPI_CS_TIMING", "the time from the last SCK edge to CS rising is off", self.rise,
                                   self.cs, f"{lag} cycles", f"{self.rise - last} cycles"))
        for k, edge in enumerate(self.clock):
            if abs(edge - first - k * half) > tolerance:
                found.append(Violation("SPI_HALF_PERIOD", f"SCK edge {k} is {edge - first - k * half:+d} cycles off",
                                       edge, self.sck, f"cycle {first + k * half}", f"cycle {edge}"))
                break
        if self.rise is not None and self.rise - last < hold:
            found.append(Violation("SPI_CS_TIMING", "CS rises too soon after the last SCK edge", self.rise, self.cs,
                                   f"at least {hold} cycles", f"{self.rise - last} cycles"))
        return found

    def _clock_count(self, n_words: int, index: int) -> list[Violation]:
        want = 2 * self.config["bits"] * n_words
        if len(self.clock) > want:
            at, pin = self.clock[want], self.sck
        elif len(self.clock) < want and self.rise is not None:
            at, pin = self.rise, self.cs
        else:
            return []
        return [Violation("SPI_BIT_COUNT", f"frame {index} has the wrong number of SCK edges", at, pin,
                          f"{want} edges ({want // 2} bits)", f"{len(self.clock)} edges")]

    def _stability(self, name: str, pin: str) -> list[Violation]:
        """First data change that is on the wrong edge or too close to a sampling edge."""
        if not self.sampling:
            return []
        setup, hold = self.config["min_setup_cycles"], self.config["min_hold_cycles"]
        tolerance, shifting = self.config["tolerance_cycles"], set(self.shifting)
        first_data = self.config["first_data_cycles"]
        exact = any(self.config[key] is not None for key in ("lead_cycles", "lag_cycles", "first_data_cycles"))
        for change in (e.cycle for e in self.trace.edges(pin) if self.fall <= e.cycle < self.end):
            on_shift = any(change + d in shifting for d in range(-tolerance, tolerance + 1))
            if exact:
                free = (first_data is not None and change < self.sampling[0]
                        and abs(change - self.fall - first_data) <= tolerance)
            else:
                free = change < self.sampling[0] or change > self.sampling[-1]
            if name == "mosi" and not on_shift and not free:
                return [Violation("SPI_DATA_EDGE", "MOSI changes away from the shifting edge of SCK", change, pin,
                                  "a change on the shifting edge", "a change " + self._where(change))]
            after = bisect_left(self.sampling, change)
            for edge in self.sampling[max(0, after - 1):after + 1]:
                if edge - setup < change < edge + hold:
                    code, what = ("SPI_SETUP", "before") if change <= edge else ("SPI_HOLD", "after")
                    limit = setup if change <= edge else hold
                    return [Violation(code, f"{name.upper()} changes too close {what} the sampling edge", change, pin,
                                      f"at least {limit} cycles", f"{abs(edge - change)} cycles")]
        return []

    def _where(self, change: int) -> str:
        nearest = min(self.sampling, key=lambda e: abs(e - change))
        return f"{change - nearest:+d} cycles from the sampling edge"

    def _values(self, name: str, pin: str, expected: list[int], index: int) -> list[Violation]:
        """First word that differs. A receiver sees the level just before the sampling edge."""
        bits = self.config["bits"]
        levels = self.trace.levels(pin)
        seen = []
        for w in range(min(len(self.sampling) // bits, len(expected))):
            edges = self.sampling[w * bits:(w + 1) * bits]
            text = "".join(levels[e - 1] for e in edges)
            if text.strip("01"):
                return []  # undefined level, reported by pin_health
            seen.append(int(text if self.config["msb_first"] else text[::-1], 2))
            if seen[w] != expected[w]:
                return [Violation(f"SPI_{name.upper()}_DATA",
                                  f"word {w} of frame {index} is 0x{seen[w]:02X}, not 0x{expected[w]:02X}",
                                  edges[-1], pin, hexes(expected), hexes(seen))]
        return []
