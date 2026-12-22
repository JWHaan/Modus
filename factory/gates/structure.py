"""structure: properties of the elaborated netlist that no simulation can establish."""
from __future__ import annotations

from factory.gates.common import (
    Context,
    Report,
    gate,
    load_design,
    load_netlist,
    read_design_script,
    source_location,
    workdir,
    yosys,
)
from factory.gates.lint import check_problems
from factory.result import Finding

TIMEOUT_S = 300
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


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    design = load_design(ctx)
    work = workdir(ctx, "structure")
    raw, clean = work / "raw.json", work / "clean.json"
    script = (
        read_design_script(design)
        + f"proc\nflatten\nwrite_json {raw}\n"
        + "check -force-detailed-loop-check\n"
        + f"opt_expr\nopt_clean\nwrite_json {clean}\n"
    )
    findings = check_problems(yosys(ctx, work, script, TIMEOUT_S))
    raw_top, top = load_netlist(raw, design.top), load_netlist(clean, design.top)
    findings += _ports(top) + _latches(raw_top) + _initial_values(raw_top) + _macro_ties(ctx, top)
    if not any(f.code == "TOP_PORTS" for f in findings):
        findings += _outputs(top)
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
