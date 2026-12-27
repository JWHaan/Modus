"""Limits of a protocol in clock cycles, for checkers whose sheet gives times in ns.

`speedup` N divides every time of the sheet by N. It lets a slow protocol be judged in a short simulation, in
which the program runs with all its times divided by N as well. N = 1 is the real protocol.
"""
from __future__ import annotations

from fractions import Fraction
from math import ceil, floor

from oracle.check import Violation, integer

SPEED_KEYS = {"speedup": 1}


class Limits:
    def __init__(self, table: dict[str, tuple[int | Fraction | None, int | Fraction | None]], config: dict) -> None:
        """`table` maps a name to (min, max) in ns; None is no limit. `config` holds `clock_hz` and `speedup`."""
        clock, speedup = integer(config["clock_hz"], "clock_hz", 1), integer(config["speedup"], "speedup", 1)
        scale = Fraction(clock, 1_000_000_000 * speedup)
        self.low = {n: None if lo is None else ceil(lo * scale) for n, (lo, _) in table.items()}
        self.high = {n: None if hi is None else floor(hi * scale) for n, (_, hi) in table.items()}

    def fits(self, name: str, cycles: int) -> bool:
        low, high = self.low[name], self.high[name]
        return (low is None or cycles >= low) and (high is None or cycles <= high)

    def text(self, name: str) -> str:
        low, high = self.low[name], self.high[name]
        if high is None:
            return f"at least {low} cycles"
        return f"at most {high} cycles" if low is None else f"{low} to {high} cycles"

    def need(self, code: str, name: str, cycles: int, at: int, pin: str, what: str) -> None:
        """Raise unless `cycles`, a time that ends or is measured at cycle `at`, is within the limits of `name`."""
        if not self.fits(name, cycles):
            raise Violation(code, f"{what} is outside {name}", at, pin, self.text(name), f"{cycles} cycles")


def match(code: str, want: int | None, cycles: int, tolerance: int, at: int, pin: str, what: str) -> None:
    """An exact time that the scenario names. None is unchecked."""
    if want is not None and abs(cycles - want) > tolerance:
        raise Violation(code, f"{what} is {cycles - want:+d} cycles off", at, pin, f"{want} cycles", f"{cycles} cycles")
