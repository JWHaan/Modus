"""Explain CI evidence without changing a failed check into a pass."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path


def annotations(root: Path, job: dict) -> list[str]:
    if not isinstance(job.get("databaseId"), int):
        return []
    endpoint = "repos/{owner}/{repo}/check-runs/" + str(job["databaseId"]) + "/annotations"
    try:
        result = subprocess.run(["gh", "api", endpoint], cwd=root, capture_output=True, text=True, timeout=10, check=True)
        return [str(a.get("message", "")) for a in json.loads(result.stdout)]
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        return []


def classify(job: dict, messages: list[str]) -> str:
    if not job:
        return "unrun"
    if job.get("status", "completed") != "completed":
        return "pending"
    verdict = job.get("conclusion")
    if verdict == "success":
        return "passed"
    if verdict != "failure":
        return verdict or "unknown"
    if any(s in " ".join(messages).lower() for s in ("recent account payments have failed", "spending limit has been reached",
                                                      "exceeded your included minutes")):
        return "quota blocked"
    if any(step.get("conclusion") == "failure" for step in job.get("steps", [])):
        return "step failed"
    return "unknown failure"


def capture(root: Path, evidence: list | None, name: str, run: dict, job: dict | None = None) -> None:
    if evidence is None:
        return
    item = run if job is None else job
    messages = annotations(root, item) if job and item.get("conclusion") == "failure" else []
    evidence.append({"name": name, "state": classify(item, messages), "revision": run.get("headSha"),
                     "url": item.get("url") or run.get("url"), "conclusion": item.get("conclusion"),
                     "failed_steps": [s["name"] for s in item.get("steps", []) if s.get("conclusion") == "failure"]})
