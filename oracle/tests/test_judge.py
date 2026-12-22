import copy
import json
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
import yaml

from oracle.check import ConfigError
from oracle.judge import judge
from oracle.trace import PinTrace, TraceError
from oracle.wavegen import I2cTiming, i2c, uart, unsettled, write_vcd

REPO = Path(__file__).parents[2]
SCENARIO = {
    "name": "smoke",
    "checks": [
        {"id": "tx", "protocol": "uart", "pins": {"data": "uo_out[4]"}, "config": {"cycles_per_bit": 16},
         "expect": {"bytes": [0x55, 0xA5]}},
        {"id": "others", "protocol": "quiet", "pins": {"all": ["uo_out[0]", "uio[7]"]}},
    ],
}


def levels(defect=None):
    wave = uart("uo_out[4]", [0x55, 0xA5], cycles_per_bit=16, defect=defect)
    n = len(wave["rst_n"])
    return {**wave, "uo_out[0]": [0] * n, "uio[7]": [1] * n}


def changed(path, value):
    """The scenario with one entry replaced; path is like ("checks", 0, "id")."""
    s = copy.deepcopy(SCENARIO)
    at = s
    for key in path[:-1]:
        at = at[key]
    at[path[-1]] = value
    return s


def test_accepts():
    assert judge(SCENARIO, PinTrace.from_levels(levels())) == []


def test_findings_have_the_fields_of_the_contract():
    findings = judge(SCENARIO, PinTrace.from_levels(levels("missing_stop")))
    assert [f["code"] for f in findings] == ["UART_STOP_MISSING"]
    assert list(findings[0]) == ["code", "message", "file", "line", "cycle", "signal", "expected", "actual",
                                 "scenario", "window"]
    assert findings[0]["scenario"] == "smoke" and findings[0]["message"].startswith("[tx] ")


def test_quiet_pin_that_changes():
    wave = levels()
    wave["uo_out[0]"][40] = 1
    findings = judge(SCENARIO, PinTrace.from_levels(wave))
    assert [(f["code"], f["cycle"], f["signal"]) for f in findings] == [("QUIET_CHANGED", 40, "uo_out[0]")]


def quiet(wave, **check):
    s = {"name": "q", "checks": [{"id": "q", "protocol": "quiet", "pins": {"all": ["uo_out[0]", "uio[7]"]}, **check}]}
    return [(f["code"], f["cycle"], f["signal"]) for f in judge(s, PinTrace.from_levels(wave))]


def test_quiet_level():
    wave = levels()
    assert quiet(wave) == []
    assert quiet(wave, config={"level": 0}) == [("QUIET_LEVEL", 3, "uio[7]")]
    assert quiet(wave, config={"level": 1}) == [("QUIET_LEVEL", 3, "uo_out[0]")]
    wave["uio[7]"] = [0] * len(wave["rst_n"])
    assert quiet(wave, config={"level": 0}) == []
    wave["uio[7]"][50] = 1
    assert quiet(wave, config={"level": 0}) == [("QUIET_CHANGED", 50, "uio[7]")]


@pytest.mark.parametrize("defect, code", [
    (None, None), ("late", "PIN_NOT_SETTLED"), ("wiggles", "QUIET_CHANGED"), ("never", "PIN_NOT_SETTLED")])
def test_quiet_pin_that_settles(defect, code):
    wave = levels()
    wave["uio[7]"] = [0] * len(wave["rst_n"])
    wave = unsettled(wave, "uo_out[0]", 0, 6, defect)
    found = quiet(wave, config={"level": 0}, settle_cycles=6)
    assert [f[0] for f in found] == [code] * (code is not None)
    assert [f[0] for f in quiet(wave, config={"level": 0})] == ["QUIET_LEVEL"]


def test_covers_is_accepted_and_changes_nothing():
    for tags in ([], ["uart.tx", "uart.baud_other"]):
        assert judge({**SCENARIO, "covers": tags}, PinTrace.from_levels(levels())) == []
        assert judge({**SCENARIO, "covers": tags}, PinTrace.from_levels(levels("late_edge")))


