"""flow: src/config.json may tune the layout but not the checks on it.

LibreLane settings can switch off a check, limit timing to the easy corners or slow the clock down.
Each of those makes a bad layout look clean, so only settings named in policy may differ, and only by
the values that policy allows there. A hard macro may be placed, but its files come from the PDK: the
timing of a memory must not be written by the candidate whose timing is judged with it.
"""
from __future__ import annotations

import json
import re

from factory import env
from factory.gates.common import Context, GateError, Report, gate
from factory.result import Finding

CONFIG = "src/config.json"
BASELINE = env.REPO / "factory" / "flow_baseline.json"


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    try:
        config, repeated = _load((ctx.root / CONFIG).read_text())
        baseline, _ = _load(BASELINE.read_text())
    except (OSError, ValueError) as exc:
        raise GateError("NO_CONFIG", f"cannot read the flow settings: {exc}")
    free = ctx.policy["flow"]["free"]
    findings = [Finding("FLOW_REPEATED", f"{key} is set twice", CONFIG, signal=key) for key in repeated]
    for key in sorted(set(config) | set(baseline)):
        if config.get(key) == baseline.get(key) and (key in config) == (key in baseline):
            continue
        if key == "MACROS":
            findings += _check_macros(ctx, config.get(key))
        elif key in free:
            if key in config and not _allowed(config[key], free[key]):
                message = f"{key} is {config[key]!r}; allowed: {free[key]}"
                findings.append(Finding("FLOW_VALUE", message, CONFIG, signal=key, actual=config[key]))
        else:
            findings.append(Finding(
                "FLOW_SETTING", f"{key} may not be changed without Han's approval", CONFIG, signal=key,
                expected=baseline.get(key), actual=config.get(key),
            ))  # fmt: skip

    limit = 1e9 / ctx.policy["chip"]["clock_hz"]
    period = config.get("CLOCK_PERIOD")
    if isinstance(period, bool) or not isinstance(period, (int, float)) or not 0 < period <= limit:
        message = f"CLOCK_PERIOD is {period!r} ns; {ctx.policy['chip']['clock_hz'] / 1e6:g} MHz needs {limit:.2f} ns or less"
        findings.append(Finding("FLOW_CLOCK", message, CONFIG, signal="CLOCK_PERIOD", expected=limit, actual=period))
    report.metrics["clock_period_ns"] = period
    return findings


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _allowed(value: object, rule: dict) -> bool:
    """True if a value fits its rule in policy: `min` and `max`, `one_of`, or a pattern for `each` item."""
    if "one_of" in rule:
        return value in rule["one_of"]
    if "each" in rule:
        return isinstance(value, list) and all(isinstance(v, str) and re.fullmatch(rule["each"], v) for v in value)
    return _number(value) and rule["min"] <= value <= rule.get("max", 1e9)


def _check_macros(ctx: Context, macros: object) -> list[Finding]:
    """Hard macros from policy only, with the views named there. Where they stand is free."""
    if not isinstance(macros, dict):
        return [Finding("FLOW_MACRO", "MACROS must be a set of macros by name", CONFIG, signal="MACROS")]
    findings = []
    for name, entry in macros.items():
        views = ctx.policy["chip"]["macros"].get(name, {}).get("views")
        if views is None:
            problem = "is not a macro with views in policy.yaml"
        elif not isinstance(entry, dict) or {k: v for k, v in entry.items() if k != "instances"} != views:
            problem = f"must name exactly these files, and nothing but `instances` beside them: {views}"
        elif not _placed(entry.get("instances")):
            problem = "needs instances of the form NAME: {location: [x, y], orientation: N}"
        else:
            continue
        findings.append(Finding("FLOW_MACRO", f"macro {name} {problem}", CONFIG, signal="MACROS", expected=views))
    return findings


def _placed(instances: object) -> bool:
    return isinstance(instances, dict) and all(
        re.fullmatch(r"[\w./\[\]]+", name)
        and isinstance(place, dict)
        and set(place) == {"location", "orientation"}
        and isinstance(place["location"], list)
        and len(place["location"]) == 2
        and all(_number(x) and 0 <= x <= 1e4 for x in place["location"])
        and place["orientation"] in ("N", "S", "E", "W", "FN", "FS", "FE", "FW")
        for name, place in instances.items()
    )


def _load(text: str) -> tuple[dict, list[str]]:
    """The settings without comments, and any key given twice, of which LibreLane would keep one."""
    repeated: list[str] = []

    def pairs(items: list[tuple[str, object]]) -> dict:
        out: dict = {}
        for key, value in items:
            if key == "//":
                continue
            if key in out:
                repeated.append(key)
            out[key] = value
        return out

    data = json.loads(text, object_pairs_hook=pairs)
    if not isinstance(data, dict):
        raise ValueError("the settings are not a JSON object")
    return data, repeated
