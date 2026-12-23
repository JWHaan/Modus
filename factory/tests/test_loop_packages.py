"""Packages that share a folder: what has landed, whose tests are whose, and the regression check."""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from factory import env
from factory.gates import REGISTRY
from factory.generate import generate
from factory.loop.board import render, state
from factory.loop.checks import run_checks
from factory.loop.engine import ACCEPTED, NEEDS_HUMAN, REJECTED
from factory.loop.guard import AI_LOG
from factory.loop.project import Project
from factory.loop.workspace import covers, fold, git
from factory.result import ERROR, FAIL, PASS, Finding, GateResult
from factory.tests.test_loop_support import commit, edit, make_engine, repo, write

SHARED = {"writes": ["tools/**"], "gates": ["hygiene", "acceptance"], "done_when": "x"}
A = {"title": "Tool", "needs": [], "tests": ["test/a"], **SHARED}
B = {"title": "More of the tool", "needs": ["A"], "tests": ["test/a", "test/b"], **SHARED}
C = {"title": "Something else", "needs": ["A"], "tests": ["test/c"], **SHARED}


def says(path: str, word: str) -> str:
    """A test that passes when the file holds the word."""
    return f"import pathlib\ndef test_{word}():\n    assert '{word}' in pathlib.Path('{path}').read_text()\n"


@pytest.fixture
def shared(repo: Path) -> Path:
    """A has landed and its tests exist; B and C write to the same folder."""
    write(repo, "factory/packages.yaml", json.dumps({"packages": {"A": A, "B": B, "C": C}}))  # safe_dump would write aliases
    write(repo, "test/a/test_a.py", says("tools/a.py", "alpha"))
    write(repo, "test/c/test_c.py", says("tools/a.py", "gamma"))
    commit(repo, "Packages and tests")
    write(repo, "tools/a.py", "alpha\n")
    commit(repo, "Tool\n\nFactory-Package: A")
    return repo


# Landed


def test_shared_folders_do_not_confuse_what_has_landed(shared: Path) -> None:
    project = Project(shared)
    assert project.landed("main") == {"A"}
    write(shared, "tools/b.py", "beta\n")
    commit(shared, "Later work\n\nFactory-Package: B")
    assert project.landed("main") == {"A", "B"}


def test_text_that_is_not_a_trailer_does_not_count(shared: Path) -> None:
    commit(shared, "B")
    commit(shared, "Notes\n\nFactory-Package: B is next.\n\nMore text.")
    assert Project(shared).landed("main") == {"A"}


@pytest.mark.parametrize(
    ("files", "stray"),
    [
        ([], "no file of the package"),
        ([f"{AI_LOG}/run.md"], "no file of the package"),
        (["docs/info.md"], "docs/info.md"),
        (["tools/b.py", "src/top.v"], "src/top.v"),
        (["tools/b.py", "test/b/test_b.py"], "test/b/test_b.py"),  # only its verifier may write that
    ],
)
def test_a_trailer_on_other_work_lands_nothing(shared: Path, files: list[str], stray: str) -> None:
    for path in files:
        write(shared, path, "# new\n")
    sha = commit(shared, "Tidy\n\nFactory-Package: B")
    project = Project(shared)
    assert project.landed("main") == {"A"}
    text = render(project, datetime(2027, 1, 1, tzinfo=timezone.utc))
    assert f"{sha[:12]} says that it is B" in text and f"it changes {stray}" in text


def test_a_merge_with_a_trailer_is_judged_by_what_it_brings(shared: Path) -> None:
    for number, path in enumerate(("docs/info.md", "tools/b.py")):
        git(shared, "switch", "-q", "-c", f"work{number}")
        write(shared, path, "beta\n")
        commit(shared, "Work")
        git(shared, "switch", "-q", "main")
        git(shared, "merge", "-q", "--no-ff", "-m", "Merge\n\nFactory-Package: B", f"work{number}")
        assert ("B" in Project(shared).landed("main")) is (path == "tools/b.py")


def test_each_name_in_a_commit_needs_its_own_right_to_the_files(shared: Path) -> None:
    packages = {"A": A, "B": B, "C": {**C, "writes": ["docs/**"]}}
    write(shared, "factory/packages.yaml", json.dumps({"packages": packages}))
    commit(shared)
    write(shared, "tools/b.py", "beta\n")
    commit(shared, "Two at once\n\nFactory-Package: B\nFactory-Package: C\nFactory-Package: Z")
    assert Project(shared).landed("main") == {"A", "B"}


