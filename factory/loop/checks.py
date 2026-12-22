"""Runs a package's gates, plus the two checks that only the loop needs: tests_red and regression."""
from __future__ import annotations

from pathlib import Path

from factory.env import ToolError
from factory.loop.red import NAME as TESTS_RED, tests_red
from factory.result import GateResult, write_json, write_junit

REGRESSION = "regression"


def run_checks(
    names: list[str], root: Path, out: Path, policy: dict, package: dict | None, options: dict | None = None, fail_fast: bool = True
) -> list[GateResult]:
    """The gates in order, then the loop's own checks. With `fail_fast`, stop after the first that blocks.

    `package["tests"]` are the package's own tests and `package["earlier_tests"]` those of landed
    packages; `Project.judged` fills in both.
    """
    from factory.gates import Context, run_gates  # late, so that ./modus status works without the gates

    own = [n for n in names if n in (TESTS_RED, REGRESSION)]
    if own and not package:
        raise ToolError(f"{', '.join(own)} needs a package")
    out.mkdir(parents=True, exist_ok=True)
    gates = [n for n in names if n not in own]
    results = run_gates(gates, Context(root, out, policy, package, options or {}), fail_fast) if gates else []
    for name in own:
        if fail_fast and not all(r.ok for r in results):
            break
        results.append(tests_red(root, out, package) if name == TESTS_RED else _regression(root, out, policy, package["earlier_tests"]))
    write_json(results, out / "results.json")
    write_junit(results, out / "results.xml")
    return results


def _regression(root: Path, out: Path, policy: dict, tests: list[str]) -> GateResult:
    """The acceptance gate once more, with the tests of the packages that landed before."""
    from factory.gates import Context, run_gates

    (result,) = run_gates(["acceptance"], Context(root, out / REGRESSION, policy, {"id": REGRESSION, "tests": tests}))
    result.gate = REGRESSION
    result.metrics["paths"] = ", ".join(tests)
    for finding in result.findings:
        finding.message = f"in the tests of a package that landed before: {finding.message}"
    return result
