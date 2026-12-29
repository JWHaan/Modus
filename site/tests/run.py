"""Tests the page's port of the chip against the golden model and the oracle.

    python site/tests/run.py [--node NODE] [--more N] [--jobs J] [--slow] [PART OF A SCENARIO'S NAME ...]

1. Every scenario of test/scenarios/ (with --slow also test/surprise/slow/) whose program is on main: the model with the original devices, and
   the port with its own devices and serial port, each on its own. Every pin in every cycle and every record must be equal.
2. The project's oracle judges the pins of the port, HMISO included, by the checks of the scenario.
3. The random cases of test/random/ and N more seeds: every pin in every cycle and every record.
4. The page's own sessions: the tour, each protocol loaded beside the UART, each prepared change. The model gets the same input as the port.
   And sessions with loads that interrupt each other in many orders and cycles (interrupt.js): the state after them, and some of them against the model.
5. The assembler of the page against the one of the command line: words, certificates and messages, on the programs, the changes, and each
   program with one more instruction before each of its timed instructions.
6. What the page says in plain words about the scenarios is compared with what they expect (decode.js).

This compares runs. It proves nothing about programs or inputs that are not among them.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
WORK = ROOT / ".factory/tmp"
CARGO = "cargo"
REST = (0b1101_1101, 0xFF, 0xFF, 0x00, 0x00)  # ui, uo, uio, uio_oe, pins that a device pulls


def scenarios(slow: bool, parts: list[str]) -> list[Path]:
    files = sorted((ROOT / "test/scenarios").glob("*.yaml")) + (sorted((ROOT / "test/surprise/slow").glob("*.yaml")) if slow else [])
    out = []
    for file in files:
        program = yaml.safe_load(file.read_text()).get("program")
        if program and not (ROOT / program).is_file():
            print(f"left out: {file.name}, {program} is not on main")
        elif not parts or any(p in file.stem for p in parts):
            out.append(file)
    return out


def judge(file: Path, folder: Path) -> dict[str, int]:
    """The findings of the oracle for each check, on the pins of the port."""
    from oracle.judge import judge_by_check
    from oracle.trace import PinTrace

    scenario = yaml.safe_load(file.read_text())
    data = (folder / f"{scenario['name']}.pins").read_bytes()
    ports = ("ui_in", "uo_out", "uio", "uio_oe", "peer_oe")
    before = list(REST)
    before[0], before[2] = data[0], data[2]  # the devices are at rest from the reset on
    levels = {}
    for i, port in enumerate(ports):
        column = data[i::5]
        for bit in range(8):
            # 2 cycles of reset, then the 2 cycles from the end of reset at the pad to cycle 0
            levels[f"{port}[{bit}]"] = [before[i] >> bit & 1] * 4 + [byte >> bit & 1 for byte in column]
    for bit in range(8):  # two of the oracle's signals that say who drives: the port has no conflict, the chip wins at the pad as in the model
        levels[f"conflict[{bit}]"] = [0] * len(levels["ui_in[0]"])
        levels[f"uio_out[{bit}]"] = levels[f"uio[{bit}]"]
        levels[f"peer_out[{bit}]"] = [0] * len(levels["ui_in[0]"])
    levels["rst_n"] = [0, 0] + [1] * (len(data) // 5 + 2)
    return {check: len(findings) for check, findings in judge_by_check(scenario, PinTrace.from_levels(levels)).items()}


def replay(folder: Path, name: str) -> None:
    """The golden model with the input of a session of the page. Writes what lockstep.js compares."""
    from model.chip import Chip
    from model.inputs import Action

    case = json.loads((folder / f"{name}.json").read_text())
    pins = {c: (ui, uio) for c, ui, uio in case["pins"]}
    chip = Chip(case["program"], pins, [Action(c, kind, tuple(values), name) for c, kind, values in case["actions"]])
    out = bytearray()
    for c in range(case["cycles"]):
        chip._cycle(c)
        both = chip.levels[c]
        out += bytes((both & 255, both >> 8, *chip.shown, 0))
    (folder / f"{name}.bin").write_bytes(out)
    (folder / f"{name}.trace").write_text("".join(r + "\n" for r in chip.records))


def command_line(folder: Path, build: Path) -> int:
    """How many sources get another answer from the command line tool than from the page."""
    subprocess.run([CARGO, "build", "-q", "--release", "--offline", "--locked", "--manifest-path", ROOT / "tools/asm/Cargo.toml", "--target-dir", build], check=True)
    wrong, kinds = 0, {}
    for item in json.loads((folder / "sources.json").read_text()):
        answer = item["answer"]
        kinds[answer["kind"]] = kinds.get(answer["kind"], 0) + 1
        (folder / "x.asm").write_text(item["source"])
        for old in ("x.hex", "x.json"):
            (folder / old).unlink(missing_ok=True)
        done = subprocess.run([build / "release/modus-asm", "build", "x.asm", "-o", "x.hex", "--cert", "x.json"], cwd=folder, capture_output=True, text=True)
        if answer["kind"] == "ok":
            same = done.returncode == 0 and (folder / "x.hex").read_text().split() == [f"{w:04x}" for w in answer["words"]] and (folder / "x.json").read_text().rstrip() == answer["text"].rstrip()
        else:
            same = done.returncode != 0 and not (folder / "x.hex").exists() and done.stderr.strip() == f"x.asm:{answer['line']}: error: {answer['message']}"
        if not same:
            wrong += 1
            print(f"ASSEMBLER page: {answer['kind']} {answer.get('line')} {answer.get('message')}\n  command line: {done.stderr.strip()}")
    print(f"assembler: {sum(kinds.values())} sources ({', '.join(f'{n} {k}' for k, n in kinds.items())}), {wrong} with another answer than the command line tool")
    return wrong


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--node", default="node")
    parser.add_argument("--more", type=int, default=400)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--slow", action="store_true")
    parser.add_argument("--random-only", action="store_true", help="no scenarios")
    parser.add_argument("parts", nargs="*")
    options = parser.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    failed = 0
    total = {"scenarios": [0, 0, 0], "random": [0, 0, 0], "sessions": [0, 0, 0]}
    with tempfile.TemporaryDirectory(dir=WORK) as name, ThreadPoolExecutor(options.jobs) as pool:
        folder = Path(name)

        def python(*arguments: object) -> None:
            subprocess.run([sys.executable, *map(str, arguments)], check=True, cwd=ROOT)

        def compare(group: str, names: list[str]) -> bool:
            done = subprocess.run([options.node, HERE / "lockstep.js", folder, *names], capture_output=True, text=True)
            lines = done.stdout.splitlines()
            for line in lines[:-1]:
                print(line)
            if not lines or not lines[-1].startswith("{"):
                print(done.stdout + done.stderr)
                return False
            result = json.loads(lines[-1])
            for i, key in enumerate(("runs", "cycles", "records")):
                total[group][i] += result[key]
            return done.returncode == 0

        if options.random_only:
            options.parts = []
        files = [] if options.random_only else scenarios(options.slow, options.parts)
        # Long scenarios first, one at a time to each process.
        files.sort(key=lambda f: -yaml.safe_load(f.read_text())["max_cycles"])

        def scenario(file: Path) -> int:
            python(HERE / "reference.py", folder, file)
            return not compare("scenarios", [yaml.safe_load(file.read_text())["name"]])

        failed += sum(pool.map(scenario, files))
        print(f"scenarios: {total['scenarios'][0]} runs, {total['scenarios'][1]:,} cycles and {total['scenarios'][2]:,} records compared with the model")

        checks = found = 0
        for file, result in zip(files, pool.map(lambda f: judge(f, folder), files)):
            checks += len(result)
            for check, findings in result.items():
                if findings:
                    found += 1
                    print(f"ORACLE {file.stem}: {findings} findings in {check}")
        failed += found
        print(f"oracle: {checks} checks of these scenarios on the pins of the port, {checks - found} accepted")

        done = subprocess.run([options.node, HERE / "decode.js", folder, *(str(f) for f in files)], input=json.dumps([yaml.safe_load(f.read_text()) for f in files]), text=True)
        failed += done.returncode != 0

        if not options.parts:
            def random(part: int) -> int:
                python(HERE / "random_cases.py", folder, part, options.jobs * 4, options.more)
                return 0

            list(pool.map(random, range(options.jobs * 4)))
            done = subprocess.run([options.node, HERE / "session.js", folder], capture_output=True, text=True)
            lines = done.stdout.splitlines()
            print("\n".join(lines[:-1]) or done.stderr, end="\n" if lines[:-1] or done.stderr else "")
            result = json.loads(lines[-1])
            failed += result["failed"]
            sessions = result["names"]
            parts = list(pool.map(lambda i: subprocess.run([options.node, HERE / "interrupt.js", folder, str(i), "4"], capture_output=True, text=True), range(4)))
            count = {"runs": 0, "loads": 0, "failed": 0}
            for done in parts:
                *lines, last = done.stdout.splitlines() or [""]
                print("".join(line + "\n" for line in lines) + done.stderr, end="")
                if not last.startswith("{"):
                    raise SystemExit("interrupt.js gave no result")
                result = json.loads(last)
                sessions += result["names"]
                for key in count:
                    count[key] += result[key]
            failed += count["failed"]
            print(f"interrupted loads: {count['runs']} sessions with {count['loads']} loads, {count['failed']} wrong")
            list(pool.map(lambda n: replay(folder, n), sessions))
            failed += not compare("sessions", sessions)
            print(f"sessions of the page: {total['sessions'][0]} runs, {total['sessions'][1]:,} cycles and {total['sessions'][2]:,} records compared with the model")
            failed += command_line(folder, WORK / "asm")
            names = sorted(f.stem for f in folder.glob("random_*.json"))
            failed += sum(pool.map(lambda i: bool(names[i::options.jobs]) and not compare("random", names[i::options.jobs]), range(options.jobs)))
            print(f"random programs: {total['random'][0]} runs, {total['random'][1]:,} cycles and {total['random'][2]:,} records compared with the model")
    cycles = total["scenarios"][1] + total["random"][1] + total["sessions"][1]
    print(f"{'FAILED' if failed else 'equal'}: {cycles:,} cycles in all")
    return int(failed > 0)


if __name__ == "__main__":
    sys.exit(main())
