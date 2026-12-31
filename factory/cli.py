"""The ./modus command. Exit codes: 0 passed, 1 rejected, 2 could not check (or a person must decide)."""
from __future__ import annotations

import argparse
import fcntl
import json
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from factory import env
from factory.loop.checks import TESTS_RED, run_checks
from factory.result import FAIL, GateResult, verdict

PASSED, REJECTED, UNDECIDED = 0, 1, 2

# Gates that need more than the design itself, with the command that runs each.
_NOT_PER_DESIGN = {"mutation": "./modus mutate", "gds_check": "./modus gds-check FILE"}


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.command(args)
    except KeyboardInterrupt:
        print("modus: interrupted", file=sys.stderr)
    except Exception as exc:  # whatever breaks, nothing was approved
        print(f"modus: {type(exc).__name__}: {exc}", file=sys.stderr)
    return UNDECIDED


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="modus", description="Software factory for the protocol emulator chip.")
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    def add(name: str, function: Callable[[argparse.Namespace], int], text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text)
        sub.set_defaults(command=function)
        return sub

    add("status", _status, "show what waits for Han, every package, the human gates and the days left")
    add("goals", _goals, "check the five deliverables against evidence")
    sub = add("doctor", _doctor, "check tools, versions, login and signing key")
    sub.add_argument("--ci", action="store_true", help="only what a CI machine needs")
    sub = add("clean", _clean, "list, or with --yes delete, the files of finished runs that are on main; keeps every record")
    sub.add_argument("--yes", action="store_true", help="delete; without it, only list what would go, with sizes")
    add("ci-tests", _ci_tests, "run the factory's tests as the GitHub job does, in a clean clone of HEAD")
    for name, description in (("dashboard", "show local package activity and frozen inputs"),
                              ("health", "diagnose CI and layout checks"),
                              ("readiness", "check strict goals, CI evidence and release blockers")):
        sub = add(name, _report, description)
        sub.set_defaults(report=name)
        sub.add_argument("--json", action="store_true", help="emit structured evidence")
    from factory import campaigns, capabilities, evidence, local_verify, planner
    sub = add("improve", planner.command, "recommend work or dispatch one approved package")
    choice = sub.add_mutually_exclusive_group()
    choice.add_argument("--dispatch", metavar="PACKAGE")
    choice.add_argument("--allow", nargs="+", metavar="PACKAGE", help="dispatch the top eligible package on this list")
    sub.add_argument("--budget", type=_positive, help="maximum whole dollars for this run")
    sub.add_argument("--json", action="store_true")
    sub = add("capabilities", capabilities.command, "inspect certified resources and compare unmodified programs")
    sub.add_argument("names", nargs="*")
    sub.add_argument("--json", action="store_true")
    sub = add("campaign", campaigns.command, "run and record a replayable stress campaign")
    sub.add_argument("campaign", choices=campaigns.CHOICES)
    sub.add_argument("--seed", type=_positive)
    add("evidence", evidence.command, "index documentation, current certificates and formal task declarations")
    sub = add("verify", local_verify.command, "local repeat check with an isolated development cache")
    sub.add_argument("gate", choices=local_verify.GATES)
    sub.add_argument("--mode", choices=["refresh", "shadow", "reuse"], default="shadow")
    sub.add_argument("--seed", type=_positive)
    sub = add("integrate", _integrate, "rehearse two accepted program branches locally without landing")
    sub.add_argument("packages", nargs=2)
    mode = sub.add_mutually_exclusive_group()
    mode.add_argument("--review", action="store_true", help="request a paid independent review after all checks")
    mode.add_argument("--preflight", action="store_true", help="only rebuild programs and certificates")
    sub = add("resume", _run, "resume independent review using the original remaining budget")
    sub.add_argument("resume_id")
    sub = add("run", _run, "let an agent work on a package until the gates accept it")
    sub.add_argument("package")
    sub.add_argument("--role", choices=["builder", "verifier"], help="verifier writes the package's tests")
    sub.add_argument("--max-attempts", type=_positive)
    sub.add_argument("--push", action="store_true", help="push the accepted branch and open a pull request")
    sub.add_argument("--dry-run", action="store_true", help="show the prompt and workspace, spend nothing")
    sub = add("gate", _gate, "run gates on a directory")
    sub.add_argument("names", nargs="*", metavar="NAME")
    sub.add_argument("--root", type=Path, default=env.REPO)
    sub.add_argument("--package", help="the package whose tests the acceptance gate runs")
    sub.add_argument("--earlier", nargs="+", default=[], metavar="PATH", help="tests of landed packages, for the regression check")
    sub.add_argument("--landed", nargs="+", metavar="ID", help="run only scenarios of these packages and of --package; default: all")
    sub.add_argument("--design", action="store_true", help="every gate of the packages that have landed")
    part = sub.add_mutually_exclusive_group()
    part.add_argument("--only", metavar="NAME", help="with --design: this gate alone, if a landed package asks for it")
    part.add_argument("--without", metavar="NAME", help="with --design: every gate but this one, which then has to run elsewhere")
    sub.add_argument("--out", type=Path, default=env.STATE / "gate", help="where results and logs go")
    sub.add_argument("--seed", type=_positive, help="repeat the sim run that printed this seed")
    sub = add("gen", _gen, "write the encoding tables from spec/isa.yaml")
    sub.add_argument("--check", action="store_true", help="only report tables that are out of date")
    sub.add_argument("--root", type=Path, default=env.REPO)
    sub = add("calibrate", _calibrate, "prove that the gates catch every planted bug")
    sub.add_argument("names", nargs="*", metavar="NAME")
    sub = add("mutate", _mutate, "plant bugs in the design and require the tests to catch them")
    sub.add_argument("--seed", type=int, default=1)
    sub.add_argument("--design", action="store_true", help="succeed when no RTL has landed yet")
    sub.add_argument("--jobs", type=_positive, help="simulations at the same time; otherwise as many as the computer allows")
    part = sub.add_mutually_exclusive_group()
    part.add_argument("--part", type=_part, metavar="K/N", help="judge only every Nth scenario, from the Kth, and write part-K.json; no verdict")
    part.add_argument("--parts", type=Path, metavar="DIR", help="give the verdict from the part files of all N parts in this folder")
    sub = add("guard", _guard, "require a signed commit for every change outside the packages' own files")
    sub.add_argument("--base", required=True)
    sub.add_argument("--head", required=True)
    sub.add_argument("--linear", action="store_true", help="for a push: also refuse a head that does not contain the base")
    sub = add("gds-check", _gds_check, "judge a Tiny Tapeout stats/metrics.csv")
    sub.add_argument("path", type=Path)
    sub = add("packet", _packet, "print the last feedback packet of a run")
    sub.add_argument("run")
    return parser


