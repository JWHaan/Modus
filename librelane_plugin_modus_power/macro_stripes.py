# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""Work out which Metal4 stripes power the hard macros of a tile.

This module only does geometry. It knows nothing about OpenROAD, so it can be
tested with plain Python. All lengths are database units (1000 per micron
here). `make_plan` returns what to remove and what to draw, or raises
GridError. It never returns a plan that breaks a rule.

Words used here:
  stripe  a vertical power wire on the stripe layer (Metal4)
  rail    a horizontal standard cell power wire on the rail layer (Metal1)
  piece   one via, or one metal patch, of the via stack that joins the two
  column  the supply pins of a macro that lie above each other, on one net
  region  neighbouring columns of a macro that hold the same pins
"""

import re
from collections import defaultdict
from decimal import Decimal
from typing import NamedTuple

# Limits of Tiny Tapeout's precheck (pin_check.py, tech_data.py), in microns.
PRECHECK_MIN_WIDTH = 2.1
PRECHECK_MAX_END_GAP = 10

# Every region of a macro gets at least this many stripes.
MIN_STRIPES = 3


class GridError(Exception):
    """The power grid cannot be made as required."""


class Rect(NamedTuple):
    x0: int
    y0: int
    x1: int
    y1: int

    def overlaps(self, other):
        """True if both share some area. Touching edges do not count."""
        return (
            self.x0 < other.x1
            and other.x0 < self.x1
            and self.y0 < other.y1
            and other.y0 < self.y1
        )

    def grown(self, by):
        return Rect(self.x0 - by, self.y0 - by, self.x1 + by, self.y1 + by)

    def moved_x(self, dx):
        return Rect(self.x0 + dx, self.y0, self.x1 + dx, self.y1)


class Wire(NamedTuple):
    net: str
    rect: Rect


class Piece(NamedTuple):
    net: str
    what: str  # a name the caller uses to make the same thing again
    layers: frozenset  # names of the layers it has metal or cuts on
    rect: Rect


class Supply(NamedTuple):
    pin: str
    use: str  # POWER or GROUND, from the macro's LEF
    net: str  # the net the pin is connected to, "" if none
    rect: Rect  # placed in the tile


class Macro(NamedTuple):
    name: str
    box: Rect
    supplies: list  # of Supply, on the stripe layer
    blocked: list  # of Rect: obstructions and signal pins on the stripe layer


class Rules(NamedTuple):
    die: Rect
    dbu: int  # database units per micron
    grid: int  # manufacturing grid
    spacing: int  # stripe layer, for long wires of the stripe's width
    max_gap: int  # longest distance between two stripes in a region
    stack_layers: frozenset  # layers a complete via stack must have
    net_use: dict  # net name -> POWER or GROUND


class Column(NamedTuple):
    net: str
    x0: int
    x1: int
    pins: tuple  # of (y0, y1, pin name), from bottom to top


class Plan(NamedTuple):
    stripes: list  # of Wire: every stripe of the finished grid
    pieces: list  # of Piece: every via piece of the finished grid
    remove_stripes: list  # of Wire
    remove_pieces: list  # of Piece
    add_stripes: list  # of Wire
    add_pieces: list  # of Piece
    bridges: list  # of (macro name, Rect): stripe metal between two pins


def place(rect, width, height, x, y, orient):
    """Move a rectangle of a macro to where it lies in the tile.

    (x, y) is the lower left corner of the placed macro. Only N (R0) and FS
    (MX, upside down) keep the columns vertical and in the same x order.
    """
    if orient == "R0":
        return Rect(rect.x0 + x, rect.y0 + y, rect.x1 + x, rect.y1 + y)
    if orient == "MX":
        return Rect(
            rect.x0 + x, y + height - rect.y1, rect.x1 + x, y + height - rect.y0
        )
    raise GridError(f"macro orientation {orient} is not supported, use N or FS")


def read_def_pins(text, layer):
    """Return (dbu, die, pin rectangles on layer) of a template DEF.

    The signal pins are not in the database yet when the grid is made, so
    they are read from the same DEF template that will place them later.
    """
    units = re.search(r"^UNITS DISTANCE MICRONS (\d+) ;", text, re.M)
    die = re.search(
        r"^DIEAREA \( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \) ;", text, re.M
    )
    pins = re.search(r"^PINS (\d+) ;(.*?)^END PINS", text, re.M | re.S)
    if not (units and die and pins):
        raise GridError("the DEF template has no UNITS, DIEAREA or PINS")
    found = re.findall(
        r"\+ LAYER (\S+) \( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \)\s*"
        r"\+ (?:PLACED|FIXED) \( (-?\d+) (-?\d+) \) (\S+) ;",
        pins[2],
    )
    if len(found) != int(pins[1]):
        raise GridError(
            f"the DEF template has {pins[1]} pins but {len(found)} were understood"
        )
    rects = []
    for name, *numbers, orient in found:
        if orient != "N":
            raise GridError(f"pin orientation {orient} in the DEF template")
        x0, y0, x1, y1, x, y = map(int, numbers)
        if name == layer:
            rects.append(Rect(x + x0, y + y0, x + x1, y + y1))
    return int(units[1]), Rect(*map(int, die.groups())), rects


def find_columns(macro, rules):
    """Group the supply pins of a macro into columns, from left to right."""
    by_x = defaultdict(list)
    for supply in macro.supplies:
        if not supply.net:
            raise GridError(
                f"{macro.name}/{supply.pin} is on no net, see PDN_MACRO_CONNECTIONS"
            )
        if rules.net_use.get(supply.net) != supply.use:
            raise GridError(
                f"wrong polarity: {supply.use} pin {macro.name}/{supply.pin} "
                f"is on net {supply.net}"
            )
        by_x[supply.rect.x0, supply.rect.x1].append(supply)
    columns = []
    for (x0, x1), supplies in sorted(by_x.items()):
        nets = {supply.net for supply in supplies}
        if len(nets) != 1:
            raise GridError(f"{macro.name} has a column with nets {sorted(nets)}")
        pins = sorted((s.rect.y0, s.rect.y1, s.pin) for s in supplies)
        columns.append(Column(nets.pop(), x0, x1, tuple(pins)))
    for left, right in zip(columns, columns[1:]):
        if left.x1 > right.x0:
            raise GridError(f"{macro.name} has supply columns that overlap")
    for use in ("POWER", "GROUND"):
        if use not in {supply.use for supply in macro.supplies}:
            raise GridError(f"{macro.name} has no {use} pin on the stripe layer")
    return columns


def find_regions(columns):
    """Split the columns into regions, for each net on its own.

    Two neighbours of one net are in the same region when they hold the same
    pins at the same height. The two bit cell arrays become two regions
    because the columns of the control part, with other pins, lie between.
    """
    regions = []
    for net in sorted({column.net for column in columns}):
        before = None
        for column in columns:
            if column.net != net:
                continue
            if column.pins != before:
                regions.append([])
            regions[-1].append(column)
            before = column.pins
    return regions


def stripe_problem(stripe, macros, tile_pins, kept, rules):
    """Say why a stripe may not be drawn, or return None if it may."""
    near = stripe.rect.grown(rules.spacing)
    die = rules.die
    if stripe.rect.x0 < die.x0 or stripe.rect.x1 > die.x1:
        return "outside the die"
    if stripe.rect.x0 % rules.grid or stripe.rect.x1 % rules.grid:
        return "off the manufacturing grid"
    if any(near.overlaps(pin) for pin in tile_pins):
        return "too close to a signal pin of the tile"
    if any(near.overlaps(other.rect) for other in kept):
        return "too close to another stripe"
    for macro in macros:
        if not near.overlaps(macro.box):
            continue
        column = column_around(stripe, macro, rules)
        if column is None:
            return f"over {macro.name} but not inside a {stripe.net} column"
        # The column must be supply metal at both edges of the macro. What
        # lies between two pins of the column is crossed on purpose.
        if column.pins[0][0] > macro.box.y0 or column.pins[-1][1] < macro.box.y1:
            return f"over {macro.name} beyond the ends of its column"
        for rect in macro.blocked:
            beside = rect.x1 <= column.x0 or rect.x0 >= column.x1
            between = any(
                low[1] <= rect.y0 and rect.y1 <= high[0]
                for low, high in zip(column.pins, column.pins[1:])
            )
            if near.overlaps(rect) and (beside or not between):
                return f"too close to blocked metal of {macro.name}"
    return None


def column_around(stripe, macro, rules):
    """Return the column of the stripe's net that holds the stripe, or None."""
    for column in find_columns(macro, rules):
        if (
            column.net == stripe.net
            and column.x0 <= stripe.rect.x0
            and stripe.rect.x1 <= column.x1
        ):
            return column
    return None


