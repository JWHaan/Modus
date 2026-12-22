"""budget: synthesised size against the die, before layout. `gds_check` has the real number."""
from __future__ import annotations

import re
from collections import Counter

from factory.gates.common import (
    Context,
    GateError,
    Report,
    gate,
    load_design,
    load_netlist,
    read_design_script,
    workdir,
    yosys,
)
from factory.result import Finding

TIMEOUT_S = 900
_NOT_CELLS = {"$scopeinfo"}


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    chip = ctx.policy["chip"]
    design = load_design(ctx)
    findings = [
        Finding("CHIP_SETTING", f"info.yaml {key} must match factory/policy.yaml", "info.yaml",
                expected=chip[key], actual=design.project.get(key))
        for key in ("tiles", "clock_hz") if design.project.get(key) != chip[key]
    ]  # fmt: skip

    work = workdir(ctx, "budget")
    netlist = work / "netlist.json"
    script = read_design_script(design) + (
        f"synth -flatten -noabc -top {design.top}\nabc -g simple\nopt_clean\nwrite_json {netlist}\n"
    )
    yosys(ctx, work, script, TIMEOUT_S)
    kinds = Counter(cell["type"] for cell in load_netlist(netlist, design.top)["cells"].values())
    macros = {kind: n for kind, n in kinds.items() if kind in chip["macros"]}
    gates = {kind: n for kind, n in kinds.items() if re.fullmatch(r"\$_\w+_", kind)}
    unknown = sorted(set(kinds) - set(macros) - set(gates) - _NOT_CELLS)
    if any(kind.startswith("$") for kind in unknown):
        raise GateError("UNMAPPED_CELLS", f"synthesis left cells that cannot be counted: {unknown}")
    findings += [
        Finding("UNKNOWN_MACRO", f"{kind} has no contents and is not a macro in policy.yaml", signal=kind)
        for kind in unknown
    ]

    macro_area = sum(n * chip["macros"][kind]["area_um2"] for kind, n in macros.items())
    limit = int(chip["max_cells"] * (1 - macro_area / chip["die_area_um2"]))
    cells = sum(gates.values())
    report.metrics.update(
        cells=cells,
        flops=sum(n for kind, n in gates.items() if "DFF" in kind),
        macros=sum(macros.values()),
        max_cells=limit,
        note="pre-layout estimate in simple gates",
    )
    if cells > limit:
        message = f"{cells} cells after synthesis, more than the {limit} left beside the macros"
        findings.append(Finding("OVER_BUDGET", message, expected=limit, actual=cells))
    if cells == 0:
        findings.append(Finding("EMPTY_DESIGN", "synthesis left no cells at all"))
    return findings
