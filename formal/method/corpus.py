"""All sources that test/timing and test/asm give to the assembler, collected by running these tests (about a minute).

They are kept in the output folder and collected again when a test or the assembler changes. `python formal/method/corpus.py FILE` does the
collecting; it is a process of its own because pytest leaves much behind."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import solve
from solve import HERE, ROOT

TESTS = ["test/timing", "test/asm"]
LEFT_OUT = "test/timing/test_method.py"  # runs the quick check of this folder and has no sources of its own


def sources() -> list[str]:
    files = sorted(p for folder in [*TESTS, "tools/asm/src"] for p in (ROOT / folder).rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    key = hashlib.sha256(b"".join(p.name.encode() + b"\0" + p.read_bytes() for p in files)).hexdigest()[:16]
    kept = solve.OUT / f"corpus_{key}.json"
    if not kept.exists():
        kept.parent.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(["nice", "-n", "5", sys.executable, str(HERE / "corpus.py"), str(kept)], cwd=ROOT, capture_output=True, text=True,
                              env={**os.environ, "MODUS_ROOT": str(ROOT)})  # fmt: skip
        if done.returncode or not kept.exists():
            raise SystemExit(f"formal/method: the tests that give the sources failed:\n{done.stdout[-3000:]}{done.stderr[-3000:]}")
    found = json.loads(kept.read_text())
    assert len(found) > 1000, f"only {len(found)} sources"
    return found


def collect(file: Path) -> int:
    sys.path.append(str(ROOT))
    import pytest

    from factory import testing

    seen: dict[str, None] = {}
    original = testing.run_program

    def run_program(folder, argv, *args, **kwargs):
        argv = list(argv)
        if len(argv) > 2 and argv[1] == "build" and (folder / argv[2]).is_file():
            seen.setdefault((folder / argv[2]).read_bytes().decode("utf-8", "replace").replace("\0", " "))
        return original(folder, argv, *args, **kwargs)

    testing.run_program = run_program
    settings = ["-c", str(ROOT / "factory/pytest.ini"), f"--rootdir={ROOT}", "--import-mode=importlib", "-q", f"--ignore={ROOT / LEFT_OUT}"]
    code = pytest.main([*settings, *(str(ROOT / t) for t in TESTS)])
    if code == 0:
        file.write_text(json.dumps(list(seen)))
    return int(code)


if __name__ == "__main__":
    sys.exit(collect(Path(sys.argv[1])))