def choose(centres, usable, max_gap):
    """Choose which columns of a region get a stripe.

    `centres` are the x centres of all columns, `usable` those where a stripe
    is allowed. The first and last usable column are always chosen, and no
    column is left further than max_gap from its neighbour stripe. Then the
    widest hole is split until there are MIN_STRIPES.
    """
    wanted = min(MIN_STRIPES, len(centres))
    if len(usable) < wanted:
        raise GridError(f"only {len(usable)} of {len(centres)} columns can be used")
    if usable[0] - centres[0] > max_gap or centres[-1] - usable[-1] > max_gap:
        raise GridError("an end of the region is too far from any stripe")
    chosen = [usable[0]]
    while chosen[-1] != usable[-1]:
        reach = [x for x in usable if chosen[-1] < x <= chosen[-1] + max_gap]
        if not reach:
            raise GridError(f"no usable column within {max_gap} of x={chosen[-1]}")
        chosen.append(reach[-1])
    while len(chosen) < wanted:
        holes = [
            (right - left, left, right)
            for left, right in zip(chosen, chosen[1:])
            if any(left < x < right for x in usable)
        ]
        _, left, right = max(holes)
        inside = [x for x in usable if left < x < right]
        chosen.append(min(inside, key=lambda x: abs(2 * x - left - right)))
        chosen.sort()
    return chosen


