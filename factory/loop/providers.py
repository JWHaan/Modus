"""Explicit provider selection. The optional local JSON adapter always runs without network."""
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from factory import env
from factory.loop.review import ClaudeReviewer, Review
from factory.loop.runner import ClaudeGenerator, DONE, ERROR, TIMEOUT, GeneratorResult


class LocalJSON:
    """An offline provider receives one JSON request on stdin and returns one JSON reply."""

    def __init__(self, config, role):
        self.path = Path(config["executable"])
        self.expected = config["sha256"]
        self.role = role
        self.name = f"local-json-{self.expected[:12]}"
        self.validate()

    def validate(self):
        if not self.path.is_absolute() or not self.path.is_file() or not os.access(self.path, os.X_OK):
            raise env.ToolError("local provider needs an absolute executable path")
        with self.path.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != self.expected:
                raise env.ToolError("local provider executable changed")

    def invoke(self, prompt, root, limits):
        self.validate()
        if env.inside_sandbox():
            raise env.ToolError("local provider needs its own isolated sandbox")
        started = time.monotonic()
        request = {"role": self.role, "prompt": prompt, "timeout_s": limits.timeout_s, "budget_usd": 0}
        with tempfile.TemporaryDirectory(dir=root.parent) as folder:
            scratch = Path(folder)
            allowed = [scratch] if self.role == "reviewer" else [scratch, root]
            readable = [] if self.role == "reviewer" else [root.parent / "kit"]
            proc = env.run([self.path], cwd=root, writable=allowed, readable=readable,
                           hidden=[env.REPO / "oracle", env.REPO / "factory"],
                           timeout=limits.timeout_s, env=env.clean_env(HOME=folder, TMPDIR=folder),
                           stdin=json.dumps(request))
        duration = time.monotonic() - started
        if proc.timed_out or proc.returncode:
            return GeneratorResult(TIMEOUT if proc.timed_out else ERROR, "offline session failed", 0, duration), None
        try:
            reply = json.loads(proc.output)
            if not isinstance(reply, dict) or reply.get("status") != DONE or not isinstance(reply.get("summary"), str):
                raise ValueError()
            return GeneratorResult(DONE, reply["summary"], 0, duration, self.name), reply.get("verdict")
        except ValueError:
            return GeneratorResult(ERROR, "invalid offline response", 0, duration), None

    def generate(self, prompt, workspace, limits):
        if self.role != "builder":
            raise env.ToolError("review providers cannot write")
        return self.invoke(prompt, workspace, limits)[0]

    def review(self, prompt, root, limits):
        if self.role != "reviewer":
            raise env.ToolError("generation providers cannot approve")
        session, verdict = self.invoke(prompt, root, limits)
        return Review(verdict, session)


def select(rules, role):
    if role not in ("builder", "reviewer"):
        raise env.ToolError(f"unknown provider role {role}")
    config = rules.get("providers", {}).get(role, {"type": "claude"})
    if config["type"] == "claude":
        return ClaudeGenerator(rules["model"]) if role == "builder" else ClaudeReviewer(rules["review_model"])
    if config["type"] == "local-json":
        return LocalJSON(config, role)
    raise env.ToolError(f"unsupported {role} provider")
