# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""The grid check may forgive stripes in the open gaps, and nothing else.

`shorts` writes the report that OpenROAD's grid check would write. It works
from the LEF as world.py reads it, by OpenROAD's rule: metal of a net is a
short where it lies on an obstruction and on no pin (pins grown by 1 nm).
"""

import hashlib
import json
from types import SimpleNamespace

import pytest
from scenarios import GOOD, proposed
from test_steps import CONFIG, plugin  # noqa: F401
from world import LEF, MODULE, PLUGIN, H, World, load, read_lef

ms = load()
SUPPLY, BLOCKED, _ = read_lef()
CONFIGURED = json.loads((PLUGIN / "config_fragment.json").read_text())
GAP = ms.read_open_gap(CONFIGURED["MACRO_POWER_OPEN_GAPS"][0])
NAME = {"R0": "N", "MX": "FS"}


def crossings(placed, module=ms):
    places = [(n, x / 1000, y / 1000, NAME[o]) for n, x, y, o in placed]
    return module.find_crossings(module.OpenGap(*GAP), LEF, places)


def entry(net, name, box, kind="Shorts", layer="Metal4"):
    x0, y0, x1, y1 = (f"{v / 1000:.4f}" for v in box)
    return (
        f"violation type: {kind}\n\tsrcs: net:{net} inst:{name}\n"
        f"\tbbox = ({x0}, {y0}) - ({x1}, {y1}) on Layer {layer}\n"
    )


def shorts(stripes, placed, net):
    """Return the shorts of a net as (instance, box)."""
    found = set()
    for name, x, y, orient in placed:

        def put(r):
            low, high = (r[1], r[3]) if orient == "R0" else (H - r[3], H - r[1])
            return r[0] + x, low + y, r[2] + x, high + y

        pins = [put(r) for rects in SUPPLY.values() for r in rects]
        for wire, box in stripes:
            if wire != net:
                continue
            for a in map(put, BLOCKED):
                x0, x1 = max(a[0], box[0]), min(a[2], box[2])
                y0, y1 = max(a[1], box[1]), min(a[3], box[3])
                if x0 >= x1:
                    continue
                for p in sorted(pins, key=lambda p: p[1]):
                    if p[0] - 1 <= x0 and x1 <= p[2] + 1 and p[1] - 1 <= y0:
                        y0 = max(y0, p[3] + 1)
                    elif p[0] - 1 <= x0 and x1 <= p[2] + 1 and p[1] - 1 < y1:
                        y1 = p[1] - 1
                if y0 < y1:
                    found.add((name, (x0, y0, x1, y1)))
    return sorted(found)


def text(found, net="VPWR"):
    return "".join(entry(net, name, box) for name, box in found)


@pytest.mark.parametrize("name", sorted(GOOD))
def test_good_grids_have_only_crossings(name):
    placed = GOOD[name]
    plan = World(placed).plan(ms)
    wires = [(w.net, tuple(w.rect)) for w in plan.stripes]
    found = shorts(wires, placed, "VPWR")
    assert found and len(found) == len(plan.bridges)
    result = ms.count_violations("VPWR", "failed", text(found), "POWER", crossings(placed))
    assert result == (0, len(found))
    assert shorts(wires, placed, "VGND") == []


def test_proposed_grid_has_twenty():
    plan = World(proposed()).plan(ms)
    found = shorts([(w.net, tuple(w.rect)) for w in plan.stripes], proposed(), "VPWR")
    assert len(found) == 20
    # Without the list all of them are faults, as before.
    assert ms.count_violations("VPWR", "failed", text(found)) == (20, 0)


def forgiven(module=ms):
    """Return the names of the bad reports that are not counted as faults."""
    allowed = crossings(proposed(), module)
    name, _, use, rect = allowed[0]
    x0, y0, x1, y1 = rect
    good = (x0 + 300, y0 + 260, x1 - 300, y1 - 260)
    other = next(c for c in allowed if c.instance != name)
    bad = {
        "one nm above": entry("VPWR", name, (x0, y0, x1, y1 + 1)),
        "one nm below": entry("VPWR", name, (x0, y0 - 1, x1, y1)),
        "one nm left": entry("VPWR", name, (x0 - 1, y0, x1, y1)),
        "one nm right": entry("VPWR", name, (x0, y0, x1 + 1, y1)),
        "not turned": entry("VPWR", name, (x0, 3780 + 39085, x1, 3780 + 45205)),
        "other macro": entry("VPWR", other.instance, good),
        "other net": entry("VGND", name, good),
        "other layer": entry("VPWR", name, good, layer="Metal3"),
        "no short": entry("VPWR", name, good, kind="Unconnected shape"),
        "a pin": entry("VPWR", name, good).replace("inst:", "iterm:"),
        "two sources": entry("VPWR", name, good).replace("inst:", "net:VGND inst:"),
        "empty box": entry("VPWR", name, (x0, y0, x0, y1)),
    }
    fine = entry("VPWR", name, good)
    assert module.count_violations("VPWR", "failed", fine, use, allowed) == (0, 1)
    missed = [
        key
        for key, report in bad.items()
        if module.count_violations("VPWR", "failed", fine + report + fine, use, allowed)
        != (1, 2)
    ]
    if module.count_violations("VPWR", "failed", fine, "GROUND", allowed) != (1, 0):
        missed.append("ground net in a power gap")
    if module.count_violations("VPWR", "failed", fine + "\tbbox = ?\n", use, allowed)[0] == 0:
        missed.append("unreadable entry")
    return missed


def test_everything_else_is_a_fault():
    assert forgiven() == []


BUGS = {
    "no upper limit": ("< box.y1 <= crossing.rect.y1", "< box.y1"),
    "no lower limit": ("crossing.rect.y0 <= box.y0 <", "box.y0 <"),
    "no left limit": ("crossing.rect.x0 <= box.x0 <", "box.x0 <"),
    "no right limit": ("< box.x1 <= crossing.rect.x1", "< box.x1"),
    "layer ignored": ("and match[7] == crossing.layer", ""),
    "use ignored": ("and use == crossing.use", ""),
    "kind ignored": ('or match[1] != "Shorts"', ""),
    "sources ignored": (
        'match[2].split() == [f"net:{net}", f"inst:{crossing.instance}"]',
        "True",
    ),
    "macro not turned": ('"FS": "MX"', '"FS": "R0"'),
    "unreadable entries dropped": ("return count - crossed, crossed", "return 0, crossed"),
}


@pytest.mark.parametrize("name", sorted(BUGS))
def test_planted_bug(name):
    old, new = BUGS[name]
    source = MODULE.read_text()
    assert source.count(old) == 1
    try:
        assert forgiven(load(source.replace(old, new))) != []
    except AssertionError:
        pass  # the good report was not understood any more, also noticed


def test_out_of_date_list_is_refused():
    for wrong in (GAP._replace(y0=38820), GAP._replace(macro="x"), GAP._replace(layer="Metal2")):
        with pytest.raises(ms.GridError):
            ms.find_crossings(wrong, LEF, [("u_pmem", 0, 0, "N")])
    with pytest.raises(ms.GridError):
        ms.find_crossings(GAP, LEF, [("u_pmem", 0, 0, "W")])
    for wrong in ("", "a Metal4 1 2", "a Metal4 1 2 abc", "a Metal4 1.0001 2 " + "0" * 64):
        with pytest.raises(ms.GridError):
            ms.read_open_gap(wrong)


def test_step(plugin, tmp_path):  # noqa: F811
    gds, lef = tmp_path / "m.gds", tmp_path / "m.lef"
    gds.write_bytes(b"layout")
    lef.write_text(LEF)
    place = SimpleNamespace(location=(230.4, 3.78), orientation=SimpleNamespace(value="FS"))
    macro = SimpleNamespace(gds=[gds], lef=[lef], instances={"u_pmem": place})
    seen = hashlib.sha256(b"layout").hexdigest()
    line = f"{GAP.macro} Metal4 38.825 45.465 {seen}"
    config = CONFIG | {"MACROS": {GAP.macro: macro}, "MACRO_POWER_OPEN_GAPS": [line]}
    box = crossings(proposed())[0].rect
    (tmp_path / "VPWR-grid-status.txt").write_text("failed: x\n")
    (tmp_path / "VPWR-grid-errors.rpt").write_text(entry("VPWR", "u_pmem", box))
    (tmp_path / "VGND-grid-status.txt").write_text("connected\n")
    (tmp_path / "VGND-grid-errors.rpt").write_text("")
    metric = "design__power_grid_violation__count"
    count = "design__power_grid_open_gap_crossing__count"
    metrics = plugin.CheckPowerGrid(config).run(None)[1]
    assert (metrics[metric], metrics[count]) == (0, 1)
    metrics = plugin.CheckPowerGrid(config | {"MACRO_POWER_OPEN_GAPS": None}).run(None)[1]
    assert (metrics[metric], metrics[count]) == (1, 0)
    gds.write_bytes(b"another layout")
    with pytest.raises(plugin.StepException, match="looked at"):
        plugin.CheckPowerGrid(config).run(None)