def test_checks_begin_when_reset_ends():
    wave = levels()
    wave["uo_out[0]"][0:2] = ["x", 1]
    assert judge(SCENARIO, PinTrace.from_levels(wave)) == []
    wave["uo_out[0]"][3] = "x"
    assert [f["code"] for f in judge(SCENARIO, PinTrace.from_levels(wave))] == ["PIN_UNDEFINED"]
    wave["uo_out[0]"][3] = "z"
    assert [f["code"] for f in judge(SCENARIO, PinTrace.from_levels(wave))] == ["PIN_UNDEFINED"]


@pytest.mark.parametrize("reset", [
    "1", "x1", "0", "0z", "1110001", "0010001", "xx10001", "00010", "0001x", "0001z1"])
def test_reset_must_end_exactly_once(reset):
    """The last level lasts to the end. Whatever happens outside the one run after reset would not be judged."""
    wave = levels()
    n = len(wave["rst_n"])
    assert judge(SCENARIO, PinTrace.from_levels({**wave, "rst_n": ("x00" + "1" * n)[:n]})) == []
    with pytest.raises(ConfigError, match="rst_n"):
        judge(SCENARIO, PinTrace.from_levels({**wave, "rst_n": (reset + reset[-1] * n)[:n]}))


def test_the_trace_must_be_as_long_as_the_scenario_says():
    cycles = len(levels()["rst_n"]) - 3
    assert judge({**SCENARIO, "max_cycles": cycles}, PinTrace.from_levels(levels())) == []
    with pytest.raises(TraceError, match="max_cycles"):
        judge({**SCENARIO, "max_cycles": cycles + 1}, PinTrace.from_levels(levels()))


def driven(enable):
    """The UART on a bidirectional pin. The design drives it in the cycles for which `enable` is 1."""
    wave = levels()
    n = len(wave["rst_n"])
    line = [level if oe else 1 for level, oe in zip(wave["uo_out[4]"], enable(wave["uo_out[4]"]))]
    return {**wave, "uio[2]": line, "uio_oe[2]": enable(wave["uo_out[4]"]), "peer_oe[2]": [0] * n}


@pytest.mark.parametrize("enable, settle, cycle", [
    (lambda line: [1] * len(line), None, None),
    (lambda line: [1 - level for level in line], None, 3),  # pulls low and lets go, like an open drain
    (lambda line: [1 - level for level in line], 1000, 39),  # the first 1 after the start bit
    (lambda line: [0] * len(line), 1000, 3),
    (lambda line: [0] * 8 + [1] * (len(line) - 8), None, 3),
    (lambda line: [0] * 8 + [1] * (len(line) - 8), 5, None),
    (lambda line: [0] * 9 + [1] * (len(line) - 9), 5, 3),
    (lambda line: [1] * (len(line) - 1) + [0], None, -1),
])
def test_an_output_must_not_rely_on_the_pull_up(enable, settle, cycle):
    wave = driven(enable)
    s = changed(("checks", 0, "pins"), {"data": "uio[2]"})
    s["checks"][0]["settle_cycles"] = settle
    want = [] if cycle is None else [("PIN_NOT_DRIVEN", cycle % len(wave["rst_n"]))]
    assert [(f["code"], f["cycle"]) for f in judge(s, PinTrace.from_levels(wave))] == want
    if want:  # a peer that drives the pin does not make it an output of the design
        assert judge(s, PinTrace.from_levels({**wave, "peer_oe[2]": [1] * len(wave["rst_n"])}))


def test_undefined_direction_of_a_pad_is_found():
    wave = levels()
    wave["uio_oe[7]"] = [0] * len(wave["rst_n"])
    wave["uio_oe[7]"][50] = "x"
    findings = judge(SCENARIO, PinTrace.from_levels(wave))
    assert [(f["code"], f["signal"]) for f in findings] == [("PIN_UNDEFINED", "uio_oe[7]")]


