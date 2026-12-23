"""Starts an untrusted coding agent in a workspace. Nothing it says is believed; only files count."""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from factory import env
from factory.env import TOOLS, VENV, ToolError, clean_env
from factory.loop import leftovers

DONE = "done"
BUDGET = "budget"
TIMEOUT = "timeout"
ERROR = "error"
USAGE_LIMIT = "usage_limit"  # of the Claude plan. It says nothing about the work, and it passes

KIT = "kit"  # beside the workspace: a read-only copy of the project, to run its gates and tests from


@dataclass
class Limits:
    timeout_s: float
    budget_usd: float


@dataclass
class GeneratorResult:
    status: str  # DONE, or why the session ended early
    summary: str = ""
    cost_usd: float = 0.0
    duration_s: float = 0.0
    model: str = "unknown"

    @property
    def ok(self) -> bool:
        return self.status == DONE


class Generator(Protocol):
    """Anything that edits files in a workspace. Another agent product needs only this method."""

    name: str

    def generate(self, prompt: str, workspace: Path, limits: Limits) -> GeneratorResult: ...


class ScriptedGenerator:
    """Replays prepared edits, one per attempt. For tests and rehearsals; it costs nothing."""

    name = "scripted"

    def __init__(self, steps: list[Callable[[Path], None]], cost_usd: float = 0.0) -> None:
        self._steps = steps
        self._cost = cost_usd
        self.prompts: list[str] = []

    def generate(self, prompt: str, workspace: Path, limits: Limits) -> GeneratorResult:
        step = self._steps[min(len(self.prompts), len(self._steps) - 1)]
        self.prompts.append(prompt)
        step(workspace)
        return GeneratorResult(DONE, "replayed a scripted edit", self._cost, model="none")


def claude_path() -> str:
    found = shutil.which("claude") or shutil.which("claude", path=str(Path.home() / ".local" / "bin"))
    if not found:
        raise ToolError("the claude command is not installed")
    return found


def rust_home() -> Path:
    """The folder of the compiler behind the rustc shim. rustup keeps it in the home directory."""
    proc = env.run([env.tool("rustc"), "--print", "sysroot"], cwd=env.REPO, timeout=60)
    path = Path(proc.output.strip())
    if proc.returncode or not (path / "bin" / "rustc").is_file():
        raise ToolError(f"cannot find the Rust compiler's folder: {proc.output.strip()[:200]}")
    return path


def agent_env(tmp: Path) -> dict[str, str]:
    """No tokens, SSH agent or parent-session variables. HOME stays, so the normal login works.

    Cargo's caches and build output go to the scratch folder: the agent may not write anywhere else.
    """
    return clean_env(
        CARGO_HOME=str(tmp / "cargo"),
        CARGO_TARGET_DIR=str(tmp / "target"),
        CARGO_NET_OFFLINE="true",
        CLAUDE_CODE_TMPDIR=str(tmp),
        GIT_CONFIG_GLOBAL="/dev/null",
        CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
    )


def builder_settings(workspace: Path, readable: list[Path], tmp: Path) -> dict:
    """The operating system enforces `sandbox` on Bash; `permissions` governs the file tools."""
    home = Path.home()
    # Claude gives sandboxed Bash a scratch folder that all of the user's sessions share. It has to stay
    # usable, so what other programs already keep there and next to it is closed entry by entry.
    shared = Path(f"/private/tmp/claude-{os.getuid()}")
    others = [str(p) for d in (shared.parent, shared) if d.is_dir() for p in d.iterdir() if p != shared]
    secrets = [home / p for p in (".ssh", ".config", ".claude", ".aws", ".gnupg", ".netrc", "Library")]
    return {
        "disableAllHooks": True,
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
            "filesystem": {
                "allowWrite": [str(workspace), str(tmp)],
                "denyWrite": others,
                # All of the home directory, which holds the real repository, then back in what is needed.
                "denyRead": [str(home), *map(str, secrets), "/private/var/folders", *others],
                "allowRead": sorted({str(p) for q in (workspace, tmp, *readable) for p in (q, q.resolve())}),
            },
            "network": {"allowedDomains": [], "allowLocalBinding": False},
        },
        "permissions": {"deny": [f"{tool}(/{p}/**)" for tool in ("Read", "Edit") for p in secrets] + ["WebFetch", "WebSearch"]},
    }


