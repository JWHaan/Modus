"""Whether this machine can run the factory: tools, pinned versions, login and signing key."""
from __future__ import annotations

import importlib.metadata
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from factory import env
from factory.loop.guard import SIGNERS, has_signers
from factory.loop.runner import agent_env, claude_path

_VERSION_COMMANDS = {
    "iverilog": ["-V"],
    "vvp": ["-V"],
    "verilator": ["--version"],
    "yosys": ["-V"],
    "sby": ["--help"],
    "yices-smt2": ["--version"],
    "z3": ["--version"],
    "bitwuzla": ["--version"],
}
_SHIMS = ("vvp", "iverilog", "cargo", "rustc")


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    required: bool = True  # False: the loop works without it, but something else does not


def tool_checks(policy: dict) -> list[Check]:
    """What gates and calibration need, on any machine."""
    pins = policy["toolchain"]
    python = "{}.{}".format(*sys.version_info[:2])
    checks = [Check("python", python == pins["python"], f"{python}, policy {pins['python']}")]
    for line in (env.REPO / "factory" / "requirements.txt").read_text().split():
        name, _, want = line.partition("==")
        try:
            have = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            have = "missing"
        checks.append(Check(name, have == want, f"{have}, pinned {want}"))
    version = env.SUITE / "VERSION"
    have = version.read_text().strip() if version.is_file() else "missing"
    checks.append(Check("oss-cad-suite", have == pins["oss_cad_suite"].replace("-", ""), f"{have}, policy {pins['oss_cad_suite']}"))
    checks += [_runs(name, args) for name, args in _VERSION_COMMANDS.items()]
    checks += [_rust(name, pins["rust"]) for name in ("cargo", "rustc")]
    for name in _SHIMS:
        found = shutil.which(name, path=env.clean_env()["PATH"])
        checks.append(Check(f"{name} shim", found == str(env.SHIMS / name), str(found)))
    return [*checks, _git(), _sandbox()]


def loop_checks(repo: Path) -> list[Check]:
    """What running agents and landing their work need, on Han's machine."""
    signers = repo / SIGNERS
    enrolled = signers.is_file() and has_signers(signers.read_text())
    gh = shutil.which("gh")
    key = "a key is enrolled" if enrolled else f"no key in {SIGNERS}: protected changes cannot pass CI"
    rules = env.policy()["loop"]
    selected = rules.get("providers", {})
    checks = []
    if any(selected.get(role, {}).get("type", "claude") == "claude" for role in ("builder", "reviewer")):
        checks.append(_claude())
    if selected:
        from factory.loop.providers import select
        for role in selected:
            provider = select(rules, role)
            checks.append(Check(role, True, provider.name))
    return [
        *checks,
        Check("signing key", enrolled, key, required=False),
        Check("gh", gh is not None, gh or "missing: --push will not work", required=False),
    ]


def missing_tools(repo: Path, policy: dict) -> list[str]:
    return [f"{c.name} ({c.detail})" for c in tool_checks(policy) + loop_checks(repo) if c.required and not c.ok]


def _runs(name: str, args: list[str]) -> Check:
    try:
        proc = env.run([env.tool(name), *args], cwd=env.REPO, timeout=60)
    except (env.ToolError, OSError) as exc:
        return Check(name, False, str(exc))
    first = next((line.strip() for line in proc.output.splitlines() if line.strip()), "no output")
    return Check(name, proc.returncode == 0, first[:70])


def _rust(name: str, want: str) -> Check:
    check = _runs(name, ["--version"])
    have = re.match(rf"{name} (\d+\.\d+)\.", check.detail)
    return Check(name, check.ok and bool(have) and have[1] == want, f"{check.detail}, policy {want}")


def _git() -> Check:
    try:
        out = subprocess.run(["git", "--version"], capture_output=True, text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return Check("git", False, str(exc))
    found = re.search(r"(\d+)\.(\d+)", out)
    return Check("git", bool(found) and tuple(map(int, found.groups())) >= (2, 40), f"{out}, needs 2.40")


def _sandbox() -> Check:
    try:
        env.inside_sandbox()
    except env.ToolError as exc:
        return Check("sandbox", False, str(exc))
    return Check("sandbox", True, "confines candidate code")


def _claude() -> Check:
    try:
        path = claude_path()
        run = lambda *a: subprocess.run([path, *a], env=agent_env(env.STATE), capture_output=True, text=True, timeout=60).stdout
        version = run("--version").strip()
        logged_in = json.loads(run("auth", "status"))["loggedIn"] is True
    except (env.ToolError, OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as exc:
        return Check("claude", False, f"cannot check: {exc}")
    return Check("claude", logged_in, f"{version}, {'logged in' if logged_in else 'not logged in: run claude and use /login'}")
