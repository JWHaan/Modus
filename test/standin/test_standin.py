"""The scenarios of W13 tried on the stand-in: each can be passed, a dead chip passes none, and typical mistakes are noticed.

This tests the scenarios, the devices and the judges against each other. It says nothing about the chip or its programs.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from oracle.judge import SIGNALS, judge
from oracle.trace import PinTrace
from test.standin.standin import PROGRAMS, simulate
from test.surprise.w13_host import host_of

ROOT = Path(__file__).resolve().parents[2]
PATHS = {p.stem: p for folder in ("test/surprise/scenarios", "test/surprise/slow", "test/scenarios") for p in sorted((ROOT / folder).glob("w13_*.yaml"))}
SCENARIOS = {name: yaml.safe_load(path.read_text()) for name, path in PATHS.items()}

# mistake -> the scenarios that notice it; all others of this protocol still pass
ALL = "all"
BUGS = {
    "onewire": {
        "msb_first": {"rom", "fast_device", "slow_device", "wrong_crc", "temperature", "never_ready", "noise_in_slots", "beside_uart"},
        "short_reset": ALL,
        "looks_too_late": {"fast_device", "noise_in_slots"},
        "looks_too_early": {"slow_device"},
        "looks_for_presence_too_early": {"slow_device", "fast_device", "rom", "temperature", "wrong_crc", "never_ready", "noise_in_slots",
                                         "beside_uart"},
        "looks_for_presence_too_late": {"fast_device"},
        "takes_any_low_for_presence": {"noise_no_device"},
        "ignores_the_crc": {"wrong_crc"},
        "never_clears_the_crc": {"wrong_crc"},
        "does_not_poll": {"temperature", "never_ready", "beside_uart"},
    },
    "swd": {
        "swdio_late": ALL,
        "no_turnaround": ALL,
        "looks_too_early": {"late_target", "spikes"},
        "looks_too_late": {"early_target"},
        "msb_first": {"dpidr", "from_jtag", "registers", "early_target", "late_target", "wait_and_fault", "wrong_parity", "wrong_request", "spikes", "beside_uart"},
        "ignores_the_parity": {"wrong_parity"},
        "odd_parity": {"registers", "wait_and_fault"},
        "data_after_wait": {"wait_and_fault"},
        "gives_up_early": {"no_target", "wrong_request"},
    },
    "dali": {
        "lsb_first": ALL,
        "levels_exchanged": ALL,
        "one_cycle_late": ALL,
        "narrow_limits": {"slow_gear", "uneven_gear"},
        "gives_up_early": {"queries", "slow_gear", "uneven_gear", "damaged", "pulses", "beside_uart"},
        "sends_too_early": {"queries", "slow_gear", "uneven_gear", "no_answer", "damaged", "beside_uart"},
        "a_pulse_moves_the_window": {"pulses"},
        "takes_a_pulse": {"pulses"},
        "no_upper_limit": {"damaged"},
        "ignores_the_code": {"damaged"},
        "any_length": {"damaged"},
    },
    "nec": {
        "msb_first": {"frames", "held_key", "slow_long", "slow_short", "fast_long", "fast_short", "wrong_inverse", "broken", "wrong_lengths", "beside_uart"},
        "ignores_the_inverse": {"wrong_inverse"},
        "checks_the_address": {"frames"},
        "knows_no_repeat": {"held_key"},
        "narrow_limits": {"fast_short"},
        "splits_too_low": {"slow_short"},
        "splits_too_high": {"fast_long"},
        "takes_any_burst": {"noise_no_remote", "broken", "wrong_lengths"},
        "waits_for_ever": {"broken"},
        "takes_a_long_burst": {"wrong_lengths"},
        "takes_any_leader_space": {"wrong_lengths"},
        "takes_any_short_space": {"wrong_lengths"},
    },
    "nec_send": {
        "msb_first": {"frame_and_repeat", "patterns", "beside_uart"},
        "one_flash_less": ALL,
        "half_the_period": ALL,
        "counts_from_the_end": {"frame_and_repeat"},
    },
}


@pytest.fixture(scope="session")
def root(tmp_path_factory):
    """A folder with programs of the right size and shape, which do nothing: the stand-in ignores the words."""
    folder = tmp_path_factory.mktemp("root")
    (folder / "programs").mkdir()
    for name in [*PROGRAMS, "uart"]:
        words, base = (85, 0) if name == "uart" else (171, 85)
        (folder / f"programs/{name}.hex").write_text("6000\n" * words)
        patch = {"register": "A", "address": base, "value": 0x6000 // 200 * 200, "low": 1, "high": 32000, "least": 1}
        thread = {"thread": 2, "entry": base, "pins": [], "events": [], "patches": [patch]}
        (folder / f"programs/{name}.cert.json").write_text(json.dumps({"base": base, "words": words, "threads": [thread]}))
    return folder


def outcome(name, root, **options):
    scenario = SCENARIOS[name]
    return judge(scenario, simulate(scenario, host_of(scenario, root), **options))


@pytest.mark.parametrize("name", SCENARIOS)
def test_the_scenario_can_be_passed(name, root):
    found = outcome(name, root)
    assert not found, "\n".join(f"{f['code']} in {f['cycle']}: {f['message']}, expected {f['expected']}, got {f['actual']}\n{f['window']}" for f in found)


@pytest.mark.parametrize("name", SCENARIOS)
def test_a_dead_chip_passes_no_check_that_matters(name, root):
    scenario = SCENARIOS[name]
    found = outcome(name, root, alive=False)
    failed = {f["message"].split("]")[0][1:] for f in found}
    silent = {c["id"] for c in scenario["checks"]} - {"others", *(c["id"] for c in scenario["checks"] if c.get("config", {}).get("side") == "peer")}
    assert failed == silent


@pytest.mark.parametrize("protocol, bug", [(p, b) for p, bugs in BUGS.items() for b in bugs])
def test_a_mistake_is_noticed(protocol, bug, root):
    names = [n for n, s in SCENARIOS.items() if Path(s["program"]).stem == protocol and s["max_cycles"] < 1_000_000]  # the long one at real speed would take too long here
    noticed = {n.removeprefix(f"w13_{protocol}_") for n in names if outcome(n, root, bug=bug)}
    want = BUGS[protocol][bug]
    assert noticed == ({n.removeprefix(f"w13_{protocol}_") for n in names} if want == ALL else want)


# One scenario of each protocol through the real bench, the real peers and a dump
DRIVER = """
import json, sys
from cocotb_tools.runner import Icarus, Verilator
class IcarusVcd(Icarus):  # the stock runner passes -none, which switches the dump off
    def _test_command(self):
        return [[a for a in c if a != "-none"] for c in super()._test_command()]