def full_height(rect, rules):
    """True if a stripe comes as close to both die edges as precheck wants."""
    limit = PRECHECK_MAX_END_GAP * rules.dbu
    return (
        rules.die.y0 <= rect.y0 <= rules.die.y0 + limit
        and rules.die.y1 - limit <= rect.y1 <= rules.die.y1
    )


def split_grid(stripes, macros, rules):
    """Return (kept, removed) stripes of the grid that pdngen made.

    pdngen cuts a stripe that meets a macro. All parts of such a stripe go,
    also those above and below the macro. All others must be whole.
    """
    kept, removed = [], []
    for stripe in stripes:
        near = [
            macro
            for macro in macros
            if stripe.rect.x0 - rules.spacing < macro.box.x1
            and macro.box.x0 < stripe.rect.x1 + rules.spacing
        ]
        (removed if near else kept).append(stripe)
    for stripe in kept:
        if not full_height(stripe.rect, rules):
            raise GridError(f"pdngen left a short {stripe.net} stripe {stripe.rect}")
    return kept, removed


def crossing(stripe, rail):
    """Return the area where a stripe crosses a whole rail width, or None."""
    if (
        stripe.net == rail.net
        and stripe.rect.overlaps(rail.rect)
        and rail.rect.x0 <= stripe.rect.x0
        and stripe.rect.x1 <= rail.rect.x1
    ):
        return Rect(stripe.rect.x0, rail.rect.y0, stripe.rect.x1, rail.rect.y1)
    return None


def group_pieces(stripes, pieces):
    """Return {stripe: its via pieces}. A piece on no stripe is an error."""
    groups = {stripe: [] for stripe in stripes}
    # Many pieces share one x range, so look for its stripes only once.
    above = {}
    for piece in pieces:
        net, x0, x1 = piece.net, piece.rect.x0, piece.rect.x1
        if (net, x0, x1) not in above:
            above[net, x0, x1] = [
                s for s in groups if s.net == net and s.rect.x0 < x1 and x0 < s.rect.x1
            ]
        for stripe in above[net, x0, x1]:
            if stripe.rect.overlaps(piece.rect):
                groups[stripe].append(piece)
                break
        else:
            raise GridError(f"a {net} via at {piece.rect} is on no stripe")
    return groups


