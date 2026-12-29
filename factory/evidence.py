"""Tie claims to current bytes. A manifest describes intent and is never a proof result."""
import hashlib
import json
import re
from pathlib import Path

from factory import env
from factory.loop import freeze
from factory.loop.workspace import git


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def certificate(source: Path):
    cert = source.with_suffix(".cert.json")
    image = source.with_suffix(".hex")
    data = json.loads(cert.read_bytes())
    if data["source_sha256"] != sha(source) or data["hex_sha256"] != sha(image):
        raise env.ToolError(f"{cert.name} is stale")
    if data["words"] != len(image.read_text().splitlines()) or not 0 <= data["base"] < data["base"] + data["words"] <= 256:
        raise env.ToolError(f"invalid image range in {cert.name}")
    return data


def inventory(root):
    certificates = {}
    for source in sorted((root / "programs").glob("*.asm")):
        c = certificate(source)
        certificates[source.stem] = {"words": c["words"], "source": c["source_sha256"], "image": c["hex_sha256"],
                                     "certificate": sha(source.with_suffix(".cert.json"))}
    return certificates


def discrepancies(root, programs):
    page = (root / "README.md").read_text()
    rows = re.findall(r"^\| .*?\(programs/([\w-]+)\.asm\).*?\|\s*(\d+)\s*\|\s*$", page, re.M)
    problems = []
    if rows:
        counts = {name: int(count) for name, count in rows}
        for name in sorted(counts.keys() | programs.keys()):
            if counts.get(name) != programs.get(name, {}).get("words"):
                problems.append(f"README program table disagrees with {name}")
    if re.search(r"(?i)trial.{0,50}settings.{0,50}not on .?main", page) and (root / "src/config.json").exists():
        problems.append("Check the trial layout status against the committed layout inputs")
    return problems


def snapshot(root):
    head = git(root, "rev-parse", "HEAD").strip()
    proofs = env.load_yaml(root / "formal/manifest.yaml")["proofs"]
    programs = inventory(root)
    issues = discrepancies(root, programs)
    frozen = freeze.inventory(root, head)
    if frozen.get("drift"):
        issues.append("G2 inputs changed since freeze")
    files = ["README.md", "docs/info.md", "formal/manifest.yaml", "info.yaml", "src/config.json"]
    files += [str(p.relative_to(root)) for p in sorted((root / "docs/writeup").glob("*.md"))]
    files += sorted({"formal/" + entry["sby"] for entry in proofs})
    return {"revision": head, "freeze": frozen, "files": {f: sha(root / f) for f in files},
            "programs": programs, "issues": issues,
            "formal_tasks": [{k: p[k] for k in ("id", "claim", "depth", "sby", "task") if k in p} for p in proofs]}


def command(args):
    from factory.local_verify import inputs
    from factory.loop.checks import run_checks
    from factory.result import verdict
    from factory.cli import _claim
    out = env.STATE / "evidence"
    with _claim(out):
        before = inputs(env.REPO)
        data = snapshot(env.REPO)
        names = ["claims", "programs"]
        results = run_checks(names, env.REPO, out, env.policy(), None, fail_fast=False)
        data["checks"] = [r.to_dict() for r in results]
        data["inputs"] = before
        if before != inputs(env.REPO):
            raise env.ToolError("inputs changed while collecting evidence")
        data["ok"] = verdict(results, names) and not data["issues"]
        target = out / "index.json"
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        tmp.replace(target)
    print(f"{len(data['programs'])} programs, {len(data['formal_tasks'])} formal tasks declared. Index at {target}")
    for issue in data["issues"]:
        print(issue)
    for result in results:
        print(result.gate, result.status)
    return 0 if data["ok"] else 1
