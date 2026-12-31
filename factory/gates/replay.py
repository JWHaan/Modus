"""Which scenarios cannot notice a mutant? A quick replay of all mutants at once, for the mutation gate.

Icarus needs some 10 to 50 seconds for one mutant in one scenario, and nearly all of that time is spent where the
mutant changes no pin. This finds those pairs. It feeds the inputs that the design saw in a scenario to 63 mutants
at once, in a program written for this design, and compares their output pins with the recorded ones.

It never judges. A pair gets one of three answers:

* `same`: at every time in the dump, every output pin of the mutant is surely 0 or 1 and equal to the recorded one.
  Then Icarus would write the same dump. The test bench sees only the pins and is the same program with the same seed, so as
  long as the pins agree it does the same, and as long as it does the same the inputs agree. The oracle has
  accepted that dump already.
* `differs`: at this time, this pin surely has the other value. Icarus and the oracle still have to judge.
* `unknown`: no claim. Icarus and the oracle have to judge.

For that, a bit that is 0 or 1 here must be so in Icarus. Every rule in replay.h claims at most what Icarus gives: an
unknown bit in a sum or a comparison makes all of it unknown, an unknown enable or address of a write leaves
unknown what may have been written, and an unknown reset leaves the register unknown. A register that changes twice at
one time, because a clock edge loads it and also starts its reset, makes a pulse of no length, which other registers and the
test bench may see: `unknown` too.

The replay sees only what is left when a time step is over. A register can react to less: logic with two inputs that
change at one time may make a pulse of no length, and such a pulse at a clock or at a reset without a clock is enough for a
register. So the replay follows only designs and mutants in which these come from one place:

* The design is refused (`Unsupported`) if a clock is not `clk`, if a reset without a clock does not come straight from
  a register or from `rst_n`, if an output pin does not come straight from a register (the test bench could see the
  pulse, and a dump does not hold it), or if a cell has no rule. The gate then runs everything on Icarus, as it did before
  there was a replay.
* A mutant can break this too (`_Writer.unsure`). It is then `unknown` in every scenario, so it alone runs on Icarus. An
  inverter in a reset is harmless: it has one input. So is a mutant between a register and an output pin: as long as the pin
  is right, the second bit that such a mutant looks at has not changed.
* The test bench can make such pulses at `clk` and `rst_n`. The netlist on Icarus notes them, and from there on
  everything is `unknown`.

The gate also checks it: the design itself is copy 0 of every replay and must follow its dump, and whatever Icarus
runs later is compared with the answer here (`check`).
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path

from factory import env
from factory.gates.common import Design, GateError

MACRO = "RM_IHPSG13_1P_256x16_c2_bm_bist"
SAME, DIFFERS, UNKNOWN = "same", "differs", "unknown"
COPIES = 63  # mutants in one program; copy 0 is the design itself
INPUTS = {"rst_n": 1, "ena": 1, "ui_in": 8, "uio_in": 8}  # the order in replay_main.h, highest bit first
OUTPUTS = ("uo_out", "uio_out", "uio_oe")
PARTS = env.REPO / "factory" / "fixtures" / "netlist"

# Lines for the netlist that Icarus runs. A flip-flop that reads a pin at the edge reads what this block reads. They have
# a file of their own: on the terminal, output of cocotb can end up in the middle of a line. A register sees each change of
# rst_n and clk, even two at one time. `reset` notes all changes of rst_n, `pulse` a second one of clk at one time. These lines are
# the last ones in the netlist, and Icarus starts its blocks in that order. So if this one was ready for the first change of
# rst_n, at time 0, then so were all registers.
NOTES = "notes.txt"
SAMPLER = f"""  integer \\notes.file ;
  initial \\notes.file = $fopen("{NOTES}");
  reg [17:0] \\sampled.inputs ;
  always @(posedge clk) if (\\sampled.inputs !== {{rst_n, ena, ui_in, uio_in}}) begin
    \\sampled.inputs = {{rst_n, ena, ui_in, uio_in}}; $fdisplay(\\notes.file , "sampled %0t %b", $realtime, \\sampled.inputs );
  end
  always @(rst_n) $fdisplay(\\notes.file , "reset %0t", $realtime);
  real \\clk.changed = -1;
  always @(clk) if (\\clk.changed == $realtime) $fdisplay(\\notes.file , "pulse %0t", $realtime); else \\clk.changed = $realtime;
