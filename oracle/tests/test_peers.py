"""The peers on both simulators, with the waveform judged by the oracle."""
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from cocotb.types import LogicArray

from oracle.judge import SIGNALS, judge
from oracle.peers import _Pins
from oracle.trace import PinTrace
from oracle.wavegen import I2cTiming, i2c, spi

HERE = Path(__file__).parent
REPO = HERE.parent.parent
TOOLS = REPO / ".tools"
DRIVER = """
import json, sys
from cocotb_tools.runner import Icarus, Verilator
class IcarusVcd(Icarus):  # the stock runner passes -none, which switches the dump off
    def _test_command(self):
        return [[a for a in c if a != "-none"] for c in super()._test_command()]
c = json.loads(sys.argv[1])
verilator = c["simulator"] == "verilator"
runner = (Verilator if verilator else IcarusVcd)()
if c["action"] == "build":
    runner.build(sources=[c["bench"]], hdl_toplevel="tb", build_dir=c["build_dir"], waves=verilator, always=True,
                 build_args=["--timing", "-Wno-fatal"] if verilator else [])
else:
    runner.test(hdl_toplevel="tb", hdl_toplevel_lang="verilog", test_module="oracle.tests.cocotb_peers",
                testcase=c["testcase"], build_dir=c["build_dir"], test_dir=c["test_dir"], results_xml=c["results"])
"""


def drive(cwd, extra_env=None, **config):
    env = {k: os.environ[k] for k in ("HOME", "TMPDIR", "LANG") if k in os.environ}
    path = [TOOLS / "shims", Path(sys.executable).parent, TOOLS / "oss-cad-suite" / "bin", "/usr/bin", "/bin"]
    env |= {"PATH": ":".join(map(str, path)), "PYTHONPATH": str(REPO), "PYTHONDONTWRITEBYTECODE": "1",
            **(extra_env or {})}
    done = subprocess.run([sys.executable, "-c", DRIVER, json.dumps(config, default=str)], cwd=cwd, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=600)
    return done.returncode, done.stdout


@pytest.fixture(scope="module", params=["icarus", "verilator"])
def simulator(request, tmp_path_factory):
    build = tmp_path_factory.mktemp(request.param)
    code, output = drive(build, simulator=request.param, action="build", build_dir=build, bench=HERE / "peer_bench.v")
    assert code == 0, output
    return request.param, build


def simulate(simulator, tmp_path, testcase, case):
    """Run one cocotb test. Returns whether it passed, its output and the trace."""
    name, build = simulator
    (tmp_path / "case.json").write_text(json.dumps(case))
    results = tmp_path / "results.xml"
    code, output = drive(tmp_path, {"PEER_CASE": str(tmp_path / "case.json")}, simulator=name, action="test",
                         build_dir=build, test_dir=tmp_path, results=results, testcase=testcase)
    passed = code == 0 and results.is_file() and "<failure" not in results.read_text() \
        and "<error" not in results.read_text() and f'name="{testcase}"' in results.read_text()
    return passed, output, tmp_path / "dump.vcd"


def findings(simulator, tmp_path, testcase, case, check):
    passed, output, dump = simulate(simulator, tmp_path, testcase, case)
    assert passed, output
    trace = PinTrace.from_vcd(dump, signals=SIGNALS)
    return judge({"name": "peer", "checks": [{"id": "c", **check}]}, trace)


def codes(*args):
    return [f["code"] for f in findings(*args)]


def vectors(levels, drives):
    """Pack levels of the pins the design drives into uio_oe and uio_out."""
    start = levels["rst_n"].index(1)
    n = len(levels["rst_n"])
    oe = sum(1 << b for b in drives.values())
    out = [sum(levels[pin][c] << bit for pin, bit in drives.items()) for c in range(start, n)]
    return {"uio_oe": [oe] * len(out), "uio_out": out, "tail": 50}


@pytest.mark.parametrize("mode, bits, msb_first, miso", [
    (0, 8, True, "uio[2]"), (1, 8, True, "uio[2]"), (2, 8, False, "uio[2]"), (3, 12, True, "uio[2]"),
    (0, 8, True, "ui_in[2]"), (3, 8, False, "ui_in[2]")])
