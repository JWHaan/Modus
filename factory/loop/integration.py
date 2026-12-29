"""Rehearse two accepted program branches without changing a ref or the working tree."""
from __future__ import annotations

from factory.env import ToolError
from factory.loop import board
from factory.loop.guard import check_commits
from factory.loop.project import Project
from factory.loop.workspace import git
from factory.result import GateResult, verdict


def prepare(project: Project, names: list[str]) -> tuple[dict, list[str], dict]:
    if len(set(names)) != 2 or len(names) != 2:
        raise ToolError("choose two distinct program packages")
    base = project.commit()
    snapshot = board.dashboard(project)
    records, _ = board.records(project.repo)
    heads, checks, tests, earlier = {}, [], [], []
    for name in names:
        package = project.package(name)
        item = snapshot["packages"][name]
        if item["state"] == board.NO_COMMIT:
            raise ToolError(f"{name} was accepted before runs stored their commit, so nothing shows that its branch is what was "
                            "reviewed; run the package again")
        if package.get("writes") != ["programs/**"] or item["state"] != "awaiting integration":
            raise ToolError(f"{name} needs an accepted program branch on current main")
        plan = project.plan(package, "builder", base)
        record = records[name]
        if record["run_id"] != item["run"]["run_id"] or record["role"] != "builder":
            raise ToolError(f"{name} run changed")
        results = [GateResult.from_dict(r) for r in record["gates"]]
        if not verdict(results, ["guard", *plan.gates, "review"]):
            raise ToolError(f"{name} has incomplete gate or review evidence")
        tip = project.commit("refs/heads/" + record["branch"])
        if tip != record["commit"]:
            raise ToolError(f"{name} branch changed after its review")
        if (name, tip, []) not in project.claims(tip) or not all(r.ok for r in check_commits(project.repo, base, tip)):
            raise ToolError(f"{name} branch fails ownership or signature checks")
        heads[name] = tip
        checks.extend(plan.gates)
        tests.extend(plan.tests)
        earlier.extend(plan.earlier_tests)
    tree = git(project.repo, "merge-tree", "--write-tree", *heads.values()).strip()
    package = {"id": "integration", "landed": sorted(project.landed(base).union(names)),
               "tests": list(dict.fromkeys(tests)), "earlier_tests": list(dict.fromkeys(earlier))}
    return {"base": base, "heads": heads, "tree": tree}, list(dict.fromkeys(checks)), package


def review_pair(project, evidence, names, root, out, reviewer):
    """Review the whole change after full combined checks, never on a preflight."""
    import json
    from factory.loop.review import MAX_DIFF_CHARS, build_prompt, judge
    from factory.loop.runner import Limits

    gates = [GateResult.from_dict(row) for row in json.loads((out / "checks/results.json").read_text())]
    if not verdict(gates, names) or not {"sim", "programs", "acceptance"} <= set(names):
        raise ToolError("combined gates incomplete")
    diff = git(project.repo, "diff", "--no-ext-diff", "--no-textconv", "--text", "--no-renames",
               evidence["base"], evidence["tree"])
    if len(diff) > MAX_DIFF_CHARS:
        raise ToolError("combined diff exceeds independent review limit")
    packages = [project.package(name) for name in evidence["heads"]]
    brief = {"id": "integration", "title": " + ".join(evidence["heads"]),
             "done_when": "\n".join(p["done_when"] for p in packages)}
    template = (project.repo / "factory/prompts/reviewer.md").read_text()
    rules = project.policy["loop"]
    limits = Limits(rules["attempt_timeout_s"], min(rules["attempt_budget_usd"], rules["run_budget_usd"]))
    review = reviewer.review(build_prompt(template, brief, "builder", diff, gates), root, limits)
    result = judge(review)
    (out / "review.json").write_text(json.dumps({"inputs": evidence, "result": result.to_dict(),
                                                "session": vars(review.session)}, indent=2))
    return result
