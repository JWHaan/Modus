"""Rank eligible packages. Dispatch at most one explicitly named package per request."""
import json
import math
import tempfile
from datetime import datetime, timezone

from factory import env
from factory.loop import board
from factory.loop.project import Project


def priorities(snapshot, now, blocked_goals=()):
    gates = snapshot["human_gates"]
    # These gates stop spending, so an unclear value such as a quoted yes stops it too. Elsewhere only true accepts a gate.
    frozen = any(gates.get(name, {}).get("accepted") for name in ("G3", "G4"))
    closed = now >= board.DEADLINE or frozen
    tasks = []
    for name, item in snapshot["packages"].items():
        state = item["state"]
        if state == "landed":
            continue
        role = "verifier" if state.startswith("needs tests") else None
        ready = state == "ready" or role is not None
        reasons = [state]
        if name == "W19":
            rank = 0
            reasons.append("known NEC frame loss under long host reads")
        elif name == "W15":
            rank = 1
            reasons.append("competition write-up and supporting evidence")
        elif name == "W14":
            rank = 4
            reasons.append("optional USB demonstration")
            if blocked_goals or (board.DEADLINE - now).days < 7:
                reasons.append("release work takes precedence")
                ready = False
        else:
            rank = 2
        if closed or snapshot["protected_changes"] or snapshot["main"] != snapshot["head"] or snapshot["warnings"]:
            ready = False
            reasons.append("freeze, deadline, workspace or record requires attention")
        if snapshot["freeze"].get("active") and (not snapshot["freeze"].get("signed") or snapshot["freeze"].get("drift")):
            reasons.append("G2 evidence needs review")
            ready = False
        run = item["run"]
        # A run that needs a person says so in the state until its work lands. After that its record decides nothing.
        if run.get("status") in ("running", "accepted"):
            ready = False
        tasks.append({"package": name, "priority": rank, "dispatchable": ready, "role": role,
                      "last_cost_usd": run.get("cost_usd"), "reasons": reasons})
    return sorted(tasks, key=lambda row: (row["priority"], row["last_cost_usd"] or 0, row["package"]))


def command(args):
    from factory.cli import _claim, _run
    from factory.campaigns import CHOICES
    from factory.local_verify import inputs
    allowed = args.allow or ([args.dispatch] if args.dispatch else [])
    if allowed and args.json:
        raise env.ToolError("--json is for recommendations without dispatch")
    if args.budget and not allowed:
        raise env.ToolError("a budget needs --allow or --dispatch")
    project = Project(env.REPO)
    folder = env.STATE / "decisions"
    folder.mkdir(parents=True, exist_ok=True)
    with _claim(folder):
        snapshot = board.dashboard(project)
        now = datetime.now(timezone.utc)
        issues = []
        health = env.STATE / "health.json"
        if health.exists():
            last = json.loads(health.read_text())
            if last["revision"] == snapshot["head"] and 0 <= (now - datetime.fromisoformat(last["observed"])).total_seconds() < 3600:
                issues.extend(last["blockers"])
            else:
                issues.append("refresh stale CI evidence with ./modus health")
        else:
            issues.append("run ./modus health to diagnose CI")
        for name, gate in project.human_gates.items():
            if gate.get("accepted") is not True:
                issues.append(f"{name} decision due {gate['due']}")
        fingerprint = inputs(env.REPO)
        evidence = env.STATE / "evidence/index.json"
        if evidence.exists():
            index = json.loads(evidence.read_text())
            if index.get("revision") != snapshot["head"] or index.get("inputs") != fingerprint or not index.get("ok"):
                issues.append("refresh evidence index")
        else:
            issues.append("collect evidence index")
        for campaign in CHOICES:
            path = env.STATE / "campaigns" / campaign
            reports = list(path.glob("*/report.json"))
            if reports:
                report = json.loads(max(reports, key=lambda p: p.stat().st_mtime_ns).read_text())
                if report.get("inputs") != fingerprint:
                    issues.append(f"refresh {path.name} campaign for these inputs")
                elif report.get("outcome") != "passed":
                    issues.append(f"inspect {path.name} campaign")
            else:
                issues.append(f"no recorded {campaign} campaign")
        if snapshot["protected_changes"]:
            issues.append("protected changes require signed review")
        tasks = priorities(snapshot, now, [i for i in issues if not i.startswith(("G3 decision", "G4 decision"))])
        chosen = next((t for t in tasks if t["package"] in allowed and t["dispatchable"]), None)
        args.dispatch = chosen["package"] if chosen else None
        decision = {"at": now.isoformat(), "base": snapshot["main"], "attention": issues, "tasks": tasks,
                    "allowed": allowed, "selected": args.dispatch, "budget_usd": args.budget}
        with tempfile.NamedTemporaryFile("w", dir=folder, suffix=".json", delete=False) as log:
            json.dump(decision, log, indent=2)
        if args.json:
            print(json.dumps(decision, indent=2))
        else:
            for issue in issues:
                print("Check", issue)
            for task in tasks:
                print(task["package"], "eligible" if task["dispatchable"] else "hold", " • ".join(task["reasons"]))
        if not allowed:
            return 0
        if not chosen or not chosen["dispatchable"]:
            raise env.ToolError("requested package unavailable for dispatch")
        if args.budget is None or not 0 < args.budget <= project.policy["loop"]["run_budget_usd"] or not math.isfinite(args.budget):
            raise env.ToolError("dispatch requires an explicit positive budget within policy")
        if any(r.get("package") == args.dispatch and r.get("status") == "running"
               for r in (board._read(path) or {} for path in (env.STATE / "runs").glob("*/run.json"))):
            raise env.ToolError("package already running")
        if project.commit() != snapshot["main"]:
            raise env.ToolError("main changed during selection")
        args.package, args.role = args.dispatch, chosen["role"]
        args.push, args.dry_run, args.max_attempts = False, False, None
        return _run(args)
