import pytest
from factory import env, gates, local_verify as cache
from factory.tests.test_loop_support import repo, write
from factory.result import GateResult


def test_repeat_and_invalidation(repo, monkeypatch):
    monkeypatch.setattr(env, "STATE", repo / ".factory")
    monkeypatch.setattr(cache.checkpoint, "tools", lambda: "v1")
    calls = []
    def run(name, ctx):
        calls.append(name)
        return GateResult(name, "pass", metrics={"tests": 5})
    monkeypatch.setattr(gates, "run_gate", run)
    def check(seed=1, mode="reuse", owners=None):
        return cache.verify(repo, "sim", {"landed": owners or ["W1"]}, {"seed": seed}, mode)[0]
    assert check() == "ran"
    assert check() == "hit" and len(calls) == 1
    assert check(mode="shadow") == "matched"
    next((env.STATE / "local-verify").glob("*.json")).write_text("{")
    assert check() == "ran"
    assert check(2) == check(owners=["W2"]) == "ran"
    write(repo, "test/new.py", "change")
    assert check() == "ran"
    monkeypatch.setattr(cache.checkpoint, "tools", lambda: "v2")
    assert check() == "ran"
    monkeypatch.setattr(gates, "run_gate", lambda name, ctx: GateResult(name, "pass", metrics={"tests": 4}))
    with pytest.raises(env.ToolError, match="coverage"):
        check(mode="shadow")
    monkeypatch.setattr(gates, "run_gate", lambda name, ctx: GateResult(name, "fail"))
    assert check() == check() == "failed"
    with pytest.raises(env.ToolError):
        check(0)


def test_documentation_only_change_keeps_program_result(repo, monkeypatch):
    monkeypatch.setattr(env, "STATE", repo / ".factory")
    monkeypatch.setattr(cache.checkpoint, "tools", lambda: "v1")
    monkeypatch.setattr(gates, "run_gate", lambda name, ctx: GateResult(name, "pass"))
    def check():
        return cache.verify(repo, "programs", None, {}, "reuse")[0]
    assert check() == "ran"
    write(repo, "docs/guide.md", "clearer explanation")
    assert check() == "hit"
    write(repo, "tools/asm/target/build.rs", "not allowed")
    assert check() == "ran"
    write(repo, "programs/a.hex", "0000")
    assert check() == "ran"


def test_a_result_is_not_stored_if_its_inputs_changed_meanwhile(repo, monkeypatch):
    monkeypatch.setattr(env, "STATE", repo / ".factory")
    monkeypatch.setattr(cache.checkpoint, "tools", lambda: "v1")
    before = (repo / "tools/a.py").read_text()

    def run(name, ctx):
        write(repo, "tools/a.py", "changed while the gate ran")
        return GateResult(name, "pass")

    monkeypatch.setattr(gates, "run_gate", run)
    with pytest.raises(env.ToolError, match="inputs changed"):
        cache.verify(repo, "programs", None, {}, "reuse")
    assert not list((env.STATE / "local-verify").glob("*.json"))
    write(repo, "tools/a.py", before)
    monkeypatch.setattr(gates, "run_gate", lambda name, ctx: GateResult(name, "pass"))
    assert cache.verify(repo, "programs", None, {}, "reuse")[0] == "ran"
