"""Names, wires and the two files that describe the chip. Done when: "The pinout in info.yaml and docs/info.md describe this chip, not the template's adder."

ARCH is spec/architecture.md. Whether the prose of docs/info.md is true and clear is for the person who reviews it; here is only what a program can decide."""
import functools
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import w7_rtl  # noqa: E402
from factory import env  # noqa: E402
from factory.gates.common import macro_file  # noqa: E402
from factory.testing import candidate_root  # noqa: E402
from w7_rtl import MACRO, TOP  # noqa: E402

HOST_PINS = {"HCS_N": "ui[4]", "HSCK": "ui[5]", "HMOSI": "ui[6]", "HMISO": "uo[5]"}  # ARCH section 6
# Words of an adder, and its operands and sum in any spelling: a[0], b[7], A3, b_1, s[2]. No pin of this chip has such a name (ARCH section 6).
ADDER = re.compile(r"\b(adder|adds|addend|addition|operands?|sum|carry)(\b|_|\d)|(?<![A-Za-z0-9])[abs]_?[\[(<]?[0-7]\b", re.I)
# ARCH "`modus_core` and `modus_host`" with the directions turned round, and "`modus_host` and `modus_pins`".
PORTS = {n: ("input", w) for n, w in dict(clk=1, rst_n=1, host_pins=3, rxq_word=16, stat=13, halted=4, pmem_done=1, pmem_word=16, dmem_done=1, dmem_word=16).items()} | {
    n: ("output", w) for n, w in dict(host_miso=1, run=4, entry=32, host_thread=2, host_wdata=16, txq_push=1, rxq_pop=1, stat_clear=5, host_addr=8, host_we=1,
                                      pmem_req=1, dmem_req=1).items()}


@functools.cache
def _design() -> dict:
    assert (candidate_root() / "src" / "host.v").is_file(), "src/host.v does not exist; ARCH section 2 names it"
    folder = w7_rtl.BUILD[0] / "structure"
    folder.mkdir(exist_ok=True)
    files = "\n".join(f"read_verilog -sv -I{candidate_root() / 'src'} {f}" for f in w7_rtl.sources())
    (folder / "make.ys").write_text(f"read_verilog -lib {macro_file('stub', MACRO)}\n{files}\nhierarchy -check -top {TOP}\nproc\nopt_clean\nwrite_json design.json\n")
    w7_rtl.command([env.tool("yosys"), "-q", "-s", folder / "make.ys"], folder)
    return json.loads((folder / "design.json").read_text())["modules"]


def test_ports_of_the_host_link():
    """Bug: a port that is missing, extra or of another width, which a simulator only warns about."""
    module = _design().get("modus_host")
    assert module, f"the chip does not contain modus_host; it has {sorted(_design())}"
    actual = {name: (port["direction"], len(port["bits"])) for name, port in module["ports"].items()}
    differ = {n: f"expected {PORTS.get(n)}, got {actual.get(n)}" for n in {*actual, *PORTS} if actual.get(n) != PORTS.get(n)}
    assert not differ, f"modus_host: {differ}"
    assert not module.get("parameter_default_values"), "modus_host: expected no parameter"


def test_wires_in_the_top():
    """ARCH: "a wire of that name in the top connects them". Bugs: a constant of W5 or W6 left in the place of a signal; swapped wires."""
    cells = _design()[TOP]["cells"]
    kinds = {n: cells.get(n, {}).get("type") for n in ("u_core", "u_pins", "u_host", "u_pmem", "u_dmem")}
    expected = {"u_core": "modus_core", "u_pins": "modus_pins", "u_host": "modus_host", "u_pmem": MACRO, "u_dmem": MACRO}
    assert kinds == expected, f"instances of the top: expected {expected}, got {kinds}"
    host = cells["u_host"]["connections"]
    for port in PORTS:
        other = "u_pins" if port in ("host_pins", "host_miso") else "u_core"
        assert host[port] == cells[other]["connections"][port], f"top: {port} of u_host and {other} are different nets: {host[port]} and {cells[other]['connections'][port]}"


def _info() -> dict:
    path = candidate_root() / "info.yaml"
    assert path.is_file(), "info.yaml does not exist"
    data = env.load_yaml(path)
    assert isinstance(data, dict) and isinstance(data.get("project"), dict) and isinstance(data.get("pinout"), dict), "info.yaml needs the sections project and pinout"
    return data


