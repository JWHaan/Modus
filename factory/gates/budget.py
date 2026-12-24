"""budget: synthesised size against the die, before layout. `gds_check` has the real number."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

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
from factory.gates.common import blocks as blocks_of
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
    loaded = work / "loaded.json"
    yosys(ctx, work, read_design_script(design) + f"proc\nwrite_json {loaded}\n", TIMEOUT_S, "load")
    gates, macros, unknown = _synthesise(ctx, work, loaded, design.top, "chip")
    findings += [
        Finding("UNKNOWN_MACRO", f"{kind} has no contents and is not a macro in policy.yaml", signal=kind)
        for kind in unknown
    ]

    macro_area = sum(n * chip["macros"][kind]["area_um2"] for kind, n in macros.items())
    limit = int(chip["max_cells"] * (1 - macro_area / chip["die_area_um2"]))
    # A block that no pin depends on yet is not in the count of the chip, so each one is also measured alone.
    blocks = {
        name: sum(_synthesise(ctx, work, loaded, name, f"block{i}")[0].values())
        for i, name in enumerate(blocks_of(loaded, design.top))
    }
    cells = sum(gates.values())
    report.metrics.update(
        cells=cells,
        flops=sum(n for kind, n in gates.items() if "DFF" in kind),
        macros=sum(macros.values()),
        blocks=blocks,
        max_cells=limit,
        note="pre-layout estimate in simple gates",
    )
    for name, size in {"the chip": cells, **blocks}.items():
        if size > limit:
            message = f"{name} has {size} cells after synthesis, more than the {limit} left beside the macros"
            findings.append(Finding("OVER_BUDGET", message, expected=limit, actual=size))
    package = ctx.package or {}
    may_be_empty = blocks and package and chip["connected_by"] not in {package.get("id"), *(package.get("landed") or [])}
    if cells == 0 and not may_be_empty:
        findings.append(Finding("EMPTY_DESIGN", "synthesis left no cells at all"))
    findings += [
        Finding("EMPTY_BLOCK", f"synthesis left no cells of {name}, taken on its own", signal=name)
        for name, size in blocks.items() if size == 0
    ]  # fmt: skip
    return findings


def _synthesise(ctx: Context, work: Path, loaded: Path, top: str, name: str) -> tuple[Counter, dict[str, int], list[str]]:
    """Simple gates, policy macros and unknown cells of one module with everything below it."""
    netlist = work / f"{name}.json"
    script = f"read_json {loaded}\nsynth -flatten -noabc -top {top}\nabc -g simple\nopt_clean\nwrite_json {netlist}\n"
    yosys(ctx, work, script, TIMEOUT_S, name)
    kinds = Counter(cell["type"] for cell in load_netlist(netlist, top)["cells"].values())
    macros = {kind: n for kind, n in kinds.items() if kind in ctx.policy["chip"]["macros"]}
    gates = Counter({kind: n for kind, n in kinds.items() if re.fullmatch(r"\$_\w+_", kind)})
    unknown = sorted(set(kinds) - set(macros) - set(gates) - _NOT_CELLS)
    if any(kind.startswith("$") for kind in unknown):
        raise GateError("UNMAPPED_CELLS", f"synthesis left cells that cannot be counted: {unknown}")
    return gates, macros, unknown