def test_spi_target(simulator, tmp_path, mode, bits, msb_first, miso):
    pins = {"cs": "uio[0]", "mosi": "uio[1]", "miso": miso, "sck": "uio[3]"}
    frames = [{"mosi": [0xA5, 0x3C], "miso": [0x5A, 0xC1]}, {"mosi": [0x96], "miso": [0x8F]}]
    wave = spi(pins, frames, mode=mode, half_period=5, bits=bits, msb_first=msb_first)
    peer = {"kind": "spi_target", "pins": {k: pins[k] for k in ("cs", "sck", "miso")},
            "config": {"mode": mode, "bits": bits, "msb_first": msb_first, "miso": [0x5A, 0xC1, 0x8F]}}
    case = {"peers": [peer], **vectors(wave, {"uio[0]": 0, "uio[1]": 1, "uio[3]": 3})}
    check = {"protocol": "spi", "pins": pins, "expect": {"frames": frames}, "config": {
        "mode": mode, "bits": bits, "msb_first": msb_first, "half_period_cycles": 5}}
    assert codes(simulator, tmp_path, "play", case, check) == []


def test_contention_with_a_peer_is_found(simulator, tmp_path):
    pins = {"cs": "uio[0]", "mosi": "uio[1]", "miso": "uio[2]", "sck": "uio[3]"}
    frames = [{"mosi": [0xA5], "miso": [0x5A]}]
    wave = spi(pins, frames, mode=0, half_period=5)
    peer = {"kind": "spi_target", "pins": {k: pins[k] for k in ("cs", "sck", "miso")},
            "config": {"mode": 0, "miso": [0xA5]}}
    case = {"peers": [peer], **vectors(wave, {pin: int(pin[4]) for pin in pins.values()})}
    check = {"protocol": "spi", "pins": pins, "expect": {"frames": frames}, "config": {
        "mode": 0, "half_period_cycles": 5}}
    assert codes(simulator, tmp_path, "play", case, check) == ["PIN_CONTENTION"]


I2C_PEER = {"kind": "i2c_target", "pins": {"scl": "uio[2]", "sda": "uio[3]"}}


EXACT = {"low_cycles": 78, "high_cycles": 72, "data_offset_cycles": 39}  # of cocotb_peers.i2c_controller


def i2c_check(transactions, **config):
    return {"protocol": "i2c", "pins": I2C_PEER["pins"], "expect": {"transactions": transactions},
            "config": {"clock_hz": 60_000_000, "speed": "fast", **config}}


@pytest.mark.parametrize("stretch", [0, 500])
def test_i2c_target_registers(simulator, tmp_path, stretch):
    transactions = [
        {"address": 0x50, "rw": "write", "data": [0x01, 0x12, 0xC3], "acks": [True] * 4, "end": "stop"},
        {"address": 0x50, "rw": "write", "data": [0x00], "acks": [True, True], "end": "restart"},
        {"address": 0x50, "rw": "read", "data": [0xEE, 0x12, 0xC3, 0xDD], "acks": [True] * 4 + [False], "end": "stop"},
        {"address": 0x51, "rw": "write", "data": [], "acks": [False], "end": "stop"},
    ]
    peer = {**I2C_PEER, "config": {"address": 0x50, "registers": [0xEE, 0xAA, 0xBB, 0xDD], "stretch_cycles": stretch}}
    case = {"peers": [peer], "transactions": transactions}
    exact = {**EXACT, "idle_cycles": [None, 78, 78]}
    assert codes(simulator, tmp_path, "i2c_controller", case, i2c_check(transactions, exact=exact)) == []
    trace = PinTrace.from_vcd(tmp_path / "dump.vcd", signals=SIGNALS)
    for key in EXACT:
        wrong = i2c_check(transactions, exact={**exact, key: exact[key] + 1})
        assert judge({"name": "peer", "checks": [{"id": "c", **wrong}]}, trace), key
    falls = [e.cycle for e in trace.edges("uio[2]") if e.new == "0"]
    rises = [e.cycle for e in trace.edges("uio[2]") if e.new == "1"]
    assert (max(r - f for f, r in zip(falls, rises)) >= 500) == (stretch == 500)


def test_i2c_target_refuses_a_byte(simulator, tmp_path):
    transactions = [{"address": 0x50, "rw": "write", "data": [0x01, 0x12], "acks": [True, True, False], "end": "stop"}]
    peer = {**I2C_PEER, "config": {"address": 0x50, "nack_byte": 2}}
    case = {"peers": [peer], "transactions": transactions}
    assert codes(simulator, tmp_path, "i2c_controller", case, i2c_check(transactions)) == []


def test_ignoring_clock_stretching_is_rejected(simulator, tmp_path):
    transactions = [{"address": 0x50, "rw": "write", "data": [0x01, 0x12], "acks": [True] * 3, "end": "stop"}]
    timing = I2cTiming(low=80, high=80, hold_start=80, setup_start=80, setup_stop=80, bus_free=80, setup_data=40)
    wave = i2c(2, 3, transactions, timing)
    start = wave["rst_n"].index(1)
    oe = [scl << 2 | sda << 3 for scl, sda in zip(wave["uio_oe[2]"], wave["uio_oe[3]"])][start:]
    for stretch, want in ((0, []), (140, ["I2C_THIGH"])):
        peer = {**I2C_PEER, "config": {"address": 0x50, "stretch_cycles": stretch}}
        case = {"peers": [peer], "uio_oe": oe, "uio_out": [0] * len(oe), "tail": 200}
        folder = tmp_path / str(stretch)
        folder.mkdir()
        assert codes(simulator, folder, "play", case, i2c_check(transactions)) == want


