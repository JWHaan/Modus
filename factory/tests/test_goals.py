"""The finish line: every deliverable stays open until its evidence is there."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml

import factory.gates
from factory import env, goals
from factory.loop.workspace import git
from factory.result import ERROR, FAIL, PASS, Finding, GateResult
from factory.tests.test_loop_support import commit, repo, write

GOALS = env.load_yaml(env.REPO / "factory" / "goals.yaml")


@pytest.fixture
def here(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(env, "STATE", repo / ".factory")
    return repo


class FakeGh:
    """A gh command that answers from files: runs per workflow and jobs per run."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir()
        write(folder, "gh", f"""#!/bin/sh
echo "$@" >> {folder}/log
case "$2" in
  list) cat "{folder}/$4.json" ;;
  view) cat "{folder}/$3.json" ;;
esac
""")
        (folder / "gh").chmod(0o755)

    def runs(self, workflow: str, *runs: tuple[str, str, str]) -> None:
        rows = [{"databaseId": n, "headSha": sha, "status": status, "conclusion": end} for n, (sha, status, end) in enumerate(runs)]
        write(self.folder, f"{workflow}.yaml.json", json.dumps(rows))

    def jobs(self, run: int, **jobs: str) -> None:
        write(self.folder, f"{run}.json", json.dumps({"jobs": [{"name": n, "conclusion": c} for n, c in jobs.items()]}))


@pytest.fixture
def gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeGh:
    fake = FakeGh(tmp_path / "bin")
    monkeypatch.setenv("PATH", f"{fake.folder}:{os.environ['PATH']}")
    return fake


def gates_give(monkeypatch: pytest.MonkeyPatch, *results: GateResult) -> list:
    seen = []

    def run_gates(names, ctx):
        seen.append((names, ctx.root, ctx.package))
        return [r for r in results if r.gate in names]

    monkeypatch.setattr(factory.gates, "run_gates", run_gates)
    return seen


# Silicon

GOOD_JOBS = dict.fromkeys(GOALS["silicon"]["ci_jobs"], "success")


@pytest.fixture
def chip(here: Path, gh: FakeGh) -> str:
    """A committed chip whose build succeeded. Returns the commit."""
    write(here, "info.yaml", yaml.safe_dump({"project": {"top_module": "tt_um_x", "tiles": env.policy()["chip"]["tiles"]}}))
    write(here, "src/project.v", "module tt_um_x; endmodule\n")
    head = commit(here)
    gh.runs("gds", (head, "completed", "success"))
    gh.jobs(0, **GOOD_JOBS)
    return head


def silicon(repo: Path) -> list[str]:
    return goals.silicon(repo, GOALS["silicon"])


def test_silicon_is_done_with_a_build_of_this_very_source(here: Path, chip: str) -> None:
    assert silicon(here) == []
    write(here, "docs/info.md", "# News\n")
    commit(here)  # a later commit that leaves the chip alone keeps the build valid
    assert silicon(here) == []


def test_silicon_with_a_template_is_open(here: Path, chip: str) -> None:
    write(here, "info.yaml", yaml.safe_dump({"project": {"top_module": "tt_um_example", "tiles": "8x4"}}))
    assert "placeholder" in silicon(here)[0]


def test_silicon_with_another_size_or_no_top_file_is_open(here: Path, chip: str, gh: FakeGh) -> None:
    write(here, "info.yaml", yaml.safe_dump({"project": {"top_module": "tt_um_x", "tiles": "1x1"}}))
    (here / "src/project.v").unlink()
    gh.runs("gds", (commit(here), "completed", "success"))
    assert silicon(here) == ["src/project.v is missing", f"info.yaml asks for 1x1 tiles, not {env.policy()['chip']['tiles']}"]


def test_a_build_of_other_source_does_not_count(here: Path, chip: str) -> None:
    write(here, "src/project.v", "module tt_um_x; wire a; endmodule\n")
    assert "not committed" in silicon(here)[0]
    commit(here)
    assert silicon(here) == ["no finished chip build matches the current src/ and info.yaml"]