def test_what_the_loop_commits_counts_as_landed(shared: Path) -> None:
    write(shared, "test/b/test_b.py", says("tools/a.py", "good"))
    commit(shared)
    outcome = make_engine(shared, edit("tools/a.py", "good\n")).run("B")
    assert outcome.status == ACCEPTED
    git(shared, "merge", "-q", "--no-ff", "-m", "Merge", outcome.branch)
    assert Project(shared).landed("main") == {"A", "B"}


def test_a_reverted_package_has_not_landed_until_it_is_restored(shared: Path) -> None:
    project = Project(shared)
    git(shared, "revert", "--no-edit", "HEAD")
    assert project.landed("main") == set()
    git(shared, "revert", "--no-edit", "HEAD")
    assert project.landed("main") == {"A"}


def test_reverting_a_merge_takes_back_what_it_brought(shared: Path) -> None:
    git(shared, "switch", "-q", "-c", "work")
    write(shared, "tools/b.py", "beta\n")
    commit(shared, "Work\n\nFactory-Package: B")
    git(shared, "switch", "-q", "main")
    git(shared, "merge", "-q", "--no-ff", "-m", "Merge", "work")
    assert Project(shared).landed("main") == {"A", "B"}
    git(shared, "revert", "--no-edit", "-m", "1", "HEAD")
    assert Project(shared).landed("main") == {"A"}


# Tests


def test_a_verifier_may_not_touch_the_tests_of_a_needed_package(shared: Path) -> None:
    project = Project(shared)
    plan = project.plan(project.package("B"), "verifier", "main")
    assert plan.allowed == plan.tests == ["test/b"]


def test_new_tests_must_fail_on_the_folder_as_it_is_now(shared: Path) -> None:
    """A test that A's code already satisfies says nothing about B."""
    vacuous = make_engine(shared, edit("test/b/test_b.py", says("tools/a.py", "alpha")), gates=run_checks)
    outcome = vacuous.run("B", "verifier", max_attempts=1)
    assert outcome.status == REJECTED and "TESTS_VACUOUS" in (outcome.run_dir / "packet.json").read_text()
    honest = make_engine(shared, edit("test/b/test_b.py", says("tools/a.py", "beta")), gates=run_checks)
    assert honest.run("B", "verifier", max_attempts=1).status == NEEDS_HUMAN


# Regression


def record(outcome) -> dict:
    return json.loads((outcome.run_dir / "run.json").read_text())


