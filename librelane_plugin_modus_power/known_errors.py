# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""Compare a Magic DRC report with the errors that are known and signed.

known_magic_errors.rpt is Magic's own report of a layout in which every error
lay inside the two memories. The comparison is exact and works both ways: an
error in a place that the list does not have is new, and a place of the list
without an error is missing. Neither is forgiven, wherever it lies.

Magic cuts the area of an error into boxes, and where it cuts depends on what
lies around. So the places are compared as areas, rule by rule and to the
nanometre, and not as lines of text. No library is needed.
"""

import re
from collections import defaultdict
from decimal import Decimal

BOX = re.compile(r" (-?\d+\.\d{3})um (-?\d+\.\d{3})um (-?\d+\.\d{3})um (-?\d+\.\d{3})um")
COUNT = re.compile(r"\[INFO\] COUNT: (\d+)")
LINE = "-" * 40
TILE = 5000  # nanometres; only makes the search fast


class ReportError(Exception):
    """The report cannot be read, so nothing is known about the layout."""


def read_report(text):
    """Return (cell, {rule: [box]}, number of boxes); boxes in nanometres.

    Every line must be understood. The count that Magic writes at the end
    shows that the report is whole.
    """
    lines = text.splitlines()
    if len(lines) < 2 or not lines[0].strip() or lines[1] != LINE:
        raise ReportError("the report does not begin with the name of a cell")
    boxes, rule, total, at = {}, None, 0, 2
    while at < len(lines) and not lines[at].startswith("[INFO]"):
        if at + 1 >= len(lines) or lines[at + 1] != LINE or BOX.fullmatch(lines[at]):
            raise ReportError(f"line {at + 1} is not the name of a rule: {lines[at]!r}")
        rule, at = lines[at], at + 2
        found = boxes.setdefault(rule, [])
        while at < len(lines) and lines[at] != LINE:
            match = BOX.fullmatch(lines[at])
            if not match:
                raise ReportError(f"line {at + 1} is not a box: {lines[at]!r}")
            box = tuple(int(Decimal(value) * 1000) for value in match.groups())
            if box[0] >= box[2] or box[1] >= box[3]:
                raise ReportError(f"line {at + 1} is a box without an area: {lines[at]!r}")
            found.append(box)
            total, at = total + 1, at + 1
        if at == len(lines) or not found:
            raise ReportError(f"the list of {rule!r} is empty or has no end")
        at += 1
    counted = COUNT.fullmatch(lines[at]) if at < len(lines) else None
    if not counted or int(counted[1]) != total:
        raise ReportError(f"the report has {total} boxes, and its count does not say so")
    if any(line.strip() and not line.startswith("[INFO] Should be") for line in lines[at + 1 :]):
        raise ReportError("the report goes on after its count")
    return lines[0].strip(), boxes, total


def tiles(box):
    """Yield the squares of a coarse grid that a box touches, each with the part of the box in it."""
    for x in range(box[0] // TILE, (box[2] - 1) // TILE + 1):
        for y in range(box[1] // TILE, (box[3] - 1) // TILE + 1):
            left, low = max(box[0], x * TILE), max(box[1], y * TILE)
            yield (x, y), (left, low, min(box[2], (x + 1) * TILE), min(box[3], (y + 1) * TILE))


def cut_out(box, hole):
    """Return the parts of a box that lie outside another one."""
    x0, y0, x1, y1 = box
    a0, b0, a1, b1 = max(x0, hole[0]), max(y0, hole[1]), min(x1, hole[2]), min(y1, hole[3])
    if a0 >= a1 or b0 >= b1:
        return [box]
    parts = [(x0, y0, x1, b0), (x0, b1, x1, y1), (x0, b0, a0, b1), (a1, b0, x1, b1)]
    return [part for part in parts if part[0] < part[2] and part[1] < part[3]]


def is_covered(box, index):
    """True if no part of the box is left. Stops at the first square with a rest, so a huge box costs little."""
    for tile, piece in tiles(box):
        rest = [piece]
        for hole in index.get(tile, ()):
            rest = [part for old in rest for part in cut_out(old, hole)]
        if rest:
            return False
    return True


def uncovered(boxes, cover):
    """Return the boxes that do not lie wholly on the area of `cover`."""
    left = sorted(set(boxes) - set(cover))
    if not left:
        return []
    index = defaultdict(list)
    for box in set(cover):
        for tile, _ in tiles(box):
            index[tile].append(box)
    return [box for box in left if not is_covered(box, index)]


def compare(report, known):
    """Return (new, missing), each a list of (rule, box), of two report texts."""
    (cell, seen, _), (known_cell, listed, _) = read_report(report), read_report(known)
    if cell != known_cell:
        raise ReportError(f"the report is about {cell}, the list about {known_cell}")
    rules = sorted(set(seen) | set(listed))
    new = [(r, box) for r in rules for box in uncovered(seen.get(r, []), listed.get(r, []))]
    missing = [(r, box) for r in rules for box in uncovered(listed.get(r, []), seen.get(r, []))]
    return new, missing
