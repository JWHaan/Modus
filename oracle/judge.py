"""Applies the checks of a scenario to a trace."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from oracle import can, dali, i2c, jtag, mdio, mil1553, nec, onewire, ps2, quiet, spi, swd, uart, usb
from oracle.check import Checker, ConfigError, Violation, fields, integer, items, not_driven, pin_health
from oracle.trace import PinTrace, TraceError

# What the test bench must dump: every signal a check can depend on.
SIGNALS = ["clk", "rst_n", "ui_in", "uo_out", "uio_out", "uio_oe", "pad", "peer_oe", "peer_out", "conflict"]

_PIN = re.compile(r"^(ui_in|uo_out|uio)\[[0-7]\]$")


@dataclass(frozen=True)
class _Protocol:
    check: Checker
    pins: tuple[str, ...]
    optional_pins: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()  # the design must drive these all the time
    selected_outputs: tuple[str, ...] = ()  # and these while `cs` is low


PROTOCOLS = {
    "uart": _Protocol(uart.check, ("data",), outputs=("data",)),
    "spi": _Protocol(spi.check, ("cs", "sck"), spi.DATA_PINS, outputs=("cs", "sck"), selected_outputs=("mosi",)),
    "i2c": _Protocol(i2c.check, ("scl", "sda")),
    "onewire": _Protocol(onewire.check, ("dq",)),
    "swd": _Protocol(swd.check, ("swclk", "swdio"), outputs=("swclk",)),
    "dali": _Protocol(dali.check, ("tx", "rx"), outputs=("tx",)),
    "nec": _Protocol(nec.check, ("ir",)),
    "can": _Protocol(can.check, ("tx", "rx"), outputs=("tx",)),
    "mdio": _Protocol(mdio.check, ("mdc", "mdio")),
    "mil1553": _Protocol(mil1553.check, ("rxp", "rxn", "txp", "txn"), outputs=("txp", "txn")),
    "jtag": _Protocol(jtag.check, ("tck", "tms", "tdi", "tdo"), outputs=("tck", "tms", "tdi")),
    "ps2": _Protocol(ps2.check, ("clk", "data")),
    "usb": _Protocol(usb.check, ("dp", "dm")),
    "quiet": _Protocol(quiet.check, ("all",)),
}


def judge(scenario: dict, trace: PinTrace) -> list[dict]:
    """All findings, in the order of the checks; [] means accepted. Raises OracleError if it cannot judge."""
    return [finding for findings in judge_by_check(scenario, trace).values() for finding in findings]


def judge_by_check(scenario: dict, trace: PinTrace) -> dict[str, list[dict]]:
    """Findings per check id."""
    s = fields(scenario, "scenario", ("name", "checks"), {
        "package": None, "testbench": None, "max_cycles": None, "program": None, "plusargs": None, "peers": None,
        "covers": [], "clock_hz": None, "output_delay_ns": 0})
    if not isinstance(s["covers"], list) or not all(isinstance(tag, str) and tag for tag in s["covers"]):
        raise ConfigError(f"covers must be a list of strings, not {s['covers']!r}")
    start = _reset_end(trace)
    if "max_cycles" in scenario:
        cycles = trace.n_cycles - start
        if cycles < integer(s["max_cycles"], "max_cycles", 1):
            raise TraceError(f"the trace has {cycles} cycles after reset, not the {s['max_cycles']} of max_cycles")
    if "clock_hz" in scenario:
        trace.check_clock(integer(s["clock_hz"], "clock_hz", 1), start)
    delay = _output_delay(s["output_delay_ns"], trace)
    out: dict[str, list[dict]] = {}
    for given in items(s["checks"], "checks"):
        check = fields(given, "check", ("id", "protocol", "pins"), {"config": {}, "expect": {}, "settle_cycles": None})
        if not isinstance(check["id"], str) or not check["id"] or check["id"] in out:
            raise ConfigError(f"check id {check['id']!r} is empty, repeated or not text")
        out[check["id"]] = [_finding(v, s["name"], check["id"], trace, pins)
                            for v, pins in _run(check, trace, start, delay)]
    return out


def _output_delay(value: object, trace: PinTrace) -> float:
    """How long after the clock edge an output may change, for netlists whose cells have delays."""
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ConfigError(f"output_delay_ns must be a number of at least 0, not {value!r}")
    if value and (period := trace.shortest_period_ns()) is not None and value >= period:
        raise ConfigError(f"output_delay_ns must be shorter than the clock period of {period:g} ns, not {value!r}")
    return value


def _reset_end(trace: PinTrace) -> int:
    """The cycle in which rst_n goes high. A second reset would hide a part of the run."""
    levels = trace.levels("rst_n")
    if not re.fullmatch("[0xz]*01+", levels):
        raise ConfigError("rst_n must be low, go high exactly once and stay high")
    return levels.index("1")


def _run(check: dict, trace: PinTrace, start: int, output_delay_ns: float) -> list[tuple[Violation, list[str]]]:
    if not isinstance(check["protocol"], str) or check["protocol"] not in PROTOCOLS:
        raise ConfigError(f"unknown protocol {check['protocol']!r}")
    protocol = PROTOCOLS[check["protocol"]]
    pins = fields(check["pins"], f"pins of {check['id']}", protocol.pins, dict.fromkeys(protocol.optional_pins))
    pins = {role: pin for role, pin in pins.items() if role in check["pins"]}
    names = items(pins["all"], "pins.all") if protocol.check is quiet.check else list(pins.values())
    for pin in names:
        if not isinstance(pin, str) or not _PIN.match(pin):
            raise ConfigError(f"{pin!r} is not a pin; use ui_in[n], uo_out[n] or uio[n]")
        trace.levels(pin)  # raises if the trace lacks it
    if len(set(names)) != len(names):
        raise ConfigError(f"check {check['id']} uses a pin twice")

    settle = check["settle_cycles"]
    if settle is not None:
        integer(settle, "settle_cycles", 0)
    if isinstance(check["config"], dict) and "clock_hz" in check["config"]:
        trace.check_clock(integer(check["config"]["clock_hz"], "clock_hz", 1), start)

    found = pin_health(trace, start, names, output_delay_ns)
    for role in protocol.outputs + protocol.selected_outputs:
        if role in pins:
            select = pins["cs"] if role in protocol.selected_outputs else None
            found += not_driven(trace, start, pins[role], settle, select)
    # Behind an undefined or undriven level or a glitch, protocol errors are only a consequence. So there
    # the protocol is judged up to that cycle, ignoring that the trace then ends.
    broken = min((v.cycle for v in found if v.code != "PIN_CONTENTION"), default=trace.n_cycles)
    try:
        protocol.check(trace.head(max(broken, start + 1)), start, pins, check["config"], check["expect"],
                       settle)
    except Violation as v:
        if broken == trace.n_cycles or v.cycle < broken - 1:
            found.append(v)
    return [(v, names) for v in sorted(found, key=lambda v: v.cycle)]


def _finding(v: Violation, scenario: str, check_id: str, trace: PinTrace, names: list[str]) -> dict:
    """Same fields as factory.result.Finding."""
    shown = [v.signal, *(p for p in names if p != v.signal)][:8]
    return {
        "code": v.code,
        "message": f"[{check_id}] {v.message}",
        "file": None,
        "line": None,
        "cycle": v.cycle,
        "signal": v.signal,
        "expected": v.expected,
        "actual": v.actual,
        "scenario": scenario,
        "window": trace.window(shown, v.cycle),
    }
