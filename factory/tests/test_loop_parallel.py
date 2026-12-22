"""Several ./modus commands at the same time, as Han starts them in separate terminals."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

from factory import cli, env
from factory.loop import board
from factory.loop.project import Project
from factory.loop.workspace import git
from factory.tests.test_cli import CODE, gates_return, here
from factory.tests.test_loop_support import repo

RUNS = 4

# One process of the crowd. The run names are made to collide: every process draws 0, 1, 2 ...
WORKER = """
import itertools, sys, time
from pathlib import Path
from factory.loop import engine
from factory.tests.test_loop_support import make_engine, write

repo, me, crowd = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
numbers = itertools.count()
engine.secrets.token_hex = lambda n: f"{next(numbers):04x}"
meeting = repo.parent / "meeting"

def meet(name):
    (meeting / f"{name}-{me}").touch()
    give_up = time.monotonic() + 60
    while len(list(meeting.glob(f"{name}-*"))) < crowd:
        assert time.monotonic() < give_up, "another process of the crowd is gone"
        time.sleep(0.005)

def step(ws):
    assert not (ws / f"tools/{me}.txt").exists()
    write(ws, "tools/a.py", "good\\n")
    write(ws, f"tools/{me}.txt", me)
    meet("edited")

meeting.mkdir(exist_ok=True)
loop = make_engine(repo, step)
meet("ready")
outcome = loop.run("P1")
print(outcome.status, outcome.run_dir.name, outcome.branch)
"""

def test_runs_at_the_same_time_do_not_disturb_each_other(repo: Path) -> None:
    head, status = git(repo, "rev-parse", "HEAD"), git(repo, "status", "--porcelain")
    crowd = [
        subprocess.Popen(
            [sys.executable, "-P", "-c", WORKER, repo, f"w{n}", str(RUNS)],
            env=env.clean_env(PYTHONPATH=str(CODE)), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for n in range(RUNS)
    ]  # fmt: skip
    names = set()
    for n, process in enumerate(crowd):
        out, err = process.communicate(timeout=120)
        assert process.returncode == 0, err
        status_word, name, branch = out.split()
        names.add(name)
        assert (status_word, branch) == ("accepted", f"factory/P1-{name}")
        # Each branch holds its own work and nothing of the others.
        changed = git(repo, "diff", "--name-only", "main", branch).split()
        assert [p for p in changed if not p.startswith("docs/ai-log/")] == ["tools/a.py", f"tools/w{n}.txt"]
        assert len(changed) == 3 and name in changed[0]
        record = json.loads((repo / ".factory/runs" / name / "run.json").read_text())
        assert (record["status"], record["run_id"], record["branch"]) == ("accepted", name, branch)
    assert len(names) == RUNS == len(list((repo / ".factory/runs").iterdir()))
    assert len(git(repo, "branch", "--list", "factory/*").splitlines()) == RUNS
    git(repo, "fsck", "--strict")
    assert (git(repo, "rev-parse", "HEAD"), git(repo, "status", "--porcelain")) == (head, status)

def test_status_never_sees_a_half_written_record(repo: Path) -> None:
    from factory.loop.engine import Record, _save

    run_dir = repo / ".factory/runs/r"
    run_dir.mkdir(parents=True)
    record = Record("r", "P1", "builder", "0" * 40, "now", history=["x" * 200_000])
    _save(run_dir, record)
    stop = threading.Event()

    def keep_writing() -> None:
        while not stop.is_set():
            _save(run_dir, record)

    writer = threading.Thread(target=keep_writing)
    writer.start()
    try:
        texts = {board.last_runs(repo)["P1"] for _ in range(200)}
    finally:
        stop.set()
        writer.join()
    assert len(texts) == 1 and "unreadable" not in board.render(Project(repo), datetime.now(timezone.utc))

def test_the_loop_takes_no_optional_git_locks(repo: Path) -> None:
    """A lock left by Han's own git command must not stop a run, nor the other way round."""
    (repo / ".git/index.lock").touch()
    (repo / "tools/a.py").touch()
    assert Project(repo).changed_protected("main") == []

def test_two_commands_never_share_a_results_folder(here: Path, monkeypatch, capsys) -> None:
    out = here / ".factory/gate"
    code = f"import time; from pathlib import Path; from factory import cli\nwith cli._claim(Path({str(out)!r})): print('held', flush=True); time.sleep(60)"
    holder = subprocess.Popen([sys.executable, "-P", "-c", code], env=env.clean_env(PYTHONPATH=str(CODE)), stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline() == "held\n"
    seen = gates_return(monkeypatch)
    try:
        assert cli.main(["gate", "lint", "--root", str(here)]) == 2
        assert "another ./modus" in capsys.readouterr().err and seen == []
        cli.main(["gate", "lint", "--root", str(here), "--out", str(here / ".factory/other")])
        assert len(seen) == 1
    finally:
        holder.kill()
        holder.wait()
    cli.main(["gate", "lint", "--root", str(here)])  # a killed command leaves no lock behind
    assert len(seen) == 2
