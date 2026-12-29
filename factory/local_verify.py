"""Opt-in development cache. No release command, agent or CI gate reads this store."""
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from factory import env
from factory.loop import checkpoint
from factory.loop.workspace import git
from factory.result import GateResult, verdict

GATES = ("claims", "generated", "programs", "acceptance", "sim")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def inputs(root, gate=None):
    """Hash actual working files including new sources, modes and ignored gate inputs."""
    paths = []

    def inaccessible(error):
        raise error

    for directory, folders, files in os.walk(root, onerror=inaccessible):
        here = Path(directory)
        exclude = {"__pycache__", ".pytest_cache"}
        if here == root:
            exclude.update((".git", ".factory", ".tools", ".venv"))
            # The assembler and its checks operate on tools/ and programs/ plus
            # the trusted kit. A prose edit cannot change their byte comparisons.
            if gate == "programs":
                exclude.add("docs")
                files = [f for f in files if f != "README.md"]
        folders[:] = sorted(f for f in folders if f not in exclude)
        for name in folders + sorted(files):
            path = here / name
            if path.is_symlink():
                raise env.ToolError(f"untracked dependency through symlink {path}")
            if path.is_dir():
                continue
            if not path.is_file():
                raise env.ToolError(f"unexpected input {path}")
            with path.open("rb") as handle:
                paths.append((str(path.relative_to(root)), path.stat().st_mode, hashlib.file_digest(handle, "sha256").hexdigest()))
    return digest(paths)


def identity(root, name, package, options):
    revision = git(root, "rev-parse", "HEAD").strip() if name != "programs" else "working inputs"
    return digest([2, revision, inputs(root, name), checkpoint.tools(), name,
                   package, options, env.policy(), {k: v for k, v in env.clean_env().items() if k != "TMPDIR"}])


def read(path, key, name):
    try:
        data = json.loads(path.read_text())
        row = data["result"]
        if data["key"] != key or digest([key, row]) != data["checksum"]:
            return None
        result = GateResult.from_dict(row)
        if verdict([result], [name]):
            return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def verify(root, name, package, options, mode):
    from factory.gates import Context, run_gate
    if name not in GATES or mode not in ("refresh", "shadow", "reuse"):
        raise env.ToolError("unsupported local check")
    if name == "sim" and not 0 < (options.get("seed") or 0) < 2**31:
        raise env.ToolError("local simulation reuse requires an explicit positive 31-bit seed")
    key = identity(root, name, package, options)
    store = env.STATE / "local-verify"
    store.mkdir(parents=True, exist_ok=True)
    path = store / (key + ".json")
    previous = read(path, key, name)
    if mode == "reuse" and previous:
        return "hit", previous
    started = time.monotonic()
    work = Path(tempfile.mkdtemp(dir=store))
    result = run_gate(name, Context(root, work, env.policy(), package, options))
    if identity(root, name, package, options) != key:
        raise env.ToolError("inputs changed during verification")
    if not result.ok:
        path.unlink(missing_ok=True)
        return "failed", result

    def coverage(r):
        return {k: v for k, v in r.metrics.items() if not k.endswith("_s")}

    if mode == "shadow" and previous and coverage(previous) != coverage(result):
        path.unlink(missing_ok=True)
        raise env.ToolError("coverage mismatch, local result discarded")
    row = result.to_dict()
    row["artifacts"] = []
    draft = work / "entry.json"
    draft.write_text(json.dumps({"key": key, "result": row, "checksum": digest([key, row]),
                                 "elapsed": time.monotonic() - started}))
    draft.replace(path)
    return ("matched" if mode == "shadow" and previous else "ran"), result


def command(args):
    from factory.cli import _claim, _design_gates, _print_result
    from factory.loop.project import Project
    package = None
    if args.gate in ("sim", "acceptance"):
        names, package = _design_gates(Project(env.REPO))
        if args.gate not in names:
            raise env.ToolError("no eligible landed package")
    with _claim(env.STATE / "local-verify"):
        state, result = verify(env.REPO, args.gate, package, {"seed": args.seed}, args.mode)
    print(f"Development check ({state}). Release gates always run separately.")
    _print_result(result)
    return 0 if result.ok else 1
