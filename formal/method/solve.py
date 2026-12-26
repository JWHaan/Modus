"""Runs SMT-LIB text through the solvers of the toolchain, two at a time."""
from __future__ import annotations

import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / ".factory/method"  # solver inputs, builds and results, never committed. The quick check sets another folder
COMMANDS = {"z3": ["z3", "-T:120"], "cvc5": ["cvc5", "--tlimit=120000"], "bitwuzla": ["bitwuzla", "--time-limit", "120000"]}


def solver(name: str) -> str:
    """The pinned one of this repository, else the one on PATH: a tree under test has no .tools/ of its own."""
    found = shutil.which(name, path=os.pathsep.join([str(ROOT / ".tools/oss-cad-suite/bin"), os.environ.get("PATH", "")]))
    if not found:
        raise SystemExit(f"formal/method: the solver {name} is not installed; run scripts/setup.sh")
    return found


def run(jobs: list[tuple[str, str, str]]) -> list[str]:
    """Each job is (name, solver, text). The answer is `sat`, `unsat` or whatever else came out."""
    (OUT / "smt2").mkdir(parents=True, exist_ok=True)
    programs = {name: solver(name) for name in {job[1] for job in jobs}}

    def one(job):
        name, which, text = job
        path = OUT / "smt2" / f"{name}.smt2"
        path.write_text(text)
        command = ["nice", "-n", "5", programs[which], *COMMANDS[which][1:], str(path)]
        done = subprocess.run(command, capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"})
        lines = (done.stdout + done.stderr).split("\n")
        if any("error" in line.lower() for line in lines):
            return "ERROR " + " ".join(lines)[:300]
        return lines[0].strip() or "nothing"

    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(one, jobs))


def ask(queries) -> tuple[int, list[str]]:
    """How many queries (name, solver, text, expected) were asked, and those with another answer than expected."""
    queries = list(queries)
    answers = run([q[:3] for q in queries])
    return len(queries), [f"{q[0]}: {a}, expected {q[3]}" for q, a in zip(queries, answers, strict=True) if a != q[3]]
