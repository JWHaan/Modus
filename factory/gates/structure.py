"""structure: properties of the elaborated netlist that no simulation can establish."""
from __future__ import annotations

import json
import re
from pathlib import Path

from factory.gates.common import (
    Context,
    GateError,
    Report,
    blocks,
    gate,
    load_design,
    load_netlist,
    read_sources_script,
    source_location,
    workdir,
    yosys,
)
from factory.gates.lint import check_problems
from factory.result import Finding

TIMEOUT_S = 300
# Kept even if nothing in the chip depends on them yet, so that the rules for clocks and macros see all of them.
_STORES = "t:$*dff* t:$dlatch* t:$adlatch* t:$sr t:$ff t:$mem*"
PORTS = {
    "ui_in": ("input", 8), "uo_out": ("output", 8), "uio_in": ("input", 8), "uio_out": ("output", 8),
    "uio_oe": ("output", 8), "ena": ("input", 1), "clk": ("input", 1), "rst_n": ("input", 1),
}  # fmt: skip
# A hard macro reads these pins as settings. Unconnected or driven by logic, the memory may not work,
# or its self-test port may take over: https://github.com/IHP-GmbH/IHP-Open-PDK, sg13g2_sram.
MACRO_TIES = {"A_DLY": "1", "A_BIST_EN": "0"}
LATCHES = {"$dlatch", "$adlatch", "$dlatchsr", "$sr"}
_PLAIN_FLOPS = {"$dff", "$dffe", "$sdff", "$sdffe", "$sdffce"}
_ASYNC_RESET_FLOPS = {"$adff", "$adffe"}
# Load data without a clock edge, or have two asynchronous controls. The library has no such cell.
_ASYNC_LOAD_FLOPS = {"$aldff", "$aldffe", "$dffsr", "$dffsre", "$ff"}
# Where clk may go: registers and memories, the macro, and the trigger of an `assert`, which is not in the chip.
_CLOCK_PORTS = {"CLK", "A_CLK", "TRG"}


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    design = load_design(ctx)
    work = workdir(ctx, "structure")
    declared, used, raw, clean = (work / name for name in ("declared.txt", "used.json", "raw.json", "clean.json"))
    script = (
        read_sources_script(design)
        + f"tee -q -o {declared} ls\nhierarchy -check -top {design.top}\nproc\nwrite_json {used}\n"
        + f"flatten\nwrite_json {raw}\n"
        + "check -force-detailed-loop-check\n"
        + f"setattr -set keep 1 {' '.join([_STORES, *(f't:{m}' for m in design.macros)])}\n"
        + f"opt_expr\nopt_clean\nwrite_json {clean}\n"
    )
    findings = check_problems(yosys(ctx, work, script, TIMEOUT_S))
    raw_top, top = load_netlist(raw, design.top), load_netlist(clean, design.top)
    findings += _unused_modules(ctx, declared.read_text(), json.loads(used.read_text())["modules"])
    findings += _ports(top) + _latches(raw_top) + _initial_values(raw_top) + _macro_ties(ctx, top)
    if not any(f.code == "TOP_PORTS" for f in findings):
        findings += _outputs(top) + _clocks(ctx, top, top["ports"]["clk"]["bits"], top["ports"]["rst_n"]["bits"])
        seen = {(f.code, f.file, f.line) for f in findings}
        findings += [f for f in _blocks(ctx, work, used, design.top) if (f.code, f.file, f.line) not in seen]
    flops = [c for c in top["cells"].values() if "dff" in c["type"]]
    report.metrics["flop_bits"] = sum(len(c["connections"]["Q"]) for c in flops)
    report.artifacts.append(str(clean))
    return findings


def _where(item: dict) -> tuple[str | None, int | None]:
    return source_location(item.get("attributes", {}).get("src", ""))


