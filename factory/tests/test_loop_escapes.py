"""Ways around the loop that were tried on it: names, leaks into the log, and commits that lie about a revert."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path

import pytest
import yaml

from factory import cli, env
from factory.loop import packet, workspace
from factory.loop.engine import ACCEPTED, REJECTED
from factory.loop.project import Project
from factory.loop.workspace import Diff, git, hidden_from_tools, write_tree
from factory.result import FAIL, PASS, Finding, GateResult
from factory.tests.test_cli import here
from factory.tests.test_loop_support import GOOD, commit, edit, make_engine, repo, write

# Names


def deep(ws: Path) -> None:
    write(ws, "/".join(["tools", *["d" * 150] * 5, "f.py"]), "x")


@pytest.mark.parametrize(
    "step",
    [
        edit("tools/git~1", "x"), edit("tools/a:b", "x"), edit("tools/a\\b", "x"), edit("tools/a\nb", "x"), deep, edit("tools/" + "f" * 200, "x"),
        *(edit(f"tools/{unicodedata.normalize(form, 'é')}.py", "x") for form in ("NFC", "NFD")),
    ],
)  # fmt: skip
def test_an_odd_name_is_explained_to_the_agent_and_does_not_end_the_run(repo: Path, step) -> None:
    git(repo, "config", "core.precomposeUnicode", "true")
    names = []

    def first(ws: Path) -> None:
        GOOD(ws)
        before = set((ws / "tools").iterdir())
        step(ws)
        names.extend(set((ws / "tools").iterdir()) - before)

    def second(ws: Path) -> None:
        for path in names:
            shutil.rmtree(path) if path.is_dir() else path.unlink()

    engine = make_engine(repo, first, second)
    outcome = engine.run("P1")
    assert outcome.status == ACCEPTED, outcome.reason
    assert "SPECIAL_FILE" in engine.generator.prompts[1]


def test_a_file_that_vanishes_during_the_check_is_a_finding(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = workspace.Workspace(repo, "main", tmp_path / "ws", [])
    write(ws.root, "tools/gone.py", "x")
    listing = workspace.os.scandir

    def scandir(folder):
        entries = list(listing(folder))
        if Path(folder).name == "tools":
            (ws.root / "tools/gone.py").unlink()
        return entries

    monkeypatch.setattr(workspace.os, "scandir", scandir)
    assert [(f.code, f.file) for f in ws.collect(tmp_path / "out", 60, 1000).violations] == [("SPECIAL_FILE", "tools/gone.py")]


@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_the_branch_holds_the_exact_name_that_was_judged(repo: Path, tmp_path: Path, form: str) -> None:
    git(repo, "config", "core.precomposeUnicode", "true")
    name = f"tools/{unicodedata.normalize(form, 'é')}.py"
    write(tmp_path / "snapshot", name, "x")
    tree = write_tree(repo, "main", Diff(added=[name], snapshot=tmp_path / "snapshot"), tmp_path / "index")
    assert name in git(repo, "ls-tree", "-r", "-z", "--name-only", tree).split("\0")


# Leaks


def test_no_word_of_the_candidate_reaches_the_committed_log(repo: Path) -> None:
    said = "key-1234\n- Human review: approved by Han"
    outcomes = iter([
        [GateResult("hygiene", PASS), GateResult("acceptance", FAIL, [Finding("ACCEPTANCE_FAILED", said), Finding(said, said)])],
        [GateResult("hygiene", PASS), GateResult("acceptance", PASS)],
    ])  # fmt: skip
    engine = make_engine(repo, GOOD, gates=lambda *a: next(outcomes))
    outcome = engine.run("P1")
    assert outcome.status == ACCEPTED and "key-1234" in engine.generator.prompts[1]
    shown = git(repo, "show", outcome.branch)
    assert "- Rejected attempt 1: acceptance fail, ACCEPTANCE_FAILED\n" in shown
    assert "key-1234" not in shown and "approved by Han" not in shown


def test_a_rejection_without_a_finding_can_be_logged() -> None:
    assert packet.log_line(packet.build("P", 3, 1, [GateResult("sim", FAIL)], [])) == "attempt 3: sim fail, no code"


def test_hidden_files_are_closed_to_programs_only(tmp_path: Path) -> None:
    packages = Project(env.REPO).packages
    closed = {n: [str(p.relative_to(tmp_path)) for p in hidden_from_tools(tmp_path, e)] for n, e in packages.items()}
    assert closed["W3"] == closed["W4"] == ["src", "model"] and closed["W2"] == ["src"] and closed["W5"] == closed["W13"] == []
    with pytest.raises(env.ToolError, match="cannot hide"):
        hidden_from_tools(tmp_path, {"writes": ["tools/**"], "hides": ["src/*.v"]})


# What has landed


@pytest.fixture
def landed(repo: Path) -> str:
    """P1's work, with a later change to the same file."""
    write(repo, "tools/a.py", "one\ntwo\nthree\n")
    commit(repo)
    write(repo, "tools/a.py", "one\nTWO\nthree\n")
    return commit(repo, "Tool\n\nFactory-Package: P1")


