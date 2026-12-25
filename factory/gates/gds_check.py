"""gds_check: the numbers of the finished layout, from Tiny Tapeout's stats/metrics.csv.

The file has two columns, Metric and Value, and is written by LibreLane. The Tiny Tapeout flow runs
the foundry's design rules in the separate `precheck` job, which is the authority on them. LibreLane's
own Magic count must be there and 0: Modus.CompareMagicErrors has replaced it by the number of differences
from the signed list of errors inside the memories. Its KLayout count is checked when present.
"""
from __future__ import annotations

import csv
import math

from factory.gates.common import Context, GateError, Report, gate
from factory.result import Finding

METRICS = "tt_submission/stats/metrics.csv"
# Sign-off corners of ihp-sg13cmos5l, as reported by a real run of the flow.
CORNERS = ("nom_fast_1p32V_m40C", "nom_slow_1p08V_125C", "nom_typ_1p20V_25C")
ZERO = {
    "route__drc_errors": "DRC_ERRORS",
    "design__lvs_error__count": "LVS_ERRORS",
    "antenna__violating__nets": "ANTENNA_VIOLATIONS",
    "design__max_slew_violation__count": "SLEW_VIOLATIONS",
    "design__max_cap_violation__count": "CAPACITANCE_VIOLATIONS",
    "design__power_grid_violation__count": "POWER_GRID_VIOLATIONS",
    "magic__drc_error__count": "DRC_ERRORS",
}
OPTIONAL_DRC = ("klayout__drc_error__count",)
CELLS = "design__instance__count__stdcell"
UTILISATION = "design__instance__utilization"
# All boxes in Magic's report, known or not. Only reported.
MAGIC_ALL = "magic__drc_error__count__all"


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    name = ctx.options.get("metrics", METRICS)
    values = _read(ctx, name)
    chip = ctx.policy["chip"]
    findings = []

    def number(metric: str) -> float | None:
        """A finite metric; anything else is a finding of its own."""
        try:
            value = float(values[metric])
        except KeyError:
            findings.append(Finding("METRIC_MISSING", f"{metric} is not in the report", name, signal=metric))
            return None
        except ValueError:
            value = math.nan
        if not math.isfinite(value):
            # Infinite slack means that no path was timed at all.
            message = f"{metric} is {values[metric]!r}, not a usable number"
            findings.append(Finding("METRIC_UNUSABLE", message, name, signal=metric))
            return None
        return value

    for kind in ("setup", "hold"):
        limit = chip[f"min_{kind}_slack_ns"]
        prefix = f"timing__{kind}__ws__corner:"
        corners = sorted(set(CORNERS) | {m.removeprefix(prefix) for m in values if m.startswith(prefix)})
        for corner in corners:
            slack = number(prefix + corner)
            if slack is None:
                continue
            report.metrics[f"{kind}_slack_ns@{corner}"] = slack
            if slack < limit:
                message = f"{kind} slack at {corner} is {slack:.3f} ns, below {limit} ns"
                findings.append(Finding(f"{kind.upper()}_SLACK", message, name, expected=limit, actual=slack))

    for metric, code in (ZERO | {m: "DRC_ERRORS" for m in OPTIONAL_DRC if m in values}).items():
        count = number(metric)
        if count:
            findings.append(Finding(code, f"{metric} is {count:g}, not 0", name, expected=0, actual=count))

    cells, utilisation = number(CELLS), number(UTILISATION)
    report.metrics.update(cells=cells, utilisation=utilisation)
    if MAGIC_ALL in values:
        report.metrics["magic_boxes"] = number(MAGIC_ALL)
    if cells is not None and not 0 < cells <= chip["max_cells"]:
        message = f"{cells:g} standard cells, allowed are 1 to {chip['max_cells']}"
        findings.append(Finding("OVER_BUDGET", message, name, expected=chip["max_cells"], actual=cells))
    if utilisation is not None and not 0 < utilisation <= 1:
        findings.append(Finding("UTILISATION", f"utilisation {utilisation} is not between 0 and 1", name))
    return findings


def _read(ctx: Context, name: str) -> dict[str, str]:
    path = ctx.root / name
    try:
        rows = list(csv.reader(path.read_text().splitlines()))
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise GateError("NO_METRICS", f"cannot read {path}: {exc}")
    if not rows or rows[0] != ["Metric", "Value"] or any(len(row) != 2 for row in rows):
        raise GateError("NO_METRICS", f"{path} is not a two-column Metric,Value file")
    values = dict(rows[1:])
    if len(values) != len(rows) - 1:
        raise GateError("NO_METRICS", f"{path} names a metric twice")
    return values