def _ports(top: dict) -> list[Finding]:
    actual = {name: (p["direction"], len(p["bits"])) for name, p in top["ports"].items()}
    return [
        Finding("TOP_PORTS", f"top-level port {name} does not match the Tiny Tapeout interface",
                signal=name, expected=PORTS.get(name), actual=actual.get(name))
        for name in sorted(PORTS.keys() | actual.keys()) if PORTS.get(name) != actual.get(name)
    ]  # fmt: skip


def _unused_modules(ctx: Context, listing: str, used: dict) -> list[Finding]:
    """Modules in src/ that are not in the elaborated chip: no RTL gate looks at those."""
    declared = set(re.findall(r"^\s+(\S+)$", listing, re.M)) - set(ctx.policy["chip"]["macros"])
    if not declared:
        raise GateError("NETLIST_UNREADABLE", f"cannot read the list of modules: {listing[-300:]}")
    # A module with parameters is called $paramod\\name\\... or $paramod$hash\\name.
    names = {re.sub(r"^\$paramod[^\\]*\\([^\\]+).*", r"\1", name) for name in used}
    return [
        Finding("MODULE_UNUSED", f"module {name} is not part of the chip below the top, so nothing would check it:"
                " instantiate it or leave it out", signal=name)
        for name in sorted(declared - names)
    ]  # fmt: skip


def _latches(top: dict) -> list[Finding]:
    return [
        Finding("LATCH", f"latch inferred ({cell['type']}): give the signal a value on every path", *_where(cell))
        for cell in top["cells"].values() if cell["type"] in LATCHES
    ]  # fmt: skip


def _initial_values(top: dict) -> list[Finding]:
    return [
        Finding("INITIAL_VALUE", f"{name} has an initial value, which silicon does not have", *_where(net), signal=name)
        for name, net in top["netnames"].items() if set(net["attributes"].get("init", "x")) - set("x")
    ]  # fmt: skip


def _macro_ties(ctx: Context, top: dict) -> list[Finding]:
    return [
        Finding("MACRO_TIE", f"tie {pin} of {name} to 1'b{level}", *_where(cell), signal=f"{name}.{pin}",
                expected=level, actual=cell["connections"].get(pin))
        for name, cell in top["cells"].items() if cell["type"] in ctx.policy["chip"]["macros"]
        for pin, level in MACRO_TIES.items() if cell["connections"].get(pin) != [level]
    ]  # fmt: skip


def _blocks(ctx: Context, work: Path, used: Path, top: str) -> list[Finding]:
    """The rules for clocks in each block on its own. In the chip, an input that is tied to 0 until another package
    connects it makes logic disappear; here every input is open."""
    chip, findings = load_netlist(used, top), []
    registered = {b for c in chip["cells"].values() if "dff" in c["type"] for b in c["connections"]["Q"]}
    clock, reset = chip["ports"]["clk"]["bits"], chip["ports"]["rst_n"]["bits"]
    for i, (name, instances) in enumerate(blocks(used, top).items()):
        netlist = work / f"block{i}.json"
        yosys(ctx, work, f"read_json {used}\nhierarchy -top {name}\nflatten\nopt_expr\nopt_clean\nwrite_json {netlist}\n",
              TIMEOUT_S, f"block{i}")  # fmt: skip
        block = load_netlist(netlist, name)
        for pins in instances:
            clocks = [b for p, bits in pins.items() if bits == clock for b in block["ports"][p]["bits"]]
            resets = [b for p, bits in pins.items() if bits == reset or set(bits) <= registered for b in block["ports"][p]["bits"]]
            findings += _clocks(ctx, block, clocks, resets)
    return findings


