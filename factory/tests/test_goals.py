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


PINOUT = {"ui[0]": "host clock", "ui[1]": "", "uo[0]": "bus 0"}


@pytest.fixture
def chip(here: Path, gh: FakeGh) -> str:
    """A committed chip whose build succeeded. Returns the commit."""
    write(here, "info.yaml", yaml.safe_dump({"project": {"top_module": "tt_um_x", "tiles": env.policy()["chip"]["tiles"]}, "pinout": PINOUT}))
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
    write(here, "info.yaml", yaml.safe_dump({"project": {"top_module": "tt_um_x", "tiles": "1x1"}, "pinout": PINOUT}))
    (here / "src/project.v").unlink()
    gh.runs("gds", (commit(here), "completed", "success"))
    assert silicon(here) == ["src/project.v is missing", f"info.yaml asks for 1x1 tiles, not {env.policy()['chip']['tiles']}"]


@pytest.mark.parametrize("pinout, reason", [
    ({**PINOUT, "uo[7]": "sum[7]", "uio[0]": "b[0]"}, "the pinout in info.yaml still has names of the template: b[0], sum[7]"),
    ({"ui[0]": "", "uo[0]": ""}, "the pinout in info.yaml names no pin"),
    (None, "the pinout in info.yaml names no pin"),
])  # fmt: skip
def test_the_pinout_must_be_that_of_the_chip(here: Path, chip: str, gh: FakeGh, pinout: dict | None, reason: str) -> None:
    write(here, "info.yaml", yaml.safe_dump({"project": {"top_module": "tt_um_x", "tiles": "8x4"}, "pinout": pinout}))
    gh.runs("gds", (commit(here), "completed", "success"))
    assert silicon(here) == [reason]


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


UART = {"id": "a", "protocol": "uart", "pins": {"data": "uo_out[4]"},
        "config": {"cycles_per_bit": 521, "idle_cycles": [21, 900]}, "expect": {"bytes": [0x55, 0xC4]}}
SPI = {"id": "a", "protocol": "spi", "pins": {"cs": "uo_out[0]", "sck": "uo_out[1]", "mosi": "uo_out[2]", "miso": "ui_in[2]"},
       "config": {"mode": 0, "half_period_cycles": 15, "idle_cycles": [21, 30], "lead_cycles": 15, "lag_cycles": 15, "first_data_cycles": 0},
       "expect": {"frames": [{"mosi": [0xA5], "miso": [0x3C]}, {"mosi": [0x3C], "miso": [0xC5]}]}}
WRITE = {"address": 0x50, "rw": "write", "data": [0x12], "acks": [True, True], "end": "stop"}
ABSENT = {"address": 0x51, "rw": "write", "data": [], "acks": [False], "end": "stop"}
READ = {"address": 0x50, "rw": "read", "data": [0x12, 0x34], "acks": [True, True, False], "end": "stop"}
I2C = {"id": "a", "protocol": "i2c", "pins": {"scl": "uio[2]", "sda": "uio[3]"},
       "config": {"clock_hz": 60000000, "speed": "fast",
                  "exact": {"low_cycles": 90, "high_cycles": 90, "data_offset_cycles": 40, "idle_cycles": [21, 90]}},
       "expect": {"transactions": [WRITE, ABSENT]}}
CHECKS = {"uart": UART, "spi": SPI, "i2c": I2C}
SENDER = {"kind": "uart_sender", "pins": {"data": "ui_in[3]"}, "config": {"cycles_per_bit": 521, "bytes": [0xC4]}}
SPI_TARGET = {"kind": "spi_target", "pins": {k: v for k, v in SPI["pins"].items() if k != "mosi"}, "config": {"mode": 0, "miso": [0x3C, 0xC5]}}
I2C_TARGET = {"kind": "i2c_target", "pins": I2C["pins"], "config": {"address": 0x50, "stretch_cycles": 900}}
PEERS = {"uart": [SENDER], "spi": [SPI_TARGET], "i2c": [I2C_TARGET]}