def test_without_reset_nothing_can_be_judged():
    wave = levels()
    with pytest.raises(ConfigError):
        judge(SCENARIO, PinTrace.from_levels({**wave, "rst_n": [0] * len(wave["rst_n"])}))
    del wave["rst_n"]
    with pytest.raises(TraceError):
        judge(SCENARIO, PinTrace.from_levels(wave))


def test_an_earlier_protocol_error_is_reported_before_an_undefined_level():
    wave = levels("late_edge")
    wave["uo_out[4]"][-5] = "x"
    assert [f["code"] for f in judge(SCENARIO, PinTrace.from_levels(wave))] == ["UART_BIT_TIMING", "PIN_UNDEFINED"]


BAD = [
    (("checks",), []), (("checks",), None), (("checks",), {}), (("chekcs",), []),
    (("checks", 0, "protocol"), "can"), (("checks", 0, "protocol"), None), (("checks", 0, "protocol"), ["uart"]),
    (("checks", 0, "expects"), {}), (("checks", 0, "id"), "others"), (("checks", 0, "id"), ""),
    (("checks", 0, "config"), None), (("checks", 0, "expect"), {}), (("checks", 0, "expect"), {"byte": [1]}),
    (("checks", 0, "pins"), {}), (("checks", 0, "pins"), {"data": "uo_out[4]", "clk": "uo_out[1]"}),
    (("checks", 0, "pins"), {"data": "uo_out[8]"}), (("checks", 0, "pins"), {"data": "uo_out"}),
    (("checks", 0, "pins"), {"data": "peer_out[1]"}), (("checks", 0, "pins"), {"data": None}),
    (("checks", 1, "pins"), {"all": []}), (("checks", 1, "pins"), {"all": "uo_out[0]"}),
    (("checks", 1, "pins"), {"all": ["uo_out[0]", "uo_out[0]"]}), (("checks", 1, "config"), {"strict": True}),
    (("checks", 1, "expect"), {"level": 0}), (("checks", 1, "config"), {"level": 2}),
    (("checks", 1, "config"), {"level": True}), (("checks", 1, "config"), {"level": None}),
    (("checks", 1, "settle_cycles"), 5), (("checks", 0, "settle_cycles"), -1), (("checks", 0, "settle_cycles"), 1.5),
    (("checks", 0, "settle_cycles"), True), (("covers",), "uart.tx"), (("covers",), None), (("covers",), [1]),
    (("covers",), [""]), (("covers",), {"uart.tx": 1}), (("clock_hz",), 0), (("clock_hz",), None),
    (("clock_hz",), "60MHz"), (("output_delay_ns",), -1), (("output_delay_ns",), None), (("output_delay_ns",), True),
    (("max_cycles",), 0), (("max_cycles",), None), (("max_cycles",), "9"), (("output_delay_ns",), float("nan")), (("output_delay_ns",), float("inf")),
]


@pytest.mark.parametrize("path, value", BAD)
def test_scenarios_that_make_no_sense_raise(path, value):
    with pytest.raises(ConfigError):
        judge(changed(path, value), PinTrace.from_levels(levels()))


def test_pin_that_was_not_recorded_raises():
    with pytest.raises(TraceError):
        judge(changed(("checks", 1, "pins"), {"all": ["uo_out[1]"]}), PinTrace.from_levels(levels()))


def cli(tmp_path, scenario, wave=None, dump=None, **options):
    (tmp_path / "s.yaml").write_text(scenario if isinstance(scenario, str) else yaml.safe_dump(scenario))
    if wave:
        write_vcd(tmp_path / "d.vcd", wave, **options)
    done = subprocess.run([sys.executable, "-m", "oracle", "judge", tmp_path / "s.yaml", dump or tmp_path / "d.vcd",
                           "--json", tmp_path / "o.json", "--junit", tmp_path / "o.xml"], cwd=REPO, timeout=60)
    return done.returncode, json.loads((tmp_path / "o.json").read_text()), ET.parse(tmp_path / "o.xml").getroot()