def _positive(text: str) -> int:
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _part(text: str) -> tuple[int, int]:
    number, _, count = text.partition("/")
    if not (number.isdecimal() and count.isdecimal() and 1 <= int(number) <= int(count)):
        raise argparse.ArgumentTypeError("must look like 1/3")
    return int(number), int(count)


def _status(args: argparse.Namespace) -> int:
    from factory.loop.board import render
    from factory.loop.project import Project

    print(render(Project(env.REPO), datetime.now(timezone.utc)))
    return PASSED


def _clean(args: argparse.Namespace) -> int:
    from factory.loop.clean import clean

    print(clean(env.REPO, delete=args.yes))
    return PASSED


def _report(args: argparse.Namespace) -> int:
    from factory import goals
    from factory.loop import board
    from factory.loop.project import Project

    project = Project(env.REPO)
    data = board.dashboard(project)
    blockers = []
    if args.report != "dashboard":
        data["ci"] = []
        with _claim(env.STATE / "goals"):
            data["goals"] = goals.check(env.REPO, data["ci"], health_only=args.report == "health")
        blockers = [f"{name}: {p}" for name, issues in data["goals"].items() for p in issues]
        if args.report == "readiness":
            data["program_images"] = goals.program_inventory(env.REPO)
            if data["main"] != data["head"]:
                blockers.append("HEAD differs from main")
            if not data["freeze"].get("signed") or data["freeze"].get("drift"):
                blockers.append("G2 baseline missing, unsigned or changed")
            blockers.extend(f"{name} still open" for name, gate in project.human_gates.items() if gate.get("accepted") is not True)
            if data["protected_changes"]:
                blockers.append("protected changes pending")
        data["blockers"] = blockers
        if args.report == "health":
            target = env.STATE / "health.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            with _claim(target):
                draft = target.with_suffix(".tmp")
                draft.write_text(json.dumps({"revision": data["head"], "observed": datetime.now(timezone.utc).isoformat(),
                                             "blockers": blockers, "ci": data["ci"]}, indent=2))
                draft.replace(target)
    if args.json:
        print(json.dumps(data, indent=2, default=str))
    else:
        if args.report != "health":
            print(board.render(project, datetime.now(timezone.utc), data))
        for item in data.get("ci", []):
            print(item["name"], item["state"], (item.get("revision") or "")[:8], item.get("url") or "")
        for owner, images in data.get("program_images", {}).items():
            missing = [image for image, state in images.items() if state == "missing"]
            print(owner, "missing " + ", ".join(missing) if missing else "program images present")
        for message in blockers:
            print("open ", message)
        if args.report != "dashboard" and not blockers:
            print("All requested checks passed")
    return REJECTED if blockers else PASSED