def is_whole_stack(pieces, rules):
    layers = frozenset().union(*(piece.layers for piece in pieces))
    return rules.stack_layers <= layers


def find_stacks(kept, rails, groups, rules):
    """Return {(net, rail y0, rail y1): (stripe, its pieces on that rail)}.

    These are the via stacks that pdngen drew. One per height is enough.
    """
    stacks = {}
    for rail in rails:
        key = (rail.net, rail.rect.y0, rail.rect.y1)
        for stripe in kept:
            area = crossing(stripe, rail)
            if key in stacks or not area:
                continue
            pieces = [p for p in groups[stripe] if p.rect.overlaps(area)]
            if is_whole_stack(pieces, rules):
                stacks[key] = (stripe, pieces)
    return stacks


def copy_stacks(stripe, rails, stacks, macros):
    """Join a new stripe to every rail it crosses.

    The new via stacks are copies of what pdngen drew on another stripe of
    the same net and width, at the same height, so they obey the same rules.
    """
    made = []
    for rail in rails:
        if not crossing(stripe, rail):
            continue
        key = (rail.net, rail.rect.y0, rail.rect.y1)
        if key not in stacks:
            raise GridError(f"no whole via stack to copy for {key}")
        old, pieces = stacks[key]
        dx = stripe.rect.x0 - old.rect.x0
        made += [piece._replace(rect=piece.rect.moved_x(dx)) for piece in pieces]
    for piece in made:
        if any(piece.rect.overlaps(macro.box) for macro in macros):
            raise GridError(f"a via at {piece.rect} would lie on a macro")
    return made


def check_rails(rails, groups, rules):
    """Every part of every rail needs at least one whole via stack."""
    for rail in rails:
        for stripe, pieces in groups.items():
            area = crossing(stripe, rail)
            if area and is_whole_stack(
                [p for p in pieces if p.rect.overlaps(area)], rules
            ):
                break
        else:
            raise GridError(
                f"the {rail.net} rail {rail.rect} is joined to no stripe, "
                "move the macros or widen the gap"
            )