@pytest.fixture
def real_acceptance(shared: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The real acceptance gate, on the throwaway project; hygiene is not the subject here."""
    import factory.gates

    monkeypatch.setattr(factory.gates.acceptance, "env", _EnvAt(shared))
    monkeypatch.setitem(factory.gates.REGISTRY, "hygiene", lambda ctx: GateResult("hygiene", PASS))
    return shared


class _EnvAt:
    """factory.env with another REPO for test files, while Python still finds this factory."""

    def __init__(self, repo: Path) -> None:
        self.REPO = repo

    def __getattr__(self, name: str):
        return getattr(env, name)

    def clean_env(self, **extra: str) -> dict[str, str]:
        return env.clean_env(**{**extra, "PYTHONPATH": str(env.REPO)})


def test_a_later_package_may_not_break_an_earlier_one(real_acceptance: Path) -> None:
    engine = make_engine(real_acceptance, edit("tools/a.py", "gamma\n"), edit("tools/a.py", "alpha gamma\n"), gates=run_checks)
    outcome = engine.run("C")
    assert outcome.status == ACCEPTED and len(engine.generator.prompts) == 2
    assert "`regression` check" in engine.generator.prompts[1] and "landed before" in engine.generator.prompts[1]
    gates = record(outcome)["gates"]
    assert [g["gate"] for g in gates] == ["guard", "hygiene", "acceptance", "regression", "review"]
    assert gates[3]["metrics"]["paths"] == "test/a" and gates[3]["metrics"]["tests"] == 1
    assert "regression ran the tests of packages that landed before: test/a" in git(real_acceptance, "show", outcome.branch)


def test_tests_that_the_package_runs_anyway_are_not_run_twice(shared: Path) -> None:
    project = Project(shared)
    assert "regression" not in project.plan(project.package("B"), None, "main").gates
    assert project.plan(project.package("C"), None, "main").earlier_tests == ["test/a"]


def test_regression_without_a_result_blocks(shared: Path) -> None:
    """A gate runner that forgets the check, or cannot run it, does not get a pass."""
    forgets = lambda names, *a: [GateResult(n, PASS) for n in names if n != "regression"]
    fails = lambda names, *a: [GateResult(n, ERROR if n == "regression" else PASS) for n in names]
    for gates in (forgets, fails):
        outcome = make_engine(shared, edit("tools/a.py", "gamma\n"), gates=gates).run("C", max_attempts=1)
        assert outcome.status == "blocked" and outcome.branch is None


def test_a_package_with_simulation_needs_a_scenario_before_money_is_spent(shared: Path) -> None:
    engine = make_engine(shared, edit("tools/a.py", "alpha\n"))
    engine.project.packages["C"]["gates"] = ["sim"]
    outcome = engine.run("C")
    assert outcome.status == "blocked" and "test/scenarios/" in outcome.reason and engine.generator.prompts == []
    assert state(engine.project, engine.project.package("C"), "main", {"A"}) == "needs a scenario in test/scenarios/"
    write(shared, "test/scenarios/one.yaml", "name: one\npackage: B\n")  # of a package that has not landed
    commit(shared)
    assert engine.run("C").status == "blocked"
    write(shared, "test/scenarios/one.yaml", "name: one\npackage: A\n")
    commit(shared)
    assert state(engine.project, engine.project.package("C"), "main", {"A"}) == "ready"


def test_a_package_whose_verifier_writes_scenarios_needs_one_of_its_own(shared: Path) -> None:
    project = Project(shared)
    package = project.package("C") | {"gates": ["sim"], "verifier_writes": ["test/scenarios/**"]}
    write(shared, "test/scenarios/a.yaml", "name: a\npackage: A\n")
    commit(shared)
    assert project.lacks_scenarios(package, "main")
    write(shared, "test/scenarios/c.yaml", "name: c\npackage: C\n")
    commit(shared)
    assert not project.lacks_scenarios(package, "main")


def test_the_gates_learn_which_packages_have_landed(shared: Path) -> None:
    seen = []

    def gates(names, root, out, policy, package) -> list[GateResult]:
        seen.append(package["landed"])
        return [GateResult(n, PASS) for n in names]

    engine = make_engine(shared, edit("tools/a.py", "gamma\n"), gates=gates)
    assert engine.run("C").status == ACCEPTED
    assert seen == [["A"]] and "--earlier test/a --landed A" in engine.generator.prompts[0]


# Faults of the tests, which no builder may cure


@pytest.mark.parametrize("gate, status, code, words", [
    ("mutation", FAIL, "MUTANT_SURVIVED", "the tests need work"),
    ("formal", ERROR, "BUG_STALE", "the proofs need work"),
    ("formal", FAIL, "BUG_NOT_CAUGHT", "the proofs need work"),
])  # fmt: skip
def test_a_fault_of_the_tests_ends_the_run_at_once(shared: Path, gate: str, status: str, code: str, words: str) -> None:
    gates = lambda names, *a: [GateResult("hygiene", PASS), GateResult(gate, status, [Finding(code, "look")])]
    engine = make_engine(shared, edit("tools/a.py", "gamma\n"), gates=gates)
    outcome = engine.run("C")
    assert outcome.status == "blocked" and words in outcome.reason and outcome.branch is None
    assert len(engine.generator.prompts) == 1 and words in (outcome.run_dir / "ESCALATION.md").read_text()


@pytest.mark.parametrize("gate, status, code", [
    ("mutation", ERROR, "UNMUTATED_REJECTED"), ("formal", FAIL, "PROOF_FAILED"), ("sim", FAIL, "UART_DATA"),
])  # fmt: skip
def test_other_failures_go_back_to_the_builder(shared: Path, gate: str, status: str, code: str) -> None:
    gates = lambda names, *a: [GateResult(gate, status, [Finding(code, "look")])]
    engine = make_engine(shared, edit("tools/a.py", "gamma\n"), gates=gates)
    engine.run("C", max_attempts=2)
    assert len(engine.generator.prompts) == 2


def test_stale_tables_that_the_agent_cannot_fix_stop_the_run_early(shared: Path) -> None:
    engine = make_engine(shared, edit("tools/a.py", "gamma\n"))
    engine.project.packages["C"].update(gates=["generated"], writes=["src/**"])
    assert "cannot be checked" in engine.run("C").reason  # no spec yet
    shutil.copytree(env.REPO / "factory/fixtures/spec/valid/spec", shared / "spec")
    commit(shared)
    reason = engine.run("C").reason
    assert "docs/isa-table.md" in reason and "./modus gen" in reason
    assert "src/isa_defs.vh" not in reason  # that one is this package's own work
    generate(shared, write=True)
    commit(shared)
    assert engine.problems(engine.project.package("C"), engine.project.plan(engine.project.package("C"), None, "main"), "main") == []
    assert engine.generator.prompts == []


# The real packages


def test_no_real_package_may_write_the_ai_log() -> None:
    for name, package in Project(env.REPO).packages.items():
        for pattern in [*package.get("writes", []), *package.get("tests", [])]:
            assert not covers([pattern], f"{AI_LOG}/x.md", folded=True), (name, pattern)
            assert not fold(pattern).startswith(AI_LOG), (name, pattern)


def test_real_packages_need_and_test_things_that_exist() -> None:
    project = Project(env.REPO)
    for package in project.packages.values():
        assert set(package.get("needs", [])) <= set(project.packages)
        assert set(package.get("gates", [])) <= set(REGISTRY), package["id"]
    assert project.own_tests(project.package("W4")) == ["test/timing"]


def all_needs(project: Project, name: str) -> set[str]:
    return {n for need in project.package(name)["needs"] for n in {need, *all_needs(project, need)}}


# What only one package makes, and what cannot be judged without it.
MAKERS = {
    "spec": "W1", "generated": "W1",  # spec/isa.yaml
    "programs": "W4",  # certificates
    "structure": "W5", "budget": "W5",  # a top level that is not the template's adder
    "formal": "W6",  # proofs, and the pin layer that they are about
    "sim": "W7", "mutation": "W7",  # a chip that loads programs
}  # fmt: skip


def test_real_packages_need_whoever_makes_what_their_gates_use() -> None:
    project = Project(env.REPO)
    for name, package in project.packages.items():
        for gate in set(package.get("gates", [])) & set(MAKERS):
            assert MAKERS[gate] in {name, *all_needs(project, name)}, (name, gate)
    assert "W2" in all_needs(project, "W5")  # its tests compare with the model's trace
    assert "W6" in all_needs(project, "W10")  # its coverage goals speak of queues and edge times


def test_everyone_who_may_change_the_flow_settings_is_checked_for_it() -> None:
    for name, package in Project(env.REPO).packages.items():
        if covers(package.get("writes", []), "src/config.json"):
            assert "flow" in package["gates"], name


@pytest.fixture
def modus(shared: Path) -> Path:
    """The throwaway project with the real packages, which G1 has unlocked."""
    shutil.copy(env.REPO / "factory" / "packages.yaml", shared / "factory")
    commit(shared)
    return shared


def test_w1_can_start_without_a_specification_and_change_it_later(modus: Path) -> None:
    engine = make_engine(modus)
    package = engine.project.package("W1")
    plan = engine.project.plan(package, None, "main")
    assert not (modus / "spec").exists() and engine.problems(package, plan, "main") == []
    shutil.copytree(env.REPO / "factory/fixtures/spec/valid/spec", modus / "spec")
    write(modus, "tools/asm/src/main.rs", "")
    assert len(tables := generate(modus, write=True)) == 4  # src/, model/ and tools/asm/ all have content
    assert all(covers(plan.allowed, name) for name in tables)


@pytest.mark.parametrize("name", ["W1", "W3", "W4"])
def test_whoever_changes_the_assembler_rebuilds_the_programs(modus: Path, name: str) -> None:
    project = Project(modus)
    package = project.package(name)
    before = project.plan(package, None, "main")
    assert "programs" not in before.gates and not covers(before.allowed, "programs/uart.hex")
    write(modus, "programs/uart.asm", "HALT\n")
    commit(modus)
    after = project.plan(package, None, "main")
    assert "programs" in after.gates
    assert covers(after.allowed, "programs/uart.hex") and covers(after.allowed, "programs/x/uart.cert.json")
    assert not covers(after.allowed, "programs/uart.asm")


@pytest.mark.parametrize("name, tried", [("W3", False), ("W5", False), ("W6", True), ("W7", True), ("W12", True)])
def test_a_verifier_that_writes_scenarios_or_proofs_must_try_them(modus: Path, name: str, tried: bool) -> None:
    project = Project(modus)
    assert ("tryout" in project.plan(project.package(name), "verifier", "main").gates) is tried