def _goals(args: argparse.Namespace) -> int:
    from factory.goals import main as goals

    with _claim(env.STATE / "goals"):
        return goals()


def _ci_tests(args: argparse.Namespace) -> int:
    from factory.ci_tests import run

    return run(env.REPO)


def _doctor(args: argparse.Namespace) -> int:
    from factory.loop.doctor import loop_checks, tool_checks

    checks = tool_checks(env.policy()) + ([] if args.ci else loop_checks(env.REPO))
    for c in checks:
        print(f"{'ok  ' if c.ok else 'FAIL' if c.required else 'note'}  {c.name}: {c.detail}")
    return PASSED if all(c.ok for c in checks if c.required) else UNDECIDED


def _integrate(args: argparse.Namespace) -> int:
    import tempfile
    from factory.loop.integration import prepare
    from factory.loop.project import Project
    from factory.loop.workspace import export

    project = Project(env.REPO)
    evidence, names, package = prepare(project, args.packages)
    if args.preflight:
        names = ["programs"]
    folder = env.STATE / "integration" / evidence["tree"]
    folder.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(dir=folder))
    (out / "inputs.json").write_text(json.dumps({**evidence, "gates": names, "package": package}, indent=2))
    print("Combined tree", evidence["tree"], "checks", ", ".join(names), flush=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp) / "candidate"
        export(env.REPO, evidence["tree"], root)
        status = _judge(names, root, out / "checks", package, {})
        if not status and args.review:
            from factory.loop.integration import review_pair
            from factory.loop.providers import select
            if prepare(project, args.packages)[0] != evidence:
                raise env.ToolError("integration inputs changed before review")
            result = review_pair(project, evidence, names, root, out, select(project.policy["loop"], "reviewer"))
            _print_result(result)
            if not result.ok:
                return REJECTED
    if project.commit() != evidence["base"] or prepare(project, args.packages)[0] != evidence:
        raise env.ToolError("main or a candidate changed during integration")
    if not status:
        print("Preflight only. Simulation and regression pending." if args.preflight else "Combined checks passed.")
    print("No branches changed. Human approval required." if args.review and not status else
          "No branches changed. Independent integration review and human approval remain required.")
    return status


def _run(args: argparse.Namespace) -> int:
    from factory.loop import engine
    from factory.loop.doctor import missing_tools
    from factory.loop.providers import select

    rules = env.policy()["loop"]
    loop = engine.Engine(
        env.REPO,
        select(rules, "builder"),
        select(rules, "reviewer"),
        missing_tools=lambda: missing_tools(env.REPO, env.policy()),
    )
    if getattr(args, "budget", None):
        if args.budget > rules["run_budget_usd"] or args.budget <= 0:
            raise env.ToolError("budget outside policy")
        loop.project.policy["loop"]["run_budget_usd"] = args.budget
        rules["run_budget_usd"] = args.budget
    if hasattr(args, "resume_id"):
        outcome = loop.resume(args.resume_id)
        print(f"{outcome.status}: {outcome.reason}")
        if outcome.branch:
            print(f"branch: {outcome.branch}")
        return {engine.ACCEPTED: PASSED, engine.REJECTED: REJECTED}.get(outcome.status, UNDECIDED)
    if args.dry_run:
        return _dry_run(loop, args)
    print(f"Running {args.package}: at most ${rules['run_budget_usd']}, records in .factory/runs/", flush=True)
    outcome = loop.run(args.package, args.role, args.max_attempts)
    print(f"{outcome.status}: {outcome.reason}")
    if outcome.run_dir:
        print(f"record: {outcome.run_dir}")
    if outcome.branch:
        print(f"branch: {outcome.branch}\nreview: git show {outcome.branch}")
        if outcome.status == engine.NEEDS_HUMAN:
            print(f"to accept it, sign it yourself: {engine.sign_command(outcome.branch)}")
        if args.push and outcome.status != engine.BLOCKED:
            title = f"{args.package}: {loop.project.package(args.package)['title']}"
            print(engine.push(env.REPO, outcome.branch, title, _pull_request_text(outcome)))
    return {engine.ACCEPTED: PASSED, engine.REJECTED: REJECTED}.get(outcome.status, UNDECIDED)


