"""Test the gates themselves: each must accept the good fixtures and catch its planted defects.

factory/fixtures/calibration.yaml lists the cases. A case succeeds only if every gate before the
expected one passes and the expected gate reports the expected code first, so that a defect caught
for the wrong reason counts as missed.
"""
from __future__ import annotations

import shutil
import sys
import time
from collections.abc import Iterable
from pathlib import Path

from factory import env
from factory.gates import REGISTRY, run_gates
from factory.gates.common import Context, GateError, apply_patch, parallel
from factory.result import FAIL, GateResult, verdict

FIXTURES = env.REPO / "factory" / "fixtures"
CASES = FIXTURES / "calibration.yaml"
_KEYS = {"base", "gates", "expect"}
_OPTIONAL = {"patch", "options", "package"}
PARALLEL = 4  # most cases start several tools of their own


def load_cases(path: Path = CASES) -> dict[str, dict]:
    cases = env.load_yaml(path)
    for name, case in cases.items():
        expect = case.get("expect") if isinstance(case, dict) else None
        good = expect == "pass" or (
            isinstance(expect, dict) and set(expect) == {"gate", "code"} and expect["gate"] in case["gates"]
        )
        if not good or not _KEYS <= set(case) <= _KEYS | _OPTIONAL or not case["gates"]:
            raise GateError("BAD_CALIBRATION", f"{name} is not a valid calibration case")
        if expect == "pass" and case.get("patch"):
            raise GateError("BAD_CALIBRATION", f"{name} is patched but expected to pass")
    return cases


def uncovered_gates(cases: Iterable[dict]) -> set[str]:
    """Gates without both an accepting and a refusing case. Such a gate is not known to work."""
    accepted, refused = set(), set()
    for case in cases:
        if case["expect"] == "pass":
            accepted |= set(case["gates"])
        else:
            refused.add(case["expect"]["gate"])
    return set(REGISTRY) - (accepted & refused)


def judge(case: dict, results: list[GateResult]) -> str | None:
    """Why the gates did not behave as expected, or None."""
    got = [f"{r.gate}={r.status}" + "".join(f":{f.code}" for f in r.findings[:1]) for r in results]
    if case["expect"] == "pass":
        return None if verdict(results, case["gates"]) else f"expected to pass, got {', '.join(got)}"
    gate, code = case["expect"]["gate"], case["expect"]["code"]
    *before, last = results
    caught = (
        all(r.ok for r in before)
        and [r.gate for r in results] == case["gates"][: case["gates"].index(gate) + 1]
        and last.status == FAIL
        and last.findings[0].code == code
    )
    return None if caught else f"expected {gate} to report {code}, got {', '.join(got)}"


def run_case(name: str, case: dict, out: Path) -> dict:
    start = time.monotonic()
    root = out / name / "root"
    results: list[GateResult] = []
    try:
        shutil.copytree(FIXTURES / case["base"], root, ignore=shutil.ignore_patterns("__pycache__"))
        for patch in case.get("patch", []):
            apply_patch(root, patch["file"], patch["find"], patch["replace"])
        ctx = Context(root, out / name / "out", env.policy(), case.get("package"), dict(case.get("options", {})))
        results = run_gates(case["gates"], ctx)
        problem = judge(case, results)
    except Exception as exc:  # a case that cannot run has not shown anything
        problem = f"{type(exc).__name__}: {exc}"
    return _result(name, case, problem, results, time.monotonic() - start)


def _result(name: str, case: dict, problem: str | None, results: list[GateResult], seconds: float) -> dict:
    return {
        "name": name,
        "ok": problem is None,
        "problem": problem,
        "expect": case["expect"],
        "gates": [r.to_dict() for r in results],
        "duration_s": round(seconds, 1),
    }


def run_calibration(out: Path, only: list[str] | None = None) -> list[dict]:
    """Run all cases, or those named in `only`, cheap ones first. Raises if there is nothing to run.

    After a stage with a failure the more expensive cases are not run, which counts as failed too.
    """
    cases = load_cases()
    if only:
        if unknown := set(only) - set(cases):
            raise GateError("BAD_CALIBRATION", f"no calibration case called {', '.join(sorted(unknown))}")
        cases = {name: cases[name] for name in cases if name in only}
    elif missing := uncovered_gates(cases.values()):
        raise GateError("BAD_CALIBRATION", f"no good and bad case for gates: {', '.join(sorted(missing))}")
    out = out.resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    results: list[dict] = []
    for stage, threads in enumerate((PARALLEL, PARALLEL, 1)):
        names = [n for n, case in cases.items() if _stage(case) == stage]
        if all(r["ok"] for r in results):
            results += parallel(lambda n: run_case(n, cases[n], out), names, threads)
        else:
            results += [_result(n, cases[n], "not run, because a cheaper case failed", [], 0) for n in names]
    return results


def _stage(case: dict) -> int:
    """0 for seconds, 1 for tens of seconds, 2 for mutation, which uses all processors by itself."""
    return 2 if "mutation" in case["gates"] else 1 if {"sim", "formal"} & set(case["gates"]) else 0


def main(names: list[str] | None = None) -> int:
    start = time.monotonic()
    try:
        results = run_calibration(env.STATE / "calibration", names)
    except env.ToolError as exc:
        print(f"calibration could not run: {exc}", file=sys.stderr)
        return 2
    for r in results:
        print(f"{'ok  ' if r['ok'] else 'FAIL'} {r['name']:36} {r['duration_s']:6.1f} s  {r['problem'] or ''}")
    good = sum(r["ok"] for r in results)
    print(f"{good} of {len(results)} cases behave as expected, {time.monotonic() - start:.0f} s")
    return 0 if results and good == len(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
