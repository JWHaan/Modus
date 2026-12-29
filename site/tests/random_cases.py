"""Random programs on the model, for the page's port: the cases of test/random/w10_cases.py and more seeds of its `scene`.

    python site/tests/random_cases.py OUT_DIR PART PARTS MORE

Levels and host actions are fixed, so the port gets exactly what the model gets. PART of PARTS runs; MORE is the number of seeds beyond those of the repository.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "test/random")]
import w10_cases  # noqa: E402
from model.chip import Chip  # noqa: E402
from model.inputs import Action  # noqa: E402


def cases(more: int):
    """(name, function that makes the case). Two groups are made as a whole."""
    for group, count in w10_cases.GROUPS.items():
        for n in range(count):
            yield f"random_{group}_{n}", lambda group=group, n=n: w10_cases.group(group)[n]
    for n in range(more):
        # 1,000 and up: no seed of test/random. A third of them has a quarter of words with any 16 bits.
        yield f"random_more_{n}", lambda n=n: w10_cases.scene(1000 + n, 0.25 if n % 3 == 2 else 0.0)


def main(folder: Path, part: int, parts: int, more: int) -> None:
    for name, make in list(cases(more))[part::parts]:
        case = make()
        program = [0xFFFF] * 256
        for base, words in case.programs.items():
            program[base:base + len(words)] = words
        actions = []
        for line in case.host:
            cycle, kind, *rest = line.split()
            actions.append(Action(int(cycle), kind, tuple(int(x, 16) for x in rest), name))
        pins = {int(c): (int(ui, 16), int(uio, 16)) for c, ui, uio in map(str.split, case.pins)}
        chip = Chip(program, pins, actions)
        out = bytearray()
        for c in range(case.cycles):
            chip._cycle(c)  # `shown` is what the pins had in cycle c; `uo` can already be that of the next cycle, after a stop
            both = chip.levels[c]
            out += bytes((both & 255, both >> 8, *chip.shown, 0))
        path = folder / name
        path.with_suffix(".json").write_text(json.dumps({"open": True, "cycles": case.cycles, "program": program, "pins": [[c, *v] for c, v in pins.items()],
                                                         "actions": [[a.cycle, a.kind, a.values] for a in actions]}))
        path.with_suffix(".bin").write_bytes(out)
        path.with_suffix(".trace").write_text("".join(r + "\n" for r in chip.records))


if __name__ == "__main__":
    main(Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))
