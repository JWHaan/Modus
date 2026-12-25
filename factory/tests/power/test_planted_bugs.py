# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""Plant bugs in macro_stripes.py. The scenarios must notice every one.

test_geometry.py shows that the same scenarios find nothing without a bug.
"""

import pytest
from scenarios import problems
from world import MODULE, load

BUGS = {
    "wrong polarity": (
        "Wire(column.net, Rect(left, bottom, left + width, top))",
        "Wire({'VPWR': 'VGND', 'VGND': 'VPWR'}[column.net], Rect(left, bottom, left + width, top))",
    ),
    "wrong polarity, own check gone too": (
        "added[stripe] = True",
        "added[stripe._replace(net={'VPWR': 'VGND', 'VGND': 'VPWR'}[stripe.net])] = True",
    ),
    "polarity of the pins not checked": (
        "if rules.net_use.get(supply.net) != supply.use:",
        "if False:",
    ),
    "pin on no net accepted": (
        "if not supply.net:",
        "if False:",
    ),
    "stripe one micron to the side, unchecked": (
        "added[stripe] = True",
        "added[stripe._replace(rect=stripe.rect.moved_x(1000))] = True",
    ),
    "stripe on the left edge of the column": (
        "left = centre - width // 2",
        "left = column.x0 - 300",
    ),
    "stripe over obstruction allowed": (
        'return f"over {macro.name} but not inside a {stripe.net} column"',
        "continue",
    ),
    "FS macro read as N": (
        "rect.x0 + x, y + height - rect.y1, rect.x1 + x, y + height - rect.y0",
        "rect.x0 + x, y + rect.y0, rect.x1 + x, y + rect.y1",
    ),
    "all orientations accepted": (
        'raise GridError(f"macro orientation {orient} is not supported, use N or FS")',
        "return Rect(rect.x0 + x, rect.y0 + y, rect.x1 + x, rect.y1 + y)",
    ),
    "one array forgotten": (
        "return regions\n",
        "return regions[:-1]\n",
    ),
    "regions not told apart": (
        "if column.pins != before:",
        "if before is None:",
    ),
    "last column of a region skipped": (
        "while chosen[-1] != usable[-1]:",
        "while len(usable) > 5 and chosen[-1] < usable[-3]:",
    ),
    "one stripe per region is enough": (
        "MIN_STRIPES = 3",
        "MIN_STRIPES = 1",
    ),
    "gap rule ignored": (
        "if chosen[-1] < x <= chosen[-1] + max_gap",
        "if chosen[-1] < x",
    ),
    "short parts left beside the macro": (
        "(removed if near else kept).append(stripe)",
        "(removed if near and stripe.rect.y0 < near[0].box.y0 else kept).append(stripe)",
    ),
    "short parts left and accepted": (
        "        if not full_height(stripe.rect, rules):",
        "        if False:",
    ),
    "macro beside a stripe not seen": (
        "if stripe.rect.x0 - rules.spacing < macro.box.x1",
        "if stripe.rect.x0 > macro.box.x1",
    ),
    "stripes too short": (
        "bottom = min(stripe.rect.y0 for stripe in kept)",
        "bottom = min(stripe.rect.y0 for stripe in kept) + 50000",
    ),
    "a stripe drawn twice": (
        "stripes=kept + added,",
        "stripes=kept + added + added[:1],",
    ),
    "double shapes accepted": (
        "if len(set(wires)) != len(wires):",
        "if False:",
    ),
    "old vias left behind": (
        "kept_pieces = [piece for stripe in kept for piece in old_groups[stripe]]",
        "kept_pieces = list(pieces)",
    ),
    "new stripes not joined to rails": (
        "pieces=kept_pieces + new_pieces,",
        "pieces=kept_pieces,",
    ),
    "vias shifted": (
        "dx = stripe.rect.x0 - old.rect.x0",
        "dx = stripe.rect.x0 - old.rect.x0 + 500",
    ),
    "part of the via stack is enough": (
        "return rules.stack_layers <= layers",
        "return bool(layers)",
    ),
    "rails without power accepted": (
        "check_rails(rails, group_pieces(plan.stripes, plan.pieces), rules)",
        "pass",
    ),
    "tile pins ignored": (
        "if any(near.overlaps(pin) for pin in tile_pins):",
        "if False:",
    ),
    "spacing to other new stripes ignored": (
        "if right.rect.x0 - left.rect.x1 < rules.spacing:",
        "if False:",
    ),
    "off grid macro accepted": (
        "if any(value % rules.grid for value in macro.box):",
        "if False:",
    ),
    "macro beyond the stripes accepted": (
        "if macro.box.y0 < bottom or macro.box.y1 > top:",
        "if False:",
    ),
    "narrow stripes accepted": (
        "if width < PRECHECK_MIN_WIDTH * rules.dbu:",
        "if False:",
    ),
}


@pytest.mark.parametrize("name", BUGS)
def test_bug_is_caught(name):
    old, new = BUGS[name]
    source = MODULE.read_text()
    assert source.count(old) == 1
    caught = next(problems(load(source.replace(old, new))), None)
    print(f"{name}: {caught}")
    assert caught