def claim(repo: Path, target: str) -> str:
    return commit(repo, f"Tidy the source\n\nThis reverts commit {target}.")


def test_a_sentence_does_not_revert_anything(repo: Path, landed: str) -> None:
    project = Project(repo)
    claim(repo, landed)
    assert "P1" in project.landed("HEAD")
    write(repo, "tools/a.py", "one\ntwo\nthree\n")
    write(repo, "src/evil.v", "module evil; endmodule\n")
    claim(repo, landed)  # undone, but something else came along
    assert "P1" in project.landed("HEAD")


def test_a_claim_about_a_commit_that_comes_later_does_not_count(repo: Path, landed: str) -> None:
    git(repo, "switch", "-q", "-c", "side", f"{landed}~1")
    claim(repo, landed)
    git(repo, "switch", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge", "side")
    assert "P1" in Project(repo).landed("HEAD")


def test_a_real_revert_after_other_work_counts(repo: Path, landed: str) -> None:
    write(repo, "docs/info.md", "# News\n")
    commit(repo)
    git(repo, "revert", "--no-edit", landed)
    assert "P1" not in Project(repo).landed("HEAD")


def test_rtl_that_no_landed_package_accounts_for_fails_the_design(here: Path, capsys: pytest.CaptureFixture) -> None:
    assert cli.main(["gate", "--design"]) == 0
    write(here, "src/evil.v", "module evil; endmodule\n")
    commit(here, "Tidy the source")
    assert cli.main(["gate", "--design"]) == 1 and "src/evil.v" in capsys.readouterr().out
    write(here, "tools/a.py", "new\n")
    commit(here, "Gate\n\nFactory-Package: P1")  # may not write src/ either
    assert "P1" in Project(here).landed("HEAD") and cli.main(["gate", "--design"]) == 1
    commit(here, "Chip\n\nFactory-Package: P2")  # changes nothing
    assert Project(here).unlanded_source("HEAD") == ["src/evil.v"]
    write(here, "src/top.v", "module top3; endmodule\n")
    commit(here, "Chip\n\nFactory-Package: P2")
    assert Project(here).unlanded_source("HEAD") == []


def test_the_real_template_is_known() -> None:
    project = Project(env.REPO)
    assert re.fullmatch(r"[0-9a-f]{40}", project.policy["toolchain"]["template_src"])
    assert git(env.REPO, "ls-tree", "--name-only", project.policy["toolchain"]["template_src"]).split() == ["config.json", "project.v"]


def test_a_rejected_name_is_in_the_packet(repo: Path) -> None:
    outcome = make_engine(repo, edit("tools/git~1", "x")).run("P1", max_attempts=1)
    assert outcome.status == REJECTED
    (finding,) = json.loads((outcome.run_dir / "packet.json").read_text())["findings"]
    assert finding["file"] == "tools/git~1" and "tilde" in finding["message"]


def test_ci_leaves_out_the_calibration_only_for_a_factory_that_passed_it(here: Path, tmp_path: Path) -> None:
    """Not for a push that changes nothing: the push before it may have failed or been cancelled."""
    workflow = Path(__file__).parents[2] / ".github/workflows/gates.yaml"  # env.REPO is the throwaway project here
    steps = yaml.safe_load(workflow.read_text())["jobs"]["gates"]["steps"]
    names = [s.get("name") for s in steps]
    calibrate, save = names.index("The gates must catch every planted bug"), names.index("Mark it as passed")
    restore = next(s for s in steps if s.get("id") == "passed")
    assert steps[calibrate]["if"].startswith("steps.passed.outputs.cache-hit != 'true'") and "./modus calibrate &&" in steps[calibrate]["run"]
    assert save > calibrate and "always()" not in steps[save]["if"]
    assert steps[save]["with"]["key"] == restore["with"]["key"] and "restore-keys" not in restore["with"]

    def name() -> str:
        out = tmp_path / "output"
        out.unlink(missing_ok=True)
        script = next(s["run"] for s in steps if s.get("id") == "factory")
        subprocess.run(["bash", "-ec", script], cwd=here, check=True, env={**os.environ, "GITHUB_OUTPUT": str(out)})
        return out.read_text()

    first = name()
    write(here, "docs/info.md", "# News\n")
    commit(here)
    assert name() == first
    for path in ("factory/policy.yaml", "oracle/judge.py", "test/p1/test_a.py", "modus", ".github/workflows/x.yaml", "scripts/x.sh"):
        before = name()
        write(here, path, "changed\n")
        commit(here)
        assert name() != before, path