"""

# The ports for which there is a rule. The model of the macro does not look at the others that start with A_BIST_.
FOLLOWED = {
    "$dff": {"D", "Q"},
    "$adff": {"D", "Q", "ARST"},
    "$mem_v2": {"RD_ADDR", "RD_DATA", "WR_ADDR", "WR_DATA", "WR_EN"},
    MACRO: {"A_MEN", "A_WEN", "A_REN", "A_ADDR", "A_DIN", "A_BM", "A_DLY", "A_DOUT", "A_BIST_CLK", "A_BIST_EN", "A_BIST_MEN",
            "A_BIST_WEN", "A_BIST_REN", "A_BIST_ADDR", "A_BIST_DIN", "A_BIST_BM"},
}  # fmt: skip
LOGIC = {"A", "B", "S", "Y"}


class Unsupported(Exception):
    """The replay has no rule for something in this design, so it says nothing about it."""


@dataclass(frozen=True)
class Answer:
    state: str
    time: int = 0
    pin: str = ""


@dataclass
class _Step:
    """A line of the program: it gives `out` their values from `needs`."""

    out: list[int]
    needs: list[int]
    text: str


def _number(text: str | int) -> int:
    return text if isinstance(text, int) else int(text, 2)


def options(command: str) -> dict[str, str]:
    return dict(re.findall(r"-(mode|cell|port|portbit|ctrlbit|wire|wirebit) (\S+)", command))


class _Writer:
    """Turns the netlist, with the mutants in it, into C++."""

    def __init__(self, top: dict, commands: list[str]) -> None:
        self.top, self.nets = top, {"0": 0, "1": 1, "x": 2, "z": 2}
        self.count, self.steps, self.lists = 3, [], []
        self.flops: list[tuple[int, int, int | None, bool, int]] = []  # q, d, reset, active high, reset value
        self.memories: list[str] = []
        self.edges: list[str] = []
        self.commits: list[str] = []
        self.changes: dict[tuple[str, str, int], list[tuple[str, int | None, int]]] = defaultdict(list)
        self.unsure = 0  # copies about which nothing is said
        # What each bit that resets registers without a clock must be to do so.
        self.resets: dict[int | str, set[int]] = defaultdict(set)
        for c in top["cells"].values():
            if c["type"] == "$adff":
                self.resets[c["connections"]["ARST"][0]].add(_number(c["parameters"]["ARST_POLARITY"]))
        for copy, command in enumerate(commands, 1):
            o = options(command)
            cell = o["cell"].removeprefix("\\")
            if cell not in top["cells"] or int(o["portbit"]) >= len(top["cells"][cell]["connections"].get(o["port"], [])):
                raise GateError("REPLAY_ERROR", f"no such place in the netlist: {command}")
            if o["mode"] not in ("inv", "const0", "const1", "cnot0", "cnot1"):
                raise Unsupported(f"mutant of the kind {o['mode']}")
            ctrl = int(o["ctrlbit"]) if o["mode"].startswith("cnot") else None
            self.changes[cell, o["port"], int(o["portbit"])].append((o["mode"], ctrl, copy))
            if not self._clear(top["cells"][cell], o):
                self.unsure |= 1 << copy
        self.clock = top["ports"]["clk"]["bits"][0]

    def _clear(self, cell: dict, o: dict[str, str]) -> bool:
        """Whether the replay sees all that this mutant can do. See the top of this file."""
        port, bit = o["port"], cell["connections"][o["port"]][int(o["portbit"])]
        if port not in FOLLOWED.get(cell["type"], LOGIC):
            return False  # a clock, or something else that has no rule here
        if port == "ARST":
            active = {_number(cell["parameters"]["ARST_POLARITY"])}
        elif cell["port_directions"][port] == "output":
            active = self.resets.get(bit, set())
        else:
            active = set()
        if not active:
            return True
        # Two bits in one gate can make a pulse. A constant never changes, so it resets a register only at a clock edge.
        return o["mode"] == "inv" or o["mode"].startswith("const") and int(o["mode"][-1]) not in active

    def new(self) -> int:
        self.count += 1
        return self.count - 1

    def net(self, bit: int | str) -> int:
        if bit not in self.nets:
            self.nets[bit] = self.new()
        return self.nets[bit]

    def table(self, nets: list[int]) -> str:
        self.lists.append(nets)
        return f"L{len(self.lists) - 1}"

    def step(self, out: list[int], needs: Iterable[int], text: str) -> None:
        self.steps.append(_Step(out, [n for n in needs if n > 2], text))

    def _changed(self, final: int, source: int, changes: list, nets: list[int]) -> None:
        """`final` is `source`, but in the copies of these mutants what the mutant makes of it."""
        one, zero, needs, masks = f"O[{source}]", f"Z[{source}]", [source], 0
        added1, added0 = [], []
        for mode, ctrl, copy in changes:
            mask = f"(U){1 << copy:#x}u" if copy < 32 else f"{1 << copy:#x}ull"
            masks |= 1 << copy
            if mode in ("const0", "const1"):
                (added1 if mode == "const1" else added0).append(mask)
                continue
            a1, a0, c1, c0 = one, zero, "ALL", "0"
            if ctrl is not None:
                c = nets[ctrl]
                needs.append(c)
                c1, c0 = (f"O[{c}]", f"Z[{c}]") if mode == "cnot1" else (f"Z[{c}]", f"O[{c}]")
            added1.append(f"({mask} & (({a1} & {c0}) | ({a0} & {c1})))")
            added0.append(f"({mask} & (({a0} & {c0}) | ({a1} & {c1})))")
        keep = f"~{masks:#x}ull"
        text = f"set({final}, " + " | ".join([f"({one} & {keep})", *added1]) + ", " + " | ".join([f"({zero} & {keep})", *added0]) + ");"
        self.step([final], needs, text)

    def ports(self, name: str, cell: dict) -> dict[str, list[int]]:
        """The nets at each port, with the mutants between the cell and the rest of the design."""
        ports = {}
        for port, bits in cell["connections"].items():
            nets = [self.net(b) for b in bits]
            output = cell["port_directions"][port] == "output"
            here = {i: c for i in range(len(nets)) if (c := self.changes.pop((name, port, i), None))}
            seen = [self.new() if i in here else net for i, net in enumerate(nets)]
            for i, changes in here.items():
                if output and nets[i] <= 2:
                    raise Unsupported("an output that drives a constant")
                # In the copy of a mutant only its own bit is changed. So the other bit that it looks at is the one of the cell
                # itself. After its changes for other copies, two such mutants could seem to wait for each other.
                source, final = (seen[i], nets[i]) if output else (nets[i], seen[i])
                self._changed(final, source, changes, seen if output else nets)
            ports[port] = seen
        return ports

    def cell(self, name: str, cell: dict) -> None:
        kind, p = cell["type"], self.ports(name, cell)
        par = {k: v for k, v in cell["parameters"].items()}

        def flag(key: str) -> bool:
            return bool(_number(par.get(key, "0")))

        if kind in ("$dff", "$adff"):
            self._flop(cell, p, flag, par)
        elif kind == "$mem_v2":
            self._memory(cell, p, par)
        elif kind == MACRO:
            self._macro(cell, p)
        elif not kind.startswith("$") or "Y" not in p:
            raise Unsupported(f"cell type {kind}")
        else:
            self._logic(kind, p, flag)

    def _clocked(self, cell: dict, port: str, polarity: object) -> None:
        if cell["connections"][port] != [self.clock] or not _number(polarity):
            raise Unsupported("a clock that is not the rising edge of clk")

    def _flop(self, cell: dict, p: dict, flag: Callable[[str], bool], par: dict) -> None:
        self._clocked(cell, "CLK", par["CLK_POLARITY"])
        reset = p["ARST"][0] if "ARST" in p else None
        value = _bits(par.get("ARST_VALUE", "0"), len(p["Q"]))
        for d, q, v in zip(p["D"], p["Q"], value):
            self.flops.append((q, d, reset, flag("ARST_POLARITY"), {"0": 0, "1": 1}.get(v, 2)))

    def _memory(self, cell: dict, p: dict, par: dict) -> None:
        reads, writes, width, bits = (_number(par[k]) for k in ("RD_PORTS", "WR_PORTS", "WIDTH", "ABITS"))
        if _number(par["RD_CLK_ENABLE"]) or writes != 1 or _number(par["OFFSET"]) or set(str(par["INIT"])) - set("x"):
            raise Unsupported("a memory with a clocked read port, several write ports, an offset or start values")
        if _number(par.get("RD_WIDE_CONTINUATION", 0)) or _number(par.get("WR_WIDE_CONTINUATION", 0)) or width > 1024:
            raise Unsupported("a memory with ports of different widths")
        if not _number(par["WR_CLK_ENABLE"]):
            raise Unsupported("a memory that is written without a clock")
        self._clocked(cell, "WR_CLK", par["WR_CLK_POLARITY"])
        name = f"mem{len(self.memories)}"
        self.memories.append(f"static Memory {name}({_number(par['SIZE'])}, {width});")
        for r in range(reads):
            addr, data = p["RD_ADDR"][r * bits : (r + 1) * bits], p["RD_DATA"][r * width : (r + 1) * width]
            self.step(data, addr, f"{{ U o[{width}], z[{width}]; {name}.read({self.table(addr)}, {bits}, o, z);"
                                  f" for (int i = 0; i < {width}; i++) set({self.table(data)}[i], o[i], z[i]); }}")  # fmt: skip
        en, data, addr = self.table(p["WR_EN"]), self.table(p["WR_DATA"]), self.table(p["WR_ADDR"])
        self.edges.append(
            f"{{ U sure[{width}], maybe[{width}], o[{width}], z[{width}]; for (int i = 0; i < {width}; i++) {{ int e = {en}[i], d = {data}[i];"
            f" sure[i] = O[e]; maybe[i] = ~O[e] & ~Z[e]; o[i] = O[d]; z[i] = Z[d]; }} {name}.write({addr}, {bits}, sure, maybe, o, z); }}"
        )

    def _macro(self, cell: dict, p: dict) -> None:
        self._clocked(cell, "A_CLK", 1)
        name = f"ram{len(self.memories)}"
        self.memories.append(f"static Sram256x16 {name};")
        out = self.table(p["A_DOUT"])
        single = ", ".join(str(p[k][0]) for k in ("A_MEN", "A_WEN", "A_REN"))
        vectors = ", ".join(self.table(p[k]) for k in ("A_ADDR", "A_DIN", "A_BM"))
        self.edges.append(f"{name}.edge({out}, {single}, {vectors}, {p['A_DLY'][0]}, {p['A_BIST_EN'][0]});")
        self.commits.append(f"{name}.commit({out});")

    def _logic(self, kind: str, p: dict, flag: Callable[[str], bool]) -> None:
        a, b, y = p["A"], p.get("B", []), p["Y"]
        signed = flag("A_SIGNED") and (kind in ("$not", "$pos", "$neg") or flag("B_SIGNED"))
        one, zero = (lambda n: f"O[{n}]"), (lambda n: f"Z[{n}]")

        def wide(nets: list[int], size: int) -> list[int]:
            return (nets + [nets[-1] if signed else 0] * (size - len(nets)))[:size]

        def bit(out: int, needs: list[int], is1: str, is0: str) -> None:
            self.step([out], needs, f"set({out}, {is1}, {is0});")

        def pad() -> None:
            for out in y[1:]:
                bit(out, [], "0", "ALL")

        def any_of(nets: list[int]) -> tuple[str, str]:
            return " | ".join(map(one, nets)), " & ".join(map(zero, nets))

        n = len(y)
        if kind in ("$not", "$pos", "$and", "$or", "$xor", "$xnor"):
            for out, i, j in zip(y, wide(a, n), wide(b, n) if b else [0] * n):
                is1, is0 = {
                    "$not": (zero(i), one(i)),
                    "$pos": (one(i), zero(i)),
                    "$and": (f"{one(i)} & {one(j)}", f"{zero(i)} | {zero(j)}"),
                    "$or": (f"{one(i)} | {one(j)}", f"{zero(i)} & {zero(j)}"),
                    "$xor": (f"({one(i)} & {zero(j)}) | ({zero(i)} & {one(j)})", f"({one(i)} & {one(j)}) | ({zero(i)} & {zero(j)})"),
                    "$xnor": (f"({one(i)} & {one(j)}) | ({zero(i)} & {zero(j)})", f"({one(i)} & {zero(j)}) | ({zero(i)} & {one(j)})"),
                }[kind]
                bit(out, [i, j], is1, is0)
        elif kind == "$mux":
            for out, i, j in zip(y, a, b):
                self.step([out], [i, j, p["S"][0]], f"mux({out}, {p['S'][0]}, {i}, {j});")
        elif kind in ("$reduce_or", "$reduce_bool", "$logic_not", "$reduce_and"):
            is1, is0 = any_of(a)
            if kind == "$logic_not":
                is1, is0 = is0, is1
            if kind == "$reduce_and":
                is1, is0 = " & ".join(map(one, a)), " | ".join(map(zero, a))
            bit(y[0], a, is1, is0)
            pad()
        elif kind in ("$logic_and", "$logic_or"):
            (a1, a0), (b1, b0) = any_of(a), any_of(b)
            both, either = ("&", "|") if kind == "$logic_and" else ("|", "&")
            bit(y[0], a + b, f"({a1}) {both} ({b1})", f"({a0}) {either} ({b0})")
            pad()
        elif kind in ("$eq", "$ne", "$lt", "$le", "$gt", "$ge"):
            size = max(len(a), len(b))
            i, j = wide(a, size), wide(b, size)
            if kind in ("$gt", "$ge"):
                i, j = j, i
            lists = f"{y[0]}, {self.table(i)}, {self.table(j)}, {size}"
            if kind in ("$eq", "$ne"):
                text = f"equal({lists}, {str(kind == '$ne').lower()});"
            else:
                text = f"less({lists}, {str(signed).lower()}, {str(kind in ('$le', '$ge')).lower()});"
            self.step([y[0]], a + b, text)
            pad()
        elif kind in ("$add", "$sub", "$neg"):
            i, j = (wide(a, n), wide(b, n)) if b else ([0] * n, wide(a, n))
            self.step(y, a + b, f"add({self.table(y)}, {self.table(i)}, {self.table(j)}, {n}, {str(kind != '$add').lower()});")
            self._all_of(a, b, y)
        elif kind == "$mul" and n <= 64 and not signed:
            few, many = sorted((a, b), key=len)
            self.step(y, a + b, f"mul({self.table(y)}, {self.table(few[:n])}, {min(len(few), n)}, {self.table(wide(many, n))}, {n});")
            self._all_of(a, b, y)
        elif kind in ("$shiftx", "$shift", "$shl", "$shr") and not flag("A_SIGNED") and len(b) <= 64 and n <= 1024:
            by_sign = str(kind in ("$shiftx", "$shift") and flag("B_SIGNED")).lower()
            text = f"shift({self.table(y)}, {n}, {self.table(a)}, {len(a)}, {self.table(b)}, {len(b)}, {by_sign}, {str(kind == '$shl').lower()}, {2 if kind == '$shiftx' else 0});"
            self.step(y, a + b, text)
        else:
            raise Unsupported(f"cell type {kind}, or this form of it")

    def _all_of(self, a: list[int], b: list[int], y: list[int]) -> None:
        """An unknown bit above the width of the result makes all of it unknown too: a simulator may work wider."""
        if max(len(a), len(b)) > len(y):
            nets, out = self.table(a + b), self.table(y)
            self.steps[-1].text += f" {{ U k = known({nets}, {len(a + b)}); for (int i = 0; i < {len(y)}; i++) {{ O[{out}[i]] &= k; Z[{out}[i]] &= k; }} }}"


def _bits(value: str | int, size: int) -> list[str]:
    """Lowest first."""
    text = f"{value:b}" if isinstance(value, int) else value
    return list(reversed(text.rjust(size, "0")))[:size]


def _in_order(steps: list[_Step]) -> list[_Step]:
    maker = {}
    for step in steps:
        for net in step.out:
            if net in maker or net <= 2:
                raise Unsupported("a net with several drivers")
            maker[net] = step
    done: dict[int, bool] = {}
    order = []
    for first in steps:
        stack = [(first, iter(first.needs))]
        if id(first) in done:
            continue
        done[id(first)] = False
        while stack:
            step, needs = stack[-1]
            for net in needs:
                other = maker.get(net)
                if other is None or done.get(id(other)):
                    continue
                if id(other) in done:
                    raise Unsupported("logic that goes in a circle")
                done[id(other)] = False
                stack.append((other, iter(other.needs)))
                break
            else:
                done[id(step)] = True
                order.append(step)
                stack.pop()
    return order


def program(top: dict, commands: list[str]) -> str:
    """The replay of one netlist and up to 63 mutants, as C++. Copy i + 1 is commands[i]."""
    if len(commands) > COPIES:
        raise GateError("REPLAY_ERROR", f"{len(commands)} mutants do not fit into one replay")
    if any("init" in net.get("attributes", {}) for net in top["netnames"].values()):
        raise Unsupported("registers with start values")
    ports = top["ports"]
    for name, size in {**INPUTS, "clk": 1, **dict.fromkeys(OUTPUTS, 8)}.items():
        if len(ports.get(name, {"bits": []})["bits"]) != size:
            raise Unsupported(f"no port {name} with {size} bits")
    w = _Writer(top, commands)
    inputs = [w.net(bit) for name in INPUTS for bit in reversed(ports[name]["bits"])]
    pins = [w.net(bit) for name in OUTPUTS for bit in reversed(ports[name]["bits"])]
    # In the design itself, before any mutant: straight from a register.
    straight = {bit for c in top["cells"].values() if c["type"] in ("$dff", "$adff") for bit in c["connections"]["Q"]}
    if not all(bit in straight or bit in ("0", "1") for name in OUTPUTS for bit in ports[name]["bits"]):
        raise Unsupported("an output pin that does not come straight from a register")
    if not set(w.resets) <= straight | set(ports["rst_n"]["bits"]):
        raise Unsupported("a reset without a clock that does not come straight from a register or rst_n")
    for name, cell in top["cells"].items():
        w.cell(name, cell)
    if not w.flops:
        raise Unsupported("a design without registers")
    if w.changes:
        raise GateError("REPLAY_ERROR", f"mutants without a place: {sorted(w.changes)}")

    order = _in_order(w.steps)
    held = {q for q, *_ in w.flops} | set(inputs)
    if any(net in held for step in order for net in step.out) or len({q for q, *_ in w.flops}) != len(w.flops):
        raise Unsupported("a net with several drivers")
    # What decides about pins and resets between two edges. The rest is only needed at the next edge.
    wanted = {n for n in pins if n > 2} | {r for _, _, r, _, _ in w.flops if r is not None}
    quick = []
    for step in reversed(order):
        if wanted.intersection(step.out):
            wanted.update(step.needs)
            quick.append(step)
    resets = [f for f in w.flops if f[2] is not None]

    def body(steps: list[_Step], name: str) -> str:
        """Many small functions, because a compiler takes very long for one large function."""
        parts = [steps[i : i + 400] for i in range(0, len(steps), 400)]
        text = "".join(f"static void {name}{i}() {{\n" + "".join(f"  {s.text}\n" for s in part) + "}\n" for i, part in enumerate(parts))
        return text + f"static void {name}() {{ " + " ".join(f"{name}{i}();" for i in range(len(parts))) + " }\n"

    def row(values: Iterable[int]) -> str:
        return "{" + ", ".join(map(str, values)) + "}"

    copies = (1 << (len(commands) + 1)) - 1
    q, d = [f[0] for f in w.flops], [f[1] for f in w.flops]
    reset = [1 if f[2] is None else f[2] for f in w.flops]  # a register without reset: constant 1, active low
    high = [int(f[3]) if f[2] is not None else 0 for f in w.flops]
    tables = "".join(f"static const int L{i}[] = {row(nets or [0])};\n" for i, nets in enumerate(w.lists))
    return f"""#define NETS {w.count}