def _clocks(ctx: Context, top: dict, clock: list, resets: list) -> list[Finding]:
    """Everything that stores a value does so at the rising edge of `clk`, and only `rst_n` or another
    flip-flop may reset it at any other moment. So nothing inside the chip moves with an input pin.
    And clk only clocks: read as a value it is 1 in a simulator, just after the edge, and 0 in a register."""
    flops = {k: c for k, c in top["cells"].items() if c["type"] in _PLAIN_FLOPS | _ASYNC_RESET_FLOPS}
    registered = {bit for cell in flops.values() for bit in cell["connections"]["Q"]} | set(resets)
    findings = []

    def bad(code: str, message: str, name: str, cell: dict) -> None:
        findings.append(Finding(code, message, *_where(cell), signal=name))

    for name, cell in top["cells"].items():
        kind, pins, params = cell["type"], cell["connections"], cell.get("parameters", {})
        memory = kind.startswith(("$memrd", "$memwr"))
        if read := sorted(port for port, bits in pins.items() if port not in _CLOCK_PORTS and set(clock) & set(bits)):
            bad("CLOCK", f"clk is used as a value ({', '.join(read)} of {kind}); it may only clock registers", name, cell)
        if kind in _ASYNC_LOAD_FLOPS:
            bad("ASYNC_LOAD", f"a flip-flop loads data without waiting for clk ({kind})", name, cell)
        elif kind in ctx.policy["chip"]["macros"]:
            if not _is(pins.get("A_CLK"), clock):
                bad("CLOCK", "A_CLK of a macro must be clk itself", name, cell)
        elif memory and int(params["CLK_ENABLE"], 2) == 0:
            if kind.startswith("$memwr"):  # reading without a clock is a multiplexer
                bad("LATCH", "memory written without a clock edge", name, cell)
        elif memory or name in flops:
            if not _is(pins["CLK"], clock) or int(params["CLK_POLARITY"], 2) != 1:
                bad("CLOCK", "clocked by something other than the rising edge of clk", name, cell)
            if kind in _ASYNC_RESET_FLOPS and not set(pins["ARST"]) <= registered:
                bad("ASYNC_RESET", "asynchronous reset made of logic; use rst_n or the output of a flip-flop", name, cell)
    return findings


def _is(pin: list | None, clock: list) -> bool:
    return bool(pin) and set(pin) <= set(clock)


def _outputs(top: dict) -> list[Finding]:
    """Every output pin must come straight from a flip-flop on `clk`, or be a constant."""
    driver = {}
    for name, cell in top["cells"].items():
        for port, bits in cell["connections"].items():
            if cell["port_directions"].get(port) != "input":
                driver.update({bit: (name, port) for bit in bits if isinstance(bit, int)})
    clock, reset = top["ports"]["clk"]["bits"][0], top["ports"]["rst_n"]["bits"][0]

    def flop_problem(bit: int) -> tuple[str, str, dict] | None:
        if bit not in driver:
            return "OUTPUT_COMBINATIONAL", "is wired to an input or to nothing", {}
        name, port = driver[bit]
        cell = top["cells"][name]
        kind, pins, params = cell["type"], cell["connections"], cell.get("parameters", {})
        if kind not in _PLAIN_FLOPS | _ASYNC_RESET_FLOPS or port != "Q":
            return "OUTPUT_COMBINATIONAL", f"is driven by {kind}, not by a flip-flop", cell
        if pins["CLK"] != [clock] or int(params["CLK_POLARITY"], 2) != 1:
            return "OUTPUT_CLOCK", "comes from a flip-flop that is not on the rising edge of clk", cell
        if kind in _ASYNC_RESET_FLOPS:
            source = pins["ARST"][0]
            synchroniser = driver.get(source, ("", ""))[0]
            if source != reset and top["cells"].get(synchroniser, {}).get("type") not in _PLAIN_FLOPS | _ASYNC_RESET_FLOPS:
                return "OUTPUT_ASYNC", "can change through an asynchronous reset made of logic", cell
        return None

    findings = []
    for port in ("uo_out", "uio_out", "uio_oe"):
        for i, bit in enumerate(top["ports"][port]["bits"]):
            if bit in ("0", "1"):
                continue
            problem = flop_problem(bit) if isinstance(bit, int) else ("NO_DRIVER", "has no defined driver", {})
            if problem:
                code, text, cell = problem
                findings.append(Finding(code, f"{port}[{i}] {text}", *_where(cell), signal=f"{port}[{i}]"))
    return findings
