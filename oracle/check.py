"""What every protocol checker shares: violations, configuration parsing and pin health."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from oracle.trace import OracleError, PinTrace


class ConfigError(OracleError):
    """The scenario asks for something the oracle does not understand."""


@dataclass
class Violation(Exception):
    """One deviation. A checker raises it at the first cause and stops there."""

    code: str
    message: str
    cycle: int
    signal: str
    expected: object = None
    actual: object = None


# (trace, cycle in which reset ends, pins, config, expect, settle_cycles or None)
Checker = Callable[[PinTrace, int, dict, dict, object, int | None], None]


def fields(given: object, what: str, required: tuple[str, ...], optional: dict[str, object]) -> dict:
    """Return `given` with defaults filled in. Missing and unknown keys are errors."""
    if not isinstance(given, dict):
        raise ConfigError(f"{what} must be a mapping, not {given!r}")
    if unknown := [k for k in given if k not in required and k not in optional]:
        raise ConfigError(f"{what} has unknown keys {unknown}")
    if missing := [k for k in required if k not in given]:
        raise ConfigError(f"{what} lacks {missing}")
    return {**optional, **given}


def integer(value: object, what: str, low: int, high: int | None = None) -> int:
    if type(value) is not int or value < low or (high is not None and value > high):
        limit = f"at least {low}" if high is None else f"{low} to {high}"
        raise ConfigError(f"{what} must be an integer, {limit}, not {value!r}")
    return value


def choice(value: object, what: str, allowed: tuple) -> object:
    if not any(type(value) is type(a) and value == a for a in allowed):
        raise ConfigError(f"{what} must be one of {list(allowed)}, not {value!r}")
    return value


def items(value: object, what: str) -> list:
    """A list with at least one entry: expecting nothing would accept a dead design."""
    if not isinstance(value, list) or not value:
        raise ConfigError(f"{what} must be a non-empty list, not {value!r}")
    return value


def words(value: object, what: str, bits: int) -> list[int]:
    return [integer(v, f"{what}[{i}]", 0, (1 << bits) - 1) for i, v in enumerate(items(value, what))]


def idle_times(value: object, frames: int, first: int = 1, later: int = 1) -> list[int | None]:
    """`idle_cycles`: the exact idle time before each frame, at least `first` and `later`; null is unchecked."""
    if len(items(value, "idle_cycles")) != frames:
        raise ConfigError(f"idle_cycles needs {frames} entries, one for each frame or START on an idle bus")
    return [v if v is None else integer(v, f"idle_cycles[{i}]", later if i else first) for i, v in enumerate(value)]


def hexes(values: list[int]) -> str:
    return "[" + ", ".join(f"0x{v:02X}" for v in values) + "]"


def settled(trace: PinTrace, start: int, idle: dict[str, str], settle_cycles: int | None) -> int:
    """The cycle from which the pins must obey the protocol. `idle` maps each pin to its idle level.

    With `settle_cycles`, a pin may start at the wrong level and go to its idle level once, that many
    cycles after reset at the latest. Until all pins are idle, no pin may do anything else. Without it
    the protocol holds from the end of reset, and the checker itself judges the idle levels.
    """
    if settle_cycles is None:
        return start
    begin = start
    for pin, level in idle.items():
        if trace.level(pin, start) == level:
            continue
        first = next((e for e in trace.edges(pin) if e.cycle > start), None)
        if first is None or first.cycle > start + settle_cycles:
            raise Violation("PIN_NOT_SETTLED", f"{pin} is not at its idle level {settle_cycles} cycles after reset",
                            min(start + settle_cycles, trace.n_cycles - 1), pin, level, trace.level(pin, start))
        begin = max(begin, first.cycle)
    moves = [(e.cycle, pin, e.new) for pin, level in idle.items() for e in trace.edges(pin)
             if start < e.cycle <= begin and e.new != level]
    if moves:
        cycle, pin, new = min(moves)
        raise Violation("PIN_SETTLES_TWICE", f"{pin} leaves its idle level before all pins are idle", cycle, pin,
                        idle[pin], new)
    return begin


def pin_health(trace: PinTrace, start: int, pins: list[str], output_delay_ns: float) -> list[Violation]:
    """Undefined levels, glitches and contention: wrong on any pin, whatever the protocol."""
    found = []
    when = f"within {output_delay_ns:g} ns after the clock edge" if output_delay_ns else "at the clock edge"
    for pin in pins:
        found += _first_undefined(trace, start, pin)
        if late := [c for c in trace.glitches(pin, output_delay_ns) if c >= start]:
            found.append(Violation(
                "PIN_GLITCH", f"{pin} changes more than once in a cycle, or away from the clock edge", late[0], pin,
                f"at most one change, {when}", f"{len(late)} cycles with a glitch"))
        if pin.startswith("uio["):
            index = pin[3:]
            if "uio_oe" + index in trace:
                found += _first_undefined(trace, start, "uio_oe" + index)
            if "conflict" + index in trace:
                at = trace.levels("conflict" + index).find("1", start)
                if at >= 0:
                    found.append(Violation("PIN_CONTENTION", f"the design and its peer drive {pin} to different levels",
                                           at, pin, "one driver", "two drivers"))
    return found


def not_driven(trace: PinTrace, start: int, pin: str, settle_cycles: int | None, select: str | None) -> list[Violation]:
    """A pin on which the design leaves the 1 to the pull-up of the test bench; a board may not have one.

    The design may take `settle_cycles` to begin, and must then drive the pin for ever. With `select`, a
    pin that is active low, it must drive exactly while that is low.
    """
    enable = "uio_oe" + pin[3:]
    if not pin.startswith("uio[") or enable not in trace:
        return []
    driven = trace.levels(enable)
    if select:
        at = next((c for c, cs in enumerate(trace.levels(select)) if c >= start and cs == "0" and driven[c] == "0"), -1)
    else:
        begin = driven.find("1", start, start + (settle_cycles or 0) + 1)
        at = driven.find("0", start if begin < 0 else begin)
    if at < 0:
        return []
    return [Violation("PIN_NOT_DRIVEN", f"the design does not drive {pin}", at, pin, f"{enable} is 1", f"{enable} is 0")]


def _first_undefined(trace: PinTrace, start: int, pin: str) -> list[Violation]:
    levels = trace.levels(pin)
    at = min((c for c in (levels.find("x", start), levels.find("z", start)) if c >= 0), default=None)
    if at is None:
        return []
    return [Violation("PIN_UNDEFINED", f"{pin} is {levels[at]} after reset", at, pin, "0 or 1", levels[at])]
