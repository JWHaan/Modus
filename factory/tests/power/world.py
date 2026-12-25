# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""A stand-in for the design at the moment pdngen has finished.

Reads the macro LEF and the real tile DEF with its own small parsers and
imitates what pdngen draws: stripes cut at the macros, rails on the rows that
are left, and via stacks. It shares no code with macro_stripes.py.
"""

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCES = Path(__file__).resolve().parent / "sources"
PLUGIN = ROOT / "librelane_plugin_modus_power"
MODULE = PLUGIN / "macro_stripes.py"
PDK_LEF = (SOURCES / "RM_IHPSG13_1P_256x16_c2_bm_bist.lef").read_text()
LEF = (PLUGIN / "RM_IHPSG13_1P_256x16_c2_bm_bist_open.lef").read_text()  # the one that the flow uses
DEF = (SOURCES / "tt_block_8x4_pgvdd.def").read_text()
W, H = 236800, 118780
PIN_NET = {"VDD!": "VPWR", "VDDARRAY!": "VPWR", "VSS!": "VGND"}
STACK = ["Metal1", "Via1", "Metal2", "Via2", "Metal3", "Via3", "Metal4"]


def load(source=None):
    """Load macro_stripes.py, or a changed text of it, as a fresh module."""
    spec = importlib.util.spec_from_file_location("macro_stripes", MODULE)
    module = importlib.util.module_from_spec(spec)
    exec(compile(source or MODULE.read_text(), "macro_stripes.py", "exec"), module.__dict__)
    return module


def nm(text):
    return round(float(text) * 1000)


def read_lef(text=LEF):
    """Return ({pin: Metal4 rects}, Metal4 obstructions, {pin: Metal2 rects})."""
    supply, blocked, signal = {}, [], {}
    owner = layer = None
    for line in text.splitlines():
        words = line.split()
        if not words:
            continue
        if words[0] == "PIN":
            owner = words[1]
        elif words[0] == "OBS":
            owner = "OBS"
        elif words[0] == "LAYER":
            layer = words[1]
        elif words[0] == "RECT":
            rect = tuple(map(nm, words[1:5]))
            if owner == "OBS":
                if layer == "Metal4":
                    blocked.append(rect)
            elif layer == "Metal4":
                supply.setdefault(owner, []).append(rect)
            else:
                signal.setdefault(owner, []).append(rect)
    return supply, blocked, signal


def read_def():
    die = tuple(map(int, re.findall(r"-?\d+", DEF.split("DIEAREA")[1].split(";")[0])))
    rows = [int(y) for y in re.findall(r"ROW \S+ CoreSite 2880 (\d+) ", DEF)]
    pins = []
    for block in DEF.split("+ LAYER Metal4 ")[1:]:
        x0, y0, x1, y1, x, y = map(int, re.findall(r"-?\d+", block)[:6])
        pins.append((x + x0, y + y0, x + x1, y + y1))
    return die, rows, pins


SUPPLY, BLOCKED, SIGNAL = read_lef()
DIE, ROWS, TILE_PINS = read_def()
CORE = (2880, ROWS[0], 2880 + 3580 * 480, ROWS[-1] + 3780)


def put(rect, x, y, orient):
    x0, y0, x1, y1 = rect
    if orient == "MX":
        y0, y1 = H - y1, H - y0
    return (x0 + x, y0 + y, x1 + x, y1 + y)


def cut(span, holes):
    """Take holes out of an interval."""
    parts = [span]
    for low, high in holes:
        parts = [
            piece
            for a, b in parts
            for piece in ((a, min(b, low)), (max(a, high), b))
            if piece[0] < piece[1]
        ]
    return parts


def union(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def grid_of(boxes, pitch=50000, offset=10000, halo=10000):
    """What pdngen leaves: [(net, rect)] stripes and rails, and pieces."""
    stripes = []
    for net, first in (("VPWR", offset), ("VGND", offset + 4100)):
        for centre in range(CORE[0] + first, CORE[2], pitch):
            x0, x1 = centre - 1050, centre + 1050
            if x1 > DIE[2]:
                continue
            holes = [
                (b[1] - 210, b[3] + 210)
                for b in boxes
                if x0 < b[2] + 210 and b[0] - 210 < x1
            ]
            for y0, y1 in cut((CORE[1], CORE[3]), holes):
                stripes.append((net, (x0, y0, x1, y1)))
    row_spans = []
    for y in ROWS:
        holes = [
            (b[0] - halo, b[2] + halo)
            for b in boxes
            if y < b[3] + halo and b[1] - halo < y + 3780
        ]
        row_spans.append(cut((CORE[0], CORE[2]), holes))
    rails = []
    for i, y in enumerate([*ROWS, CORE[3]]):
        spans = (row_spans[i - 1] if i else []) + (
            row_spans[i] if i < len(ROWS) else []
        )
        net = "VPWR" if i % 2 else "VGND"
        rails += [(net, (a, y - 220, b, y + 220)) for a, b in union(spans)]
    pieces = []
    for net, (x0, y0, x1, y1) in stripes:
        for other, (a, low, b, high) in rails:
            if other == net and a <= x0 and x1 <= b and low < y1 and y0 < high:
                for i in (0, 2, 4):
                    pieces.append(
                        (net, f"via {STACK[i + 1]}", STACK[i : i + 3], (x0, low, x1, high))
                    )
                pieces.append(
                    (net, "metal Metal2", ["Metal2"], (x0 + 50, low + 20, x1 - 50, high - 20))
                )
    return stripes, rails, pieces


class World:
    """Placed macros plus everything make_plan needs, open to changes."""

    def __init__(self, placed, max_gap=25000, **grid):
        # placed: [(name, x, y, orient)] with orient R0 or MX
        self.placed = placed
        self.max_gap = max_gap
        self.min_ground = 2  # stripes in each third of the VSS! pins
        self.boxes = [(x, y, x + W, y + H) for _, x, y, _ in placed]
        self.stripes, self.rails, self.pieces = grid_of(self.boxes, **grid)
        self.tile_pins = list(TILE_PINS)
        self.pin_net = dict(PIN_NET)

    def plan(self, ms):
        def wires(items):
            return [ms.Wire(net, ms.Rect(*rect)) for net, rect in items]

        macros = []
        for name, x, y, orient in self.placed:
            box = ms.place(ms.Rect(0, 0, W, H), W, H, x, y, orient)

            def placed(rect):
                return ms.place(ms.Rect(*rect), W, H, x, y, orient)

            supplies = [
                ms.Supply(
                    pin,
                    "GROUND" if pin == "VSS!" else "POWER",
                    self.pin_net[pin],
                    placed(rect),
                )
                for pin, rects in SUPPLY.items()
                for rect in rects
            ]
            macros.append(ms.Macro(name, box, supplies, [placed(r) for r in BLOCKED]))
        rules = ms.Rules(
            die=ms.Rect(*DIE),
            dbu=1000,
            grid=5,
            spacing=240,
            max_gap=self.max_gap,
            stack_layers=frozenset(STACK),
            net_use={"VPWR": "POWER", "VGND": "GROUND"},
        )
        return ms.make_plan(
            wires(self.stripes),
            wires(self.rails),
            [
                ms.Piece(net, what, frozenset(layers), ms.Rect(*rect))
                for net, what, layers, rect in self.pieces
            ],
            macros,
            [ms.Rect(*pin) for pin in self.tile_pins],
            rules,
        )
