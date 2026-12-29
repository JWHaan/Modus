from pathlib import Path
import json
from datetime import datetime, timezone

import pytest

from factory import capabilities, env, evidence, planner
from factory.loop import providers
from factory.loop.engine import Record
from factory.loop.review import judge
from factory.loop.runner import Limits
from factory.tests.test_loop_support import make_engine, repo, write


def test_certificate_resource_map(tmp_path):
    import shutil
    root = env.REPO
    rows = capabilities.resources(root)
    assert not capabilities.conflicts(rows["uart"], rows["onewire"])
    assert {"threads", "program words", "data words"} <= set(capabilities.conflicts(rows["uart"], rows["spi"]))
    assert "outputs" in capabilities.conflicts(rows["can_send"], rows["can_receive"])
    assert rows["uart"]["minimum_spare_cycles"] == 0
    assert "w13_onewire_beside_uart" in rows["onewire"]["scenarios"]
    for suffix in ("asm", "hex", "cert.json"):
        shutil.copy(root / "programs" / f"uart.{suffix}", tmp_path)
    evidence.certificate(tmp_path / "uart.asm")
    write(tmp_path, "uart.hex", "FFFF")
    with pytest.raises(env.ToolError, match="stale"):
        evidence.certificate(tmp_path / "uart.asm")


def test_table_and_proofs(tmp_path):
    write(tmp_path, "README.md", "| [uart.asm](programs/uart.asm) | UART | 4 |\n")
    assert evidence.discrepancies(tmp_path, {"uart": {"words": 3}})
    assert not evidence.discrepancies(tmp_path, {"uart": {"words": 4}})
    data = evidence.snapshot(env.REPO)
    assert data["freeze"]["signed"]
    assert {p["claim"] for p in data["formal_tasks"]} >= {"bounded", "unbounded"}


def test_matching_stimuli(tmp_path):
    control, pair = capabilities.control(env.REPO, tmp_path)
    left, right = env.load_yaml(Path(control)), env.load_yaml(env.REPO / pair)
    assert left["peers"][0] in right["peers"]
    assert left["checks"][0] in right["checks"]
    assert left["program"] == "programs/uart.hex"


def test_planner_limits_and_freeze():
    now = datetime(2026, 12, 29, tzinfo=timezone.utc)
    snapshot = {"head": "a", "main": "a", "protected_changes": [], "warnings": [], "freeze": {},
                "human_gates": {"G3": {"accepted": False}},
                "packages": {k: {"state": "ready", "run": {}} for k in ("W14", "W15", "W19", "W8")}}
    snapshot["packages"]["W8"]["state"] = "frozen by G2"
    tasks = planner.priorities(snapshot, now, ["GDS pending"])
    assert [t["package"] for t in tasks if t["dispatchable"]] == ["W19", "W15"]
    snapshot["packages"]["W19"]["run"]["status"] = "running"
    assert not planner.priorities(snapshot, now)[0]["dispatchable"]
    snapshot["human_gates"]["G3"]["accepted"] = True
    assert not any(t["dispatchable"] for t in planner.priorities(snapshot, now))


def test_resume_cannot_raise_budget(repo):
    loop = make_engine(repo)
    record = Record("id", "P1", "builder", "rev", "now", cost_usd=1.25, budget_cap=2)
    assert loop._limits(record).budget_usd == .75


def offline_config(tmp_path):
    script = tmp_path / "offline"
    script.write_text('#!/bin/sh\ncat >/dev/null\nprintf \'%s\\n\' \'{"status":"done","summary":"local","verdict":{"approve":true,"problems":[]}}\'\n')
    script.chmod(0o700)
    return {"type": "local-json", "executable": str(script), "sha256": evidence.sha(script)}


def test_provider_contract(tmp_path, monkeypatch):
    settings = {"providers": {"reviewer": offline_config(tmp_path)}, "model": None}
    reviewer = providers.select(settings, "reviewer")
    assert providers.select(settings, "builder").name == "claude"
    calls = []
    def fake(argv, **kw):
        calls.append(kw)
        return env.Proc(0, '{"status":"done","summary":"reviewed","verdict":{}}', False)
    monkeypatch.setattr(env, "run", fake)
    monkeypatch.setattr(env, "inside_sandbox", lambda: False)
    assert not judge(reviewer.review("test", tmp_path, Limits(5, 1))).ok
    assert tmp_path not in calls[0]["writable"]
    with pytest.raises(env.ToolError):
        reviewer.generate("test", tmp_path, Limits(5, 1))
    (tmp_path / "offline").write_text("changed")
    with pytest.raises(env.ToolError):
        reviewer.review("test", tmp_path, Limits(5, 1))
    with pytest.raises(env.ToolError):
        providers.select({"providers": {"builder": {"type": "unknown"}}}, "builder")


def test_sandboxed_offline_review(tmp_path):
    if env.inside_sandbox():
        pytest.skip("provider requires its own sandbox")
    root = tmp_path / "candidate"
    root.mkdir()
    reviewer = providers.select({"providers": {"reviewer": offline_config(tmp_path)}}, "reviewer")
    result = reviewer.review("test", root, Limits(10, 1))
    assert judge(result).ok, result


def test_advisory_default_and_explicit_allowlist(repo, monkeypatch):
    from factory import cli
    from factory.loop import board
    monkeypatch.setattr(env, "REPO", repo)
    monkeypatch.setattr(env, "STATE", repo / ".factory")
    calls = []
    monkeypatch.setattr(cli, "_run", lambda args: calls.append((args.package, args.budget, args.push)) or 0)
    head = planner.Project(repo).commit()
    snapshot = {"head": head, "main": head, "protected_changes": [], "warnings": [], "freeze": {},
                "human_gates": {}, "packages": {k: {"state": "ready", "run": {}} for k in ("W19", "W15")}}
    monkeypatch.setattr(board, "dashboard", lambda p: snapshot)
    assert cli.main(["improve"]) == 0 and not calls
    assert cli.main(["improve", "--dispatch", "W19"]) == 2 and not calls
    assert cli.main(["improve", "--dispatch", "W19", "--budget", "999"]) == 2 and not calls
    assert cli.main(["improve", "--allow", "W15", "W19", "--budget", "3"]) == 0
    assert calls == [("W19", 3, False)]
    snapshot["packages"]["W19"]["run"]["status"] = "running"
    assert cli.main(["improve", "--allow", "W19", "--budget", "3"]) == 2
    assert len(calls) == 1