def _pull_request_text(outcome) -> str:
    message = (outcome.run_dir / "commit-message.txt").read_text().split("\n\n", 1)[1]
    return f"{message}\nStatus: {outcome.status}. {outcome.reason}.\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)\n"


def _dry_run(loop, args: argparse.Namespace) -> int:
    package = loop.project.package(args.package)
    base = loop.project.commit()
    plan = loop.project.plan(package, args.role, base)
    problems = loop.problems(package, plan, base)
    run_dir, workspace, prompt = loop.prepare(package, plan, base)
    print(prompt)
    print(f"workspace: {workspace.root}\nhidden files: {len(workspace.hidden)}\ngates: {', '.join(plan.gates)}\nspent: nothing")
    for problem in problems:
        print(f"a real run would stop: {problem}")
    return UNDECIDED if problems else PASSED


def _gate(args: argparse.Namespace) -> int:
    from factory.gates import REGISTRY
    from factory.loop.project import Project

    project = Project(env.REPO)
    package = project.package(args.package) if args.package else None
    names = args.names or (package or {}).get("gates", [])
    left_out = args.only or args.without
    if left_out and (not args.design or left_out not in REGISTRY):
        raise ValueError("--only and --without belong to --design and take the name of one gate")
    if args.design:
        if names:
            raise ValueError("--design chooses the gates itself; leave out names and --package")
        if command := _NOT_PER_DESIGN.get(args.only):
            raise ValueError(f"--design leaves out the gate {args.only}, so nothing would be tested; run {command} instead")
        names, package = _design_gates(project)
        if unknown := project.unlanded_source(project.commit("HEAD")):
            print(f"No landed package accounts for {', '.join(unknown[:8])}, so nothing has judged this design.")
            return REJECTED
        if not names:
            print("No package with gates has landed, so there is no design to judge yet.")
            return PASSED
        if args.only and args.only not in names:
            print(f"No landed package asks for the gate {args.only}, so it has nothing to judge yet.")
            return PASSED
        if args.without in names:
            print(f"NOT RUN HERE: {args.without}")
        names = [n for n in names if n != args.without and args.only in (None, n)]
    if not names:
        raise ValueError("name at least one gate, or give --package or --design")
    if args.package:
        tests = project.own_tests(package) if TESTS_RED in names else package.get("tests", [])
        package = {**package, "tests": tests, "earlier_tests": args.earlier, "landed": args.landed}
    return _judge(names, args.root.resolve(), args.out.resolve(), package, {"seed": args.seed} if args.seed else {})


def _design_gates(project) -> tuple[list[str], dict]:
    """The gates of all landed packages, once each, with all their acceptance tests together."""
    from factory.gates import REGISTRY

    landed = project.landed(project.commit("HEAD"))
    packages = [p for n, p in project.packages.items() if n in landed and p.get("gates")]
    wanted = {g for p in packages for g in p["gates"]} - set(_NOT_PER_DESIGN)
    unknown = wanted - set(REGISTRY)
    if unknown:
        raise env.ToolError(f"unknown gates in packages.yaml: {', '.join(sorted(unknown))}")
    tests = list(dict.fromkeys(t for p in packages for t in p.get("tests", [])))
    return [g for g in REGISTRY if g in wanted], {"id": "design", "title": "All landed packages", "tests": tests, "landed": sorted(landed)}


def _mutate(args: argparse.Namespace) -> int:
    from factory.loop.project import Project

    project = Project(env.REPO)
    landed = project.landed(project.commit("HEAD"))
    packages = [p for n, p in project.packages.items() if n in landed and "mutation" in p.get("gates", [])]
    if args.design and not packages:
        print("No RTL package has landed, so there is nothing to mutate yet.")
        return PASSED
    tests = list(dict.fromkeys(t for p in packages for t in p.get("tests", [])))
    package = {"id": "design", "title": "All landed packages", "tests": tests, "landed": sorted(landed)}
    options = {"seed": args.seed, "strict": True} | ({"jobs": args.jobs} if args.jobs else {})
    if args.part:
        return _mutate_part(*args.part, package, options)
    if args.parts:
        if not args.parts.is_dir():
            raise env.ToolError(f"{args.parts} is not a directory, so no part of the mutation run is there")
        options["parts"] = str(args.parts.resolve())
    return _judge(["mutation"], env.REPO, env.STATE / "mutate", package, options)