def test_cli_accepts(tmp_path):
    code, report, junit = cli(tmp_path, SCENARIO, levels())
    assert (code, report) == (0, {"verdict": "accepted", "error": None, "findings": []})
    assert (junit.get("tests"), junit.get("failures"), junit.get("errors")) == ("2", "0", "0")


def test_cli_rejects(tmp_path):
    code, report, junit = cli(tmp_path, SCENARIO, levels("late_edge"))
    assert code == 1 and report["verdict"] == "rejected"
    assert [f["code"] for f in report["findings"]] == ["UART_BIT_TIMING"]
    assert " ns" in report["findings"][0]["window"]
    assert junit.get("failures") == "1" and junit.find("testcase[@name='tx']/failure") is not None


def test_cli_rejects_a_glitch_inside_a_cycle(tmp_path):
    for pin in ("uo_out[4]", "uo_out[0]", "uio[7]"):
        code, report, _ = cli(tmp_path, SCENARIO, levels(), glitch=(pin, 100))
        assert code == 1
        assert [(f["code"], f["cycle"], f["signal"]) for f in report["findings"]] == [("PIN_GLITCH", 100, pin)]
    assert cli(tmp_path, SCENARIO, levels(), glitch=("uo_out[0]", 3))[0] == 1  # reset ends in cycle 3
    assert cli(tmp_path, SCENARIO, levels(), glitch=("uo_out[0]", 2))[0] == 0


def test_cli_output_delay(tmp_path):
    def run(delay_ns, **options):
        scenario = SCENARIO if delay_ns is None else {**SCENARIO, "output_delay_ns": delay_ns}
        code, report, _ = cli(tmp_path, scenario, levels(options.pop("defect", None)), timescale="100ps",
                              half_clock=50, **options)
        return code, sorted({f["code"] for f in report["findings"]})

    assert run(0.3) == run(None) == (0, [])
    assert run(None, output_delay=3) == run(0, output_delay=3) == (1, ["PIN_GLITCH"])
    assert run(0.3, output_delay=3) == run(5, output_delay=3) == (0, [])
    assert run(0.2, output_delay=3) == (1, ["PIN_GLITCH"])
    assert run(0.3, output_delay=3, defect="late_edge") == (1, ["UART_BIT_TIMING"])
    for pin in ("uo_out[4]", "uio[7]"):  # two changes in one cycle, both early enough
        assert run(5, output_delay=3, glitch=(pin, 100)) == run(5, glitch=(pin, 100)) == (1, ["PIN_GLITCH"])
    for too_long in (10, 1000):
        assert run(too_long, output_delay=3) == (2, ["ORACLE_ERROR"])


BUS = {"address": 0x50, "rw": "write", "data": [0x12], "acks": [True, True], "end": "stop"}


@pytest.mark.parametrize("half_ps, code", [
    (8333, 0), (8334, 0), (8341, 0), (8342, 2), (8326, 0), (8324, 2), (5000, 2), (10000, 2)])  # 8333.33 is exact
def test_cli_compares_the_clock(tmp_path, half_ps, code):
    timing = I2cTiming(low=300, high=300, hold_start=300, setup_start=300, setup_stop=300, bus_free=300, setup_data=150)
    bus = {"id": "bus", "protocol": "i2c", "pins": {"scl": "uio[2]", "sda": "uio[3]"},
           "config": {"clock_hz": 60_000_000, "speed": "standard"}, "expect": {"transactions": [BUS]}}
    options = dict(half_clock=half_ps, timescale="1ps")
    in_config = {"name": "t", "checks": [bus]}
    in_scenario = {**SCENARIO, "clock_hz": 60_000_000}
    for scenario, waves in ((in_config, i2c(2, 3, [BUS], timing)), (in_scenario, levels())):
        got, report, _ = cli(tmp_path, scenario, waves, **options)
        assert got == code and ("clock_hz" in (report["error"] or "")) == (code == 2)
    assert cli(tmp_path, SCENARIO, levels(), **options)[0] == 0  # no clock_hz, nothing to compare


