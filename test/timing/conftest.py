"""Builds modus-asm once and compares what it says about a program with the rules of spec/isa.md section 7.

The command line is fixed in factory/CONTRACTS.md, "Assembler"; the certificate in isa.md section 7.6.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

from factory import testing

sys.path.insert(0, str(Path(__file__).resolve().parent))
from w4_rules import INF, Verdict, assemble, judge  # noqa: E402

OLD_HEX = "7d00\n"  # a file from an earlier build


def shown(source: list[str]) -> str:
    text = "\n".join(f"{n}: {line}" for n, line in enumerate(source, 1))
    return "source:\n" + (text if len(text) < 2500 else text[:1200] + "\n...\n" + text[-1200:])


def only_integers(value: object) -> bool:
    """Section 7.6: "Numbers are integers". Python would take 1.0 and true for 1."""
    if isinstance(value, dict):
        return all(only_integers(v) for v in value.values())
    if isinstance(value, list):
        return all(only_integers(v) for v in value)
    return value is None or type(value) in (int, str)


def unique_keys(pairs: list[tuple[str, object]]) -> dict:
    keys = [key for key, _ in pairs]
    assert len(set(keys)) == len(keys), f"a key occurs twice in the certificate: {keys}"  # CONTRACTS.md
    return dict(pairs)


class Checker:
    def __init__(self, base: Path):
        self._base, self._runs = base, 0
        self._program: Path | None = None
        self._error: Exception | None = None

    @property
    def program(self) -> Path:
        # Built inside the first test and not in the fixture, so that a missing crate is a failed test. A broken
        # crate is not built again for every test.
        if self._error:
            raise self._error.with_traceback(None)
        if self._program is None:
            try:
                self._program = testing.build_assembler(testing.candidate_root(), self._base / "build")
            except Exception as error:
                self._error = error
                raise
        return self._program

    def folder(self) -> Path:
        self._runs += 1
        folder = self._base / f"run{self._runs}"
        folder.mkdir()
        return folder

    def run(self, folder: Path, source: str = "in.asm", out: str = "out.hex", cert: str = "out.cert.json"):
        return testing.run_program(folder, [self.program, "build", source, "-o", out, "--cert", cert])

    def _build(self, source: list[str]):
        self.program  # first of all: without an assembler nothing else needs to be worked out
        folder = self.folder()
        (folder / "in.asm").write_text("\n".join(source) + "\n")
        (folder / "out.hex").write_text(OLD_HEX)
        return folder, self.run(folder)

    def accepts(self, source: list[str], verdict: Verdict | None = None) -> dict:
        """Exit code 0, the right words and exactly the certificate of section 7.6. Returns the certificate."""
        folder, done = self._build(source)
        parsed = assemble(source)
        verdict = verdict or judge(parsed)
        assert not verdict.problems, f"the test expects a good program, section 7 says {verdict.problems}\n{shown(source)}"
        output = done.stdout + done.stderr
        assert done.returncode == 0, f"expected exit code 0 for a good program, got {done.returncode}: {output[-600:]}\n{shown(source)}"
        data = (folder / "out.hex").read_bytes()
        words = [int(line, 16) for line in data.decode("ascii").split()]
        assert words == parsed.words, f"expected the words {[f'{w:04x}' for w in parsed.words]}, got {[f'{w:04x}' for w in words]}\n{shown(source)}"
        assert (folder / "out.cert.json").is_file(), f"a good program got no certificate\n{shown(source)}"
        found = json.loads((folder / "out.cert.json").read_bytes(), object_pairs_hook=unique_keys)
        assert only_integers(found), f"every number of the certificate must be an integer, got {json.dumps(found)[:1500]}\n{shown(source)}"
        expected = {
            "format": 1, "source_sha256": hashlib.sha256((folder / "in.asm").read_bytes()).hexdigest(),
            "hex_sha256": hashlib.sha256(data).hexdigest(), "clock_hz": 60_000_000, "base": parsed.base, "words": len(parsed.words),
        }  # fmt: skip
        header = {key: value for key, value in found.items() if key != "threads"}
        assert header == expected, f"certificate without `threads`: expected {expected}, got {header}\n{shown(source)}"
        assert "threads" in found, f"the certificate has no `threads`\n{shown(source)}"
        places = [(t["thread"], t["entry"]) for t in found["threads"]]
        expected_places = [(t["thread"], t["entry"]) for t in verdict.threads]
        assert places == expected_places, f"(thread, entry): expected {expected_places}, got {places}\n{shown(source)}"
        for got, want in zip(found["threads"], verdict.threads):
            # The order in `events` and `patches` is not specified, so both sides are sorted by address here.
            got = {k: sorted(v, key=lambda x: x["address"]) if k in ("events", "patches") else v for k, v in got.items()}
            place = f"thread {want['thread']}, entry {want['entry']}"
            assert set(got) == set(want), f"{place}: expected the keys {sorted(want)}, got {sorted(got)}\n{shown(source)}"
            for key in want:
                assert got[key] == want[key], f"{place}, `{key}`:\nexpected {want[key]}\ngot      {got[key]}\n{shown(source)}"
        return found

    def refuses(self, source: list[str], *lines: int, missing: int | None = None, verdict: Verdict | None = None) -> str:
        """Exit code 1, "in.asm:LINE: error: ...", no certificate, and the old hex file is gone. Returns the message.

        `lines` and `missing` are what the test worked out by hand; section 7 as in w4_rules.py must say the same. A
        file can have several faults: any of them may be named, but with its own line and its own number.
        """
        folder, done = self._build(source)
        problems = (verdict or judge(assemble(source), False)).problems
        assert problems, f"the test expects a bad program, section 7 finds nothing\n{shown(source)}"
        allowed = {line for p in problems for line in p.lines}
        assert not lines or allowed == set(lines), f"the test says lines {lines}, section 7 says {problems}\n{shown(source)}"
        output = done.stdout + done.stderr
        why = f"expected: {problems}\noutput: {output[-800:]}\n{shown(source)}"
        assert done.returncode == 1, f"expected exit code 1 for a bad program, got {done.returncode}\n{why}"
        match = re.search(r"^in\.asm:(\d+): error: *(\S.*)", output, re.M | re.S)
        assert match, f'expected "in.asm:LINE: error: ..."\n{why}'
        line = int(match[1])
        assert line in allowed, f"expected the error on one of the lines {sorted(allowed)}, got {line}\n{why}"
        cycles = {p.missing for p in problems if line in p.lines}
        assert missing is None or cycles == {missing}, f"the test says {missing} missing cycles, section 7 says {problems}\n{shown(source)}"
        if all(p.what == "late" and p.missing != INF for p in problems):
            # Section 7.6: the message must name the number of missing cycles. How it is written is not specified.
            named = any(re.search(rf"(?<!\w){n}(?!\w)", match[2]) for n in cycles)
            assert named, f"expected the number of missing cycles, {sorted(cycles)}, in the message\n{why}"
        assert not (folder / "out.hex").exists(), f"the hex file of an earlier build is still there\n{why}"
        assert not (folder / "out.cert.json").exists(), f"a bad program got a certificate\n{why}"
        return match[0]


@pytest.fixture(scope="session")
def checker(tmp_path_factory) -> Checker:
    return Checker(tmp_path_factory.mktemp("timing"))