@pytest.mark.parametrize("run", [("HEAD", "in_progress", ""), ("f" * 40, "completed", "success")])
def test_an_unfinished_or_unknown_build_does_not_count(here: Path, chip: str, gh: FakeGh, run: tuple) -> None:
    gh.runs("gds", (chip if run[0] == "HEAD" else run[0], *run[1:]))
    assert "no finished chip build" in silicon(here)[0]


@pytest.mark.parametrize("job", GOOD_JOBS)
def test_every_ci_job_must_succeed(here: Path, chip: str, gh: FakeGh, job: str) -> None:
    gh.jobs(0, **{**GOOD_JOBS, job: "failure"})
    assert silicon(here) == [f"CI job {job}: failure"]
    gh.jobs(0, **{k: v for k, v in GOOD_JOBS.items() if k != job})
    assert silicon(here) == [f"CI job {job}: missing"]


def test_the_newest_build_of_the_source_decides(here: Path, chip: str, gh: FakeGh) -> None:
    gh.runs("gds", (chip, "completed", "failure"), (chip, "completed", "success"))
    gh.jobs(0, gds="failure")
    gh.jobs(1, **GOOD_JOBS)
    assert "CI job gds: failure" in silicon(here)


# Assembler


def test_assembler(here: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    goal = GOALS["assembler"]
    seen = gates_give(monkeypatch, GateResult("generated", PASS), GateResult("acceptance", PASS))
    assert goals.assembler(here, goal) == ["tools/asm/Cargo.toml does not exist"] and seen == []
    write(here, "tools/asm/Cargo.toml", "")
    assert goals.assembler(here, goal) == []
    assert seen == [(["generated", "acceptance"], here.resolve(), {"id": "W3", "tests": ["test/asm"]})]


@pytest.mark.parametrize(
    "results",
    [
        [GateResult("generated", FAIL, [Finding("STALE", "old table")])],
        [GateResult("generated", PASS), GateResult("acceptance", FAIL, [Finding("ACC", "wrong")])],
        [GateResult("generated", PASS), GateResult("acceptance", ERROR)],
        [GateResult("generated", PASS)],
        [],
    ],
)
def test_assembler_stays_open_unless_both_gates_pass(here: Path, monkeypatch: pytest.MonkeyPatch, results: list) -> None:
    write(here, "tools/asm/Cargo.toml", "")
    gates_give(monkeypatch, *results)
    assert goals.assembler(here, GOALS["assembler"])


# Programs


EXACT = {
    "uart": {"cycles_per_bit": 521, "idle_cycles": [21, 0]},
    "spi": {"mode": 0, "half_period_cycles": 15, "idle_cycles": [21], "lead_cycles": 15, "lag_cycles": 15, "first_data_cycles": 0},
    "i2c": {"speed": "fast", "exact": {"low_cycles": 90, "high_cycles": 90, "data_offset_cycles": 40, "idle_cycles": [21]}},
}


def scenario(repo: Path, name: str, program: str | None, covers: object, checks: list | None = None) -> None:
    if checks is None:
        checks = [{"id": family, "protocol": family, "config": config} for family, config in EXACT.items()]
    text = {"name": name, "covers": covers, "checks": checks, **({"program": program} if program else {})}
    write(repo, f"test/scenarios/{name}.yaml", yaml.safe_dump(text))


@pytest.fixture
def covered(here: Path, monkeypatch: pytest.MonkeyPatch) -> list:
    """All three programs, each with one scenario for all its tags. Returns the gate calls."""
    for name in ("uart", "spi", "i2c"):
        write(here, f"programs/{name}.asm", "")
        scenario(here, name, f"programs/{name}.hex", [t for t in GOALS["programs"]["covers"] if t.startswith(f"{name}.")])
    return gates_give(monkeypatch, GateResult("programs", PASS), GateResult("sim", PASS))


def programs(repo: Path) -> list[str]:
    return goals.programs(repo, GOALS["programs"])


def test_programs_are_done_when_covered_built_and_simulated(here: Path, covered: list) -> None:
    assert programs(here) == [] and [names for names, *_ in covered] == [["programs", "sim"]]


@pytest.mark.parametrize("program", ["programs/spi.hex", "programs/uart.asm", "programs/uart/tx.hex", "test/uart.hex", None])
def test_a_tag_counts_only_for_its_own_program(here: Path, covered: list, program: str | None) -> None:
    scenario(here, "uart", program, ["uart.tx"])
    unmet = programs(here)
    assert "uart.yaml claims uart.tx but does not run programs/uart.hex" in unmet and "no scenario covers uart.tx" in unmet
    assert covered == []


@pytest.mark.parametrize("family, tag, change", [
    ("uart", "uart.tx", {"idle_cycles": None}), ("uart", "uart.tx", {"idle_cycles": [21, None]}),
    ("spi", "spi.mode0", {"idle_cycles": None}), ("spi", "spi.mode0", {"idle_cycles": [None]}),
    ("spi", "spi.mode0", {"lead_cycles": None}), ("spi", "spi.mode0", {"lag_cycles": None}),
    ("spi", "spi.mode0", {"first_data_cycles": None}), ("spi", "spi.mode2", {"mode": 2, "first_data_cycles": None}),
    ("i2c", "i2c.ack", {"exact": None}),
    ("i2c", "i2c.ack", {"exact": {k: v for k, v in EXACT["i2c"]["exact"].items() if k != "idle_cycles"}}),
    ("i2c", "i2c.ack", {"exact": {**EXACT["i2c"]["exact"], "idle_cycles": [None]}}),
])  # fmt: skip
def test_a_tag_counts_only_with_exact_times(here: Path, covered: list, family: str, tag: str, change: dict) -> None:
    config = {k: v for k, v in {**EXACT[family], **change}.items() if v is not None}
    scenario(here, "weak", f"programs/{family}.hex", [tag], [{"id": "a", "protocol": family, "config": config}])
    assert programs(here) == [f"weak.yaml claims {tag} but has no {family} check with all exact times"]


def test_modes_1_and_3_have_no_first_data_time(here: Path, covered: list) -> None:
    config = {**{k: v for k, v in EXACT["spi"].items() if k != "first_data_cycles"}, "mode": 3}
    scenario(here, "spi3", "programs/spi.hex", ["spi.mode3"], [{"id": "a", "protocol": "spi", "config": config}])
    assert programs(here) == []


@pytest.mark.parametrize("checks", [[], [{"id": "q", "protocol": "quiet", "pins": {"all": ["uo_out[7]"]}}]])
def test_a_tag_needs_a_check_of_its_protocol(here: Path, covered: list, checks: list) -> None:
    for name in ("uart", "spi", "i2c"):
        scenario(here, name, f"programs/{name}.hex", [t for t in GOALS["programs"]["covers"] if t.startswith(f"{name}.")], checks)
    unmet = programs(here)
    assert covered == [] and {f"no scenario covers {tag}" for tag in GOALS["programs"]["covers"]} <= set(unmet)


def test_one_false_claim_blocks_even_if_the_tag_is_covered_elsewhere(here: Path, covered: list) -> None:
    scenario(here, "fake", "programs/spi.hex", ["uart.tx"])
    assert programs(here) == ["fake.yaml claims uart.tx but does not run programs/uart.hex"]


def test_missing_tag_or_source(here: Path, covered: list) -> None:
    scenario(here, "spi", "programs/spi.hex", ["spi.mode0", "ps2.keys"])
    (here / "programs/i2c.asm").unlink()
    unmet = programs(here)
    assert "programs/i2c.asm does not exist" in unmet and "no scenario covers spi.mode3" in unmet
    assert not any("ps2" in u or "spi.mode0" in u for u in unmet)


@pytest.mark.parametrize("covers", ["uart.tx", [1], {"uart.tx": True}])
def test_covers_must_be_a_list_of_tags(here: Path, covered: list, covers: object) -> None:
    scenario(here, "uart", "programs/uart.hex", covers)
    with pytest.raises(env.ToolError, match="list of tags"):
        programs(here)


@pytest.mark.parametrize("bad", ["programs", "sim"])
def test_programs_need_both_gates(here: Path, covered: list, monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    gates_give(monkeypatch, *(GateResult(n, FAIL if n == bad else PASS, [Finding("X", "no")] if n == bad else []) for n in ("programs", "sim")))
    assert programs(here) == ["X: no"]


# CI


def ci(repo: Path) -> list[str]:
    return goals.ci(repo, GOALS["ci"])


def test_ci_must_be_green_on_this_commit(here: Path, gh: FakeGh) -> None:
    old, head = git(here, "rev-parse", "HEAD").strip(), commit(here)
    gh.runs("gates", (head, "completed", "success"), (old, "completed", "failure"))
    gh.runs("test", (head, "completed", "success"))
    assert ci(here) == []
    gh.runs("test", (old, "completed", "success"))
    assert ci(here) == [f"test has not run on {head[:7]}"]
    gh.runs("test", (head, "completed", "failure"), (head, "completed", "success"))
    assert ci(here) == [f"test on {head[:7]}: failure"]
    gh.runs("test", (head, "in_progress", ""))
    assert ci(here) == [f"test on {head[:7]}: in_progress"]


def test_uncommitted_work_has_not_been_through_ci(here: Path, gh: FakeGh) -> None:
    for workflow in GOALS["ci"]["workflows"]:
        gh.runs(workflow, (git(here, "rev-parse", "HEAD").strip(), "completed", "success"))
    write(here, "tools/new.py", "x\n")
    assert len(ci(here)) == 1 and "not committed" in ci(here)[0]


# README


def readme(repo: Path) -> list[str]:
    return goals.readme(repo, GOALS["readme"])


def test_readme(here: Path) -> None:
    goal = GOALS["readme"]
    sections = "".join(f"## {h}\n\ntext\n\n" for h in goal["headings"])
    write(here, "README.md", f"# Chip\n\n{sections}![Layout]({goal['layout_image']})\n")
    assert readme(here) == [f"no layout preview at {goal['layout_image']} shown in the README"]
    write(here, goal["layout_image"], "png")
    assert readme(here) == []
    write(here, "README.md", f"# Chip\n\n```sh\n{sections}```\n![Layout]({goal['layout_image']})\n")
    assert readme(here) == [f"no section called {h!r}" for h in goal["headings"]]


# All together


@pytest.fixture
def only_ci(here: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Everything else is done, so that ci decides."""
    for name in goals.CHECKS:
        if name != "ci":
            monkeypatch.setitem(goals.CHECKS, name, lambda root, goal: [])
    monkeypatch.setattr(env, "REPO", here)
    write(here, "factory/goals.yaml", (Path(goals.__file__).with_name("goals.yaml")).read_text())
    commit(here)
    return here


def test_main_succeeds_only_when_everything_is_done(only_ci: Path, gh: FakeGh, capsys: pytest.CaptureFixture) -> None:
    head = git(only_ci, "rev-parse", "HEAD").strip()
    for workflow in GOALS["ci"]["workflows"]:
        gh.runs(workflow, (head, "completed", "success"))
    assert goals.main() == 0 and "5 of 5 deliverables done" in capsys.readouterr().out
    gh.runs("test", (head, "completed", "failure"))
    assert goals.main() == 1 and "4 of 5 deliverables done" in capsys.readouterr().out


@pytest.mark.parametrize("answer", ["not json", "{}", "[1]"])
def test_an_answer_that_cannot_be_read_is_not_done(only_ci: Path, gh: FakeGh, answer: str) -> None:
    for workflow in GOALS["ci"]["workflows"]:
        write(gh.folder, f"{workflow}.yaml.json", answer)
    assert goals.check(only_ci)["ci"]


def test_a_failing_gh_is_not_done(only_ci: Path, gh: FakeGh) -> None:
    write(gh.folder, "gh", "#!/bin/sh\necho no network >&2\nexit 1\n")
    (unmet,) = goals.check(only_ci)["ci"]
    assert unmet.startswith("could not check") and "no network" in unmet


def test_a_deliverable_without_a_check_stops_everything(only_ci: Path) -> None:
    listed = env.load_yaml(only_ci / "factory/goals.yaml")
    write(only_ci, "factory/goals.yaml", yaml.safe_dump({**listed, "extra": {"title": "x"}}))
    with pytest.raises(env.ToolError, match="different deliverables"):
        goals.main()
