"""Puts one bug at a time into a copy of the port and shows whether the comparison with the model finds it.

    python site/tests/plant.py [--node NODE] [--jobs J]

The runs are the random cases of the repository without `wrap`, and one scenario for the link and the devices. Bugs of session.js
meet the interrupted loads of interrupt.js. A bug that is not found is a gap of site/tests/run.py.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUGS = [  # file, text, text with the bug
    ("chip", "if (cycle - c < 2) {", "if (cycle - c < 1) {"),
    ("chip", "for (let cycle = now.looked; cycle < c - 1; cycle++)", "for (let cycle = now.looked; cycle < c; cycle++)"),
    ("chip", "if (outOfTime || match) {\n          t.to = outOfTime;", "if (outOfTime || match) {\n          t.to = !match;"),
    ("chip", "result = rd + (operand ^ 0x80) - 0x80", "result = rd + operand"),
    ("chip", 'case "LTU": t.z = rd < operand;', 'case "LTU": t.z = rd <= operand;'),
    ("chip", "default: return bitsLeft || t.tx.length > 0;", "default: return bitsLeft;"),
    ("chip", "if (t.icnt === 0) t.isr = 0;", ""),
    ("chip", "if (t.rx.length < FIFO_WORDS) t.rx.push(t.isr);", "if (t.rx.length <= FIFO_WORDS) t.rx.push(t.isr);"),
    ("chip", "t.ocnt = t.outShift.bits;\n            this.newFaults |= UNDER;", "this.newFaults |= UNDER;"),
    ("chip", "!levels.some((given) => given[0] === pin)", "true"),
    ("chip", "if (pin < 8) this.uo |= 1 << pin;", "if (pin < 8) this.uo &= ~(1 << pin);"),
    ("chip", "refused = c === action.cycle && allRun;", "refused = false;"),
    ("chip", "(rd >> 1) ^ ((rd & 1) ^ t.lb ? operand : 0)", "(rd >> 1) ^ (rd & 1 ? operand : 0)"),
    ("chip", "if (mask & ~this.run & (1 << n))", "if (mask & (1 << n))"),
    ("link", "const DELAY = 4;", "const DELAY = 5;"),
    ("session", "if (begin >= now) back(now);", ""),
    ("session", "this.planned = this.planned.filter((f) => f.end >= bench.cycle);", "this.planned = [];"),
    ("session", "bench.plugs = bench.plugs.filter(([cycle]) => cycle <= last);", "bench.plugs = [];"),
    ("session", "this.unless(begin, () => { this.sender = before; });", ""),
    ("session", "        this.uartBit = bit;\n", ""),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--node", default="node")
    parser.add_argument("--jobs", type=int, default=4)
    options = parser.parse_args()
    node = options.node
    missed = 0
    scratch = ROOT / ".factory/tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as name, ThreadPoolExecutor(options.jobs) as pool:
        folder = Path(name)
        runs = folder / "runs"
        runs.mkdir()
        list(pool.map(lambda part: subprocess.run([sys.executable, HERE / "random_cases.py", runs, str(part), "8", "0"], check=True, cwd=ROOT), range(8)))
        subprocess.run([sys.executable, HERE / "reference.py", runs, ROOT / "test/scenarios/w13_can_send_beside_uart.yaml"], check=True, cwd=ROOT)
        names = sorted(f.stem for f in runs.glob("*.bin") if "_wrap_" not in f.stem)

        def compare(number: int, bug: tuple[str, str, str] | None) -> tuple[bool, str]:
            copy = folder / f"copy{number}"
            shutil.copytree(ROOT / "site", copy, ignore=shutil.ignore_patterns("tools"))
            if bug:
                file = copy / "js" / f"{bug[0]}.js"
                text = file.read_text()
                if text.count(bug[1]) != 1:
                    raise SystemExit(f"plant.py: {bug[1]!r} is not in {file.name} exactly once")
                file.write_text(text.replace(bug[1], bug[2]))
            own = folder / f"runs{number}"
            own.mkdir()
            for f in runs.iterdir():
                (own / f.name).symlink_to(f)
            tests = [[copy / "tests/lockstep.js", own, *names]] if not bug or bug[0] != "session" else []
            if not tests or not bug:
                tests += [[copy / "tests/interrupt.js", own, part, "4"] for part in "0123"]
            for test in tests:
                done = subprocess.run([node, *test], capture_output=True, text=True)
                if done.returncode:
                    break
            first = next((s for s in (done.stdout + done.stderr).splitlines() if "DIFFERS" in s or "INTERRUPT" in s or "Error" in s), "")
            return done.returncode != 0, first

        bad, first = compare(0, None)
        if bad:
            raise SystemExit(f"plant.py: the port differs without a bug: {first}")
        for bug, (found, first) in zip(BUGS, pool.map(lambda x: compare(*x), enumerate(BUGS, 1))):
            missed += not found
            print(f"{'found ' if found else 'MISSED'} {bug[0]}.js: {' '.join(bug[2].split()) or 'without: ' + bug[1]}\n         {first[:160]}")
    print(f"planted {len(BUGS)} bugs, found {len(BUGS) - missed}")
    return int(missed > 0)


if __name__ == "__main__":
    sys.exit(main())
