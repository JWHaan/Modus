"""Builds or runs one cocotb simulation. Started as a confined subprocess by the `sim` gate.

usage: python -P cocotb_run.py build|test CONFIG.json

The repository comes last on the import path, so that a file planted in its root shadows nothing. Python
has a package called `test` of its own, so the folder test/ alone, as a link, comes first. cocotb hands
the path on.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from cocotb_tools.runner import Icarus, Runner, Verilator

VERILATOR_BUILD = [
    "--timing", "--trace-depth", "1", "-Wno-fatal", "--x-initial", "unique", "--x-assign", "unique",
]  # fmt: skip


class IcarusVcd(Icarus):
    """The stock runner passes -none, which would switch off the dump of tb.v."""

    def _test_command(self) -> list[list[str]]:
        return [[arg for arg in command if arg != "-none"] for command in super()._test_command()]


def runner(simulator: str) -> Runner:
    return {"icarus": IcarusVcd, "netlist": IcarusVcd, "verilator": Verilator}[simulator]()


def build(config: dict) -> None:
    verilator = config["simulator"] == "verilator"
    runner(config["simulator"]).build(
        sources=config["sources"],
        includes=config["includes"],
        defines={"TOP": config["top"]},
        hdl_toplevel="tb",
        build_args=VERILATOR_BUILD if verilator else [],
        build_dir=config["build_dir"],
        always=True,
        waves=verilator,  # compiles tracing in; tb.v decides what is dumped
    )


def test(config: dict) -> None:
    if config["tests"]:
        links = Path(config["test_dir"]) / "imports"
        links.mkdir()
        (links / "test").symlink_to(config["tests"])
        sys.path.insert(0, str(links))
    seed = config["seed"]
    # Verilator gives registers this start value; on Icarus they start unknown.
    start = [f"+verilator+seed+{seed}", f"+verilator+rand+reset+{config['fill']}"]
    runner(config["simulator"]).test(
        hdl_toplevel="tb",
        hdl_toplevel_lang="verilog",
        test_module=config["testbench"],
        build_dir=config["build_dir"],
        test_dir=config["test_dir"],
        results_xml=str(Path(config["test_dir"]) / "results.xml"),
        seed=seed,
        test_args=start if config["simulator"] == "verilator" else [],
        plusargs=config["plusargs"],
        extra_env=config["env"],
    )


if __name__ == "__main__":
    sys.path.append(str(Path(__file__).resolve().parents[2]))
    {"build": build, "test": test}[sys.argv[1]](json.loads(Path(sys.argv[2]).read_text()))
