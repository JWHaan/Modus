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
from test.standin.standin import PROGRAMS, SLOW, simulate
from test.surprise.w13_host import host_of

ROOT = Path(__file__).resolve().parents[2]
PATHS = {p.stem: p for folder in ("test/surprise/scenarios", "test/surprise/slow", "test/scenarios") for p in sorted((ROOT / folder).glob("w13_*.yaml"))}
SCENARIOS = {name: yaml.safe_load(path.read_text()) for name, path in PATHS.items()}

# mistake -> the scenarios that notice it; all others of this protocol still pass
ALL = "all"
NONE: set = set()  # a finding: no scenario notices this mistake (README.md)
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
    "mdio": {
        "lsb_first": {"beside_uart", "clock_stops", "nobody_there", "other_phys", "registers", "short_high", "short_low", "wrong_frames", "address_0"},
        "looks_too_late": ALL,
        "looks_at_the_falling_edge": {"address_31", "beside_uart", "clock_stops", "glitches", "registers", "short_high", "short_low", "wrong_frames", "address_0"},
        "drives_too_late": ALL,
        "takes_31_ones": {"wrong_frames"},
        "ignores_the_start": {"wrong_frames"},
        "ignores_the_opcode": {"wrong_frames"},
        "compares_four_bits": {"other_phys", "address_0"},
        "answers_any_address": {"address_31", "beside_uart", "nobody_there", "other_phys", "address_0"},
        "reports_other_phys": {"address_31", "beside_uart", "nobody_there", "other_phys", "address_0"},
        "takes_a_value_for_others": {"beside_uart", "other_phys", "address_0"},
        "answers_without_a_value": {"nobody_there"},
        "drives_the_first_turnaround_bit": ALL,
        "no_turnaround_zero": ALL,
        "releases_late": ALL,
        "releases_for_a_one": ALL,
        "gives_up_when_the_clock_stops": {"clock_stops"},
        "loses_a_clock_after_its_frame": {"address_31", "beside_uart", "clock_stops", "glitches", "registers", "short_high", "short_low"},
    },
    "mil1553": {
        "lsb_first": {"beside_uart", "broken_words", "busy_link", "fast_controller", "gap_after_silence", "gap_after_void", "glitches", "normal", "others_and_broadcast", "parity", "slow_controller", "word_count", "address_26", "gap_inside"},
        "looks_too_early": {"fast_controller", "slow_controller"},
        "looks_too_late": {"fast_controller", "slow_controller"},
        "one_look_for_each_bit": {"broken_words", "gap_inside"},
        "ignores_the_parity": {"busy_link", "gap_after_void", "others_and_broadcast", "parity"},
        "does_not_measure_the_sync": {"glitches"},
        # Known gaps, no scenario notices them. needs_no_quiet_bus: without the wait the stand-in still looks for RXP = 1 and then its fall. In a data sync RXP is the
        # second half, so the fall is the end of the sync and not its middle: the word is read 1.5 to 2 bit times late, and none in any scenario is valid from there.
        # takes_a_data_sync_for_a_command is the harmful form of the mistake and is noticed. one_time_base_for_a_message: legal here (mil1553.md).
        "needs_no_quiet_bus": NONE,
        "takes_a_data_sync_for_a_command": {"broken_words", "fast_controller", "gap_after_silence", "others_and_broadcast"},
        "one_time_base_for_a_message": NONE,
        "compares_four_bits": {"others_and_broadcast", "address_26"},
        "knows_no_broadcast": {"beside_uart", "busy_link", "fast_controller", "gap_after_silence", "gap_after_void", "others_and_broadcast", "address_26"},
        "waits_for_ever_for_a_word": {"word_count"},
        "answers_before_the_message_ends": {"gap_after_void", "word_count"},
        "answers_a_bad_message": {"broken_words", "busy_link", "gap_after_void", "parity", "word_count", "gap_inside"},
        "answers_a_broadcast": {"beside_uart", "busy_link", "fast_controller", "gap_after_silence", "others_and_broadcast", "address_26"},
        "keeps_the_error_bit": {"broken_words", "busy_link", "gap_after_void", "parity", "word_count", "gap_inside"},
        "answers_too_early": {"beside_uart", "broken_words", "busy_link", "fast_controller", "gap_after_silence", "gap_after_void", "glitches", "normal", "others_and_broadcast", "parity", "slow_controller", "word_count", "address_26", "gap_inside"},
        "answers_too_late": {"beside_uart", "broken_words", "busy_link", "fast_controller", "gap_after_silence", "gap_after_void", "glitches", "normal", "others_and_broadcast", "parity", "slow_controller", "word_count", "address_26", "gap_inside"},
        "sends_even_parity": {"beside_uart", "broken_words", "busy_link", "fast_controller", "gap_after_silence", "gap_after_void", "glitches", "normal", "others_and_broadcast", "parity", "slow_controller", "word_count", "address_26", "gap_inside"},
        "command_sync_for_data": {"beside_uart", "busy_link", "fast_controller", "gap_after_silence", "gap_after_void", "glitches", "normal", "parity", "slow_controller", "address_26", "gap_inside"},
        "deaf_after_a_broadcast": {"busy_link", "gap_after_silence", "gap_after_void"},
        "deaf_after_a_void_message": {"busy_link", "gap_after_void"},
        "deaf_after_another_terminal": {"fast_controller", "gap_after_silence"},
        "takes_constants_from_the_host_link": {"busy_link", "gap_after_silence", "gap_after_void"},
        "one_look_at_75": {"glitches"},
        "allows_a_gap_between_words": {"gap_inside"},
        "knows_only_terminal_5": {"address_26"},
    },
    "can_send": {
        "lsb_first": ALL,
        "looks_too_early": {"extremes"},
        "looks_too_late": {"extremes"},
        "starts_too_soon": {"after_unacked", "waits"},
        "takes_11_recessive_bits_for_the_end_of_a_frame": {"after_unacked"},
        "resynchronises_while_sending": {"extremes"},
        "no_stuff_bit_after_the_crc": {"waits"},
        "a_stuff_bit_does_not_count": ALL,
        "crc_without_the_data": ALL,
        "odd_byte_from_the_low_half": ALL,
        "goes_on_after_lost_arbitration": {"lost"},
        "stops_one_bit_late": {"lost"},
        "leaves_the_words_in_tx": {"lost"},
        "drives_the_ack_slot": ALL,
        "takes_every_frame_as_acknowledged": {"no_ack"},
        "sends_again_without_an_ack": {"no_ack"},
    },
    "can_receive": {
        "lsb_first": ALL,
        "looks_too_early": {"fast_sender", "glitch", "slow_sender"},
        "looks_too_late": {"fast_sender"},
        "takes_a_pulse": {"glitch"},
        "no_resynchronisation": {"fast_sender", "slow_sender", "smallest_gaps"},
        "ignores_a_stuff_error": {"busy_link", "errors", "stuff_after_a_word", "smallest_gaps"},
        "no_stuff_bit_after_the_crc": {"fast_sender", "slow_sender"},
        "odd_byte_in_the_high_half": {"busy_link", "errors", "frames", "glitch", "stuff_after_a_word", "smallest_gaps"},
        "acks_a_wrong_crc": {"busy_link", "errors"},
        "never_acknowledges": ALL,
        "holds_the_ack_too_long": ALL,
        "counts_the_ack_from_the_start": {"fast_sender", "slow_sender", "smallest_gaps"},
        "listens_at_once_after_a_stuff_error": {"busy_link", "errors", "stuff_after_a_word", "smallest_gaps"},
        "not_ready_for_the_next_frame": {"frames", "smallest_gaps"},
        "reports_a_word_after_the_next_bit": {"stuff_after_a_word"},
        "takes_constants_from_the_host_link": {"busy_link", "smallest_gaps"},
        "waits_1317_for_an_idle_bus": {"smallest_gaps"},
    },
    "jtag": {
        "counts_to_255": {"long_scan", "registers"},
        "four_ones": ALL,
        "goes_on_without_a_word": ALL,
        "knows_only_data_registers": {"beside_uart", "chain", "early_device", "from_shift", "late_device", "lengths", "long_scan", "no_device", "registers"},
        "looks_at_the_falling_edge": {"spikes"},
        "looks_too_early": {"late_device", "spikes"},
        "looks_too_late": {"beside_uart", "chain", "early_device", "from_shift", "idcode", "late_device", "lengths", "long_scan", "registers", "spikes"},
        "loses_a_word": {"chain", "long_scan"},
        "moves_at_the_rising_edge": ALL,
        "msb_first": {"beside_uart", "chain", "early_device", "from_shift", "late_device", "lengths", "long_scan", "no_device", "registers"},
        "one_bit_more": ALL,
        "result_backwards": {"beside_uart", "chain", "early_device", "from_shift", "idcode", "late_device", "lengths", "long_scan", "registers", "spikes"},
        "result_in_the_high_bits": {"beside_uart", "chain", "early_device", "from_shift", "late_device", "lengths", "long_scan", "no_device", "registers"},
        "shifts_once_more": ALL,
        "takes_its_pins_one_by_one": ALL,
    },
    "ps2": {
        "acknowledges_a_low_stop_bit": {"receive_low_stop"},
        "acknowledges_too_long": {"beside_uart", "command", "real_time", "receive", "receive_late_data", "receive_low_stop", "receive_settling_data", "receive_stopped", "receive_wrong_parity"},
        "drives_a_one": ALL,
        "even_parity": {"beside_uart", "command", "inhibit_after", "inhibit_frame", "inhibit_idle", "real_time", "receive_low_stop", "receive_wrong_parity", "send"},
        "forgets_a_stopped_byte": {"command", "inhibit_frame"},
        "forty_microseconds_and_its_instructions": {"real_time"},
        "hides_a_low_stop_bit": {"receive_low_stop"},
        "ignores_the_host": {"command", "inhibit_frame", "receive_low_stop", "receive_stopped"},
        "ignores_the_host_in_added_clocks": {"receive_low_stop"},
        "looks_at_the_rising_edge": {"receive_settling_data"},
        "looks_too_early": {"beside_uart", "command", "real_time", "receive_late_data", "receive_low_stop", "receive_settling_data", "receive_stopped", "receive_wrong_parity"},
        "looks_too_late": {"beside_uart", "command", "real_time", "receive", "receive_late_data", "receive_low_stop", "receive_settling_data", "receive_stopped", "receive_wrong_parity"},
        "msb_first": {"beside_uart", "command", "inhibit_after", "inhibit_frame", "inhibit_idle", "real_time", "receive_low_stop", "receive_wrong_parity", "send"},
        "no_acknowledge": {"beside_uart", "command", "real_time", "receive", "receive_late_data", "receive_low_stop", "receive_settling_data", "receive_stopped", "receive_wrong_parity"},
        "refuses_wrong_parity": {"receive_wrong_parity"},
        "reports_a_stopped_byte": {"command", "inhibit_frame", "receive_stopped"},
        "sees_no_stop_while_idle": {"inhibit_idle", "real_time"},
        "sends_again_after_the_last_edge": {"inhibit_after"},
        "sends_before_a_request": {"command"},
        "sends_too_soon": {"beside_uart", "inhibit_after", "inhibit_frame", "inhibit_idle", "real_time", "send"},
        "ten_clocks_are_enough": {"inhibit_frame"},
    },
    "usb": {
        "check_bits_not_inverted": {"beside_uart", "data", "stuffing", "tokens", "two_waiting"},
        "check_bits_over_stuffed_bits": {"beside_uart", "stuffing", "tokens"},
        "check_bits_start_at_zero": {"beside_uart", "data", "stuffing", "tokens", "two_waiting"},
        "counts_ones_in_each_field": {"stuffing"},
        "levels_of_full_speed": ALL,
        "msb_first": {"beside_uart", "data", "stuffing", "tokens", "two_waiting"},
        "never_lets_go": ALL,
        "never_stuffs": {"beside_uart", "stuffing", "tokens"},
        "next_packet_too_soon": {"two_waiting"},
        "no_stuffed_bit_at_the_end": {"stuffing"},
        "odd_byte_from_the_high_half": {"data"},
        "one_line_late": ALL,
        "pid_without_inverse": ALL,
        "short_end": ALL,
        "stuffs_after_five": {"beside_uart", "data", "stuffing", "tokens"},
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


@pytest.mark.parametrize("name", [n for n, s in SCENARIOS.items() if s["package"] in ("W20", "W21")])
def test_a_slow_but_legal_program_passes(name, root):
    """The host reads and writes at fixed cycles. They must leave room for the longest times that the contract allows."""
    assert not outcome(name, root, bug=SLOW)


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
                "w13_nec_send_beside_uart", "w13_mdio_registers", "w13_mdio_beside_uart", "w13_mil1553_normal",
                "w13_mil1553_beside_uart", "w13_can_send_frames", "w13_can_receive_frames", "w13_can_receive_beside_uart",
                "w13_jtag_registers", "w13_jtag_beside_uart", "w13_ps2_command", "w13_ps2_beside_uart", "w13_usb_stuffing", "w13_usb_beside_uart"]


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