def _mutate_part(number: int, count: int, package: dict, options: dict) -> int:
    """Success here means that the part is complete, not that the tests are good enough."""
    from factory.gates import Context, mutation

    out = env.STATE / "mutate"
    path = out / f"part-{number}.json"
    with _claim(out):
        out.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)  # a run that breaks off must not leave an old one
        part = mutation.run_part(Context(env.REPO, out, env.policy(), package, options), number, count)
        path.write_text(json.dumps(part, indent=2) + "\n")
    times = ", ".join(f"{k}={v}" for k, v in part["metrics"].items() if isinstance(v, (int, float, str)))
    print(f"Part {number} of {count} is complete: {len(part['scenarios'])} scenarios, {len(part['mutants'])} mutants, {times}")
    print(f"No verdict yet. That takes all {count} parts: ./modus mutate --design --seed {options['seed']} --parts DIR")
    print(f"result: {path}")
    return PASSED


def _gds_check(args: argparse.Namespace) -> int:
    return _judge(["gds_check"], env.REPO, env.STATE / "gds-check", None, {"metrics": str(args.path.resolve())})


def _judge(names: list[str], root: Path, out: Path, package: dict | None, options: dict) -> int:
    if not root.is_dir():
        raise env.ToolError(f"{root} is not a directory")
    with _claim(out):
        results = run_checks(names, root, out, env.policy(), package, options, fail_fast=False)
    for result in results:
        _print_result(result)
    print(f"results: {out / 'results.json'}")
    if verdict(results, names):
        return PASSED
    return REJECTED if any(r.status == FAIL for r in results) else UNDECIDED


def _gen(args: argparse.Namespace) -> int:
    from factory.generate import generate

    stale = generate(args.root, write=not args.check)
    for path in stale:
        print(f"{'out of date' if args.check else 'wrote'}: {path}")
    if not stale:
        print("All tables match spec/isa.yaml.")
    return REJECTED if args.check and stale else PASSED


@contextmanager
def _claim(out: Path) -> Iterator[None]:
    """Keep a second ./modus from writing results into the same directory at the same time."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with (out.parent / f".{out.name}.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise env.ToolError(f"another ./modus is writing to {out}; try again when it is done") from None
        yield


def _print_result(result: GateResult) -> None:
    metrics = ", ".join(f"{k}={v}" for k, v in result.metrics.items() if isinstance(v, (int, float, str)))
    print(f"{result.status.upper():5} {result.gate} ({result.duration_s:.1f} s) {metrics}".rstrip())
    for f in result.findings:
        where = f"{f.file}:{f.line} " if f.file and f.line else f"{f.file} " if f.file else ""
        cycle = f" at cycle {f.cycle}" if f.cycle is not None else ""
        print(f"  {f.code} {where}{f.message}{cycle}")
        if f.window:
            print("    " + f.window.rstrip().replace("\n", "\n    "))


def _calibrate(args: argparse.Namespace) -> int:
    from factory.calibrate import main as calibrate

    with _claim(env.STATE / "calibration"):
        return calibrate(args.names)


def _guard(args: argparse.Namespace) -> int:
    from factory.loop.guard import check_commits

    reports = check_commits(env.REPO, args.base, args.head, linear=args.linear)
    for r in reports:
        if r.protected:
            shown = ", ".join(r.protected[:8]) + (f" and {len(r.protected) - 8} more" if len(r.protected) > 8 else "")
            print(f"{'ok  ' if r.ok else 'FAIL'}  {r.commit[:12]} {r.subject}\n      {'signed' if r.signed else 'NOT signed by an allowed key'}, changes {shown}")
    rejected = [r for r in reports if not r.ok]
    print(f"{len(reports)} commits, {len(rejected)} rejected")
    return REJECTED if rejected else PASSED


def _packet(args: argparse.Namespace) -> int:
    runs = env.STATE / "runs"
    if args.run not in {p.name for p in runs.glob("*")}:
        raise env.ToolError(f"no run named {args.run} in {runs}")
    path = runs / args.run / "packet.json"
    if not path.is_file():
        raise env.ToolError(f"run {args.run} has no packet: no attempt was rejected")
    print(path.read_text(), end="")
    return PASSED
