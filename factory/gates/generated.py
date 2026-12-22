"""generated: the committed instruction tables are exactly what `./modus gen` makes of spec/isa.yaml."""
from __future__ import annotations

from factory import generate
from factory.gates.common import Context, Report, gate
from factory.result import Finding


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    different = generate.generate(ctx.root, write=False)
    report.metrics["different"] = len(different)
    return [
        Finding("GENERATED_DIFFERS", f"{name} differs from spec/isa.yaml: run ./modus gen, do not edit it by hand", name)
        if (ctx.root / name).exists()
        else Finding("GENERATED_MISSING", f"{name} does not exist: run ./modus gen", name)
        for name in different
    ]
