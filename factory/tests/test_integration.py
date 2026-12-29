import json

import pytest
import yaml

from factory.env import ToolError
from factory.loop import board
from factory.loop.integration import prepare
from factory.loop.project import Project
from factory.loop.workspace import git
from factory.tests.test_loop_support import commit, repo, write


def branches(repo, conflict=False):
    packages = {n: {"writes": ["programs/**"], "title": n, "done_when": "both programs work", "gates": ["programs"], "tests": [f"test/{n}"]}
                for n in ("P1", "P2")}
    write(repo, "factory/packages.yaml", yaml.safe_dump({"packages": packages}))
    base = commit(repo)
    for name in packages:
        git(repo, "switch", "-qc", name)
        write(repo, "programs/" + ("same" if conflict else name) + ".asm", name)
        tip = commit(repo, f"{name}\n\nFactory-Package: {name}\nFactory-Run: {name}")
        git(repo, "switch", "-q", "main")
        gates = [{"gate": g, "status": "pass"} for g in ("guard", "programs", "review")]
        data = dict(status="accepted", role="builder", cost_usd=1, attempts=1, branch=name, package=name,
                    base=base, commit=tip, gates=gates)
        write(repo, f".factory/runs/{name}/run.json", json.dumps(data))
    return Project(repo)


def test_both_programs_judged_without_moving_main(repo):
    project = branches(repo)
    evidence, checks, package = prepare(project, ["P1", "P2"])
    assert checks == ["programs"]
    assert package["landed"] == ["P1", "P2"]
    assert package["tests"] == ["test/P1", "test/P2"]
    assert git(repo, "ls-tree", "--name-only", evidence["tree"], "programs/").splitlines() == [
        "programs/P1.asm", "programs/P2.asm"]
    assert project.commit() == evidence["base"]
    assert not (repo / "programs").exists()
    commit(repo)
    with pytest.raises(ToolError, match="current main"):
        prepare(project, ["P1", "P2"])


def test_conflict_refused(repo):
    project = branches(repo, conflict=True)
    with pytest.raises(ToolError, match="merge-tree"):
        prepare(project, ["P1", "P2"])


def test_missing_review_refused(repo):
    project = branches(repo)
    path = repo / ".factory/runs/P2/run.json"
    record = json.loads(path.read_text())
    record["gates"].pop()
    path.write_text(json.dumps(record))
    with pytest.raises(ToolError, match="incomplete"):
        prepare(project, ["P1", "P2"])


def test_combined_reviewer_sees_both_changes_and_can_reject(repo, tmp_path):
    from factory.loop.integration import review_pair
    from factory.tests.test_loop_support import FakeReviewer
    project = branches(repo)
    evidence, _, _ = prepare(project, ["P1", "P2"])
    names = ["programs", "sim", "acceptance"]
    write(tmp_path, "checks/results.json", json.dumps([{"gate": g, "status": "pass"} for g in names]))
    reviewer = FakeReviewer({"approve": False, "problems": []})
    assert not review_pair(project, evidence, names, repo, tmp_path, reviewer).ok
    assert all(name in reviewer.prompts[0] for name in ["P1.asm", "P2.asm"])
    with pytest.raises(ToolError):
        review_pair(project, evidence, ["programs"], repo, tmp_path, reviewer)


def update_record(repo, name, **fields):
    path = repo / f".factory/runs/{name}/run.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **fields}))


def state(project, name):
    return board.dashboard(project)["packages"][name]["state"]


def test_a_branch_amended_after_its_review_is_refused(repo):
    """The parent and both trailers stay the same, so only the stored commit shows it."""
    project = branches(repo)
    git(repo, "switch", "-q", "P2")
    write(repo, "programs/P2.asm", "not reviewed")
    git(repo, "commit", "-qa", "--amend", "--no-edit")
    git(repo, "switch", "-q", "main")
    assert state(project, "P1") == "awaiting integration" and state(project, "P2") == "accepted branch changed"
    with pytest.raises(ToolError, match="P2"):
        prepare(project, ["P1", "P2"])


def test_a_branch_amended_while_the_board_is_read_is_refused(repo, monkeypatch):
    project = branches(repo)
    seen = board.dashboard(project)
    monkeypatch.setattr(board, "dashboard", lambda _: seen)
    git(repo, "switch", "-q", "P2")
    write(repo, "programs/P2.asm", "not reviewed")
    git(repo, "commit", "-qa", "--amend", "--no-edit")
    git(repo, "switch", "-q", "main")
    with pytest.raises(ToolError, match="P2 branch changed after its review"):
        prepare(project, ["P1", "P2"])


@pytest.mark.parametrize("trailers", ["Factory-Package: P1\nFactory-Run: other", "Factory-Package: P2\nFactory-Run: P1", "no trailer"])
def test_a_branch_that_moved_is_not_awaiting_integration(repo, trailers):
    """Even if the record names the new commit: it must also be the work of this package and run."""
    project = branches(repo)
    git(repo, "switch", "-q", "P1")
    git(repo, "commit", "-q", "--amend", "-m", f"P1\n\n{trailers}")
    update_record(repo, "P1", commit=git(repo, "rev-parse", "HEAD").strip())
    git(repo, "switch", "-q", "main")
    assert state(project, "P1") == "accepted branch changed"
    with pytest.raises(ToolError, match="P1 needs an accepted"):
        prepare(project, ["P1", "P2"])


def test_a_second_commit_on_the_branch_is_not_awaiting_integration(repo):
    project = branches(repo)
    git(repo, "switch", "-q", "P1")
    tip = commit(repo, "more\n\nFactory-Package: P1\nFactory-Run: P1")
    git(repo, "switch", "-q", "main")
    update_record(repo, "P1", commit=tip)
    assert state(project, "P1") == "accepted branch changed"


def test_an_old_record_without_a_commit_says_so(repo):
    project = branches(repo)
    path = repo / ".factory/runs/P2/run.json"
    record = json.loads(path.read_text())
    del record["commit"]
    path.write_text(json.dumps(record))
    assert state(project, "P2") == board.NO_COMMIT
    with pytest.raises(ToolError, match="P2 was accepted before runs stored their commit"):
        prepare(project, ["P1", "P2"])


@pytest.mark.parametrize("stray", ["tools/extra.py", "programs/CLAUDE.md"])
def test_a_branch_with_files_that_are_not_its_own_is_refused(repo, stray):
    """The first belongs to another package, which the guard lets pass. The second lies in programs/, but is protected."""
    project = branches(repo)
    packages = yaml.safe_load((repo / "factory/packages.yaml").read_text())
    packages["packages"]["P3"] = {"title": "P3", "writes": ["tools/**"], "gates": ["programs"]}
    write(repo, "factory/packages.yaml", yaml.safe_dump(packages))
    base = commit(repo)
    for name in ("P1", "P2"):
        git(repo, "switch", "-qC", name, base)
        write(repo, f"programs/{name}.asm", name)
        if name == "P2":
            write(repo, stray, "extra")
        update_record(repo, name, base=base, commit=commit(repo, f"{name}\n\nFactory-Package: {name}\nFactory-Run: {name}"))
        git(repo, "switch", "-q", "main")
    project = Project(repo)
    assert state(project, "P2") == "awaiting integration"
    with pytest.raises(ToolError, match="P2 branch fails ownership or signature checks"):
        prepare(project, ["P1", "P2"])
