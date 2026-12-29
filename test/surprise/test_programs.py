"""W13, W16 to W18, W20 and W21: what README.md of this folder promises about the files of each program. What the programs do on the pins is judged by the scenarios w13_*.yaml.

`faults` and `unjudged` are tried on planted mistakes in test/standin/test_contract.py.
"""
import json
import re
from pathlib import Path

import pytest
import yaml

from factory.testing import candidate_root

BASE, MOST = 85, 171
PACKAGES = ("W13", "W16", "W17", "W18", "W20", "W21")
# output pins, largest speedup
# A largest speedup of 1 means that no time of the protocol is slowed or divided (mdio.md, mil1553.md, can.md, usb.md)
PROGRAMS = {"onewire": ({"uio4"}, 4), "swd": ({"uio5", "uio6"}, 2), "dali": ({"uo6"}, 50), "nec": (set(), 50), "nec_send": ({"uo7"}, 20),
            "mdio": ({"uio6"}, 1), "mil1553": ({"uo6", "uo7"}, 1), "can_send": ({"uo6"}, 1), "can_receive": ({"uo6"}, 1),
            "jtag": ({"uio5", "uio6", "uio7"}, 2), "ps2": ({"uio2", "uio3"}, 10), "usb": ({"uio4", "uio5"}, 1)}
# A program may claim these output pins in addition, or leave them alone: the scratch pin (mil1553.md, can.md)
OPTIONAL = {"mil1553": {"uio7"}, "can_send": {"uio7"}, "can_receive": {"uio7"}}
# The least number of scenarios that the sim gate runs on each program. The three in slow/ are not among them
SCENARIOS = {"onewire": 10, "swd": 11, "dali": 8, "nec": 11, "nec_send": 3, "mdio": 11, "mil1553": 15, "can_send": 7, "can_receive": 9,
             "jtag": 11, "ps2": 13, "usb": 6}
TEST = Path(__file__).resolve().parents[1]


def faults(name: str, source: str, words: int, certificate: dict) -> list[str]:
    pins, speedup = PROGRAMS[name]
    out = []
    if certificate["base"] != BASE:
        out.append(f"it begins at {certificate['base']}, not at {BASE}")
    if not words == certificate["words"] <= MOST:
        out.append(f"{words} words in the .hex, {certificate['words']} in the certificate, at most {MOST} are free beside uart.asm")
    threads = certificate["threads"]
    if [t["thread"] for t in threads] != [2]:
        return [*out, f"one entry of thread 2 is wanted, there are entries for the threads {[t['thread'] for t in threads]}"]
    if set(threads[0]["pins"]) - OPTIONAL.get(name, set()) != pins:
        out.append(f"output pins {threads[0]['pins']}, wanted {sorted(pins)}")
    if not threads[0]["events"]:
        out.append("no checked event")
    changeable = [p for p in threads[0]["patches"] if p["low"] < p["high"]]
    if not changeable and speedup > 1:
        out.append("no LDW ... in, so the scenarios cannot divide the times")
    for p in changeable:
        if p["value"] % speedup or not p["low"] <= p["value"] // speedup <= p["value"] <= p["high"]:
            out.append(f"the LDW at {p['address']} holds {p['value']} in {p['low']}..{p['high']}; it must be a multiple of {speedup} and the range must hold {p['value']} / {speedup}")
    code = [line.split(";")[0] for line in source.splitlines()]
    out += [f"line {k}: data memory belongs to the other threads" for k, line in enumerate(code, 1) if re.match(r"\s*(\w+:\s*)?(LD|ST)\s", line, re.I)]
    return out


def scenarios(folder: Path) -> list[str]:
    """The program of each scenario of these packages in this folder."""
    found = [yaml.safe_load(path.read_text()) for path in sorted(folder.glob("*.yaml"))]
    return [Path(s["program"]).stem for s in found if s["package"] in PACKAGES]


def unjudged(name: str, active: list[str], waiting: list[str]) -> list[str]:
    """The sim gate reads test/scenarios/ only. A program whose scenarios still wait elsewhere would land without a judge."""
    out = [f"{waiting.count(name)} scenarios of {name} still wait in test/surprise/scenarios/"] if name in waiting else []
    if active.count(name) < SCENARIOS[name]:
        out.append(f"{active.count(name)} scenarios of {name} are in test/scenarios/, at least {SCENARIOS[name]} are wanted")
    return out


def present() -> list[str]:
    return [n for n in PROGRAMS if (candidate_root() / f"programs/{n}.asm").is_file()]


def test_at_least_three_protocols():
    """W13 is done when three protocols work. nec.asm and nec_send.asm are one protocol, so are can_send.asm and can_receive.asm."""
    protocols = {n.split("_")[0] for n in present()}
    assert len(protocols) >= 3, f"there are programs for {sorted(protocols)}"


@pytest.mark.parametrize("name", PROGRAMS)
def test_the_contract(name):
    if name not in present():  # which ones exist is the matter of the test above
        return
    folder = candidate_root() / "programs"
    words = [w for w in (folder / f"{name}.hex").read_text().split() if re.fullmatch("[0-9A-Fa-f]{4}", w)]
    found = faults(name, (folder / f"{name}.asm").read_text(), len(words), json.loads((folder / f"{name}.cert.json").read_text()))
    assert not found, "\n".join(found)


@pytest.mark.parametrize("name", PROGRAMS)
def test_the_sim_gate_has_its_scenarios(name):
    if name not in present():
        return
    found = unjudged(name, scenarios(TEST / "scenarios"), scenarios(TEST / "surprise" / "scenarios"))
    assert not found, "\n".join(found)
