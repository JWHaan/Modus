# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""Run Tiny Tapeout's own pin_check.py on a LEF made from the plan.

Only its LEF part is really tested. There is no GDS here, so gdstk is a
stand-in that says every pin is in the GDS.
"""

import sys
from types import ModuleType, SimpleNamespace

import pytest
from scenarios import GOOD
from world import DIE, SOURCES, World, load

TOP = "tt_um_test"


@pytest.fixture
def pin_check(monkeypatch):
    class PrecheckFailure(Exception):
        pass

    shape = SimpleNamespace(contain_all=lambda *points: True)
    cell = SimpleNamespace(name=TOP, polygons=[])
    gdstk = ModuleType("gdstk")
    gdstk.read_gds = lambda path: SimpleNamespace(top_level=lambda: [cell])
    gdstk.boolean = lambda *args: [shape]
    failure = ModuleType("precheck_failure")
    failure.PrecheckFailure = PrecheckFailure
    monkeypatch.setitem(sys.modules, "gdstk", gdstk)
    monkeypatch.setitem(sys.modules, "precheck_failure", failure)
    monkeypatch.syspath_prepend(str(SOURCES))
    import pin_check as module

    def run(path, ports):
        path.write_text(lef(ports))
        template = SOURCES / "tt_block_8x4_pgvdd.def"
        module.pin_check("", str(path), str(template), TOP, False, "ihp-sg13cmos5l")

    yield run, PrecheckFailure
    for name in ("pin_check", "tech_data"):
        sys.modules.pop(name, None)


def lef(ports):
    template = (SOURCES / "tt_block_8x4_pgvdd.def").read_text()
    lines = [f"MACRO {TOP}", "ORIGIN 0 0 ;", f"SIZE {DIE[2] / 1000} BY {DIE[3] / 1000} ;"]
    pins = {}
    for block in template.split("    - ")[1:44]:
        words = block.replace("(", " ").replace(")", " ").split()
        at = words.index("PLACED")
        x, y = int(words[at + 1]), int(words[at + 2])
        pins[words[0]] = [(x - 150, y - 500, x + 150, y + 500)]
    for net, rect in ports:
        pins.setdefault(net, []).append(rect)
    for name, rects in pins.items():
        lines.append(f"PIN {name}")
        for rect in rects:
            numbers = " ".join(f"{value / 1000:.3f}" for value in rect)
            lines += ["PORT", "LAYER Metal4 ;", f"RECT {numbers} ;", "END"]
        lines.append(f"END {name}")
    return "\n".join(lines) + f"\nEND {TOP}\n"


@pytest.mark.parametrize("name", ["proposed", "stacked, face to face"])
def test_finished_grid_passes(name, pin_check, tmp_path):
    run, _ = pin_check
    plan = World(GOOD[name]).plan(load())
    run(tmp_path / "good.lef", [(w.net, w.rect) for w in plan.stripes])


def test_untouched_grid_fails(pin_check, tmp_path):
    run, failure = pin_check
    with pytest.raises(failure):
        run(tmp_path / "bad.lef", World(GOOD["proposed"]).stripes)