def test_cli_needs_a_timescale_to_compare_times(tmp_path):
    write_vcd(tmp_path / "d.vcd", levels())
    text = (tmp_path / "d.vcd").read_text()
    (tmp_path / "d.vcd").write_text(text.replace("$timescale 1ns $end\n", ""))
    assert cli(tmp_path, SCENARIO)[0] == 0
    for extra in ({"clock_hz": 100_000_000}, {"output_delay_ns": 1}):
        code, report, _ = cli(tmp_path, {**SCENARIO, **extra})
        assert code == 2 and "timescale" in report["error"]


def test_cli_cannot_judge(tmp_path):
    accepted = {"verdict": "accepted", "error": None, "findings": []}
    (tmp_path / "empty.vcd").write_text("")
    cases = [
        (SCENARIO, tmp_path / "none.vcd"), (SCENARIO, tmp_path / "empty.vcd"), ("", None), ("[1, 2", None),
        ("- a", None), (changed(("checks", 0, "config"), {"cycles_per_bit": 16, "speed": 1}), None),
    ]
    write_vcd(tmp_path / "d.vcd", levels())
    for scenario, dump in cases:
        (tmp_path / "o.json").write_text(json.dumps(accepted))  # a stale report must not survive
        code, report, junit = cli(tmp_path, scenario, dump=dump)
        assert code == 2 and report["verdict"] == "error" and report["error"]
        assert [f["code"] for f in report["findings"]] == ["ORACLE_ERROR"]
        assert junit.get("errors") == "1"


def test_cli_needs_every_signal_of_the_test_bench(tmp_path):
    write_vcd(tmp_path / "d.vcd", levels())
    text = (tmp_path / "d.vcd").read_text()
    (tmp_path / "d.vcd").write_text(text.replace(" conflict [7:0]", " conflicts [7:0]"))
    code, report, _ = cli(tmp_path, SCENARIO)
    assert code == 2 and "conflict" in report["error"]


@pytest.mark.parametrize("text, key", [
    ("name: t\nchecks: [{wrong: 1}]\nchecks: [QUIET]\n", "checks"),
    ("name: t\nchecks: [QUIET, {id: u, protocol: uart, pins: {data: 'uo_out[4]'}, config: {cycles_per_bit: 16},"
     " expect: {bytes: [1], bytes: [0x55, 0xA5]}}]\n", "bytes"),
    ("name: t\nchecks:\n - <<: {id: q, id: r}\n   protocol: quiet\n   pins: {all: ['uo_out[0]']}\n", "id"),
])
def test_cli_refuses_a_key_that_is_written_twice(tmp_path, text, key):
    quiet_check = "{id: q, protocol: quiet, pins: {all: ['uo_out[0]']}}"
    code, report, _ = cli(tmp_path, text.replace("QUIET", quiet_check), levels())
    assert code == 2 and f"repeats the key '{key}'" in report["error"]


def test_cli_usage_errors():
    for args in ([], ["judge"], ["judge", "a.yaml"], ["guess", "a", "b"]):
        done = subprocess.run([sys.executable, "-m", "oracle", *args], cwd=REPO, capture_output=True, timeout=60)
        assert done.returncode == 2


def test_oracle_does_not_import_the_factory():
    for path in (REPO / "oracle").glob("*.py"):
        assert "factory" not in [line.split()[1].split(".")[0] for line in path.read_text().splitlines()
                                 if line.startswith(("import ", "from "))], path


def test_generator_and_checkers_share_no_code():
    source = (REPO / "oracle" / "wavegen.py").read_text()
    assert "oracle." not in "".join(line for line in source.splitlines() if "import" in line)
    for name in ("uart", "spi", "i2c", "check", "judge", "trace", "peers"):
        assert "wavegen" not in (REPO / "oracle" / f"{name}.py").read_text()
