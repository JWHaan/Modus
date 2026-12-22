"""A throwaway project and stand-ins for the paid parts of the loop."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
import yaml

from factory import env
from factory.loop.engine import Engine
from factory.loop.review import Review
from factory.loop.runner import DONE, GeneratorResult, ScriptedGenerator
from factory.loop.workspace import git
from factory.result import FAIL, PASS, Finding, GateResult

PACKAGES = {
    "W0": {"title": "Setup", "status": "built_with_factory", "needs": [], "done_when": "It builds."},
    "P1": {
        "title": "Adder tool", "needs": ["W0"], "writes": ["tools/**"], "hides": ["model/**"],
        "gates": ["hygiene", "acceptance"], "tests": ["test/p1"], "done_when": "It adds.",
    },
    "P2": {"title": "Next", "needs": ["P1"], "human_gate": "G1", "writes": ["src/**"], "gates": ["lint"], "tests": [], "done_when": "x"},
    "P3": {"title": "Untested", "needs": ["W0"], "writes": ["tools/**"], "gates": ["acceptance"], "tests": ["test/p3"], "done_when": "It adds."},
    "V1": {"title": "Proofs", "role": "verifier", "needs": ["W0"], "writes": ["formal/**"], "gates": ["formal"], "tests": [], "done_when": "x"},
}  # fmt: skip

FILES = {
    "tools/a.py": "old\n",
    "model/secret.py": "answer = 42\n",
    "src/top.v": "module top; endmodule\n",
    "test/p1/test_a.py": "def test_a(): pass\n",
    "formal/props.sv": "// properties\n",
    "oracle/judge.py": "strict = True\n",
    "docs/info.md": "# Info\n",
    "HANDOFF.md": "# Brief\n",
    "modus": "#!/bin/sh\n",
    ".gitignore": ".factory/\n",
}


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def commit(repo: Path, message: str = "change") -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


def make_repo(root: Path) -> Path:
    root.mkdir()
    for rel, text in FILES.items():
        write(root, rel, text)
    shutil.copytree(env.REPO / "factory" / "prompts", root / "factory" / "prompts")
    for name in ("policy.yaml", "human_gates.yaml", "allowed_signers"):
        shutil.copy(env.REPO / "factory" / name, root / "factory" / name)
    write(root, "factory/packages.yaml", yaml.safe_dump({"packages": PACKAGES}, sort_keys=False))
    git(root, "init", "-q", "-b", "main")
    for key, value in {"user.name": "Test", "user.email": "test@example.com", "commit.gpgSign": "false", "core.hooksPath": "/dev/null"}.items():
        git(root, "config", key, value)
    git(root, "add", "-A")
    policy = (root / "factory/policy.yaml").read_text()
    source = git(root, "write-tree", "--prefix=src/").strip()
    write(root, "factory/policy.yaml", re.sub(r"template_src: \w+", f"template_src: {source}", policy))
    commit(root, "Start")
    return root


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "repo")


def edit(rel: str, text: str):
    return lambda ws: write(ws, rel, text)


GOOD = edit("tools/a.py", "good\n")
BAD = edit("tools/a.py", "bad\n")


class FakeGates:
    """Passes when tools/a.py says good. Remembers what it was given."""

    def __init__(self) -> None:
        self.roots: list[Path] = []

    def __call__(self, names, root, out, policy, package) -> list[GateResult]:
        self.roots.append(root)
        results = []
        for name in names:
            if name == "acceptance" and (root / "tools/a.py").read_text() != "good\n":
                finding = Finding("ACC_FAIL", "2 + 2 gave 5", file="tools/a.py", line=len(self.roots), cycle=7, window="clk _-_-")
                return [*results, GateResult(name, FAIL, [finding])]
            results.append(GateResult(name, PASS))
        return results


APPROVE = {"approve": True, "problems": []}


class FakeReviewer:
    name = "fake"

    def __init__(self, *verdicts: object, session: GeneratorResult | None = None) -> None:
        self.verdicts = list(verdicts) or [APPROVE]
        self.session = session or GeneratorResult(DONE, model="none")
        self.prompts: list[str] = []

    def review(self, prompt, root, limits) -> Review:
        verdict = self.verdicts[min(len(self.prompts), len(self.verdicts) - 1)]
        self.prompts.append(prompt)
        return Review(verdict, self.session)


def make_engine(repo: Path, *steps, reviewer=None, gates=None, cost: float = 0.0, **options) -> Engine:
    return Engine(repo, ScriptedGenerator(list(steps), cost), reviewer or FakeReviewer(), gates or FakeGates(), **options)
