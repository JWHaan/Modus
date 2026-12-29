import json

import pytest
import yaml

from factory.env import ToolError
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
        commit(repo, f"{name}\n\nFactory-Package: {name}\nFactory-Run: {name}")
        git(repo, "switch", "-q", "main")
        gates = [{"gate": g, "status": "pass"} for g in ("guard", "programs", "review")]
        data = dict(status="accepted", role="builder", cost_usd=1, attempts=1, branch=name, package=name,
                    base=base, gates=gates)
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
