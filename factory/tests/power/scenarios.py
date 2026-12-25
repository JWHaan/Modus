# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""Placements that must work, and faults that must be refused."""

import json

from judge import faults, gaps
from world import PLUGIN, W, World

ORIENT = {"N": "R0", "FS": "MX"}


def proposed():
    """The placement of config_fragment.json."""
    config = json.loads((PLUGIN / "config_fragment.json").read_text())
    (macro,) = config["MACROS"].values()
    return [
        (name, *(round(v * 1000) for v in inst["location"]), ORIENT[inst["orientation"]])
        for name, inst in macro["instances"].items()
    ]


def pair(x0, y0, o0, x1, y1, o1):
    return [("u_pmem", x0, y0, o0), ("u_dmem", x1, y1, o1)]


BESIDE = 230400 + W + 19520
GOOD = {
    "proposed": proposed(),
    "beside, N": pair(230400, 480060, "R0", BESIDE, 480060, "R0"),
    "beside, mixed": pair(230400, 120960, "R0", BESIDE, 120960, "MX"),
    "beside, other heights": pair(230400, 3780, "MX", 528480, 245700, "R0"),
    "beside, wide gap": pair(230400, 3780, "MX", 828480, 3780, "MX"),
    "stacked, face to face": pair(230400, 3780, "MX", 230400, 200340, "R0"),
    "stacked, both FS": pair(230400, 3780, "MX", 230400, 200340, "MX"),
    "stacked, both N": pair(1280160, 102060, "R0", 1280160, 302400, "R0"),
    "one macro, N": [("u_pmem", 830400, 302400, "R0")],
    "one macro, off the row grid": [("u_pmem", 830405, 302405, "MX")],
}


def judge(world, plan):
    """Judge a plan by its finished grid, and check the change lists too."""
    stripes = [(w.net, tuple(w.rect)) for w in plan.stripes]
    pieces = [(p.net, tuple(sorted(p.layers)), tuple(p.rect)) for p in plan.pieces]
    bad = faults(
        stripes,
        world.rails,
        pieces,
        world.placed,
        world.tile_pins,
        world.max_gap,
        world.min_ground,
    )
    # The report must name every gap in the pins that a new stripe crosses.
    if {(n, tuple(r)) for n, r in plan.bridges} != gaps(stripes, world.placed):
        bad.append("the list of crossed gaps is wrong")
    # Applying the changes to what was there must give the finished grid.
    applied = list(world.stripes)
    for wire in plan.remove_stripes:
        applied.remove((wire.net, tuple(wire.rect)))
    applied += [(w.net, tuple(w.rect)) for w in plan.add_stripes]
    if sorted(applied) != sorted(stripes):
        bad.append("the stripe changes do not lead to the finished grid")
    count = len(world.pieces) - len(plan.remove_pieces) + len(plan.add_pieces)
    gone = {(p.net, p.what, tuple(p.rect)) for p in plan.remove_pieces}
    old = {(n, w, r) for n, w, _, r in world.pieces}
    left = (old - gone) | {(p.net, p.what, tuple(p.rect)) for p in plan.add_pieces}
    if count != len(plan.pieces) or left != {
        (p.net, p.what, tuple(p.rect)) for p in plan.pieces
    }:
        bad.append("the via changes do not lead to the finished grid")
    return bad


def one(**grid):
    return World([("u_pmem", 830400, 302400, "R0")], **grid)


def swapped():
    world = one()
    world.pin_net = {"VDD!": "VGND", "VDDARRAY!": "VGND", "VSS!": "VPWR"}
    return world


def unconnected():
    world = one()
    world.pin_net["VDDARRAY!"] = ""
    return world


def pins_over(x0, x1):
    """Tile pins across the top of some columns, where the stripes end."""
    world = one()
    world.tile_pins += [
        (x, 706000, x + 300, 707000) for x in range(830400 + x0, 830400 + x1, 1000)
    ]
    return world


def short_stripe():
    world = one()
    net, (x0, y0, x1, y1) = world.stripes[0]
    world.stripes[0] = (net, (x0, y0, x1, y1 - 50000))
    return world


def twice():
    world = one()
    world.pieces.append(world.pieces[0])
    return world


def broken_vias(layer):
    world = one()
    world.pieces = [p for p in world.pieces if p[1] != f"via {layer}"]
    return world


def loose_via():
    world = one()
    net, what, layers, (x0, y0, x1, y1) = world.pieces[0]
    world.pieces.append((net, what, layers, (x0 + 20000, y0, x1 + 20000, y1)))
    return world


