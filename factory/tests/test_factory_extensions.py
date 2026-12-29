from pathlib import Path
import json
from datetime import datetime, timezone
from functools import partial

import pytest

from factory import capabilities, env, evidence, planner
from factory.loop import providers
from factory.loop.engine import Record
from factory.loop.review import judge
from factory.loop.runner import Limits, ScriptedGenerator
from factory.result import GateResult
from factory.tests.test_loop_support import GOOD, FakeGates, FakeReviewer, make_engine, repo, write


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


def test_improve_budget_limits_the_engine(repo, monkeypatch):
    """--budget must reach the paid sessions, not only the check of the command line."""
    from factory import cli
    from factory.loop import doctor, engine
    monkeypatch.setattr(env, "REPO", repo)
    monkeypatch.setattr(env, "STATE", repo / ".factory")
    monkeypatch.setattr(doctor, "missing_tools", lambda *_: [])
    monkeypatch.setattr(engine, "Engine", partial(engine.Engine, gate_runner=FakeGates()))
    allowed = []

    class Builder(ScriptedGenerator):
        def generate(self, prompt, workspace, limits):
            allowed.append(limits.budget_usd)
            return super().generate(prompt, workspace, limits)

    class Judge(FakeReviewer):
        def review(self, prompt, root, limits):
            allowed.append(limits.budget_usd)
            return super().review(prompt, root, limits)

    chosen = {"builder": Builder([GOOD], .25), "reviewer": Judge()}
    monkeypatch.setattr(providers, "select", lambda rules, role: chosen[role])
    assert cli.main(["improve", "--allow", "P1", "--budget", "1"]) == 0
    assert allowed == [1, .75]
    (path,) = (repo / ".factory/runs").glob("*/run.json")
    assert json.loads(path.read_text())["budget_cap"] == 1


def waveform(path, high):
    """A dump of 12 cycles in which the output pin is 1 in the given cycles, and the input pin always moves in cycle 5."""
    lines = ["$timescale 1ns $end", "$scope module tb $end", "$var wire 1 c clk $end", "$var wire 1 r rst_n $end",
             "$var wire 8 i ui_in [7:0] $end", "$var wire 8 o uo_out [7:0] $end", "$upscope $end", "$enddefinitions $end"]
    for cycle in range(13):
        lines += [f"#{cycle * 10}", "1c", f"{int(cycle >= 2)}r", f"b{8 if cycle >= 5 else 0:08b} i",
                  f"b{16 if cycle in high else 0:08b} o", f"#{cycle * 10 + 5}", "0c"]
    write(path.parent, path.name, "\n".join(lines) + "\n")


@pytest.mark.parametrize(("second", "same"), [({6, 7}, True), ({7, 8}, False), ({6}, False), ({6, 7, 9}, False), (set(), False)])
def test_compared_waveforms_must_have_the_same_edges(tmp_path, second, same):
    waveform(tmp_path / "run0/dump.vcd", {6, 7})
    waveform(tmp_path / "run1/dump.vcd", second)
    if same:
        assert capabilities.compare(tmp_path) == {"ui_in[3]": 1, "uo_out[4]": 2}
    else:
        with pytest.raises(env.ToolError, match=r"different edges on uo_out\[4\]"):
            capabilities.compare(tmp_path)


def test_two_silent_waveforms_are_no_match(tmp_path):
    for run in ("run0", "run1"):
        waveform(tmp_path / run / "dump.vcd", set())
    with pytest.raises(env.ToolError, match="missing"):
        capabilities.compare(tmp_path)


@pytest.mark.parametrize(("results", "code", "outcome"), [
    ([GateResult("sim", "pass")], 0, "passed"), ([GateResult("sim", "fail")], 1, "blocked"),
    ([GateResult("sim", "error")], 1, "blocked"), ([], 1, "blocked"), ([GateResult("lint", "pass")], 1, "blocked")])
def test_a_campaign_reports_what_its_gate_said(repo, monkeypatch, results, code, outcome):
    from factory import campaigns, cli
    monkeypatch.setattr(env, "REPO", repo)
    monkeypatch.setattr(env, "STATE", repo / ".factory")
    monkeypatch.setattr(campaigns, "run_checks", lambda *_: results)
    assert cli.main(["campaign", "nec", "--seed", "17"]) == code
    (path,) = (repo / ".factory/campaigns/nec").glob("*/report.json")
    report = json.loads(path.read_text())
    assert (report["outcome"], report["seed"]) == (outcome, 17)


