# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""A small stand-in for OpenDB, with only the calls that draw_power.py makes.

It finds mistakes in our Python. It cannot show that OpenDB behaves the same:
the calls were compared with OpenROAD's source by reading, not by running.
"""

from types import SimpleNamespace

import world as w


class Rect:
    def __init__(self, *numbers):
        self.numbers = numbers

    xMin, yMin, xMax, yMax = (
        lambda self: self.numbers[0],
        lambda self: self.numbers[1],
        lambda self: self.numbers[2],
        lambda self: self.numbers[3],
    )


class Layer:
    def __init__(self, name):
        self.name = name

    def getName(self):
        return self.name

    def getSpacing(self, width, length):
        assert width == 2100 and length > 10000
        return 240


class Via:
    def __init__(self, name, layers):
        self.name, self.layers = name, layers

    def getName(self):
        return self.name

    def getBoxes(self):
        return [Box((0, 0, 0, 0), layer) for layer in self.layers]


class Box(Rect):
    def __init__(self, numbers, layer=None, shape=None, via=None):
        super().__init__(*numbers)
        self.layer, self.shape, self.via = layer, shape, via

    def isVia(self):
        return self.via is not None

    def getTechLayer(self):
        return self.layer

    def getWireShapeType(self):
        return self.shape

    def getTechVia(self):
        return None

    def getBlockVia(self):
        return self.via

    def getViaXY(self):
        x0, y0, x1, y1 = self.numbers
        return [(x0 + x1) // 2, (y0 + y1) // 2]


class Holder:
    """Something with a list of boxes: a special wire or a port."""

    def __init__(self, boxes=()):
        self.boxes, self.status = list(boxes), None

    def getWires(self):
        return list(self.boxes)

    getBoxes = getWires

    def setPlacementStatus(self, status):
        self.status = status


def getter(**values):
    """An object whose methods return fixed values."""
    return SimpleNamespace(**{k: (lambda *a, v=v: v) for k, v in values.items()})


class FakeDesign:
    """Looks like LibreLane's OdbReader, filled from a World."""

    def __init__(self, world, fixed=True):
        self.layers = {name: Layer(name) for name in ["GatPoly", "Cont", *w.STACK, "TopVia1"]}
        self.tech = getter(getLayers=list(self.layers.values()), getManufacturingGrid=5)
        self.tech.findLayer = self.layers.get
        vias, self.swires, self.bterms, nets = {}, {}, {}, {}
        for net, use in (("VPWR", "POWER"), ("VGND", "GROUND")):
            stripes = [r for n, r in world.stripes if n == net]
            boxes = [Box(r, self.layers["Metal4"], "STRIPE") for r in stripes]
            boxes += [
                Box(r, self.layers["Metal1"], "FOLLOWPIN") for n, r in world.rails if n == net
            ]
            for owner, what, names, rect in world.pieces:
                if owner != net:
                    continue
                if what.startswith("metal"):
                    boxes.append(Box(rect, self.layers[names[0]], "DRCFILL"))
                else:
                    via = vias.setdefault(what, Via(what, [self.layers[n] for n in names]))
                    boxes.append(Box(rect, None, "STRIPE", via))
            self.swires[net] = Holder(boxes)
            pin = Holder(Box(r, self.layers["Metal4"]) for r in stripes)
            self.bterms[net] = SimpleNamespace(bpins=[pin])
            self.bterms[net].getBPins = lambda b=self.bterms[net]: list(b.bpins)
            nets[net] = getter(
                getName=net,
                getSigType=use,
                getSWires=[self.swires[net]],
                getBTerms=[self.bterms[net]],
            )
        insts = [self.inst(world, nets, fixed, *item) for item in world.placed]
        core_cell = getter(getMaster=getter(isBlock=False))
        self.block = getter(
            getInsts=[*insts, core_cell], getDbUnitsPerMicron=1000, getDieArea=Rect(*w.DIE)
        )
        self.block.findNet = nets.get

    def escape_verilog_name(self, name):
        return name

    def inst(self, world, nets, fixed, name, x, y, orient):
        metal4 = self.layers["Metal4"]
        iterms = []
        for pin, rects in [*w.SUPPLY.items(), *w.SIGNAL.items()]:
            use = {"VPWR": "POWER", "VGND": "GROUND"}.get(w.PIN_NET.get(pin), "SIGNAL")
            layer = metal4 if pin in w.SUPPLY else self.layers["Metal2"]
            mpins = [getter(getGeometry=[Box(rect, layer)]) for rect in rects]
            placed = [w.put(rect, x, y, orient) for rect in rects]
            iterms.append(
                getter(
                    getMTerm=getter(getName=pin, getSigType=use, getMPins=mpins),
                    getNet=nets.get(world.pin_net.get(pin)),
                    getBBox=Rect(
                        min(r[0] for r in placed),
                        min(r[1] for r in placed),
                        max(r[2] for r in placed),
                        max(r[3] for r in placed),
                    ),
                )
            )
        master = getter(
            isBlock=True,
            getOrigin=[0, 0],
            getWidth=w.W,
            getHeight=w.H,
            getObstructions=[Box(rect, metal4) for rect in w.BLOCKED],
        )
        return getter(
            getMaster=master,
            getName=name,
            isFixed=fixed,
            getBBox=Rect(x, y, x + w.W, y + w.H),
            getOrient=orient,
            getITerms=iterms,
        )

    def odb(self):
        """The functions of the odb module."""

        def make_sbox(swire, what, *rest):
            if isinstance(what, Via):
                x, y, shape = rest
                old = next(b for s in self.swires.values() for b in s.boxes if b.via is what)
                dx, dy = old.numbers[2] - old.numbers[0], old.numbers[3] - old.numbers[1]
                rect = (x - dx // 2, y - dy // 2, x + dx // 2, y + dy // 2)
                box = Box(rect, None, shape, what)
            else:
                *rect, shape = rest
                box = Box(rect, what, shape)
            swire.boxes.append(box)
            return box

        def drop_sbox(box):
            owner = next(s for s in self.swires.values() if box in s.boxes)
            owner.boxes.remove(box)

        def make_bpin(bterm):
            bterm.bpins.append(Holder())
            return bterm.bpins[-1]

        def drop_bpin(bpin):
            next(b for b in self.bterms.values() if bpin in b.bpins).bpins.remove(bpin)

        def make_box(bpin, layer, *rect):
            bpin.boxes.append(Box(rect, layer))

        return SimpleNamespace(
            Rect=Rect,
            dbSBox=SimpleNamespace(create=make_sbox, destroy=drop_sbox),
            dbBPin=SimpleNamespace(create=make_bpin, destroy=drop_bpin),
            dbBox=SimpleNamespace(create=make_box),
        )