def make_plan(stripes, rails, pieces, macros, tile_pins, rules):
    """Work out the finished grid. See Plan for what is returned."""
    for macro in macros:
        if any(value % rules.grid for value in macro.box):
            raise GridError(f"{macro.name} is off the manufacturing grid")
        if not macro.box.overlaps(rules.die) or macro.box != Rect(
            max(macro.box.x0, rules.die.x0),
            max(macro.box.y0, rules.die.y0),
            min(macro.box.x1, rules.die.x1),
            min(macro.box.y1, rules.die.y1),
        ):
            raise GridError(f"{macro.name} is not inside the die")
        for rail in rails:
            if rail.rect.overlaps(macro.box):
                raise GridError(f"the rail {rail.rect} runs into {macro.name}")
    for i, macro in enumerate(macros):
        for other in macros[i + 1 :]:
            if macro.box.overlaps(other.box):
                raise GridError(f"{macro.name} and {other.name} overlap")

    kept, removed = split_grid(stripes, macros, rules)
    if {stripe.net for stripe in kept} != set(rules.net_use):
        raise GridError("each supply net needs a whole stripe beside the macros")
    widths = {stripe.rect.x1 - stripe.rect.x0 for stripe in stripes}
    if len(widths) != 1:
        raise GridError(f"the stripes have different widths: {sorted(widths)}")
    width = widths.pop()
    if width < PRECHECK_MIN_WIDTH * rules.dbu:
        raise GridError(f"stripes of width {width} are too narrow for precheck")
    bottom = min(stripe.rect.y0 for stripe in kept)
    top = max(stripe.rect.y1 for stripe in kept)

    for macro in macros:
        if macro.box.y0 < bottom or macro.box.y1 > top:
            raise GridError(f"{macro.name} sticks out beyond the ends of the stripes")

    added = {}  # keyed by the stripe, so stacked macros share stripes
    bridges = []
    for macro in macros:
        for region in find_regions(find_columns(macro, rules)):
            by_centre = {}
            problems = []
            for column in region:
                centre = (column.x0 + column.x1) // 2
                left = centre - width // 2
                stripe = Wire(column.net, Rect(left, bottom, left + width, top))
                problem = stripe_problem(stripe, macros, tile_pins, kept, rules)
                if problem:
                    problems.append(f"x={centre}: {problem}")
                by_centre[centre] = (stripe, problem)
            usable = [x for x, (_, problem) in by_centre.items() if not problem]
            try:
                chosen = choose(list(by_centre), usable, rules.max_gap)
            except GridError as error:
                pins = "+".join(pin for _, _, pin in region[0].pins)
                raise GridError(
                    f"{macro.name}: cannot power the {pins} region at "
                    f"x={region[0].x0}..{region[-1].x1}: {error}. "
                    + "; ".join(problems)
                ) from None
            for x in chosen:
                stripe = by_centre[x][0]
                added[stripe] = True
                pins = column_around(stripe, macro, rules).pins
                for low, high in zip(pins, pins[1:]):
                    gap = Rect(stripe.rect.x0, low[1], stripe.rect.x1, high[0])
                    if gap.y0 < gap.y1:
                        bridges.append((macro.name, gap))
    added = sorted(added, key=lambda stripe: stripe.rect.x0)
    for left, right in zip(added, added[1:]):
        if right.rect.x0 - left.rect.x1 < rules.spacing:
            raise GridError(f"new stripes too close: {left.rect} and {right.rect}")

    old_groups = group_pieces(stripes, pieces)
    gone = [piece for stripe in removed for piece in old_groups[stripe]]
    kept_pieces = [piece for stripe in kept for piece in old_groups[stripe]]
    stacks = find_stacks(kept, rails, old_groups, rules)
    new_pieces = [
        piece
        for stripe in added
        for piece in copy_stacks(stripe, rails, stacks, macros)
    ]
    plan = Plan(
        stripes=kept + added,
        pieces=kept_pieces + new_pieces,
        remove_stripes=removed,
        remove_pieces=gone,
        add_stripes=added,
        add_pieces=new_pieces,
        bridges=bridges,
    )
    for wires in (plan.stripes, plan.pieces):
        if len(set(wires)) != len(wires):
            raise GridError("the grid has the same shape twice")
    check_rails(rails, group_pieces(plan.stripes, plan.pieces), rules)
    return plan


class OpenGap(NamedTuple):
    """A gap between two supply pins where the macro's GDS was seen empty."""

    macro: str  # name of the LEF macro
    layer: str
    y0: int  # in the macro, not turned, in nanometres
    y1: int
    gds_sha256: str  # of the file in which it was seen


class Crossing(NamedTuple):
    """Where stripe metal may cross an open gap of a placed macro."""

    instance: str
    layer: str
    use: str  # POWER or GROUND, of the pins at both ends of the gap
    rect: Rect  # in the tile, in nanometres


def nanometres(text):
    value = Decimal(str(text)) * 1000
    if value != int(value):
        raise GridError(f"{text} um is not a whole number of nanometres")
    return int(value)


def read_open_gap(text):
    words = text.split()
    if len(words) != 5 or not re.fullmatch("[0-9a-f]{64}", words[4]):
        raise GridError(f"not an open gap: {text!r}")
    return OpenGap(words[0], words[1], *map(nanometres, words[2:4]), words[4])