def rail_in_macro():
    world = one()
    world.rails.append(("VPWR", (830000, 310000, 900000, 310440)))
    return world


# name: (function that makes the world, part of the message it must give)
REFUSED = {
    "orientation S": (lambda: World([("m", 830400, 302400, "R180")]), "orientation"),
    "orientation FN": (lambda: World([("m", 830400, 302400, "MY")]), "orientation"),
    "off grid in x": (lambda: World([("m", 830402, 302400, "R0")]), "off the manu"),
    "off grid in y": (lambda: World([("m", 830400, 302401, "R0")]), "off the manu"),
    "outside the die": (lambda: World([("m", 1600000, 302400, "R0")]), "inside the die"),
    "below the stripes": (lambda: World([("m", 830400, 3000, "R0")]), "beyond the ends"),
    "macros overlap": (
        lambda: World(pair(830400, 302400, "R0", 900000, 302400, "R0")),
        "overlap",
    ),
    "stack out of line": (
        lambda: World(pair(830400, 102060, "R0", 836020, 302400, "R0")),
        "not inside a",
    ),
    "stack nearly in line": (
        lambda: World(pair(830400, 102060, "R0", 830700, 302400, "R0")),
        "too close",
    ),
    "rails without a stripe": (
        lambda: World(pair(230400, 3780, "MX", 230400 + W + 25000, 3780, "MX")),
        "joined to no stripe",
    ),
    "polarity swapped": (swapped, "polarity"),
    "supply pin on no net": (unconnected, "on no net"),
    "control region blocked": (lambda: pins_over(103000, 134000), "cannot power"),
    "array region blocked": (lambda: pins_over(3000, 86000), "cannot power"),
    "half an array blocked": (lambda: pins_over(3000, 70000), "cannot power"),
    "hole in the ground region": (lambda: pins_over(40000, 150000), "cannot power"),
    "short stripe left": (short_stripe, "short"),
    "via twice": (twice, "twice"),
    "via stack without Via2": (lambda: broken_vias("Via2"), "no whole via stack"),
    "via on no stripe": (loose_via, "on no stripe"),
    "rail runs into macro": (rail_in_macro, "runs into"),
    "narrow stripes": (lambda: narrow(), "too narrow"),
    "one net has no stripe": (lambda: no_ground(), "whole stripe"),
}


def narrow():
    world = one()
    world.stripes = [(n, (a, b, c - 100, d)) for n, (a, b, c, d) in world.stripes]
    return world


def no_ground():
    world = one()
    world.stripes = [s for s in world.stripes if s[0] == "VPWR"]
    return world


def blocked_columns():
    """Two tile pins block the preferred columns; the neighbours must be used."""
    world = one()
    for x in (830400 + 49220, 830400 + 77320):
        world.tile_pins.append((x + 1000, 706000, x + 1300, 707000))
    return world


def dense():
    """The smallest gap that the macro allows."""
    return World([("u_pmem", 830400, 302400, "R0")], max_gap=15450)


def sparse():
    """With a wide gap, three stripes per region are still needed."""
    world = World([("u_pmem", 830400, 302400, "R0")], max_gap=50000)
    world.min_ground = 1  # the ground pins are one region across the macro
    return world


SPECIAL = {"blocked columns": blocked_columns, "dense": dense, "sparse": sparse}


WORLDS = {}


def world_for(name):
    """Make each world once. No plan changes a world."""
    if name not in WORLDS:
        if name in GOOD:
            WORLDS[name] = World(GOOD[name])
        else:
            WORLDS[name] = (SPECIAL.get(name) or REFUSED[name][0])()
    return WORLDS[name]


def problems(ms):
    """Run everything with a macro_stripes module; yield what is wrong."""
    for name, (_, message) in REFUSED.items():
        try:
            world_for(name).plan(ms)
            yield f"{name}: was not refused"
        except ms.GridError as error:
            if message not in str(error):
                yield f"{name}: refused for another reason: {error}"
        except Exception as error:
            yield f"{name}: {type(error).__name__}: {error}"
    for name in [*SPECIAL, *GOOD]:
        world = world_for(name)
        try:
            bad = judge(world, world.plan(ms))
        except Exception as error:  # a planted bug may raise anything
            bad = [f"{type(error).__name__}: {error}"]
        if bad:
            yield f"{name}: {bad[0]} ({len(bad)} faults)"