@pytest.mark.parametrize("offset, cycles", [(0, 521), (2, 510.7843), (-2, 531.6327)])
@pytest.mark.parametrize("pin", ["ui_in[3]", "uio[5]"])
def test_uart_sender(simulator, tmp_path, pin, offset, cycles):
    data = [0x55, 0x00, 0xA7]
    form = {"parity": "odd", "stop_bits": 2}
    peer = {"kind": "uart_sender", "pins": {"data": pin},
            "config": {"cycles_per_bit": 521, "bytes": data, "baud_offset_percent": offset, "delay_cycles": 40, **form}}
    case = {"peers": [peer], "uio_oe": [0], "uio_out": [0], "tail": 25_000}

    def check(period):
        return {"protocol": "uart", "pins": {"data": pin}, "config": {"cycles_per_bit": period, **form},
                "expect": {"bytes": data}}

    passed, output, dump = simulate(simulator, tmp_path, "play", case)
    assert passed, output
    if pin.startswith("uio"):  # a line of the peer is not an output of the design
        found = judge({"name": "peer", "checks": [{"id": "c", **check(cycles)}]}, PinTrace.from_vcd(dump, signals=SIGNALS))
        assert [f["code"] for f in found] == ["PIN_NOT_DRIVEN"]
    # Without the output enables the oracle sees only the wire, whoever drives it.
    trace = PinTrace.from_vcd(dump, signals=[*(s for s in SIGNALS if s != "uio_oe"), "seen_ui"])
    assert judge({"name": "peer", "checks": [{"id": "c", **check(cycles)}]}, trace) == []
    wrong = judge({"name": "peer", "checks": [{"id": "c", **check(521 if offset else 522)}]}, trace)
    assert [f["code"] for f in wrong] == ["UART_BIT_TIMING"]
    if pin.startswith("ui_in"):  # a flip-flop sees the new level one cycle later, not in the same cycle
        assert trace.levels("seen_ui[3]")[1:] == trace.levels(pin)[:-1]


