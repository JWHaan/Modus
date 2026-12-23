"""The top level and the module structure. Done when: "src/project.v no longer holds the template's adder but a thin top level, with a
tt_um_ name of our own, that instantiates the core. Names, files and ports are those of spec/architecture.md."

Everything here must still hold after W6 and W7 have added their blocks, so what the top gives the core until then is not tested."""
import functools
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import w5_rtl  # noqa: E402
from factory import env  # noqa: E402
from factory.gates import verilog  # noqa: E402
from factory.gates.common import macro_file  # noqa: E402
from factory.testing import candidate_root  # noqa: E402

TOP = "tt_um_jwhaan_modus"
MACRO = "RM_IHPSG13_1P_256x16_c2_bm_bist"
FILES = {TOP: "project.v", "modus_core": "core.v", "modus_fifo": "fifo.v"}  # ARCH "Module interfaces", first table
LATER = {"modus_pins": "pins.v", "modus_host": "host.v"}  # W6 and W7


def _ports(text: str) -> dict[str, tuple[str, int]]:
    found = {}
    for line in text.split("\n"):
        if line.strip():
            direction, *names = line.split()
            for name in names:
                name, _, width = name.partition(":")
                found[name] = direction, int(width or 1)
    return found


PORTS = {
    TOP: _ports("input ui_in:8 uio_in:8 ena clk rst_n\noutput uo_out:8 uio_out:8 uio_oe:8"),
    "modus_fifo": _ports("input clk rst_n clear push wdata:16 pop\noutput rdata:16 count:3"),
    # The tables "memories", "`modus_core` and `modus_host`", "`modus_core` and `modus_pins`" and "trace".
    "modus_core": _ports("""
        input clk rst_n pmem_rdata:16 dmem_rdata:16
        output pmem_en pmem_we pmem_addr:8 pmem_wdata:16 dmem_en dmem_we dmem_addr:8 dmem_wdata:16
        input run:4 entry:32 host_thread:2 host_wdata:16 txq_push rxq_pop stat_clear:5 host_addr:8 host_we pmem_req dmem_req
        output rxq_word:16 stat:13 halted:4 pmem_done pmem_word:16 dmem_done dmem_word:16
        output x_thread:2 act_valid act_delay:2 act_touch:4 act_level:4 act_drive:4 snap_valid snap_age:4 look_lane:2
        output cfg_valid cfg_reg:3 cfg_data:5 stop:4
        input snap:4 look:13 cfg_refused
        output tr_valid tr_first tr_last tr_pc:8 tr_word:16 tr_faults:5 tr_d:16 tr_we tr_rd:3 tr_data:16 tr_ld_we tr_ld_data:16"""),
}


@functools.cache
def _design() -> dict:
    """The modules of the chip as Yosys reads them, before anything is flattened."""
    for name in FILES.values():
        assert (candidate_root() / "src" / name).is_file(), f"src/{name} does not exist; ARCH section 2 names it"
    folder = w5_rtl.BUILD[0] / "structure"
    folder.mkdir(exist_ok=True)
    include = candidate_root() / "src"
    files = "\n".join(f"read_verilog -sv -I{include} {f}" for f in w5_rtl.sources() if not _only_declares_the_macro(f))
    script = f"read_verilog -lib {macro_file('stub', MACRO)}\n{files}\nhierarchy -check -top {TOP}\nproc\nwrite_json {folder / 'design.json'}\n"
    (folder / "make.ys").write_text(script)
    w5_rtl.command([env.tool("yosys"), "-q", "-s", folder / "make.ys"], folder)
    return json.loads((folder / "design.json").read_text())["modules"]


def _only_declares_the_macro(path: Path) -> bool:
    return set(verilog.scan(path.read_text()).modules) == {MACRO}


def _instances(module: str) -> dict[str, str]:
    return {name: cell["type"] for name, cell in _design()[module]["cells"].items() if not cell["type"].startswith("$")}