def builder_args(settings: dict, workspace: Path, model: str | None) -> list[str]:
    inside = f"/{workspace}/**"  # a rule path that starts with // is absolute
    return [
        *common_args(model),
        *("--tools", "Read,Edit,Write,Glob,Grep,Bash"),
        *("--allowedTools", f"Read({inside}),Edit({inside}),Glob,Grep,Bash"),
        *("--settings", json.dumps(settings)),
    ]


def common_args(model: str | None) -> list[str]:
    """Print mode, no prompts, no user settings, no hooks, plugins, skills, memory or MCP servers."""
    return [
        "-p",
        *("--output-format", "json"),
        *("--permission-mode", "dontAsk"),
        *("--setting-sources", ""),
        "--restricted",
        "--safe-mode",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--no-chrome",
        *(("--model", model) if model else ()),
    ]


def call_claude(args: list[str], prompt: str, cwd: Path, tmp: Path, limits: Limits) -> tuple[GeneratorResult, dict]:
    """Run one session to its end. Returns the outcome and the raw JSON result, {} if there is none."""
    tmp.mkdir(parents=True, exist_ok=True)
    cmd = [claude_path(), *args, "--max-budget-usd", f"{limits.budget_usd:.2f}"]
    token = secrets.token_hex(16)
    started = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env={**agent_env(tmp), leftovers.MARKER: token},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        start_new_session=True,
    )
    survivors: list[int] = []
    timed_out = False
    try:
        out, err = proc.communicate(prompt, timeout=limits.timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        out, err = "", ""
    finally:
        # Also on Ctrl-C and after a normal end: nothing the agent started may outlive its session.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.wait()
        survivors = leftovers.stop(token, cwd, cwd.parent)
    took = time.monotonic() - started
    if timed_out:
        # A killed session reports no cost, so assume the most it could have spent.
        return GeneratorResult(TIMEOUT, "stopped at the time limit", limits.budget_usd, took), {}
    if survivors:
        text = f"processes {survivors} of the session could not be stopped"
        return GeneratorResult(ERROR, text, limits.budget_usd, took), {}
    return _parse(out, err, proc.returncode, limits, took)


def _parse(out: str, err: str, returncode: int, limits: Limits, took: float) -> tuple[GeneratorResult, dict]:
    try:
        raw = json.loads(out)
        cost = float(raw["total_cost_usd"])
        subtype, is_error = raw["subtype"], raw["is_error"]
    except (ValueError, KeyError, TypeError):
        text = f"claude exited with {returncode} and no usable result: {(err or out).strip()[:500]}"
        return GeneratorResult(ERROR, text, limits.budget_usd, took), {}
    model = ", ".join(sorted(raw.get("modelUsage") or {})) or "unknown"
    summary = str(raw.get("result") or raw.get("errors") or "")[:4_000]
    if subtype == "success" and is_error is False and returncode == 0:
        status = DONE
    else:
        status = BUDGET if subtype == "error_max_budget_usd" else ERROR
        if status == ERROR and re.match(r"You've hit your [\w -]{0,30}limit\b", summary):
            status = USAGE_LIMIT
    return GeneratorResult(status, summary or subtype, cost, took, model), raw


class ClaudeGenerator:
    """The claude CLI, headless and confined to the workspace."""

    name = "claude"

    def __init__(self, model: str | None = None) -> None:
        self._model = model

    def generate(self, prompt: str, workspace: Path, limits: Limits) -> GeneratorResult:
        tmp = workspace.parent / "tmp"
        settings = builder_settings(workspace, [workspace.parent / KIT, TOOLS, VENV, rust_home()], tmp)
        args = builder_args(settings, workspace, self._model)
        result, _ = call_claude(args, prompt, workspace, tmp, limits)
        return result
