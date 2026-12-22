"""Deterministic gates. See factory/CONTRACTS.md for what each one blocks on."""
from __future__ import annotations

import time
import traceback
from collections.abc import Callable

from factory.gates import (
    acceptance,
    budget,
    claims,
    flow,
    formal,
    gds_check,
    generated,
    hygiene,
    lint,
    mutation,
    programs,
    sim,
    spec,
    structure,
)
from factory.gates.common import Context
from factory.result import ERROR, Finding, GateResult, write_json, write_junit

__all__ = ["Context", "REGISTRY", "run_gates"]

# Cheapest first: whoever runs them all in this order hears about a simple mistake early.
REGISTRY: dict[str, Callable[[Context], GateResult]] = {
    "hygiene": hygiene.run,
    "spec": spec.run,
    "generated": generated.run,
    "claims": claims.run,
    "flow": flow.run,
    "gds_check": gds_check.run,
    "lint": lint.run,
    "structure": structure.run,
    "budget": budget.run,
    "programs": programs.run,
    "acceptance": acceptance.run,
    "sim": sim.run,
    "formal": formal.run,
    "mutation": mutation.run,
}


def run_gate(name: str, ctx: Context) -> GateResult:
    """Run one gate. Whatever goes wrong inside it is an ERROR, never a pass."""
    start = time.monotonic()
    try:
        if name not in REGISTRY:
            raise KeyError(f"unknown gate {name!r}")
        result = REGISTRY[name](ctx)
        if not isinstance(result, GateResult) or result.gate != name:
            raise TypeError(f"gate {name} returned {result!r}")
    except Exception as exc:
        code = getattr(exc, "code", None) or ("GATE_UNKNOWN" if name not in REGISTRY else "GATE_CRASH")
        trace = "".join(traceback.format_exception(exc)[-3:])
        result = GateResult(name, ERROR, [Finding(str(code), f"{type(exc).__name__}: {exc}", window=trace)])
    result.duration_s = round(time.monotonic() - start, 3)
    return result


def run_gates(names: list[str], ctx: Context, fail_fast: bool = True) -> list[GateResult]:
    """Run gates in order and record them. With `fail_fast`, stop after the first that blocks."""
    ctx.out.mkdir(parents=True, exist_ok=True)
    results: list[GateResult] = []
    for name in names:
        results.append(run_gate(name, ctx))
        if fail_fast and not results[-1].ok:
            break
    write_json(results, ctx.out / "results.json")
    write_junit(results, ctx.out / "results.xml")
    return results
