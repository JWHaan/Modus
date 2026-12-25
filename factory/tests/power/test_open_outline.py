# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""The outline (LEF) with the open gap: what it changes, and what OpenROAD says of the stripes over it.

VPWR-grid-errors.build2.rpt is the report of a real run, with the outline of the PDK.
"""

import re

from scenarios import proposed
from world import BLOCKED, LEF, PDK_LEF, SOURCES, SUPPLY, H, World, load, read_lef

ms = load()
REAL = (SOURCES / "VPWR-grid-errors.build2.rpt").read_text()


def shorts(blocked):
    """The shorts that OpenROAD's grid check finds: stripe metal on an obstruction and on no pin (pins grown by 1 nm)."""
    found = set()
    wires = [(w.net, tuple(w.rect)) for w in World(proposed()).plan(ms).stripes]
    for name, x, y, orient in proposed():

        def put(r):
            low, high = (r[1], r[3]) if orient == "R0" else (H - r[3], H - r[1])
            return r[0] + x, low + y, r[2] + x, high + y

        pins = sorted((put(r) for rects in SUPPLY.values() for r in rects), key=lambda p: p[1])
        for net, box in wires:
            for a in map(put, blocked):
                x0, x1 = max(a[0], box[0]), min(a[2], box[2])
                y0, y1 = max(a[1], box[1]), min(a[3], box[3])
                if x0 >= x1:
                    continue
                for p in pins:
                    if p[0] - 1 <= x0 and x1 <= p[2] + 1 and p[1] - 1 <= y0:
                        y0 = max(y0, p[3] + 1)
                    elif p[0] - 1 <= x0 and x1 <= p[2] + 1 and p[1] - 1 < y1:
                        y1 = p[1] - 1
                if y0 < y1:
                    found.add((net, name, (x0, y0, x1, y1)))
    return found


def test_the_real_report_is_understood():
    """With the outline of the PDK the stripes are 20 shorts, and this model of the check finds the same 20 as OpenROAD."""
    entries = re.findall(r"Shorts\n\tsrcs: inst:(\w+) net:(\w+)\n\tbbox = \((\S+), (\S+)\) - \((\S+), (\S+)\) on Layer Metal4\n", REAL)
    boxes = {(net, name, tuple(round(float(v) * 1000) for v in box)) for name, net, *box in entries}
    assert len(entries) == len(boxes) == 20
    assert boxes == shorts(read_lef(PDK_LEF)[1])
    assert ms.count_violations("VPWR", "failed: PSM-0069", REAL) == 20


def test_no_short_with_the_open_outline():
    assert shorts(BLOCKED) == set()


def test_only_the_strips_over_the_supply_columns_are_open():
    """Everything but Metal4 obstructions is the PDK's text. The area that is no longer blocked: 16 strips over the POWER columns in the gap, 0.26 um wider."""
    body = LEF[LEF.index("# ------") :]
    changed = {line for line in body.splitlines() if line not in set(PDK_LEF.splitlines())}
    gone = {line for line in PDK_LEF.splitlines() if line not in set(body.splitlines())}
    assert (len(changed), len(gone)) == (32, 16)
    assert body.count("\n") == PDK_LEF.count("\n") + 16
    supply, before, _ = read_lef(PDK_LEF)
    supply_now, after, _ = read_lef(LEF)
    assert supply == supply_now
    columns = {(r[0], r[2]) for pin in ("VDD!", "VDDARRAY!") for r in supply[pin] if 38825 in (r[1], r[3]) or 45465 in (r[1], r[3])}
    assert len(columns) == 16
    opened = []
    for box in set(before) - set(after):
        parts = sorted(r for r in set(after) - set(before) if box[0] <= r[0] and r[2] <= box[2])
        assert len(parts) == 2 and (parts[0][0], parts[1][2]) == (box[0], box[2])
        assert {(r[1], r[3]) for r in (*parts, box)} == {(39085, 45205)}
        opened.append((parts[0][2] + 260, parts[1][0] - 260))
    assert sorted(opened) == sorted(columns)