@pytest.mark.parametrize("module", PORTS)
def test_ports(module):
    """Names, directions and widths, all of them and no other. Bug: a port that the proofs of W6 or the blocks of W6 and W7 do not find,
    or one of a wrong width, which a simulator only warns about."""
    found = _design().get(module)
    assert found, f"the chip does not contain the module {module}; it has {sorted(_design())}"
    actual = {name: (port["direction"], len(port["bits"])) for name, port in found["ports"].items()}
    expected = PORTS[module]
    differ = {name: f"expected {expected.get(name)}, got {actual.get(name)}" for name in {*actual, *expected} if actual.get(name) != expected.get(name)}
    assert not differ, f"{module}: {differ}"


def test_modules_and_files():
    """ARCH section 2 and "Conventions": each module in its file, and no module has a parameter. Bug: W6 to W9 look in the wrong file."""
    design = _design()
    homes = {module: path.relative_to(candidate_root() / "src").as_posix() for path in w5_rtl.sources() for module in verilog.scan(path.read_text()).modules}
    for module, file in {**FILES, **{m: f for m, f in LATER.items() if m in homes}}.items():
        assert homes.get(module) == file, f"{module}: expected it in src/{file}, found it in {homes.get(module)}"
    for module, content in design.items():
        if module in {**FILES, **LATER}:
            parameters = content.get("parameter_default_values", {})
            assert not parameters, f"{module}: expected no parameter, got {sorted(parameters)}"


def test_info_yaml_names_the_chip():
    """Every gate and GitHub take the chip from info.yaml. Bug: they still judge the template."""
    project = env.load_yaml(candidate_root() / "info.yaml")["project"]
    assert project["top_module"] == TOP, f"info.yaml: expected top_module {TOP}, got {project['top_module']}"
    missing = set(FILES.values()) - set(project["source_files"])
    assert not missing, f"info.yaml: source_files {project['source_files']} lacks {sorted(missing)}"


def test_instances():
    """ARCH "Module interfaces": `u_core` and the macros `u_pmem` and `u_dmem` in the top; the 8 FIFOs in the core. Bugs: a core that is
    not in the chip; a second core or memory; FIFOs written into the core, so that `src/fifo.v` is not what the chip uses."""
    top = _instances(TOP)
    wanted = {"u_core": "modus_core", "u_pmem": MACRO, "u_dmem": MACRO}
    for name, kind in wanted.items():
        assert top.get(name) == kind, f"top: expected {name} to be a {kind}, got {top.get(name)}; instances: {top}"
    others = {name: kind for name, kind in top.items() if name not in wanted and LATER.get(kind) is None}
    assert not others, f"top: ARCH says 'Nothing else', got {others}"
    fifos = [kind for kind in _instances("modus_core").values() if kind == "modus_fifo"]
    assert len(fifos) == 8, f"modus_core: expected 8 instances of modus_fifo, got {len(fifos)}"


def test_the_top_is_thin():
    """The top may store only the two registers of the reset synchroniser ("Connections, reset synchroniser, SRAM macros. Nothing else").
    Bugs: the template's adder, or logic of the core that the bench around modus_core does not see."""
    cells = _design()[TOP]["cells"].values()
    stored = [len(cell["connections"]["Q"]) for cell in cells if "Q" in cell["connections"] and cell["type"].startswith("$")]
    assert sum(stored) == 2, f"top: expected 2 register bits, `meta` and `ready`, got {sum(stored)}"
    arithmetic = sorted({cell["type"] for cell in cells} & {"$add", "$sub", "$alu", "$mul", "$lt", "$le", "$gt", "$ge", "$shl", "$shr", "$mem_v2", "$pmux"})
    assert not arithmetic, f"top: expected connections only, got cells of type {arithmetic}"


