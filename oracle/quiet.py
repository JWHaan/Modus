"""`quiet`: pins that never change after reset, optionally at a given level."""
from __future__ import annotations

from oracle.check import ConfigError, Violation, choice, fields, settled
from oracle.trace import PinTrace


def check(trace: PinTrace, start: int, pins: dict[str, list[str]], config: dict, expect: object,
          settle_cycles: int | None) -> None:
    fields(config, "quiet config", (), {"level": None})
    fields(expect, "quiet expect", (), {})
    if "level" in config:
        level = str(choice(config["level"], "level", (0, 1)))
        start = settled(trace, start, dict.fromkeys(pins["all"], level), settle_cycles)
        for pin in pins["all"]:
            if trace.level(pin, start) != level:
                raise Violation("QUIET_LEVEL", f"{pin} must be quiet at {level}", start, pin, level,
                                trace.level(pin, start))
    elif settle_cycles is not None:
        raise ConfigError("settle_cycles of a quiet check needs the level at which the pins settle")
    changes = [(edge.cycle, pin, edge) for pin in pins["all"] for edge in trace.edges(pin) if edge.cycle > start]
    if changes:
        cycle, pin, edge = min(changes, key=lambda c: c[0])
        raise Violation("QUIET_CHANGED", f"{pin} changes but must stay quiet", cycle, pin, edge.old, edge.new)