def but(given: dict, **changes: object) -> dict:
    """A copy with other values; a mapping is merged, and None takes a key away."""
    out = {**given, **{k: but(given[k], **v) if isinstance(v, dict) and k in given else v for k, v in changes.items()}}
    return {k: v for k, v in out.items() if v is not None}


def scenario(repo: Path, name: str, program: str | None, covers: object, checks: list | None = None, peers: list | None = None) -> None:
    checks = list(CHECKS.values()) if checks is None else checks
    peers = [p for some in PEERS.values() for p in some] if peers is None else peers
    text = {"name": name, "package": "W0", "covers": covers, "checks": checks, "peers": peers, **({"program": program} if program else {})}
    write(repo, f"test/scenarios/{name}.yaml", json.dumps(text))


@pytest.fixture
def covered(here: Path, monkeypatch: pytest.MonkeyPatch) -> list:
    """All three programs with honest scenarios for all their tags. Returns the gate calls."""
    for name in ("uart", "spi", "i2c"):
        write(here, f"programs/{name}.asm", "")
        others = ("uart.baud_other", "spi.mode1", "spi.mode2", "spi.mode3")
        tags = [t for t in GOALS["programs"]["covers"] if t.startswith(f"{name}.") and t not in others]
        scenario(here, name, f"programs/{name}.hex", tags)
    scenario(here, "fast", "programs/uart.hex", ["uart.baud_other"], [but(UART, config={"cycles_per_bit": 100})])
    for mode in (1, 2, 3):
        check = but(SPI, config={"mode": mode, "first_data_cycles": 0 if mode == 2 else None})
        scenario(here, f"mode{mode}", "programs/spi.hex", [f"spi.mode{mode}"], [check])
    return gates_give(monkeypatch, GateResult("programs", PASS), GateResult("sim", PASS))


def programs(repo: Path) -> list[str]:
    return goals.programs(repo, GOALS["programs"])


def test_programs_are_done_when_covered_built_and_simulated(here: Path, covered: list) -> None:
    assert programs(here) == [] and [names for names, *_ in covered] == [["programs", "sim"]]


def test_programs_simulate_only_landed_packages(here: Path, covered: list) -> None:
    write(here, "test/scenarios/later.yaml", json.dumps({"package": "P1", "program": "programs/later.hex"}))
    assert programs(here) == []
    assert covered[0][2] == {"id": "design", "landed": ["W0"]}


def test_unlanded_scenario_cannot_supply_required_coverage(here: Path, covered: list) -> None:
    path = here / "test/scenarios/fast.yaml"
    path.write_text(json.dumps(env.load_yaml(path) | {"package": "P1"}))
    assert programs(here) == ["no scenario covers uart.baud_other"]
    assert not covered


@pytest.mark.parametrize("program", ["programs/spi.hex", "programs/uart.asm", "programs/uart/tx.hex", "test/uart.hex", None])
def test_a_tag_counts_only_for_its_own_program(here: Path, covered: list, program: str | None) -> None:
    scenario(here, "uart", program, ["uart.tx"])
    unmet = programs(here)
    assert "uart.yaml claims uart.tx but does not run programs/uart.hex" in unmet and "no scenario covers uart.tx" in unmet
    assert covered == []


@pytest.mark.parametrize("family, tag, change", [
    ("uart", "uart.tx", {"idle_cycles": None}), ("uart", "uart.tx", {"idle_cycles": [21, None]}),
    ("uart", "uart.tx", {"tolerance_cycles": 1}), ("spi", "spi.mode0", {"tolerance_cycles": 1}),
    ("i2c", "i2c.start_stop", {"exact": {"tolerance_cycles": 1}}),
    ("spi", "spi.mode0", {"idle_cycles": None}), ("spi", "spi.mode0", {"idle_cycles": [None]}),
    ("spi", "spi.mode0", {"lead_cycles": None}), ("spi", "spi.mode0", {"lag_cycles": None}),
    ("spi", "spi.mode0", {"first_data_cycles": None}), ("spi", "spi.mode2", {"mode": 2, "first_data_cycles": None}),
    ("i2c", "i2c.ack", {"exact": None}), ("i2c", "i2c.ack", {"exact": {"idle_cycles": None}}),
    ("i2c", "i2c.ack", {"exact": {"idle_cycles": [None]}}),
])  # fmt: skip
def test_a_tag_counts_only_with_exact_times(here: Path, covered: list, family: str, tag: str, change: dict) -> None:
    scenario(here, "weak", f"programs/{family}.hex", [tag], [but(CHECKS[family], config=change)])
    assert programs(here) == [f"weak.yaml claims {tag} but has no {family} check with all exact times"]