@functools.cache
def _top_run() -> list[list[str]]:
    folder = w5_rtl.BUILD[0] / "top_run"
    folder.mkdir(exist_ok=True)
    # A file of the candidate that only declares the macro must not hide the trusted model: iverilog refuses two modules of one name.
    declared = [p for p in w5_rtl.sources() if _only_declares_the_macro(p)]
    files = [p for p in w5_rtl.sources() if p not in declared]
    out = folder / "sim"
    w5_rtl.command([env.tool("iverilog"), "-g2012", f"-I{candidate_root() / 'src'}", "-s", "top_bench", "-o", out, w5_rtl.HERE / "top_bench.v", macro_file("model", MACRO), *files], folder)
    lines = w5_rtl.command([env.tool("vvp"), "-n", out], folder).splitlines()
    rows = [line.split() for line in lines if line[:2] in ("R ", "P ", "M ", "B ") or line == "END"]
    assert rows and rows[-1] == ["END"], f"the simulation of the top did not reach its end: {lines[-5:]}"
    return rows


def test_reset_synchroniser():
    """ARCH sections 3 and 7: if m is the first cycle at whose end the pad `rst_n` is 1, the blocks leave reset in cycle m + 2, which is cycle 0; the
    pad resets at once. Bugs: one register or three, so that every cycle number of the chip is off; a reset that needs a clock, or that misses a short pulse."""
    assert (candidate_root() / "src" / "project.v").is_file(), "src/project.v does not exist"
    names = ["pad low", "pad high, before the first edge (cycle m)", "cycle m + 1", "cycle m + 2", "5 cycles later", "pad low, no edge yet",
             "pad high again, no edge yet", "after 1 edge", "after 2 edges"]
    expected = "000110001"
    actual = {int(row[1]): row[2] for row in _top_run() if row[0] == "R"}
    for i, name in enumerate(names):
        assert actual.get(i) == expected[i], f"u_core.rst_n, {name}: expected {expected[i]}, got {actual.get(i)}"


def test_outputs_at_rest():
    """ARCH section 5.2 "At rest", and section 7 for `uo[5]` while HCS_N is high: without a program `uo` is ff and `uio` is released with value 0, whatever the
    other inputs do. Bugs: the template's adder; outputs that are unknown after reset, or enabled."""
    assert (candidate_root() / "src" / "project.v").is_file(), "src/project.v does not exist"
    rows = [row[1:] for row in _top_run() if row[0] == "P"]
    assert len(rows) == 600, f"expected 600 samples, got {len(rows)}"
    for i, row in enumerate(rows):
        assert row == ["11111111", "00000000", "00000000"], f"sample {i}: expected uo_out ff, uio_out 00, uio_oe 00, got {row}"


def test_wires_to_the_memories():
    """ARCH "tt_um_jwhaan_modus": the connections of both macros. Bugs: program and data memory exchanged, A_REN not the opposite of A_WEN, a mask
    that is not all 1, A_DLY 0, an active BIST port, a clock that is not `clk`, swapped address bits."""
    assert (candidate_root() / "src" / "project.v").is_file(), "src/project.v does not exist"
    rows = _top_run()
    macros, back = [row for row in rows if row[0] == "M"], [row for row in rows if row[0] == "B"]
    assert (len(macros), len(back)) == (128, 128), f"expected 128 samples of each kind, got {len(macros)} and {len(back)}"
    for i, row in enumerate(macros):
        en, we, addr, data = row[1:5]
        name = ("u_pmem", "u_dmem")[i % 2]
        expected = [en, we, str(1 - int(we)), addr, data, "ffff", "1", "1", "1"]
        assert row[7:] == expected, f"{name} with en, we, addr, wdata = {row[1:5]}: A_MEN A_WEN A_REN A_ADDR A_DIN A_BM A_DLY clk-ok bist-ok: expected {expected}, got {row[7:]}"
    for i, (_, expected, actual) in enumerate(back):
        assert actual == expected, f"{('pmem', 'dmem')[i % 2]}_rdata: expected A_DOUT = {expected}, got {actual}"