#include "replay.h"
static const U COPIES = {copies:#x}ull, UNSURE = {w.unsure:#x}ull;
static const int INPUT_NETS[] = {row(inputs)};
static const int PIN_NETS[] = {row(pins)};
static const int FLOPS = {len(w.flops)};
static const int FQ[] = {row(q)}, FD[] = {row(d)}, FR[] = {row(reset)}, FH[] = {row(high)}, FV[] = {row(f[4] for f in w.flops)};
static U next1[FLOPS], next0[FLOPS], moved[FLOPS];
{tables}{chr(10).join(w.memories)}
{body(order, "all")}{body(quick[::-1], "quick")}
static bool settle(bool edge, U &twice) {{  // resets without a clock, until nothing changes any more
  if (!edge) memset(moved, 0, sizeof moved);
  for (int round = 0; round < 100; round++) {{
    bool changed = false;
    quick();
    for (int i = 0; i < FLOPS; i++) {{
      U on = FH[i] ? O[FR[i]] : Z[FR[i]], off = FH[i] ? Z[FR[i]] : O[FR[i]];
      U one = (O[FQ[i]] & off) | (O[FV[i]] & on), zero = (Z[FQ[i]] & off) | (Z[FV[i]] & on);
      if (U other = (one ^ O[FQ[i]]) | (zero ^ Z[FQ[i]])) {{
        changed = true;
        twice |= other & moved[i];
        moved[i] |= other;
      }}
      set(FQ[i], one, zero);
    }}
    if (!changed) return true;
  }}
  return false;
}}
static void clock_edge() {{
  all();
  for (int i = 0; i < FLOPS; i++) {{
    U on = FH[i] ? O[FR[i]] : Z[FR[i]], off = FH[i] ? Z[FR[i]] : O[FR[i]];
    next1[i] = (O[FD[i]] & off) | (O[FV[i]] & on);
    next0[i] = (Z[FD[i]] & off) | (Z[FV[i]] & on);
  }}
  {chr(10).join(w.edges)}
  for (int i = 0; i < FLOPS; i++) {{
    moved[i] = (next1[i] ^ O[FQ[i]]) | (next0[i] ^ Z[FQ[i]]);
    set(FQ[i], next1[i], next0[i]);
  }}
  {chr(10).join(w.commits)}
}}
#include "replay_main.h"
"""


def build(limit: float, top: dict, commands: list[str], work: Path) -> Path:
    work.mkdir(parents=True)
    source, binary = work / "replay.cpp", work / "replay"
    source.write_text(program(top, commands))
    proc = env.run([env.tool("c++"), "-std=c++17", "-O1", "-w", "-I", PARTS, "-o", binary, source],
                   cwd=work, timeout=limit, writable=[work])  # fmt: skip
    (work / "build.log").write_text(proc.output)
    if proc.timed_out or proc.returncode != 0:
        raise GateError("REPLAY_ERROR", f"the replay cannot be compiled: {proc.output[-600:]}")
    return binary


def replay(binary: Path, mutants: int, run: Path, out: Path, timeout: float) -> list[Answer]:
    """One answer for the design itself, and then for each mutant, about the scenario whose dump and notes are in `run`.

    An answer that is missing is an error, whatever the reason. Nothing may count as `same` because nobody looked.
    """
    out.mkdir(parents=True)
    proc = env.run([binary, run / "dump.vcd", run / NOTES], cwd=out, timeout=timeout, writable=[out], readable=[run])
    (out / "replay.log").write_text(proc.output)
    if proc.timed_out:
        raise GateError("REPLAY_TIMEOUT", f"the replay of {run.name} did not finish in {timeout} s")
    answers = read_answers(proc.output, mutants) if proc.returncode == 0 else None
    if answers is None:
        raise GateError("REPLAY_ERROR", f"the replay of {run.name} left no complete answer: {proc.output[-600:]}")
    if answers[0].state == DIFFERS:
        raise GateError("REPLAY_WRONG", f"the replay of the unmutated design does not follow {run.name}: {answers[0]}")
    return answers


def read_answers(text: str, mutants: int) -> list[Answer] | None:
    """Answers for the design and each mutant; None unless every one is there once and the end is marked."""
    lines = text.splitlines()
    if len(lines) != mutants + 2 or not re.fullmatch(r"complete \d+ \d+", lines[-1]):
        return None
    answers = []
    for copy, line in enumerate(lines[:-1]):
        if line == f"copy {copy} {SAME}":
            answers.append(Answer(SAME))
        elif found := re.fullmatch(rf"copy {copy} ({DIFFERS}|{UNKNOWN}) (\d+) (\S+)", line):
            answers.append(Answer(found[1], int(found[2]), found[3]))
        else:
            return None
    return answers


def check(answer: Answer, parted: int | None) -> str | None:
    """What contradicts `answer`, if on Icarus the dumps of the design and of the mutant part at this time, or never (None)."""
    if answer.state == UNKNOWN:
        return None
    if answer.state == SAME:
        return None if parted is None else f"it says that nothing differs, but the waveforms do at {parted}"
    if parted == answer.time:
        return None
    return f"it says that {answer.pin} differs first at {answer.time}, but the waveforms " + ("are equal" if parted is None else f"do at {parted}")


def first_difference(before: str, after: str) -> int | None:
    """The time at which two dumps without their headers part; None if never. The order of signals at one time does not count."""
    def steps(text: str) -> Iterable[tuple[int, frozenset[str]]]:
        for part in text.split("\n#")[1:]:
            when, *values = part.split("\n")
            yield int(when), frozenset(v for v in values if v and not v.startswith("$"))

    if before == after:
        return None
    for one, two in zip_longest(steps(before), steps(after)):
        if one != two:
            return min(step[0] for step in (one, two) if step)
    return None


def usable(design: Design) -> None:
    if set(design.macros) - {MACRO}:
        raise Unsupported(f"macros {', '.join(design.macros)}")
