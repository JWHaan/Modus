# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""Read the grid from the design database, apply the plan, check the result.

Runs inside OpenROAD's Python. All decisions are made in macro_stripes.py;
this file only reads and writes shapes.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import macro_stripes as ms  # noqa: E402
from reader import click, click_odb, odb  # noqa: E402


def rect_of(box):
    return ms.Rect(box.xMin(), box.yMin(), box.xMax(), box.yMax())


class Grid:
    """The supply wires of the design, and a handle to change each of them."""

    def __init__(self, block, net_use, stripe_layer, rail_layer):
        self.stripes, self.rails, self.pieces = [], [], []
        self.boxes = {}  # Wire or Piece -> its dbSBox
        self.swires = {}  # net name -> its dbSWire
        self.recipes = {}  # Piece.what -> what is needed to draw it again
        for name, use in net_use.items():
            net = block.findNet(name)
            if net is None or net.getSigType() != use:
                raise ms.GridError(f"{name} is not a {use} net of the design")
            swires = net.getSWires()
            if len(swires) != 1:
                raise ms.GridError(f"{name} has {len(swires)} special wires, not 1")
            self.swires[name] = swires[0]
            for box in swires[0].getWires():
                self.read_box(name, box, stripe_layer, rail_layer)

    def read_box(self, net, box, stripe_layer, rail_layer):
        rect = rect_of(box)
        if box.isVia():
            via = box.getTechVia() or box.getBlockVia()
            x, y = box.getViaXY()
            layers = frozenset(b.getTechLayer().getName() for b in via.getBoxes())
            recipe = (via, x - rect.x0, y - rect.y0)
            what = f"via {via.getName()} {recipe[1]} {recipe[2]}"
            item = ms.Piece(net, what, layers, rect)
            self.pieces.append(item)
            self.recipes[what] = recipe
        else:
            layer = box.getTechLayer()
            shape = box.getWireShapeType()
            item = ms.Wire(net, rect)
            if layer.getName() == stripe_layer:
                if shape != "STRIPE":
                    raise ms.GridError(f"unknown {shape} shape of {net} at {rect}")
                self.stripes.append(item)
            elif shape == "FOLLOWPIN" and layer.getName() == rail_layer:
                self.rails.append(item)
            else:
                what = f"metal {layer.getName()} {shape}"
                item = ms.Piece(net, what, frozenset([layer.getName()]), rect)
                self.pieces.append(item)
                self.recipes[what] = (layer, shape)
        if item in self.boxes:
            raise ms.GridError(f"{net} has the same shape twice at {rect}")
        self.boxes[item] = box

    def apply(self, plan, layer):
        for item in plan.remove_stripes + plan.remove_pieces:
            odb.dbSBox.destroy(self.boxes[item])
        for net, rect in plan.add_stripes:
            self.draw(net, layer, *rect, "STRIPE")
        for net, what, _, rect in plan.add_pieces:
            if what.startswith("via "):
                via, dx, dy = self.recipes[what]
                self.draw(net, via, rect.x0 + dx, rect.y0 + dy, "STRIPE")
            else:
                metal, shape = self.recipes[what]
                self.draw(net, metal, *rect, shape)

    def draw(self, net, *args):
        if odb.dbSBox.create(self.swires[net], *args) is None:
            raise ms.GridError(f"OpenDB refused a {net} shape: {args[1:]}")


def read_macros(block, stripe_layer):
    macros = []
    for inst in block.getInsts():
        master = inst.getMaster()
        if not master.isBlock():
            continue
        name = inst.getName()
        if not inst.isFixed():
            raise ms.GridError(f"{name} is not placed and fixed")
        if list(master.getOrigin()) != [0, 0]:
            raise ms.GridError(f"the LEF of {name} has an origin other than 0 0")
        box = rect_of(inst.getBBox())
        size = master.getWidth(), master.getHeight()
        orient = inst.getOrient()

        def placed(shape):
            return ms.place(rect_of(shape), *size, box.x0, box.y0, orient)

        if placed(master_outline(size)) != box:
            raise ms.GridError(f"the outline of {name} is not as expected")
        supplies = []
        blocked = [
            placed(shape)
            for shape in master.getObstructions()
            if shape.getTechLayer().getName() == stripe_layer
        ]
        for iterm in inst.getITerms():
            mterm = iterm.getMTerm()
            shapes = [
                placed(shape)
                for mpin in mterm.getMPins()
                for shape in mpin.getGeometry()
                if not shape.isVia()
                and shape.getTechLayer().getName() == stripe_layer
            ]
            use = mterm.getSigType()
            if use not in ("POWER", "GROUND"):
                blocked += shapes
                continue
            if not shapes:
                raise ms.GridError(
                    f"{name}/{mterm.getName()} has no pin on {stripe_layer}"
                )
            # OpenDB's own idea of where the pin is must agree with ours.
            ours = ms.Rect(
                min(s.x0 for s in shapes),
                min(s.y0 for s in shapes),
                max(s.x1 for s in shapes),
                max(s.y1 for s in shapes),
            )
            if rect_of(iterm.getBBox()) != ours:
                raise ms.GridError(f"{name}/{mterm.getName()} is not where expected")
            net = iterm.getNet()
            supplies += [
                ms.Supply(mterm.getName(), use, net.getName() if net else "", s)
                for s in shapes
            ]
        macros.append(ms.Macro(name, box, supplies, blocked))
    return macros


