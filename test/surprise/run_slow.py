"""Runs the scenarios of slow/ on the chip and the programs of this repository: the protocols at their real speed. No gate runs them, see README.md.

usage: nice .venv/bin/python test/surprise/run_slow.py

It is the sim gate with other scenarios and more time for each run. Exit codes as in ./modus: 0 passed, 1 rejected, 2 could not check.
A program that does not exist is left out and named; if there is none at all, nothing was checked.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
del sys.path[0]  # this folder
sys.path.append(str(ROOT))  # last, so that nothing in the root can hide a module of the tools

from factory import env  # noqa: E402
from factory.gates import Context, run_gates  # noqa: E402
from factory.result import FAIL, verdict  # noqa: E402

TIMEOUT_S = 3600  # for each simulation; the gate's 300 s are too short for 2.3 million cycles


def main() -> int:
    ready = []
    for path in sorted((ROOT / "test/surprise/slow").glob("*.yaml")):
        program = env.load_yaml(path)["program"]
        if (ROOT / program).is_file():
            ready.append(str(path.relative_to(ROOT)))
        else:
            print(f"NOT RUN: {path.name} needs {program}, which does not exist")
    if not ready:
        print("nothing was checked")
        return 2
    policy = env.policy()
    policy["sim"]["timeout_s"] = TIMEOUT_S
    results = run_gates(["sim"], Context(ROOT, env.STATE / "slow", policy, None, {"scenarios": ready}))
    for result in results:
        print(f"{result.status.upper()} {', '.join(ready)}, {result.metrics.get('runs', 0)} runs in {result.duration_s:.0f} s, seeds {result.metrics.get('seeds')}")
        for f in result.findings:
            print(f"  {f.code} {f.scenario or ''} {f.message}" + (f" at cycle {f.cycle}" if f.cycle is not None else ""))
    return 0 if verdict(results, ["sim"]) else 1 if any(r.status == FAIL for r in results) else 2


if __name__ == "__main__":
    raise SystemExit(main())
