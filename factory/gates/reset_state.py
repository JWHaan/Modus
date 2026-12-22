"""What a reset leaves unknown, for the search from reset in the mutation gate.

A register without a reset holds garbage until the design writes it. The simulation shows that garbage as
unknown, and the oracle accepts no pin that depends on it, so it is the same for every scenario. To know which
registers these are, all of them start unknown here, `rst_n` is low, and the input pins may do anything.
Each bit gets the set of values that it can have in the simulation. A register counts as unknown only if no
bit of it can have any other value, now or after more cycles of reset. Whatever is not certain counts as known.
"""
from __future__ import annotations

from collections.abc import Callable
from functools import cache
from graphlib import TopologicalSorter
from itertools import product

Values = frozenset[str]
UNKNOWN: Values = frozenset("x")
PIN: Values = frozenset("01")
ANY: Values = frozenset("01x")  # also the outputs of hard macros, and of cells that are not listed below

GATES: dict[str, Callable[..., str]] = {
    "$_NOT_": lambda a: {"0": "1", "1": "0"}.get(a, "x"),
    "$_AND_": lambda a, b: "0" if "0" in (a, b) else "1" if a == b == "1" else "x",
    "$_OR_": lambda a, b: "1" if "1" in (a, b) else "0" if a == b == "0" else "x",
    "$_XOR_": lambda a, b: "x" if "x" in (a, b) else str(int(a != b)),
    "$_MUX_": lambda a, b, s: a if s == "0" or a == b else b if s == "1" else "x",
}


@cache
def _output(kind: str, *inputs: Values) -> Values:
    return frozenset(GATES[kind](*values) for values in product(*inputs))


def after_reset(top: dict, running: str) -> tuple[list[str], int]:
    """The `$dff` cells that reset leaves unknown, and after how many cycles of reset no more bits become 0 or 1.

    `top` is a flat netlist from Yosys as JSON: gates, and registers as `$dff`. The register `running` drives `rst_n`.
    """
    registers = {name: cell["connections"] for name, cell in top["cells"].items() if cell["type"] == "$dff"}
    gates = {}
    for cell in top["cells"].values():
        if cell["type"] in GATES:
            pins = cell["connections"]
            gates[pins["Y"][0]] = (cell["type"], [pins[port][0] for port in "ABS" if port in pins])
    order = [bit for bit in TopologicalSorter({y: inputs for y, (_, inputs) in gates.items()}).static_order() if bit in gates]
    fixed: dict[int | str, Values] = {"0": frozenset("0"), "1": frozenset("1")}
    fixed |= {bit: PIN for port in top["ports"].values() if port["direction"] == "input" for bit in port["bits"]}
    fixed |= {bit: fixed["0"] for bit in registers.pop(running)["Q"]}
    data = {q: d for pins in registers.values() for q, d in zip(pins["Q"], pins["D"])}

    state = {q: UNKNOWN for q in data}
    cycles, settled = 0, 1
    while True:
        values = fixed | state
        for bit in order:
            kind, inputs = gates[bit]
            values[bit] = _output(kind, *(values.get(i, ANY) for i in inputs))
        after = {q: values.get(d, ANY) for q, d in data.items()}
        if after == state:
            return [name for name, pins in registers.items() if all(state[q] == UNKNOWN for q in pins["Q"])], settled
        cycles += 1
        if any(after[q] != state[q] and after[q] in (fixed["0"], fixed["1"]) for q in data):
            settled = cycles
        state = after