def test_an_unknown_data_memory_map_is_a_possible_conflict_only(tmp_path, monkeypatch, capsys):
    """Another program may be written at any time, and nobody but Han may add it to the table of allocations."""
    import shutil
    from factory import cli
    for name in ("uart", "spi", "onewire"):
        for suffix in ("asm", "hex", "cert.json"):
            write(tmp_path, f"programs/{name}.{suffix}", (env.REPO / f"programs/{name}.{suffix}").read_text())
    for name in ("new_a", "new_b"):
        for suffix in ("asm", "hex", "cert.json"):
            shutil.copy(tmp_path / f"programs/spi.{suffix}", tmp_path / f"programs/{name}.{suffix}")
    rows = capabilities.resources(tmp_path)
    assert rows["new_a"]["data"] == "unknown" and rows["uart"]["data"] == (0, 17) and rows["onewire"]["data"] is None
    maybe = "possibly data words, allocation unknown"
    for one, other in (("new_a", "uart"), ("uart", "new_a"), ("new_a", "new_b")):
        assert maybe in capabilities.conflicts(rows[one], rows[other])
    assert maybe not in capabilities.conflicts(rows["new_a"], rows["onewire"])
    # Only the memory: nothing else that the two share.
    apart = {**rows["uart"], "threads": [], "outputs": [], "range": [300, 301]}
    assert capabilities.conflicts(apart, rows["new_a"]) == [maybe]
    monkeypatch.setattr(env, "REPO", tmp_path)
    assert cli.main(["capabilities"]) == 0
    assert "new_a           uses data memory, but its words are unknown" in capsys.readouterr().out
    assert cli.main(["capabilities", "uart", "new_a"]) == 1
    assert maybe in capsys.readouterr().out


@pytest.mark.parametrize("value", ["no", "yes", 1, None])
def test_only_true_accepts_a_gate(repo, monkeypatch, capsys, value):
    """A quoted `no` in human_gates.yaml is a text, and so is a quoted `yes`."""
    import yaml
    from factory import cli, goals
    monkeypatch.setattr(env, "REPO", repo)
    monkeypatch.setattr(env, "STATE", repo / ".factory")
    monkeypatch.setattr(goals, "check", lambda *_, **__: {})
    gates = {n: {"title": n, "due": "2027-01-14", "accepted": value, "date": None, "note": None} for n in ("G1", "G2", "G3", "G4")}
    write(repo, "factory/human_gates.yaml", yaml.safe_dump(gates))
    assert cli.main(["readiness", "--json"]) == 1
    assert {f"{n} still open" for n in gates} <= set(json.loads(capsys.readouterr().out)["blockers"])
    assert cli.main(["improve", "--json"]) == 0
    assert "G3 decision due 2027-01-14" in json.loads(capsys.readouterr().out)["attention"]
    snapshot = {"head": "a", "main": "a", "protected_changes": [], "warnings": [], "freeze": {}, "human_gates": gates,
                "packages": {"W15": {"state": "ready", "run": {}}}}
    now = datetime(2026, 12, 29, tzinfo=timezone.utc)
    assert planner.priorities(snapshot, now)[0]["dispatchable"] is (value is None)


@pytest.mark.parametrize("name", ["G3", "G4"])
@pytest.mark.parametrize(("value", "stops"), [(True, True), ("yes", True), ("true", True), (1, True), ("no", True), ("false", True),
                                              (False, False), (None, False), ("", False)])
def test_an_unclear_freeze_stops_paid_dispatch(name, value, stops):
    """G3 and G4 stop spending, so here the safe side is the reverse: only a clear no keeps dispatch open."""
    snapshot = {"head": "a", "main": "a", "protected_changes": [], "warnings": [], "freeze": {},
                "human_gates": {"G3": {"accepted": False}, "G4": {"accepted": False}, name: {"accepted": value}},
                "packages": {"W15": {"state": "ready", "run": {}}}}
    task, = planner.priorities(snapshot, datetime(2026, 12, 29, tzinfo=timezone.utc))
    assert task["dispatchable"] is not stops