def read_lef_supplies(text, macro, layer):
    """Return (width, height, [(use, Rect)]) of the supply pins on a layer."""
    body = re.search(
        rf"^MACRO {re.escape(macro)}\s*$(.*?)^END {re.escape(macro)}\s*$",
        text,
        re.M | re.S,
    )
    size = body and re.search(r"^\s*SIZE (\S+) BY (\S+) ;", body[1], re.M)
    if not size:
        raise GridError(f"the LEF has no macro {macro} with a size")
    supplies = []
    for pin in re.finditer(r"^\s*PIN (\S+)\s*$(.*?)^\s*END \1\s*$", body[1], re.M | re.S):
        use = re.search(r"^\s*USE (POWER|GROUND) ;", pin[2], re.M)
        here = None
        for line in pin[2].splitlines() if use else []:
            words = line.split()
            if words[:1] == ["LAYER"]:
                here = words[1]
            elif words[:1] == ["RECT"] and here == layer:
                supplies.append((use[1], Rect(*map(nanometres, words[1:5]))))
    return nanometres(size[1]), nanometres(size[2]), supplies


def find_crossings(gap, lef, instances):
    """Return every Crossing that an open gap allows.

    `instances` is a list of (name, x, y, orientation), the places in microns.
    A gap that the LEF does not show is an error: then the list is out of date.
    """
    width, height, supplies = read_lef_supplies(lef, gap.macro, gap.layer)
    columns = defaultdict(list)
    for use, rect in supplies:
        columns[use, rect.x0, rect.x1].append(rect)
    holes = []
    for (use, x0, x1), rects in columns.items():
        rects.sort(key=lambda rect: rect.y0)
        for low, high in zip(rects, rects[1:]):
            if (low.y1, high.y0) == (gap.y0, gap.y1):
                holes.append((use, Rect(x0, gap.y0, x1, gap.y1)))
    if not holes:
        raise GridError(f"the LEF of {gap.macro} has no supply gap at {gap[2:4]}")
    turns = {"N": "R0", "R0": "R0", "FS": "MX", "MX": "MX"}
    return [
        Crossing(
            name,
            gap.layer,
            use,
            place(
                rect,
                width,
                height,
                nanometres(x),
                nanometres(y),
                turns.get(str(orient), str(orient)),
            ),
        )
        for name, x, y, orient in instances
        for use, rect in holes
    ]


ENTRY = re.compile(
    r"violation type: (.*)\n"
    r"\tsrcs:(.*)\n"
    r"(?:\tcomment: .*\n)?"
    r"\tbbox = \((\S+), (\S+)\) - \((\S+), (\S+)\) on Layer (\S+)\n?"
)


def is_crossing(entry, net, use, crossings):
    """True if an entry of the report is stripe metal in an open gap."""
    match = ENTRY.fullmatch(entry)
    if not match or match[1] != "Shorts":
        return False
    box = Rect(*map(nanometres, match.group(3, 4, 5, 6)))
    return any(
        match[2].split() == [f"net:{net}", f"inst:{crossing.instance}"]
        and match[7] == crossing.layer
        and use == crossing.use
        and crossing.rect.x0 <= box.x0 < box.x1 <= crossing.rect.x1
        and crossing.rect.y0 <= box.y0 < box.y1 <= crossing.rect.y1
        for crossing in crossings
    )


def count_violations(net, status, report, use=None, crossings=()):
    """Return (faults, crossings) that OpenROAD's grid check found on a net.

    `status` is what check_grid.tcl wrote after the check came back, `report`
    is the text of OpenROAD's own error file. Both must agree. If they do
    not, nothing was measured and the step must fail.

    OpenROAD calls it a short when a stripe crosses an open gap, because the
    LEF marks the whole macro between its pins as blocked. Such an entry is
    counted apart. Everything else is a fault, also what cannot be read.
    """
    count = sum("bbox =" in line for line in report.splitlines())
    entries = re.split(r"^(?=violation type:)", report, flags=re.M)
    crossed = sum(is_crossing(entry, net, use, crossings) for entry in entries)
    status = status.strip()
    if status == "connected" and not report.strip():
        return 0, 0
    if status.startswith("failed") and count > 0:
        return count - crossed, crossed
    raise GridError(
        f"the grid check of {net} gave no clear result: status {status!r}, "
        f"{count} entries in its report"
    )