def frames(*words: tuple[int, int]) -> dict:
    return {"frames": [{"mosi": [out], "miso": [back]} for out, back in words]}


# Each check here is legal and exact, and still says nothing about the tag.
@pytest.mark.parametrize("tag, check, peers", [
    ("uart.tx", but(UART, pins={"data": "ui_in[3]"}), [SENDER]),
    ("uart.rx", UART, []),
    ("uart.rx", UART, [but(SENDER, config={"bytes": [0xC4, 0x11]})]),
    ("uart.rx", UART, [but(SENDER, config={"bytes": [0xC4, 0x55]})]),
    ("uart.rx", but(UART, pins={"data": "ui_in[3]"}), [SENDER]),
    ("uart.baud_115200", but(UART, config={"cycles_per_bit": 530}), []),
    ("uart.baud_115200", but(UART, config={"cycles_per_bit": 6250}), []),
    ("uart.baud_other", UART, []),
    ("uart.baud_other", but(UART, config={"cycles_per_bit": 500}), []),
    *((f"spi.mode{n}", but(SPI, config={"mode": (n + 2) % 4}), [SPI_TARGET]) for n in (0, 2)),
    *((f"spi.mode{n}", but(SPI, config={"mode": (n + 2) % 4, "first_data_cycles": None}), [SPI_TARGET]) for n in (1, 3)),
    ("spi.mode0", but(SPI, expect=frames((0x00, 0x3C), (0xFF, 0xC5))), [SPI_TARGET]),
    ("spi.mode3", but(SPI, pins={"mosi": None}, config={"mode": 3, "first_data_cycles": None}, expect={"frames": [{"miso": [0x3C]}]}), [SPI_TARGET]),
    ("spi.mode0", but(SPI, pins={"sck": "ui_in[1]"}), [SPI_TARGET]),
    ("spi.full_duplex", but(SPI, pins={"miso": None}, expect={"frames": [{"mosi": [0xA5]}, {"mosi": [0x3C]}]}), [SPI_TARGET]),
    ("spi.full_duplex", SPI, []),
    ("spi.full_duplex", SPI, [but(SPI_TARGET, pins={"miso": "ui_in[5]"})]),
    ("spi.full_duplex", but(SPI, expect=frames((0xA5, 0x3C), (0x11, 0xC5))), [SPI_TARGET]),  # sends nothing of it back
    ("spi.full_duplex", but(SPI, expect=frames((0x3C, 0x3C), (0x3C, 0xC5))), [SPI_TARGET]),  # sent it all the time
    ("spi.full_duplex", but(SPI, expect=frames((0xA5, 0xFF), (0xFF, 0xC5))), [SPI_TARGET]),  # the pull-up reads the same
    ("i2c.start_stop", UART, []),
    ("i2c.ack", but(I2C, expect={"transactions": [ABSENT]}), [I2C_TARGET]),
    ("i2c.ack", but(I2C, expect={"transactions": [{**WRITE, "data": [], "acks": [True]}]}), [I2C_TARGET]),
    ("i2c.nack", but(I2C, expect={"transactions": [WRITE, READ]}), [I2C_TARGET]),
    ("i2c.nack", but(I2C, expect={"transactions": [{**WRITE, "data": [1, 2], "acks": [True, False, True]}]}), [I2C_TARGET]),
    ("i2c.clock_stretch", I2C, []),
    ("i2c.clock_stretch", I2C, [but(I2C_TARGET, config={"stretch_cycles": None})]),
    ("i2c.clock_stretch", I2C, [but(I2C_TARGET, config={"stretch_cycles": 90})]),
    ("i2c.clock_stretch", I2C, [but(I2C_TARGET, pins={"sda": "uio[7]"})]),
    ("i2c.clock_stretch", but(I2C, expect={"transactions": [ABSENT]}), [I2C_TARGET]),
])  # fmt: skip
def test_a_tag_counts_only_if_its_check_shows_it(here: Path, covered: list, tag: str, check: dict, peers: list) -> None:
    family = tag.partition(".")[0]
    scenario(here, "other", f"programs/{family}.hex", [tag], [check], peers)
    (unmet,) = programs(here)
    assert unmet.startswith(f"other.yaml claims {tag} but ") and covered == []


