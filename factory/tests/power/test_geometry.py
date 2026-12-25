# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
import random

import pytest
from judge import faults
from scenarios import GOOD, judge, problems, proposed
from world import DEF, DIE, TILE_PINS, H, W, World, load

ms = load()


def test_all_scenarios():
    """Every placement that must work does, every fault is refused."""
    assert list(problems(ms)) == []


def test_random_placements():
    """Any plan that is returned is good, wherever the macro is."""
    draw = random.Random(1)
    made = 0
    for _ in range(12):
        x = draw.randrange(0, (DIE[2] - W) // 5) * 5
        y = draw.randrange(0, (DIE[3] - H) // 5) * 5
        world = World([("m", x, y, draw.choice(["R0", "MX"]))])
        try:
            plan = world.plan(ms)
        except ms.GridError as error:
            assert "joined to no stripe" in str(error) or "beyond the ends" in str(error)
            continue
        made += 1
        assert judge(world, plan) == []
    assert made >= 6


def test_stacked_macros_share_stripes():
    one = World(GOOD["stacked, both FS"][:1]).plan(ms)
    two = World(GOOD["stacked, both FS"]).plan(ms)
    assert two.add_stripes == one.add_stripes


def test_proposed_placement():
    world = World(proposed())
    plan = world.plan(ms)
    assert [box[1] for box in world.boxes] == [3780, 3780]
    # The new stripes stay out of the x range of the tile's signal pins.
    assert min(w.rect.x0 for w in plan.add_stripes) > max(p[2] for p in TILE_PINS)
    # Most of the Metal4 above the macros stays free for signals.
    for box in world.boxes:
        inside = [w for w in plan.add_stripes if box[0] < w.rect.x0 < box[2]]
        used = sum(w.rect.x1 - w.rect.x0 for w in inside)
        assert len(inside) == 25 and used < 0.25 * W


def test_the_judge_sees_an_untouched_grid_as_bad():
    world = World(proposed())
    pieces = [(n, tuple(ls), r) for n, _, ls, r in world.pieces]
    text = "\n".join(faults(world.stripes, world.rails, pieces, world.placed))
    assert "is not full height" in text
    assert "has 0 stripes" in text


def test_place():
    rect = ms.Rect(10, 20, 30, 50)
    assert ms.place(rect, 100, 200, 1000, 2000, "R0") == (1010, 2020, 1030, 2050)
    assert ms.place(rect, 100, 200, 1000, 2000, "MX") == (1010, 2150, 1030, 2180)


def test_def_pins():
    assert ms.read_def_pins(DEF, "Metal4") == (1000, DIE, TILE_PINS)
    assert len(TILE_PINS) == 43
    assert ms.read_def_pins(DEF, "Metal2")[2] == []
    for old, new in [
        ("PINS 43 ;", "PINS 44 ;"),
        ("710140 ) N ;", "710140 ) S ;"),
        ("DIEAREA", "AREA"),
    ]:
        with pytest.raises(ms.GridError):
            ms.read_def_pins(DEF.replace(old, new), "Metal4")


ENTRY = "violation type: Unconnected shape\n\tsrcs: net:VPWR\n\tbbox = (1, 2) - (3, 4) on Layer Metal1\n"


def test_count_violations():
    assert ms.count_violations("VPWR", "connected\n", "\n") == (0, 0)
    assert ms.count_violations("VPWR", "failed: PSM-0069", ENTRY * 3) == (3, 0)
    for status, report in [
        ("", ""),
        ("connected", ENTRY),
        ("connected", "something else"),
        ("failed: PSM-0069", ""),
        ("failed: PSM-0069", "something else"),
    ]:
        with pytest.raises(ms.GridError):
            ms.count_violations("VPWR", status, report)
