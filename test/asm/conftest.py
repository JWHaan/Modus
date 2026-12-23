"""Builds modus-asm once and runs it. The command line is fixed in factory/CONTRACTS.md, "Assembler"."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from factory import testing


@dataclass
class Build:
    source: str
    code: int
    output: str  # stdout and stderr: the contract does not name the stream of an error
    hex: bytes | None  # None: the file was not written
    cert: bytes | None

    @property
    def words(self) -> list[int]:
        """isa.md section 6: a text file with one word of four hex digits per line."""
        assert self.code == 0, f"expected exit code 0, got {self.code}\n{self.output[-600:]}\nsource:\n{self.source[:1500]}"
        assert self.hex is not None, f"exit code 0, but no hex file\nsource:\n{self.source[:1500]}"
        lines = self.hex.decode("ascii").splitlines()
        bad = [line for line in lines if not re.fullmatch("[0-9a-fA-F]{4}", line)]
        assert not bad, f"expected four hex digits on each line of the hex file, got {bad[:3]}"
        return [int(line, 16) for line in lines]


class Assembler:
    def __init__(self, base: Path):
        self._base, self._runs = base, 0
        self._program: Path | None = None
        self._error: Exception | None = None

    @property
    def program(self) -> Path:
        # Built inside the first test and not in a fixture, so that a missing crate is a failed test. A
        # broken crate is not built again for every test.
        if self._error:
            raise self._error.with_traceback(None)  # or its traceback would grow with every test
        if self._program is None:
            try:
                self._program = testing.build_assembler(testing.candidate_root(), self._base / "build")
            except Exception as error:
                self._error = error
                raise
        return self._program

    def _folder(self) -> Path:
        self._runs += 1
        folder = self._base / f"run{self._runs}"
        folder.mkdir()
        return folder

    def build(self, source: str | list[str], name: str = "in.asm") -> Build:
        text = source if isinstance(source, str) else "\n".join(source) + "\n"
        program, folder = self.program, self._folder()
        (folder / name).write_bytes(text.encode())
        done = testing.run_program(folder, [program, "build", name, "-o", "out.hex", "--cert", "out.cert.json"])
        hex_file, cert = folder / "out.hex", folder / "out.cert.json"
        return Build(
            text, done.returncode, done.stdout + done.stderr,
            hex_file.read_bytes() if hex_file.exists() else None, cert.read_bytes() if cert.exists() else None,
        )  # fmt: skip

    def run_disasm(self, text: str):
        program, folder = self.program, self._folder()
        (folder / "in.hex").write_text(text)
        return testing.run_program(folder, [program, "disasm", "in.hex"])

    def disasm(self, words: list[int]) -> str:
        done = self.run_disasm("".join(f"{w:04x}\n" for w in words))
        assert done.returncode == 0, f"disasm of {words[:4]}...: expected exit code 0, got {done.returncode}: {done.stderr[-600:]}"
        return done.stdout

    def refuses(self, source: list[str], *lines: int, name: str = "in.asm") -> None:
        """Exit code 1, "IN.asm:LINE: error: ..." with one of `lines`, and no output files."""
        done = self.build(source, name)
        shown = "\n".join(f"{i}: {text}" for i, text in enumerate(source, 1))
        shown = shown if len(shown) < 1500 else "...\n" + shown[-600:]
        assert done.code == 1, f"expected exit code 1, got {done.code}\n{done.output[-600:]}\nsource:\n{shown}"
        found = re.findall(rf"^{re.escape(name)}:(\d+): error: *\S", done.output, re.M)
        assert found, f'expected "{name}:LINE: error: ...", got {done.output[-600:]!r}\nsource:\n{shown}'
        assert int(found[0]) in lines, f"expected the error on line {lines}, got {found[0]}\n{done.output[-600:]}\nsource:\n{shown}"
        # isa.md section 7.6: a refused program leaves no hex file; "otherwise" there is a certificate.
        assert done.hex is None and done.cert is None, f"a refused program left output files\nsource:\n{shown}"


@pytest.fixture(scope="session")
def asm(tmp_path_factory) -> Assembler:
    return Assembler(tmp_path_factory.mktemp("asm"))
