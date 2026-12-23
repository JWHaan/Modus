"""The chip as Yosys reads it, flattened and written back as Verilog, for `sim` and `mutation`.

Source and silicon can differ where simulators and synthesis read Verilog differently: attributes,
`unique case`, x as "do not care", floating wires. Simulating this netlist shows such a difference.
Unknown values stay unknown: nothing is merged into clock enables, where a simulator would hide them,
and constants that the source left open are kept.
"""
from __future__ import annotations

from factory import env
from factory.gates.common import Design, read_design_script

MAPS = env.REPO / "factory" / "fixtures" / "netlist"
YOSYS_TIMEOUT_S = 300
OPT = "opt -keepdc -nodffe -nosdff\n"


def netlist_script(design: Design) -> str:
    """Yosys commands that turn the source into one flat module of simple cells."""
    return read_design_script(design) + f"proc -norom\nflatten\n{OPT}techmap -map {MAPS}/pmux.v t:$pmux\n{OPT}"


def simulated_script(design: Design) -> str:
    """The same for `sim`, with resets and memory writes as multiplexers in front of plain registers.

    Verilog writes them as `if`, where a simulator takes an unknown condition for false and hides it.
    """
    return netlist_script(design) + f"async2sync\ndffunmap\nmemory_map -keepdc\n{OPT}"
