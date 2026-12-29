"""The job `gates` in gates.yaml: its limit, and which files leave the mark of the proofs unchanged."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

from factory import env
from factory.loop.workspace import git
from factory.tests.test_loop_support import write

FILES = {
    "factory/human_gates.yaml": "G1: {}\n",
    "factory/README.md": "# Factory\n",
    "factory/CONTRACTS.md": "# Contracts\n",
    "factory/prompts/builder.md": "Build.\n",
    "factory/tests/test_a.py": "def test_a(): pass\n",
    "factory/policy.yaml": "loop: {}\n",
    "factory/loop/engine.py": "x = 1\n",
    "src/top.v": "module top; endmodule\n",
    "info.yaml": "project: {}\n",
    "formal/props.sv": "// properties\n",
    "scripts/setup.sh": "true\n",
    "modus": "#!/bin/sh\n",
    ".github/workflows/gates.yaml": "name: gates\n",
}
LEFT_OUT = [
    "factory/human_gates.yaml",
    "factory/README.md",
    "factory/CONTRACTS.md",
    "factory/prompts/builder.md",
    "factory/tests/test_a.py",
    "factory/prompts/new_role.md",  # a new file in a listed folder
    "factory/tests/test_new.py",
]
COUNTS = [
    "factory/policy.yaml",
    "factory/loop/engine.py",
    "factory/new_module.py",  # a new file counts by default
    "factory/human_gates.yaml.bak",
    "factory/README.md.bak",
    "factory/tests.py",
    "src/top.v",
    "info.yaml",  # the gate `formal` refuses a design whose source list is wrong
    "formal/props.sv",
    "scripts/setup.sh",
    "modus",
    ".github/workflows/gates.yaml",
]


def job() -> dict:
    return yaml.safe_load((env.REPO / ".github/workflows/gates.yaml").read_text())["jobs"]["gates"]


def test_the_jobs_other_than_the_proofs_may_take_three_hours() -> None:
    assert job()["timeout-minutes"] == "${{ matrix.part == 'proofs' && 240 || 180 }}"


def mark(root: Path, files: dict[str, str]) -> str:
    """The hash that the step `chip` writes for a committed tree."""
    for rel, text in files.items():
        write(root, rel, text)
    git(root, "init", "-q", "-b", "main")
    for key, value in {"user.name": "Test", "user.email": "test@example.com", "commit.gpgSign": "false", "core.hooksPath": "/dev/null"}.items():
        git(root, "config", key, value)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "tree")
    (step,) = [s["run"] for s in job()["steps"] if s.get("id") == "chip"]
    output = root.parent / f"{root.name}.output"
    subprocess.run(["bash", "-e", "-c", step], cwd=root, check=True, env={**os.environ, "GITHUB_OUTPUT": str(output)})
    return output.read_text()


@pytest.fixture
def base(tmp_path: Path) -> str:
    return mark(tmp_path / "base", FILES)


@pytest.mark.parametrize("path", LEFT_OUT)
def test_changing_a_file_that_cannot_change_a_proof_keeps_the_mark(tmp_path: Path, base: str, path: str) -> None:
    assert mark(tmp_path / "changed", {**FILES, path: "changed\n"}) == base


@pytest.mark.parametrize("path", COUNTS)
def test_changing_any_other_file_changes_the_mark(tmp_path: Path, base: str, path: str) -> None:
    assert mark(tmp_path / "changed", {**FILES, path: "changed\n"}) != base


def test_a_hash_that_cannot_be_made_stops_the_job(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without this, every commit would get the hash of an empty list, and the mark of one would excuse all others."""
    write(tmp_path, "bin/awk", "#!/bin/sh\nexit 2\n")
    (tmp_path / "bin/awk").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    with pytest.raises(subprocess.CalledProcessError):
        mark(tmp_path / "tree", FILES)