def test_five_peers_at_once(simulator, tmp_path):
    spi_pins = {"cs": "uio[0]", "mosi": "uio[1]", "miso": "ui_in[2]", "sck": "uio[3]"}
    buses = [({"scl": "uio[4]", "sda": "uio[5]"}, 0x50), ({"scl": "uio[6]", "sda": "uio[7]"}, 0x2D)]
    frames = [{"mosi": [0xA5, 0x3C], "miso": [0x5A, 0xC1]}]
    transactions = [[{"address": address, "rw": "write", "data": [0x01, data], "acks": [True] * 3, "end": "stop"}]
                    for address, data in ((0x50, 0x12), (0x2D, 0xE7))]
    timing = I2cTiming(low=80, high=80, hold_start=80, setup_start=80, setup_stop=80, bus_free=80, setup_data=40)

    # What the design drives: one byte per cycle for each bus, merged into one pair of vectors.
    played = [vectors(spi(spi_pins, frames, mode=0, half_period=7), {"uio[0]": 0, "uio[1]": 1, "uio[3]": 3})]
    for (pins, _), want in zip(buses, transactions):
        scl, sda = (int(pins[role][4]) for role in ("scl", "sda"))
        wave = i2c(scl, sda, want, timing)
        begin = wave["rst_n"].index(1)
        oe = [a << scl | b << sda for a, b in zip(wave[f"uio_oe[{scl}]"], wave[f"uio_oe[{sda}]"])][begin:]
        played.append({"uio_oe": oe, "uio_out": [0] * len(oe)})
    length = max(len(p["uio_oe"]) for p in played)
    merged = {name: [sum(column) for column in zip(*(p[name] + p[name][-1:] * (length - len(p[name])) for p in played))]
              for name in ("uio_oe", "uio_out")}

    serial = [("ui_in[0]", 100, [0x55, 0x00], 0), ("ui_in[7]", 86.8, [0xA7], 33)]
    peers = [
        {"kind": "spi_target", "pins": {k: spi_pins[k] for k in ("cs", "sck", "miso")},
         "config": {"mode": 0, "miso": [0x5A, 0xC1]}},
        *({"kind": "i2c_target", "pins": pins, "config": {"address": address}} for pins, address in buses),
        *({"kind": "uart_sender", "pins": {"data": pin},
           "config": {"cycles_per_bit": cycles, "bytes": data, "delay_cycles": delay}}
          for pin, cycles, data, delay in serial),
    ]
    checks = [
        {"id": "spi", "protocol": "spi", "pins": spi_pins, "expect": {"frames": frames},
         "config": {"mode": 0, "half_period_cycles": 7}},
        *({"id": pins["scl"], **i2c_check(want, exact={
            "low_cycles": 80, "high_cycles": 80, "data_offset_cycles": 40}), "pins": pins}
          for (pins, _), want in zip(buses, transactions)),
        *({"id": pin, "protocol": "uart", "pins": {"data": pin}, "config": {"cycles_per_bit": cycles},
           "expect": {"bytes": data}} for pin, cycles, data, _ in serial),
        {"id": "rest", "protocol": "quiet", "pins": {"all": ["ui_in[1]", "ui_in[3]", "ui_in[4]", "ui_in[5]", "ui_in[6]"]},
         "config": {"level": 0}},
    ]
    passed, output, dump = simulate(simulator, tmp_path, "play", {"peers": peers, "tail": 50, **merged})
    assert passed, output
    trace = PinTrace.from_vcd(dump, signals=SIGNALS)
    scenario = {"name": "peers", "clock_hz": 60_000_000, "checks": checks}
    assert judge(scenario, trace) == []
    # Every peer is really looked at: a wrong expectation on one of them is one finding from its check.
    wrong = [("spi", "frames", [{"mosi": [0xA5, 0x3C], "miso": [0x5A, 0xC0]}]),
             *((pins["scl"], "transactions", [{**want[0], "acks": [True, True, False]}])
               for (pins, _), want in zip(buses, transactions)),
             *((pin, "bytes", [data[0] ^ 1, *data[1:]]) for pin, _, data, _ in serial)]
    for check_id, key, value in wrong:
        changed = [{**c, "expect": {key: value}} if c["id"] == check_id else c for c in checks]
        found = judge({**scenario, "checks": changed}, trace)
        assert len(found) == 1 and found[0]["message"].startswith(f"[{check_id}]"), check_id


def test_a_peer_keeps_what_the_bench_wrote_just_before(simulator, tmp_path):
    peer = {"kind": "uart_sender", "pins": {"data": "ui_in[3]"}, "config": {"cycles_per_bit": 20, "bytes": [0x55]}}
    case = {"peers": [peer], "ui_in": 0x81, "uio_oe": [0], "uio_out": [0], "tail": 50}
    passed, output, dump = simulate(simulator, tmp_path, "play", case)
    assert passed, output
    trace = PinTrace.from_vcd(dump, signals=SIGNALS)
    assert {n: set(trace.levels(f"ui_in[{n}]")[4:]) for n in range(8) if n != 3} == {n: {"1" if n in (0, 7) else "0"} for n in range(8) if n != 3}


def test_an_input_that_nobody_drives_becomes_0():
    signals = {name: SimpleNamespace(value=0) for name in ("peer_oe", "peer_out")}
    pins = _Pins(SimpleNamespace(ui_in=SimpleNamespace(value=LogicArray("1xzx0xXZ")), **signals))
    pins.claim("data", "ui_in[3]", True)
    pins.apply()
    assert pins.dut.ui_in.value == 0b1000_1000


def test_two_peers_cannot_drive_one_pin(simulator, tmp_path):
    peers = [{**I2C_PEER, "config": {"address": address}} for address in (0x50, 0x51)]
    passed, output, _ = simulate(simulator, tmp_path, "play", {"peers": peers, "uio_oe": [0], "uio_out": [0], "tail": 10})
    assert not passed and "driven twice" in output


@pytest.mark.parametrize("peer", [
    {"kind": "can_node", "pins": {}}, {**I2C_PEER, "config": {"adress": 0x50}}, {**I2C_PEER, "config": {}},
    {**I2C_PEER, "pins": {"scl": "uio[2]"}, "config": {"address": 1}},
    {**I2C_PEER, "pins": {"scl": "uo_out[2]", "sda": "uio[3]"}, "config": {"address": 1}},
    {"kind": "uart_sender", "pins": {"data": "ui_in[3]"}, "config": {"cycles_per_bit": 16, "bytes": []}},
])
def test_bad_peer_stops_the_simulation(simulator, tmp_path, peer):
    case = {"peers": [peer], "uio_oe": [0], "uio_out": [0], "tail": 10}
    passed, output, _ = simulate(simulator, tmp_path, "play", case)
    assert not passed and "ConfigError" in output