def test_project():
    """ARCH, first table and section 2. Bugs: the template's top, clock or size; a file that the build leaves out; a project without a name, or with the adder's."""
    project = _info()["project"]
    for key, value in (("top_module", TOP), ("tiles", "8x4"), ("clock_hz", 60_000_000)):
        assert project.get(key) == value, f"info.yaml: {key}: expected {value!r}, got {project.get(key)!r}"
    files = project.get("source_files") or []
    lacking = {"project.v", "core.v", "pins.v", "fifo.v", "host.v"} - set(files)
    assert not lacking, f"info.yaml: source_files {files} lacks {sorted(lacking)}"
    for key in ("title", "author", "description"):
        assert str(project.get(key) or "").strip(), f"info.yaml: {key}: expected a text, got {project.get(key)!r}"
    for key in ("title", "description"):
        assert not re.search(r"\badder\b", str(project[key]), re.I), f"info.yaml: {key}: expected this chip, got the template's adder: {project[key]!r}"


@pytest.mark.parametrize("port", ["ui", "uo", "uio"])
def test_pinout(port):
    """ARCH section 6: every pin has a use. Bugs: labels left empty; a host pin on the wrong line, or named twice; the template's operands a[n] and b[n], or its sum, on any of the 24 pins."""
    pinout = _info()["pinout"]
    for i in range(8):
        name = f"{port}[{i}]"
        label = str(pinout.get(name) or "").strip()
        assert label, f"info.yaml: pinout of {name}: expected its use, got nothing"
        named = {signal for signal in HOST_PINS if re.search(rf"\b{signal}\b", label, re.I)}
        expected = {signal for signal, pin in HOST_PINS.items() if pin == name}
        assert named == expected, f"info.yaml: pinout of {name}: expected the host signals {sorted(expected)}, got {sorted(named)} in {label!r}"
        assert not ADDER.search(label), f"info.yaml: pinout of {name}: expected its use in this chip, got a label of the template's adder: {label!r}"
        assert re.search(r"[A-Za-z]{2}", label), f"info.yaml: pinout of {name}: expected a word that says its use, got {label!r}"


def _page() -> str:
    path = candidate_root() / "docs" / "info.md"
    assert path.is_file(), "docs/info.md does not exist"
    return path.read_text()


def test_datasheet_is_not_the_template():
    """Tiny Tapeout prints docs/info.md in its datasheet, with these two headings. Bugs: the template's page with its instructions to the author; the adder."""
    text = _page()
    for heading in ("How it works", "How to test"):
        found = re.search(rf"^##\s+{heading}\s*$(.*?)(?=^##\s|\Z)", text, re.M | re.S | re.I)
        words = len(re.findall(r"\w+", found[1])) if found else 0
        assert words >= 40, f"docs/info.md: expected a section '## {heading}' with at least 40 words, got {words}"
    for phrase in ("Explain how your project works", "Explain how to use your project", "List external hardware used in your project", "adder", "ui_in + uio_in"):
        assert phrase.lower() not in text.lower(), f"docs/info.md still has the template's text {phrase!r}"


@pytest.mark.parametrize("signal", HOST_PINS)
def test_datasheet_names_the_host_pins(signal):
    """A reader must find each host signal and its pin on one line, as in ARCH section 6. Bug: a page without the pins, or with a pin that is not the signal's."""
    pin = HOST_PINS[signal]
    port, index = pin[:-3], pin[-2]
    spelled = re.compile(rf"\b{port}(_in|_out)?\[{index}\]")
    lines = [line for line in _page().splitlines() if re.search(rf"\b{signal}\b", line, re.I)]
    assert any(spelled.search(line) for line in lines), f"docs/info.md: expected a line with {signal} and {pin}, got {lines[:3]}"


def test_datasheet_says_how_to_load():
    """ARCH section 7, "Loading a program", with the names of the registers, and 60 MHz. Bug: a page from which nobody can start the chip."""
    text = _page()
    missing = [name for name in ("PPTR", "PDATA", "ENTRY", "RUN") if not re.search(rf"\b{name}\b", text)]
    assert not missing, f"docs/info.md: expected the registers for loading a program, {missing} are not there"
    assert re.search(r"\b60\s*MHz\b", text), "docs/info.md: expected the clock, 60 MHz"
