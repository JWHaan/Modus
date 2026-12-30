"""The finish line: checks Han's five deliverables against evidence, not against claims."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from factory import ci_health, env
from factory.loop.project import Project
from factory.result import verdict


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


def _gh(root: Path, *args: str) -> object:
    proc = subprocess.run(["gh", "run", *args], cwd=root, capture_output=True, text=True, timeout=60)
    if proc.returncode:
        raise env.ToolError(f"cannot read CI results: {proc.stderr.strip()[:200]}")
    return json.loads(proc.stdout)


def _runs(root: Path, workflow: str) -> list[dict]:
    """The latest runs of a workflow on main, newest first. The file name is unique; a display name is not."""
    fields = "databaseId,headSha,status,conclusion,url"
    return _gh(root, "list", "-w", f"{workflow}.yaml", "-b", "main", "-L", "50", "--json", fields)


def _uncommitted(root: Path, *paths: str) -> bool:
    status = _git(root, "status", "--porcelain", "--", *paths)
    if status.returncode:
        raise env.ToolError(f"git status failed: {status.stderr.strip()[:200]}")
    return bool(status.stdout.strip())


BUILD_INPUTS = ("src", "info.yaml", ".github/workflows/gds.yaml", "librelane_plugin_modus_power",
                "factory/gates/gds_check.py", "factory/policy.yaml", "test/Makefile", "test/test.py")


def silicon(root: Path, goal: dict, evidence: list | None = None) -> list[str]:
    page = env.load_yaml(root / "info.yaml")
    info = page["project"]
    chip = env.policy()["chip"]
    if info["top_module"] == goal["placeholder_top"]:
        return ["src/ still holds the template placeholder, not a chip"]
    unmet = []
    if not (root / goal["top_file"]).is_file():
        unmet.append(f"{goal['top_file']} is missing")
    if info["tiles"] != chip["tiles"]:
        unmet.append(f"info.yaml asks for {info['tiles']} tiles, not {chip['tiles']}")
    names = [str(name) for name in (page.get("pinout") or {}).values() if name]
    if not names:
        unmet.append("the pinout in info.yaml names no pin")
    if old := [name for name in names if re.fullmatch(goal["template_pins"], name)]:
        unmet.append(f"the pinout in info.yaml still has names of the template: {', '.join(old)}")
    if _uncommitted(root, *BUILD_INPUTS):
        unmet.append("The layout or verification inputs have changes that are not committed, so no build has seen them")
    # A newer matching build in progress supersedes older results.
    run = next((r for r in _runs(root, "gds")
                if _git(root, "diff", "--quiet", r["headSha"], "HEAD", "--", *BUILD_INPUTS).returncode == 0), {})
    if run.get("status") != "completed":
        ci_health.capture(root, evidence, "gds", run)
        return [*unmet, "no finished chip build matches the current src/ and info.yaml"]
    rows = _gh(root, "view", str(run["databaseId"]), "--json", "jobs")["jobs"]
    by_name = {j["name"]: j for j in rows}
    jobs = {}
    for name in goal["ci_jobs"]:
        job = by_name.get(name, {})
        ci_health.capture(root, evidence, name, run, job)
        jobs[name] = job.get("conclusion") if job.get("status", "completed") == "completed" else "pending"
    return unmet + [f"CI job {j}: {jobs.get(j) or 'missing'}" for j in goal["ci_jobs"] if jobs.get(j) != "success"]


def assembler(root: Path, goal: dict) -> list[str]:
    if not (root / goal["crate"] / "Cargo.toml").is_file():
        return [f"{goal['crate']}/Cargo.toml does not exist"]
    return _gates(root, ["generated", "acceptance"], {"id": "W3", "tests": [goal["tests"]]})


def program_inventory(root: Path) -> dict:
    """File availability by owner. Presence is never evidence of a successful simulation."""
    owners = {}
    for path in sorted((root / "test" / "scenarios").glob("*.yaml")):
        scenario = env.load_yaml(path)
        owner = scenario.get("package", "unknown")
        if program := scenario.get("program"):
            names = owners.setdefault(owner, {})
            names[program] = "present" if (root / program).is_file() else "missing"
    return owners


def programs(root: Path, goal: dict) -> list[str]:
    """A tag counts only in a scenario that runs its program and has an exact check that shows what the tag says."""
    unmet = [f"{name} does not exist" for name in goal["files"] if not (root / name).is_file()]
    built = {Path(name).stem: str(Path(name).with_suffix(".hex")) for name in goal["files"]}
    # Match gate --design. A pending scenario must neither block simulation nor earn coverage.
    project = Project(root)
    landed = project.landed(project.commit("HEAD"))
    covered: set[str] = set()
    for path in sorted((root / "test" / "scenarios").glob("*.yaml")):
        scenario = env.load_yaml(path)
        if scenario.get("package") not in landed:
            continue
        tags = scenario.get("covers", [])
        if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
            raise env.ToolError(f"{path.name}: covers must be a list of tags")
        for tag in tags:
            family = tag.partition(".")[0]
            if family not in built:
                continue  # another program's tag
            exact = [check for check in scenario.get("checks", []) if _exact(check, family)]
            if scenario.get("program") != built[family]:
                unmet.append(f"{path.name} claims {tag} but does not run {built[family]}")
            elif not exact:
                unmet.append(f"{path.name} claims {tag} but has no {family} check with all exact times")
            elif tag in goal["covers"] and not any(tag in _shown(check, scenario.get("peers") or []) for check in exact):
                unmet.append(f"{path.name} claims {tag} but no check shows it; factory/CONTRACTS.md says what it takes")
            else:
                covered.add(tag)
    unmet += [f"no scenario covers {tag}" for tag in goal["covers"] if tag not in covered]
    return unmet or _gates(root, ["programs", "sim"], {"id": "design", "landed": sorted(landed)})


def _exact(check: dict, family: str) -> bool:
    """Whether a check is of this protocol and leaves no time of the design open."""
    config = check.get("config") or {}
    if check.get("protocol") != family:
        return False
    if family == "i2c":  # the other times are mandatory in `exact`
        config = config.get("exact") or {}
    needed = ["idle_cycles"]
    if family == "spi":
        needed += ["lead_cycles", "lag_cycles"] + ["first_data_cycles"] * (config.get("mode") in (0, 2))
    if config.get("tolerance_cycles"):
        return False
    return all(config.get(key) is not None for key in needed) and None not in config["idle_cycles"]


def _shown(check: dict, peers: list[dict]) -> set[str]:
    """The tags that an exact check stands for: it would fail on a chip that lacks the feature. See CONTRACTS.md."""
    family, pins, config, expect = (check[key] for key in ("protocol", "pins", "config", "expect"))
    if any(pin.startswith("ui_in") for role, pin in pins.items() if role != "miso"):
        return set()  # only the test bench drives an input pin

    def partners(kind: str, *roles: str) -> list[dict]:
        """The settings of the peers of this kind that are on these pins of the check."""
        return [p["config"] for p in peers if p["kind"] == kind and all(p["pins"][r] == pins.get(r) for r in roles)]

    if family == "uart":
        off = abs(env.policy()["chip"]["clock_hz"] / config["cycles_per_bit"] / 115_200 - 1)
        found = {
            "tx": True,
            "rx": any(_in_order(p["bytes"], expect["bytes"]) for p in partners("uart_sender")),
            "baud_115200": off <= 0.01,
            "baud_other": off > 0.05,
        }
    elif family == "spi":
        mosi, miso = ([word for frame in expect["frames"] for word in frame.get(role, [])] for role in ("mosi", "miso"))
        flat = (0, (1 << config.get("bits", 8)) - 1)  # without a change on the wire, the clock edge does not show
        found = {
            f"mode{config['mode']}": any(word not in flat for word in mosi),
            "full_duplex": bool(partners("spi_target", "cs", "sck", "miso"))
            and any(word not in flat and word in mosi[i + 1:] and word not in mosi[:i + 1] for i, word in enumerate(miso)),
        }
    else:
        transfers = expect["transactions"]
        goes_on = any(t["acks"][0] and len(t["acks"]) > 1 for t in transfers)
        held = max((p.get("stretch_cycles", 0) for p in partners("i2c_target", "scl", "sda")), default=0)
        found = {
            "start_stop": True,
            "ack": goes_on,
            "nack": any(not t["acks"][-1] and (t["rw"] == "write" or len(t["acks"]) == 1) for t in transfers),
            "clock_stretch": goes_on and held > config["exact"]["low_cycles"],
        }
    return {f"{family}.{name}" for name, shown in found.items() if shown}


def _in_order(some: list[int], all_: list[int]) -> bool:
    rest = iter(all_)
    return all(value in rest for value in some)


def ci(root: Path, goal: dict, evidence: list | None = None) -> list[str]:
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    unmet = ["there are changes that are not committed, so CI has not seen them"] if _uncommitted(root) else []
    for workflow in goal["workflows"]:
        run = next((r for r in _runs(root, workflow) if r["headSha"] == head), None)
        ci_health.capture(root, evidence, workflow, run or {})
        if run is None:
            unmet.append(f"{workflow} has not run on {head[:7]}")
        elif run["status"] != "completed" or run["conclusion"] != "success":
            unmet.append(f"{workflow} on {head[:7]}: {run['conclusion'] or run['status']}")
    return unmet


def readme(root: Path, goal: dict) -> list[str]:
    text = re.sub(r"^```.*?^```", "", (root / goal["file"]).read_text(), flags=re.M | re.S)  # a comment in code is no heading
    headings = {h.strip().casefold() for h in re.findall(r"^#+\s+(.*)$", text, re.M)}
    unmet = [f"no section called {h!r}" for h in goal["headings"] if h.casefold() not in headings]
    image = goal["layout_image"]
    if not (root / image).is_file() or f"]({image})" not in text:
        unmet.append(f"no layout preview at {image} shown in the README")
    for name, phrases in goal["outdated"].items():
        page = " ".join((root / name).read_text().split()).casefold()
        unmet += [f"{name} still describes the template: {p!r}" for p in phrases if p.casefold() in page]
    return unmet


def _gates(root: Path, names: list[str], package: dict | None) -> list[str]:
    """What the gates object to; all of them must run and pass."""
    from factory.gates import Context, run_gates

    out = env.STATE / "goals" / "-".join(names)
    results = run_gates(names, Context(root=root, out=out, policy=env.policy(), package=package))
    if verdict(results, names):
        return []
    return [f"{f.code}: {f.message}" for r in results for f in r.findings] or [f"gates did not pass: {', '.join(names)}"]


CHECKS = {"silicon": silicon, "assembler": assembler, "programs": programs, "ci": ci, "readme": readme}


def check(root: Path, evidence: list | None = None, *, health_only: bool = False) -> dict[str, list[str]]:
    """Unmet conditions per deliverable. A check that cannot run counts as unmet."""
    goals = env.load_yaml(env.REPO / "factory" / "goals.yaml")
    if set(goals) != set(CHECKS):
        raise env.ToolError("factory/goals.yaml and factory/goals.py list different deliverables")
    unmet = {}
    for name, goal in goals.items():
        try:
            if name in ("silicon", "ci") and evidence is not None:
                unmet[name] = CHECKS[name](root, goal, evidence)
            elif not health_only:
                unmet[name] = CHECKS[name](root, goal)
        except Exception as exc:  # a crash must not read as done
            unmet[name] = [f"could not check: {exc}"]
            if evidence is not None:
                evidence.append({"name": name, "state": "unavailable", "reason": str(exc)})
    return unmet


def main() -> int:
    goals = env.load_yaml(env.REPO / "factory" / "goals.yaml")
    unmet = check(env.REPO)
    for name, problems in unmet.items():
        print(f"{'done' if not problems else 'open'}  {goals[name]['title']}")
        for p in problems[:8]:
            print(f"        {p}")
        if len(problems) > 8:
            print(f"        and {len(problems) - 8} more")
    done = sum(not p for p in unmet.values())
    print(f"{done} of {len(unmet)} deliverables done")
    return 0 if done == len(unmet) else 1
