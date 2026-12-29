"""Repeatable local stress campaigns, including tests owned by packages that have not landed."""
import json
import secrets
import tempfile
from pathlib import Path

from factory import capabilities, env
from factory.loop.checks import run_checks
from factory.loop.workspace import git
from factory.result import verdict

SCENARIOS = {
    "isolation": ["w12_uart_while_spi_hangs", "w12_uart_while_i2c_hangs"],
    "host": ["w7_all_threads", "w7_waits", "w7_load_beside_running"],
    "nec": ["w19_nec_long_read"],
    "concurrency": ["w12_uart_115200", "w13_onewire_beside_uart"],
}
TESTS = {"random": ["test/random"], "timing": ["test/timing/test_one_cycle.py", "test/timing/test_refusals.py"],
         "reset": ["test/top", "test/core"]}
CHOICES = (*SCENARIOS, *TESTS, "calibration", "mutation")


def command(args):
    from factory.cli import _design_gates
    from factory.loop.project import Project
    from factory.local_verify import inputs
    name = args.campaign
    root = env.REPO
    folder = env.STATE / "campaigns" / name
    folder.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(dir=folder))
    seed = args.seed or secrets.randbelow(2**31 - 1) + 1
    if seed >= 2**31:
        raise env.ToolError("seed must fit in 31 bits")
    report = {"campaign": name, "seed": seed, "revision": git(root, "rev-parse", "HEAD").strip(),
              "inputs": inputs(root), "replay": f"./modus campaign {name} --seed {seed}", "outcome": "incomplete"}
    print(report["replay"], out, flush=True)
    path = out / "report.json"
    path.write_text(json.dumps(report, indent=2))
    if name == "calibration":
        from factory import calibrate
        rows = calibrate.run_calibration(out / "cases", ["good_two_wire", "one_cycle_late"])
        report["cases"] = rows
        ok = {r["name"] for r in rows} == {"good_two_wire", "one_cycle_late"} and all(r["ok"] for r in rows)
    else:
        options = {"seed": seed}
        package = {"id": "campaign"}
        if name in SCENARIOS:
            gate = "sim"
            options["scenarios"] = [f"test/scenarios/{s}.yaml" for s in SCENARIOS[name]]
            if name == "concurrency":
                options.update(scenarios=capabilities.control(root, out), simulators=["icarus"])
        elif name in TESTS:
            gate = "acceptance"
            package["tests"] = TESTS[name]
        else:
            gate = "mutation"
            _, package = _design_gates(Project(root))
        report.update(options=options, package=package)
        results = run_checks([gate], root, out / "checks", env.policy(), package, options)
        report["results"] = [r.to_dict() for r in results]
        ok = verdict(results, [gate])
        if ok and name == "concurrency":
            report["matched_edges"] = capabilities.compare(out / "checks/sim/icarus")
            print("Matched edges", report["matched_edges"])
        for result in results:
            for finding in result.findings[:5]:
                print(finding.code, finding.scenario or "", finding.message[:300])
    report["outcome"] = "passed" if ok else "blocked"
    if inputs(root) != report["inputs"]:
        report["outcome"] = "inputs changed"
    path.write_text(json.dumps(report, indent=2, default=str))
    print(name, report["outcome"], path)
    return 0 if report["outcome"] == "passed" else 1
