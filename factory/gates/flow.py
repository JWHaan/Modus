"""flow: src/config.json may tune the layout but not the checks on it.

LibreLane settings can switch off a check, limit timing to the easy corners or slow the clock down.
Each of those makes a bad layout look clean, so only settings named in policy may differ.
"""
from __future__ import annotations

import fnmatch
import json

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
        if not any(fnmatch.fnmatchcase(key, pattern) for pattern in free):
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
