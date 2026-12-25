# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""Judge a finished grid from the LEF and the DEF alone.

Nothing here calls or copies macro_stripes.py. `faults` returns a list of
plain sentences; an empty list means the grid is good.
"""

from world import BLOCKED, CORE, DIE, PIN_NET, STACK, SUPPLY, TILE_PINS, put

SPACE = 240  # Metal4 wider than 0.39 um beside metal longer than 1 um


def gap(a, b):
    """Distance of two rectangles, 0 if they touch or overlap."""
    dx = max(a[0] - b[2], b[0] - a[2], 0)
    dy = max(a[1] - b[3], b[1] - a[3], 0)
    return max(dx, dy) if not (dx and dy) else (dx * dx + dy * dy) ** 0.5


def overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


# The supply regions, read off the LEF by hand: x range of the pins in the
# macro, and whether the pin ends before the middle of the macro.
REGIONS = [
    ("VDDARRAY!", 0, 90000),
    ("VDDARRAY!", 150000, 236800),
    ("VDD!", 0, 90000),
    ("VDD!", 100000, 133000),
    ("VDD!", 150000, 236800),
    ("VSS!", 0, 95000),
    ("VSS!", 98000, 138000),
    ("VSS!", 145000, 236800),
]
# The widest step between two neighbour columns of one net, from the LEF.
WIDEST_STEP = 21180


def gaps(stripes, placed):
    """The gaps between VDD! and VDDARRAY! that the stripes cross."""
    found = set()
    for name, x, y, orient in placed:
        for lower in SUPPLY["VDD!"]:
            if lower[3] < 118780:
                gap_box = put((lower[0], lower[3], lower[2], 45465), x, y, orient)
                for _, r in stripes:
                    if overlap(r, gap_box):
                        found.add((name, (r[0], gap_box[1], r[2], gap_box[3])))
    return found


def faults(stripes, rails, pieces, placed, extra_pins=(), max_gap=25000, min_ground=2):
    """stripes, rails: [(net, rect)]; pieces: [(net, layers, rect)]."""
    bad = []
    if len(set(stripes)) != len(stripes):
        bad.append("a stripe is there twice")
    for net, rect in stripes:
        x0, y0, x1, y1 = rect
        if x1 - x0 < 2100:
            bad.append(f"stripe {rect} is too narrow")
        if y0 > 10000 or DIE[3] - y1 > 10000 or y0 < 0 or y1 > DIE[3]:
            bad.append(f"stripe {rect} is not full height")
        if x0 < 0 or x1 > DIE[2]:
            bad.append(f"stripe {rect} is outside the die")
        if any(value % 5 for value in rect):
            bad.append(f"stripe {rect} is off grid")
        for pin in [*TILE_PINS, *extra_pins]:
            if gap(rect, pin) < SPACE:
                bad.append(f"stripe {rect} is too close to tile pin {pin}")
    ordered = sorted(rect for _, rect in stripes)
    for a, b in zip(ordered, ordered[1:]):
        if b[0] - a[2] < SPACE:
            bad.append(f"stripes {a} and {b} are too close")

    for name, x, y, orient in placed:
        pins = [
            (pin, put(rect, x, y, orient))
            for pin, rects in SUPPLY.items()
            for rect in rects
        ]
        walls = [put(rect, x, y, orient) for rect in BLOCKED]
        for net, rect in stripes:
            for pin, shape in pins:
                if overlap(rect, shape) and PIN_NET[pin] != net:
                    bad.append(f"{net} stripe {rect} shorts {name}/{pin}")
            inside = any(
                PIN_NET[pin] == net and s[0] <= rect[0] and rect[2] <= s[2]
                for pin, s in pins
            )
            for wall in walls:
                if gap(rect, wall) < SPACE and not (
                    inside and wall[0] < rect[0] and rect[2] < wall[2]
                ):
                    bad.append(f"stripe {rect} is on blocked metal of {name}")
        for pin, low, high in REGIONS:
            region = [
                put(r, x, y, orient) for r in SUPPLY[pin] if low <= r[0] and r[2] <= high
            ]
            hit = [
                s
                for s in region
                if any(
                    net == PIN_NET[pin]
                    and s[0] <= r[0]
                    and r[2] <= s[2]
                    and r[1] <= s[1]
                    and s[3] <= r[3]
                    for net, r in stripes
                )
            ]
            # VSS! has the same pins everywhere, so it is one region in the LEF.
            # It is judged in three parts, which may have fewer stripes each.
            if len(hit) < (min_ground if pin == "VSS!" else 3):
                bad.append(f"{name}/{pin} region at {low} has {len(hit)} stripes")
        for net in ("VPWR", "VGND"):
            here = sorted(
                r[0] for n, r in stripes if n == net and x <= r[0] and r[2] <= x + 236800
            )
            if any(b - a > max(max_gap, WIDEST_STEP) for a, b in zip(here, here[1:])):
                bad.append(f"{name} has too wide a hole between {net} stripes")
        for _, _, rect in pieces:
            if overlap(rect, (x, y, x + 236800, y + 118780)):
                bad.append(f"via {rect} lies on {name}")

    if len({(n, tuple(ls), r) for n, ls, r in pieces}) != len(pieces):
        bad.append("a via is there twice")
    joined, used = set(), 0
    by_place = {}
    for net, layers, rect in pieces:
        by_place.setdefault((net, (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2), []).append(layers)
    for net, stripe in stripes:
        for rail_net, rail in rails:
            if net != rail_net or rail[0] > stripe[0] or rail[2] < stripe[2]:
                continue
            place = (net, (stripe[0] + stripe[2]) // 2, (rail[1] + rail[3]) // 2)
            stack = by_place.get(place, [])
            if {layer for layers in stack for layer in layers} != set(STACK):
                bad.append(f"{net} stripe at {stripe[0]} misses the rail at {rail[1]}")
            else:
                joined.add((rail_net, rail))
                used += len(stack)
    if used != len(pieces):
        bad.append(f"{len(pieces) - used} via pieces are on no crossing")
    for rail in rails:
        if rail not in joined:
            bad.append(f"rail {rail} has no power")
    if any(CORE[1] < r[1] or r[3] < CORE[3] for _, r in stripes):
        bad.append("a stripe does not reach all rails")
    return bad
