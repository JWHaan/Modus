# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""Try the odb script, the steps and the Tcl files against stand-ins.

None of this runs OpenROAD or LibreLane. See fake_odb.py.
"""

import importlib.util
import json
import shutil
import subprocess
import sys
from types import ModuleType, SimpleNamespace

import pytest
from factory import env
from factory.loop.guard import covers
from fake_odb import FakeDesign
from judge import faults
from scenarios import GOOD, proposed
from world import DIE, PLUGIN, SOURCES, STACK, World

TEMPLATE = str(SOURCES / "tt_block_8x4_pgvdd.def")


def import_file(path, name):
    spec = importlib.util.spec_from_file_location(
        name, path, submodule_search_locations=[str(path.parent)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def draw(monkeypatch):
    """Return a function that runs draw_power.py on a fake design."""

    def same(*args, **kwargs):
        return lambda function: function

    def run(design, expected=("u_pmem", "u_dmem"), template=TEMPLATE):
        reader = ModuleType("reader")
        reader.click = SimpleNamespace(command=same, option=same)
        reader.click_odb = lambda function: function
        reader.odb = design.odb()
        monkeypatch.setitem(sys.modules, "reader", reader)
        script = import_file(PLUGIN / "draw_power.py", "draw_power")
        script.main(
            design, "VPWR", "VGND", "Metal4", "Metal1", 25.0, template, expected
        )

    return run


@pytest.mark.parametrize("name", ["proposed", "stacked, face to face"])
def test_database_after_the_step(name, draw, capsys):
    design = FakeDesign(World(GOOD[name]))
    draw(design)
    stripes, rails, pieces, ports = [], [], [], []
    for net, swire in design.swires.items():
        for box in swire.boxes:
            if box.via:
                names = tuple(layer.name for layer in box.via.layers)
                pieces.append((net, names, box.numbers))
            elif box.shape == "DRCFILL":
                pieces.append((net, (box.layer.name,), box.numbers))
            else:
                (stripes if box.shape == "STRIPE" else rails).append((net, tuple(box.numbers)))
        (pin,) = design.bterms[net].bpins
        assert pin.status == "FIRM"
        ports += [(net, box.numbers) for box in pin.boxes]
    assert faults(stripes, rails, pieces, GOOD[name]) == []
    assert sorted(ports) == sorted(stripes)
    assert "Crossed the gap" in capsys.readouterr().out


def refused(draw, capsys, message, design, **options):
    with pytest.raises(SystemExit) as stop:
        draw(design, **options)
    assert stop.value.code == 1
    out = capsys.readouterr().out
    assert out.startswith("[ERROR] ") and message in out


def test_script_fails_loudly(draw, capsys, tmp_path):
    world = World(GOOD["proposed"])
    refused(draw, capsys, "not placed", FakeDesign(world, fixed=False))
    refused(draw, capsys, "the design has macros", FakeDesign(world), expected=["u_pmem"])
    other = tmp_path / "other.def"
    text = (SOURCES / "tt_block_8x4_pgvdd.def").read_text()
    other.write_text(text.replace("( 1724160 710640 )", "( 1724160 710000 )"))
    refused(draw, capsys, "another die", FakeDesign(world), template=str(other))
    unconnected = World(GOOD["proposed"])
    unconnected.pin_net["VDDARRAY!"] = ""
    refused(draw, capsys, "on no net", FakeDesign(unconnected))


def test_shape_that_opendb_refuses(draw, capsys):
    design = FakeDesign(World(GOOD["proposed"]))
    real = design.odb()
    real.dbSBox.create = lambda *args: None
    design.odb = lambda: real
    refused(draw, capsys, "OpenDB refused", design)


def test_design_without_macros_is_left_alone(draw):
    design = FakeDesign(World([]))
    before = [list(s.boxes) for s in design.swires.values()]
    draw(design, expected=())
    assert before == [list(s.boxes) for s in design.swires.values()]


@pytest.fixture
def plugin(monkeypatch, tmp_path):
    """The plugin, with stand-ins for the LibreLane classes it uses."""

    class Base:
        config_vars: list = []

        def __init__(self, config):
            self.config, self.step_dir = config, str(tmp_path)

        def get_command(self):
            return ["run"]

        def run(self, state_in, **kwargs):
            return {}, {}

    def aggregate(metrics, how):
        ((name, (start, add)),) = how.items()
        parts = [v for k, v in metrics.items() if k.startswith(name + "__")]
        return {**metrics, name: add([start, *parts])}

    names = ["FP_DEF_TEMPLATE", "PDN_VERTICAL_LAYER", "PDN_RAIL_LAYER", "PDN_VPITCH"]
    source = SimpleNamespace(config_vars=[SimpleNamespace(name=n) for n in names])
    common, config, steps = map(ModuleType, ["common", "config", "steps"])
    common.aggregate_metrics = aggregate
    config.Variable = lambda name, *args, **kwargs: SimpleNamespace(name=name)
    steps.Odb = SimpleNamespace(ApplyDEFTemplate=source)
    steps.OpenROAD = SimpleNamespace(GeneratePDN=source)
    steps.OdbpyStep = steps.OpenROADStep = Base
    steps.Step = SimpleNamespace(factory=SimpleNamespace(register=lambda: lambda c: c))
    steps.StepException = type("StepException", (Exception,), {})
    monkeypatch.setitem(sys.modules, "librelane", ModuleType("librelane"))
    for name, module in (("common", common), ("config", config), ("steps", steps)):
        monkeypatch.setitem(sys.modules, f"librelane.{name}", module)
    return import_file(PLUGIN / "__init__.py", "librelane_plugin_modus_power")


CONFIG = {"MACROS": {}, "MACRO_POWER_OPEN_GAPS": None, "VDD_NETS": None, "GND_NETS": None, "VDD_PIN": "VPWR", "GND_PIN": "VGND"}


def test_command_line(plugin):
    config = CONFIG | {
        "PDN_VERTICAL_LAYER": "Metal4",
        "PDN_RAIL_LAYER": "Metal1",
        "PDN_VPITCH": 50,
        "MACRO_POWER_MAX_GAP": None,
        "FP_DEF_TEMPLATE": "tile.def",
        "MACROS": {"ram": SimpleNamespace(instances={"u_pmem": 0, "u_dmem": 0})},
    }
    command = " ".join(plugin.PowerMacros(config).get_command())
    assert command == (
        "run --power VPWR --ground VGND --stripe-layer Metal4 --rail-layer Metal1 "
        "--max-gap 25.0 --def-template tile.def --macro u_pmem --macro u_dmem"
    )
    with pytest.raises(plugin.StepException):
        plugin.PowerMacros(config | {"VDD_NETS": ["A", "B"]}).get_command()


def test_metric_is_measured(plugin, tmp_path):
    step = plugin.CheckPowerGrid(CONFIG)
    metric = "design__power_grid_violation__count"

    def write(net, status, report):
        (tmp_path / f"{net}-grid-status.txt").write_text(status)
        (tmp_path / f"{net}-grid-errors.rpt").write_text(report)

    write("VPWR", "failed: x\n", "\tbbox = (0, 0) - (1, 1) on Layer Metal1\n" * 2)
    with pytest.raises(plugin.StepException):  # nothing yet for VGND
        step.run(None)
    write("VGND", "connected\n", "")
    assert step.run(None)[1] == {
        f"{metric}__net:VPWR": 2,
        f"{metric}__net:VGND": 0,
        metric: 2,
        "design__power_grid_open_gap_crossing__count": 0,
    }
    (tmp_path / "VGND-grid-errors.rpt").unlink()
    with pytest.raises(plugin.StepException):
        step.run(None)
    write("VGND", "failed: x\n", "")
    with pytest.raises(plugin.StepException):
        step.run(None)


TCLSH = shutil.which("tclsh")


def run_tcl(tmp_path, text):
    path = tmp_path / "test.tcl"
    path.write_text(text)
    return subprocess.run([TCLSH, str(path)], capture_output=True, text=True, check=False)


@pytest.mark.skipif(not TCLSH, reason="no tclsh")
def test_check_grid_tcl(tmp_path):
    common = tmp_path / "openroad" / "common"
    common.mkdir(parents=True)
    (common / "io.tcl").write_text("proc read_current_odb {} {}\n")
    (common / "set_power_nets.tcl").write_text(
        "set ::env(VDD_NETS) VPWR\nset ::env(GND_NETS) VGND\n"
    )
    result = run_tcl(
        tmp_path,
        f"""set ::env(SCRIPTS_DIR) {{{tmp_path}}}
        set ::env(STEP_DIR) {{{tmp_path}}}
        proc check_power_grid {{args}} {{
            if {{ [lindex $args 1] eq "VGND" }} {{ error PSM-0069 }}
        }}
        source {{{PLUGIN / "check_grid.tcl"}}}""",
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "VPWR-grid-status.txt").read_text() == "connected\n"
    assert (tmp_path / "VGND-grid-status.txt").read_text() == "failed: PSM-0069\n"
    assert (tmp_path / "VPWR-grid-errors.rpt").read_text() == ""


@pytest.mark.skipif(not TCLSH, reason="no tclsh")
@pytest.mark.parametrize("multilayer", [0, 1])
def test_pdn_cfg_tcl(tmp_path, multilayer):
    names = "set_global_connections set_voltage_domain define_pdn_grid add_pdn_stripe add_pdn_connect"
    result = run_tcl(
        tmp_path,
        f"""foreach name {{{names}}} {{ proc $name args "puts \\"$name \\$args\\"" }}
        proc append_if_equals {{list_arg name value flag}} {{
            upvar $list_arg l
            if {{ $::env($name) == $value }} {{ lappend l $flag }}
        }}
        array set ::env {{PDN_MULTILAYER {multilayer} PDN_CORE_RING 0 PDN_ENABLE_RAILS 1
            PDN_ENABLE_PINS 1 VDD_NETS VPWR GND_NETS VGND VDD_NET VPWR GND_NET VGND
            PDN_VERTICAL_LAYER Metal4 PDN_RAIL_LAYER Metal1 PDN_EXTEND_TO core_ring
            PDN_VWIDTH 2.1 PDN_VPITCH 50 PDN_VOFFSET 10 PDN_VSPACING 2 PDN_RAIL_WIDTH 0.44}}
        source {{{PLUGIN / "pdn_cfg.tcl"}}}""",
    )
    if multilayer:
        assert result.returncode != 0 and "only for one layer" in result.stderr
        return
    assert result.returncode == 0, result.stderr
    assert "-macro" not in result.stdout
    assert "-extend_to_core_ring" in result.stdout
    assert "add_pdn_connect -grid stdcell_grid -layers {Metal1 Metal4}" in result.stdout


def test_config_fragment():
    config = json.loads((PLUGIN / "config_fragment.json").read_text())
    names = [name for name, *_ in proposed()]
    lines = [line.split() for line in config["PDN_MACRO_CONNECTIONS"]]
    assert sorted(lines) == sorted(
        [name, "VPWR", "VGND", power, "VSS!"]
        for name in names
        for power in ("VDD!", "VDDARRAY!")
    )
    assert not any(key.startswith("ERROR_ON") for key in config)
    assert DIE[2] > 0 and STACK[-1] == "Metal4"


def test_policy_allows_these_steps_and_nobody_may_change_them(plugin):
    policy = env.policy()
    meta = policy["flow"]["free"]["meta"]["one_of"]
    steps = [plugin.PowerMacros.id, plugin.CheckPowerGrid.id]
    assert [list(m["substituting_steps"].items()) for m in meta] == [
        [("+OpenROAD.GeneratePDN", steps[0]), ("+" + steps[0], steps[1])]
    ]
    for path in PLUGIN.iterdir():
        assert covers(policy["protected"], f"{PLUGIN.name}/{path.name}", folded=True)
    others = ["librelane_plugin_other.py", "Librelane_Plugin_x/a/b.tcl", "openlane_plugin_x.py", "openlane_plugin_x/a.py"]
    for path in others:
        assert covers(policy["protected"], path, folded=True)
