"""Builds the programs of W12 and runs them in the model on inputs that no scenario shows; the oracle judges the pins.

The scenarios are fixed text that a program could answer by heart (factory/CONTRACTS.md, "What a tag needs"). Here the data is random, with fixed seeds.
The model is the one of W2: spec/architecture.md, "Trace". Its cycle n is cycle n of the oracle here, because reset ends in cycle 0.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from factory import env, testing

sys.path.insert(0, str(Path(__file__).resolve().parent))
import w12_host  # noqa: E402


class Program:
    def __init__(self, folder: Path, hex_text: str, certificate: dict):
        self.folder, self.certificate = folder, certificate
        self.words = [int(line, 16) for line in hex_text.split()]
        self.runs = 0

    def entries(self, thread: int) -> list[int]:
        return [t["entry"] for t in self.certificate["threads"] if t["thread"] == thread]

    def run(self, change, entries: dict[int, int], host: list[str], ui: dict[int, int], uio: dict[int, int], cycles: int):
        """`change` gives the new value of a ranged LDW, `ui` and `uio` the outside levels from a cycle on. Returns (levels by pin, results of host reads)."""
        self.runs += 1
        folder = self.folder / f"run{self.runs}"
        folder.mkdir()
        words = w12_host.patched(self.words, self.certificate, change)
        (folder / "p.hex").write_text("".join(f"{w:04x}\n" for w in words))
        start = [f"{2 + 2 * i} entry {t} {e:x}" for i, (t, e) in enumerate(entries.items())] + [f"20 run {sum(1 << t for t in entries):x}"]
        (folder / "host").write_text("\n".join(start + host) + "\n")
        a = b = 0xFF
        lines = []
        for cycle in sorted({*ui, *uio}):
            a, b = ui.get(cycle, a), uio.get(cycle, b)
            lines.append(f"{cycle} {a:02x} {b:02x}")
        (folder / "pins").write_text("\n".join(lines) + "\n")
        root = testing.candidate_root()
        argv = [env.PYTHON, "-P", root / "factory/launch.py", "model", "--program", f"{folder / 'p.hex'}@{self.certificate['base']}", "--pins", str(folder / "pins"), "--host", str(folder / "host"),
                "--cycles", str(cycles), "--out", str(folder / "out")]  # fmt: skip
        done = testing.run_program(root, argv, timeout=120)
        assert done.returncode == 0, f"the model exits with {done.returncode}: {(done.stdout + done.stderr)[-600:]}"
        pins, reads = {}, []
        for record in (line.split() for line in (folder / "out").read_text().splitlines()):
            if record[0] == "P":
                pins[int(record[1])] = [int(x, 16) for x in record[2:]]
            elif record[0] == "H":
                reads.append(int(record[-1], 16))
        return _levels(pins, ui, uio, cycles), reads


def _levels(pins: dict[int, list[int]], ui: dict[int, int], uio: dict[int, int], cycles: int) -> dict[str, list[int]]:
    names = ("ui_in", "uo_out", "uio", "uio_out", "uio_oe", "peer_oe")
    out: dict[str, list[int]] = {f"{name}[{i}]": [] for name in names for i in range(8)}
    a, b, state = 0xFF, 0xFF, [0xFF, 0, 0]
    for cycle in range(cycles):
        a, b, state = ui.get(cycle, a), uio.get(cycle, b), pins.get(cycle, state)
        uo, value, enable = state
        for name, bits in zip(names, (a, uo, value & enable | b & ~enable, value, enable, ~b)):
            for i in range(8):
                out[f"{name}[{i}]"].append(bits >> i & 1)
    out["rst_n"] = [1] * cycles
    # A cycle of reset in front: reset ends in cycle 0 of the model, and the oracle counts idle times from there.
    return {name: [0 if name == "rst_n" else levels[0], *levels] for name, levels in out.items()}


@pytest.fixture(scope="session")
def programs(tmp_path_factory):
    """programs("uart") is programs/uart.asm, built by the assembler of the candidate. A missing file is a failed test."""
    base, built = tmp_path_factory.mktemp("w12"), {}

    def get(name: str) -> Program:
        root = testing.candidate_root()
        source = root / "programs" / f"{name}.asm"
        assert source.is_file(), f"programs/{name}.asm does not exist"
        if name not in built:
            if "asm" not in built:
                built["asm"] = testing.build_assembler(root, base / "build")
            folder = base / name
            (folder / "programs").mkdir(parents=True, exist_ok=True)
            (folder / "programs" / f"{name}.asm").write_bytes(source.read_bytes())
            argv = [built["asm"], "build", f"programs/{name}.asm", "-o", f"programs/{name}.hex", "--cert", f"programs/{name}.cert.json"]
            done = testing.run_program(folder, argv)
            assert done.returncode == 0, f"modus-asm refuses programs/{name}.asm: {(done.stdout + done.stderr)[-800:]}"
            built[name] = Program(folder, (folder / f"programs/{name}.hex").read_text(), json.loads((folder / f"programs/{name}.cert.json").read_text()))
        return built[name]

    return get