c = json.loads(sys.argv[1])
verilator = c["simulator"] == "verilator"
runner = (Verilator if verilator else IcarusVcd)()
runner.build(sources=[c["bench"]], hdl_toplevel="tb", build_dir=c["dir"], waves=verilator, always=True, build_args=["--timing", "-Wno-fatal"] if verilator else [])
runner.test(hdl_toplevel="tb", hdl_toplevel_lang="verilog", test_module="test.standin.standin_bench", build_dir=c["dir"], test_dir=c["dir"], results_xml=c["dir"] + "/results.xml")
"""
IN_SIMULATOR = ["w13_onewire_noise_in_slots", "w13_onewire_beside_uart", "w13_swd_wait_and_fault", "w13_swd_beside_uart", "w13_dali_damaged", "w13_dali_beside_uart", "w13_nec_broken", "w13_nec_beside_uart",
                "w13_nec_send_beside_uart"]


@pytest.mark.parametrize("simulator", ["icarus", "verilator"])
@pytest.mark.parametrize("name", IN_SIMULATOR)
def test_the_same_in_a_simulator(name, simulator, root, tmp_path):
    tools = ROOT / ".tools"
    env = {k: os.environ[k] for k in ("HOME", "TMPDIR", "LANG") if k in os.environ}
    path = [tools / "shims", Path(sys.executable).parent, tools / "oss-cad-suite" / "bin", "/usr/bin", "/bin"]
    env |= {"PATH": ":".join(map(str, path)), "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1", "MODUS_ROOT": str(root), "MODUS_CLOCK_HZ": "60000000",
            "MODUS_SCENARIO": str(PATHS[name])}
    config = {"simulator": simulator, "bench": str(ROOT / "oracle/tests/peer_bench.v"), "dir": str(tmp_path)}
    done = subprocess.run([sys.executable, "-c", DRIVER, json.dumps(config)], cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=500)
    results = tmp_path / "results.xml"
    assert done.returncode == 0 and results.is_file() and "<failure" not in results.read_text() and "<error" not in results.read_text(), done.stdout[-4000:]
    trace = PinTrace.from_vcd(tmp_path / "dump.vcd", signals=SIGNALS)
    assert judge(SCENARIOS[name], trace) == []
    # The two ways to run a scenario give the same edges, so what the other tests show in Python holds here too.
    scenario = SCENARIOS[name]
    plain = simulate(scenario, host_of(scenario, root))
    first = [t.levels("rst_n").index("1") for t in (trace, plain)]
    for pin in [f"{v}[{k}]" for v in ("ui_in", "uo_out", "uio") for k in range(8)]:
        edges = [[(e.cycle - at, e.new) for e in t.edges(pin) if 0 < e.cycle - at < scenario["max_cycles"] - 1] for t, at in zip((trace, plain), first)]
        assert edges[0] == edges[1], pin