def master_outline(size):
    return odb.Rect(0, 0, *size)


def read_tile_pins(block, template, stripe_layer, dbu, die):
    """Signal pins of the tile, from the template or else from the design."""
    if template:
        with open(template, encoding="utf8") as file:
            units, area, pins = ms.read_def_pins(file.read(), stripe_layer)
        if (units, area) != (dbu, die):
            raise ms.GridError("the DEF template has other units or another die")
        return pins
    pins = [
        rect_of(box)
        for bterm in block.getBTerms()
        if bterm.getSigType() not in ("POWER", "GROUND")
        for bpin in bterm.getBPins()
        for box in bpin.getBoxes()
        if box.getTechLayer().getName() == stripe_layer
    ]
    if not pins:
        raise ms.GridError(
            "the places of the tile's signal pins are unknown, set FP_DEF_TEMPLATE"
        )
    return pins


def supply_bterm(block, net):
    bterms = block.findNet(net).getBTerms()
    if len(bterms) != 1:
        raise ms.GridError(f"{net} has {len(bterms)} ports, not 1")
    return bterms[0]


def draw_pins(block, plan, net_use, layer):
    """Make the port shapes of each supply net the same as its stripes."""
    for net in net_use:
        bterm = supply_bterm(block, net)
        for bpin in bterm.getBPins():
            for box in bpin.getBoxes():
                if box.getTechLayer().getName() != layer.getName():
                    raise ms.GridError(f"port {net} has a shape on another layer")
        for bpin in bterm.getBPins():
            odb.dbBPin.destroy(bpin)
        bpin = odb.dbBPin.create(bterm)
        for stripe in plan.stripes:
            if stripe.net == net:
                odb.dbBox.create(bpin, layer, *stripe.rect)
        bpin.setPlacementStatus("FIRM")


def check_written(block, plan, net_use, stripe_layer, rail_layer):
    """Read the database again. It must hold the plan and nothing else."""
    grid = Grid(block, net_use, stripe_layer, rail_layer)
    if sorted(grid.stripes) != sorted(plan.stripes):
        raise ms.GridError("the stripes in the database are not the planned ones")
    if set(grid.pieces) != set(plan.pieces):
        raise ms.GridError("the vias in the database are not the planned ones")
    ports = [
        ms.Wire(net, rect_of(box))
        for net in net_use
        for bpin in supply_bterm(block, net).getBPins()
        for box in bpin.getBoxes()
    ]
    if sorted(ports) != sorted(plan.stripes):
        raise ms.GridError("the ports are not the same as the stripes")


def power_macros(
    reader, power, ground, stripe_layer, rail_layer, max_gap, template, expected
):
    block, tech = reader.block, reader.tech
    macros = read_macros(block, stripe_layer)
    found = sorted(macro.name for macro in macros)
    expected = sorted(reader.escape_verilog_name(name) for name in expected)
    if found != expected:
        raise ms.GridError(f"the design has macros {found}, MACROS has {expected}")
    if not macros:
        print("There are no macros, so the grid stays as it is.")
        return

    net_use = {power: "POWER", ground: "GROUND"}
    grid = Grid(block, net_use, stripe_layer, rail_layer)
    if not grid.stripes:
        raise ms.GridError(f"there are no stripes on {stripe_layer}")
    names = [layer.getName() for layer in tech.getLayers()]
    layer = tech.findLayer(stripe_layer)
    dbu = block.getDbUnitsPerMicron()
    die = rect_of(block.getDieArea())
    first = grid.stripes[0].rect
    rules = ms.Rules(
        die=die,
        dbu=dbu,
        grid=tech.getManufacturingGrid(),
        spacing=layer.getSpacing(first.x1 - first.x0, die.y1 - die.y0),
        max_gap=round(max_gap * dbu),
        stack_layers=frozenset(
            names[names.index(rail_layer) : names.index(stripe_layer) + 1]
        ),
        net_use=net_use,
    )
    pins = read_tile_pins(block, template, stripe_layer, dbu, die)
    plan = ms.make_plan(grid.stripes, grid.rails, grid.pieces, macros, pins, rules)

    grid.apply(plan, layer)
    draw_pins(block, plan, net_use, layer)
    check_written(block, plan, net_use, stripe_layer, rail_layer)

    print(f"Removed {len(plan.remove_stripes)} stripe parts beside the macros.")
    for net, rect in plan.add_stripes:
        print(f"Drew {net} on {stripe_layer} from x={rect.x0} to {rect.x1}.")
    for name, rect in plan.bridges:
        print(f"Crossed the gap between two supply pins of {name} at {rect}.")


@click.command()
@click.option("--power", required=True)
@click.option("--ground", required=True)
@click.option("--stripe-layer", required=True)
@click.option("--rail-layer", required=True)
@click.option("--max-gap", type=float, required=True, help="in microns")
@click.option("--def-template", default=None)
@click.option("--macro", "macros", multiple=True, help="instances that must exist")
@click_odb
def main(
    reader, power, ground, stripe_layer, rail_layer, max_gap, def_template, macros
):
    try:
        power_macros(
            reader,
            power,
            ground,
            stripe_layer,
            rail_layer,
            max_gap,
            def_template,
            macros,
        )
    except ms.GridError as error:
        # LibreLane shows lines of this form and stops on the exit code.
        print(f"[ERROR] {error}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
