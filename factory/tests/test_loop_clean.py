"""./modus clean on a made-up runs folder: what goes, what stays, and where it refuses."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from factory.env import ToolError
from factory.loop.clean import clean
from factory.loop.workspace import git
from factory.tests.test_loop_support import commit, repo

RUN = "20270101-000000-ab12"
BIG = b"0" * 1_000_001
GONE = {
    "kit/modus": b"#!/bin/sh\n",
    "tmp/gates/out.txt": b"x\n",
    "tmp/cargo/registry.txt": b"x\n",
    "tmp/target/debug/app": b"x\n",
    "attempt-1/root/tools/a.py": b"old\n",
    "attempt-1/tmp/x.txt": b"x\n",
    "resume-0a1b2c3d4e5f/root/tools/a.py": b"old\n",
    "attempt-1/out/sim/icarus/build/sim.vvp": b"x\n",
    "attempt-1/out/sim/icarus/run0/dump.vcd": BIG,
    "attempt-1/out/mutation/m001/wave.fst": BIG,
    "attempt-1/out/acceptance/tmp/junk.txt": b"x\n",
    "attempt-1/out/acceptance/.pytest_cache/v/x": b"x\n",
}
KEPT = {
    "run.json": b"{}",
    "prompt.md": b"task\n",
    "commit-message.txt": b"message\n",
    "ESCALATION.md": b"why\n",
    "ws/tools/a.py": b"new ws\n",  # the workspace is never removed
    "tmp/w17/emu.py": b"print('emu')\n",  # the agent's own file in tmp/ is never removed
    "tmp/gates/gate.log": b"log\n",  # a log inside a folder that goes stays
    "tmp/cargo/build.log": b"log\n",
    "kit/build.log": b"log\n",
    "attempt-1/prompt.md": b"task\n",
    "attempt-1/packet.json": b"{}",
    "attempt-1/session.json": b"{}",
    "attempt-1/review.json": b"{}",
    "attempt-1/review-session.json": b"{}",
    "attempt-1/candidate/tools/a.py": b"new\n",
    "attempt-1/candidate.diff": b"+new\n",
    "resume-0a1b2c3d4e5f/candidate/tools/a.py": b"new\n",
    "resume-0a1b2c3d4e5f/candidate.diff": b"+new\n",
    "resume-0a1b2c3d4e5f/review.json": b"{}",
    "resume-0a1b2c3d4e5f/review-session.json": b"{}",
    "resumed/root/a.txt": b"mine\n",  # not a name that the factory gives
    "attempt-1/results.json": b"{}",
    "attempt-1/results.xml": b"<testsuite/>\n",
    "attempt-1/root/results.json": b"{}",  # a record inside a folder that goes stays
    "attempt-1/root/build.log": b"log\n",
    "attempt-1/tmp/x.log": b"log\n",
    "attempt-1/out/acceptance/pytest.log": b"log\n",
    "attempt-1/out/sim/icarus/build/sim.log": b"log\n",
    "attempt-1/out/sim/icarus/run0/oracle.json": b"{}",
    "attempt-1/out/sim/icarus/run0/small.vcd": b"x\n",
    "attempt-1/out/sim/icarus/run0/edge.vcd": b"0" * 1_000_000,  # one megabyte is not over it
    "attempt-1/out/big.bin": BIG,  # large, but neither a dump nor a build
}


def put(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def make_run(runs: Path, outside: Path, name: str = RUN, status: str = "accepted") -> Path:
    """A run with every kind of file. The tools it links to live in `outside`, never in the repository."""
    run = runs / name
    for rel, data in {**GONE, **KEPT}.items():
        put(run / rel, data)
    put(run / "run.json", json.dumps({"status": status, "package": "P1", "role": "builder", "run_id": name}).encode())
    put(outside / "real_tools/keep.txt", b"tool\n")
    (run / "kit/.tools").symlink_to(outside / "real_tools")
    (run / "kit/.venv").symlink_to(outside / "real_tools")
    (run / "attempt-1/out/link.vcd").symlink_to(outside / "real_tools/keep.txt")
    return run


def landed(repo: Path, name: str = RUN) -> None:
    commit(repo, f"Work\n\nFactory-Run: {name}")


def runs_of(repo: Path) -> Path:
    return repo / ".factory" / "runs"


def test_listing_deletes_nothing_and_shows_sizes(repo: Path) -> None:
    run = make_run(runs_of(repo), repo.parent)
    landed(repo)
    text = clean(repo, delete=False)
    assert "Would delete" in text and "Run ./modus clean --yes" in text
    assert f"{RUN} (accepted)" in text and "1.0 MB" in text
    assert f".factory/runs/{RUN}/attempt-1/out/sim/icarus/run0/dump.vcd" in text
    assert f".factory/runs/{RUN}/ws" not in text
    assert all(os.path.lexists(run / rel) for rel in [*GONE, *KEPT])


@pytest.mark.parametrize("status", ["accepted", "needs_human"])
def test_yes_deletes_the_build_files_and_keeps_every_record(repo: Path, status: str) -> None:
    run = make_run(runs_of(repo), repo.parent, status=status)
    landed(repo)
    text = clean(repo, delete=True)
    assert text.startswith(f"{RUN} ({status})") and "Deleted" in text and "Would delete" not in text
    assert not any(os.path.lexists(run / rel) for rel in GONE)
    assert all(os.path.lexists(run / rel) for rel in KEPT)
    assert not os.path.lexists(run / "kit/.tools") and not os.path.lexists(run / "kit/.venv")
    assert (run / "attempt-1/out/link.vcd").is_symlink()  # a link in out/ is neither followed nor removed


def test_the_agents_own_tmp_files_survive(repo: Path) -> None:
    run = make_run(runs_of(repo), repo.parent)
    landed(repo)
    clean(repo, delete=True)
    assert (run / "tmp/w17/emu.py").read_bytes() == b"print('emu')\n"
    assert not os.path.lexists(run / "tmp/gates/out.txt") and not os.path.lexists(run / "tmp/target/debug/app")


@pytest.mark.parametrize("status", ["running", "blocked", "rejected", "weird"])
def test_a_run_that_is_not_finished_is_never_touched(repo: Path, status: str) -> None:
    run = make_run(runs_of(repo), repo.parent, status=status)
    landed(repo)
    assert clean(repo, delete=True) == "Nothing to clean: no finished run on main has files to remove."
    assert all(os.path.lexists(run / rel) for rel in [*GONE, *KEPT])


def test_a_finished_run_whose_trailer_is_only_on_a_branch_is_kept(repo: Path) -> None:
    run = make_run(runs_of(repo), repo.parent)
    git(repo, "switch", "-q", "-c", "side")
    landed(repo)
    git(repo, "switch", "-q", "main")
    assert clean(repo, delete=True).startswith("Nothing to clean")
    assert all(os.path.lexists(run / rel) for rel in GONE)


def test_a_run_with_an_unreadable_record_is_kept(repo: Path) -> None:
    run = make_run(runs_of(repo), repo.parent)
    landed(repo)
    put(run / "run.json", b"{")
    assert clean(repo, delete=True).startswith("Nothing to clean")
    assert all(os.path.lexists(run / rel) for rel in GONE)


def test_a_run_json_that_is_a_link_is_not_read(repo: Path) -> None:
    run = make_run(runs_of(repo), repo.parent)
    landed(repo)
    outside = repo.parent / "outside.json"
    outside.write_text(json.dumps({"status": "accepted"}))
    (run / "run.json").unlink()
    (run / "run.json").symlink_to(outside)
    assert clean(repo, delete=True).startswith("Nothing to clean")
    assert all(os.path.lexists(run / rel) for rel in GONE) and outside.exists()


def test_links_are_removed_but_their_targets_are_never_followed(repo: Path) -> None:
    run = make_run(runs_of(repo), repo.parent)
    landed(repo)
    outside = repo.parent / "outside"
    put(outside / "keep.txt", b"keep\n")
    put(outside / "big.vcd", BIG)
    put(run / "attempt-2/x", b"x\n")
    (run / "attempt-2/root").symlink_to(outside)  # a link where the judged tree was
    (run / "attempt-3").symlink_to(outside)  # a whole attempt that is a link
    (run / "attempt-4").mkdir()
    (run / "attempt-4/out").symlink_to(outside)  # an out/ folder that is a link, full of dumps
    (run / "tmp/gate-link").symlink_to(outside)  # a link named gate* in tmp/ goes as a link
    clean(repo, delete=True)
    assert not os.path.lexists(run / "attempt-2/root") and not os.path.lexists(run / "tmp/gate-link")
    assert not os.path.lexists(run / "kit/modus") and not os.path.lexists(run / "kit/.tools")
    assert (outside / "keep.txt").read_bytes() == b"keep\n" and (outside / "big.vcd").stat().st_size == len(BIG)
    assert (run / "attempt-3").is_symlink() and (run / "attempt-4/out").is_symlink()
    assert (repo.parent / "real_tools" / "keep.txt").exists()


def test_a_run_folder_that_is_a_link_is_not_followed(repo: Path) -> None:
    elsewhere = repo.parent / "elsewhere"
    run = make_run(elsewhere, repo.parent, name="linked")
    runs_of(repo).mkdir(parents=True)
    (runs_of(repo) / "linked").symlink_to(run)
    landed(repo, "linked")
    assert clean(repo, delete=True).startswith("Nothing to clean")
    assert all(os.path.lexists(run / rel) for rel in GONE)


@pytest.mark.parametrize("link", ["runs", "factory"])
def test_refuses_when_the_runs_folder_or_its_parent_is_a_link(repo: Path, link: str) -> None:
    if link == "runs":
        target = repo.parent / "elsewhere"
        (repo / ".factory").mkdir()
        (repo / ".factory/runs").symlink_to(target)
    else:
        target = repo.parent / "elsewhere_factory" / "runs"
        (repo / ".factory").symlink_to(repo.parent / "elsewhere_factory")
    run = make_run(target, repo.parent)
    landed(repo)
    with pytest.raises(ToolError, match="is a link"):
        clean(repo, delete=True)
    assert all(os.path.lexists(run / rel) for rel in GONE)


def test_nothing_to_do_without_a_runs_folder(repo: Path) -> None:
    assert clean(repo, delete=True) == "Nothing to clean: no finished run on main has files to remove."