@pytest.mark.parametrize("check, peers", [
    (UART, [SENDER]), (SPI, [SPI_TARGET]), (I2C, [I2C_TARGET]),
])  # fmt: skip
def test_one_check_never_covers_a_whole_program(here: Path, covered: list, check: dict, peers: list) -> None:
    """Of two tags that exclude each other, one stays open, whatever the scenario claims."""
    family = check["protocol"]
    for path in (here / "test/scenarios").glob("*.yaml"):
        path.unlink()
    scenario(here, family, f"programs/{family}.hex", [t for t in GOALS["programs"]["covers"] if t.startswith(family)], [check], peers)
    unmet = [u for u in programs(here) if u.startswith("no scenario covers " + family)]
    assert unmet == [f"no scenario covers {t}" for t in {"uart": ["uart.baud_other"], "spi": ["spi.mode1", "spi.mode2", "spi.mode3"], "i2c": []}[family]]


def test_a_tag_that_nobody_asks_for_needs_only_an_exact_check(here: Path, covered: list) -> None:
    scenario(here, "more", "programs/uart.hex", ["uart.parity"], [UART])
    assert programs(here) == []


@pytest.mark.parametrize("checks", [[], [{"id": "q", "protocol": "quiet", "pins": {"all": ["uo_out[7]"]}}]])
def test_a_tag_needs_a_check_of_its_protocol(here: Path, covered: list, checks: list) -> None:
    for path in (here / "test/scenarios").glob("*.yaml"):
        path.unlink()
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
    assert "programs/i2c.asm does not exist" in unmet and "no scenario covers spi.full_duplex" in unmet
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


# Both pages as they were before there was a chip.
@pytest.mark.parametrize("page, text, count", [
    ("README.md", """**Status, 22 December 2026: the chip is not designed yet.** `src/project.v` is still the Tiny
Tapeout template.""", 2),
    ("docs/info.md", """The design has not started: `src/project.v` is still the Tiny Tapeout
template adder, kept only to prove that the build flow works.""", 1),
    ("docs/info.md", """Set `ui_in` and `uio_in` and read their sum on `uo_out`. This page is rewritten once the real design
lands.""", 2),
])  # fmt: skip
def test_a_page_about_the_template_is_open(here: Path, page: str, text: str, count: int) -> None:
    goal = GOALS["readme"]
    write(here, goal["layout_image"], "png")
    write(here, "README.md", "".join(f"## {h}\n\n" for h in goal["headings"]) + f"![Layout]({goal['layout_image']})\n")
    assert readme(here) == []
    write(here, page, (here / page).read_text() + text)
    unmet = readme(here)
    assert len(unmet) == count and all(u.startswith(f"{page} still describes the template") for u in unmet)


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


def test_layout_inputs_and_evidence(here: Path, chip: str, gh: FakeGh) -> None:
    evidence = []
    gh.jobs(0, **{**GOOD_JOBS, "precheck": "failure"})
    assert goals.silicon(here, GOALS["silicon"], evidence) == ["CI job precheck: failure"]
    assert next(r for r in evidence if r["name"] == "precheck")["state"] == "unknown failure"
    write(here, ".github/workflows/gds.yaml", "changed")
    commit(here)
    assert "no finished chip build" in silicon(here)[0]
