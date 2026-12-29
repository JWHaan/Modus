"""Runs the scenarios of this repository on the golden model, and writes what the page's port must reproduce.

    python site/tests/reference.py OUT_DIR SCENARIO.yaml ...

The model (model/chip.py) takes the host's actions, not the levels of the serial port, and fixed levels at the pins. So two things are
added here: the frames of the host are read from its pins by the table "Exact times" of spec/architecture.md section 7, and the
devices of oracle/peers.py run beside the model in the same cycle, as they do beside the RTL. The devices are the originals; only the
simulator under them is replaced, by `Pins` below. Nothing here comes from site/js.

For NAME.yaml it writes NAME.json (the levels that the host drives, the devices, the number of cycles) for the port, and as the expected result
NAME.bin with 6 bytes for each cycle (ui, uio at the pads, uo, uio_out, uio_oe, 0) and NAME.trace with the records of ARCH "Trace".
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "test/programs"), str(ROOT / "test/surprise")]
from model.chip import DATA_ACCESS_CYCLES, Chip  # noqa: E402
from model.inputs import MEMORY_WORDS, UNWRITTEN, Action  # noqa: E402
from oracle import peers  # noqa: E402

REST = 0b1101_1101  # test/tb/loader.py
RESET = 2  # the devices see 2 cycles of the running chip before cycle 0 of the architecture


def host_of(scenario: dict):
    import importlib

    return importlib.import_module(scenario["testbench"]).host_of(scenario, ROOT)


# --- the host link, spec/architecture.md section 7 -----------------------------------------------------------------------------


def actions(ui: list[int], refused: set[int] = frozenset()) -> list[Action]:
    """The host's actions from the levels of ui in every cycle, each 4 cycles after its edge. `refused`: accesses in these cycles do not move the pointer."""
    found: list[Action] = []
    pointer = {"p": 0, "d": 0}
    bits: list[int] | None = None
    for n in range(1, len(ui)):
        before, now = ui[n - 1], ui[n]
        if before & 16 and not now & 16:
            bits = []
        elif now & 16:
            bits = None
        if bits is None or not (now & 32 and not before & 32):
            continue
        bits.append(now >> 6 & 1)
        if len(bits) <= 8:
            continue
        command = int("".join(map(str, bits[:8])), 2)
        register, thread, place = command & 127, command & 3, len(bits) - 9

        def act(kind: str, *values: int) -> None:
            found.append(Action(n + 4, kind, values, f"cycle {n}"))  # noqa: B023

        if command & 128:
            if place % 24:
                continue
            if register in (5, 7):
                memory = "p" if register == 5 else "d"
                act(f"{memory}read", pointer[memory])
                pointer[memory] = (pointer[memory] + (n + 4 not in refused)) % 256
            elif register >> 2 == 4:
                act("stat", thread)
            elif register >> 2 == 7:
                act("rx", thread)
        elif place % 16 == 15:
            word = int("".join(map(str, bits[-16:])), 2)
            if register == 1:
                act("run", word & 15)
            elif register in (4, 6):
                pointer["p" if register == 4 else "d"] = word & 255
            elif register in (5, 7):
                memory = "p" if register == 5 else "d"
                act(f"{memory}write", pointer[memory], word)
                pointer[memory] = (pointer[memory] + (n + 4 not in refused)) % 256
            elif register >> 2 == 4:
                act("clear", thread, word & 31)
            elif register >> 2 == 5:
                act("entry", thread, word & 255)
            elif register >> 2 == 6:
                act("tx", thread, word)
    return found


# --- the devices of oracle/peers.py without cocotb -----------------------------------------------------------------------------


class _Point:
    def __init__(self, name: str) -> None:
        self.name = name

    def __await__(self):
        yield self.name


class Pins:
    """What a device of oracle/peers.py needs of `_Pins`."""

    def __init__(self) -> None:
        self.ui: dict[int, int] = {}
        self.uio: dict[int, int] = {}
        self.seen = (0xFF, 0xFF, 0xFF)  # ui, uo, uio
        self.first = True

    async def settled(self) -> None:
        await _Point("settled")

    async def next_cycle(self) -> None:
        await _Point("next")

    async def out_of_reset(self) -> None:
        await _Point("settled")

    def read(self, pin: str) -> int:
        name, index = peers._split(pin)
        return self.seen[("ui_in", "uo_out", "uio").index(name)] >> index & 1

    def drive(self, pin: str, level: int | None) -> None:
        name, index = peers._split(pin)
        if name == "ui_in":
            self.ui[index] = 1 if level is None else level
        elif level is None:
            self.uio.pop(index, None)
        else:
            self.uio[index] = level


class Devices:
    def __init__(self, given: list[dict]) -> None:
        self.pins = Pins()
        self.tasks = []
        for peer in given:
            make, _, _ = peers.KINDS[peer["kind"]]
            task = make(self.pins, peer["pins"], peer.get("config", {}))
            self.tasks.append([task, task.send(None)])  # to the first point: the pins are at rest, reset is on

    def _go(self, point: str) -> None:
        for entry in list(self.tasks):
            if entry[1] == point:
                try:
                    entry[1] = entry[0].send(None)
                except StopIteration:
                    self.tasks.remove(entry)

    def next(self) -> None:
        self._go("next")

    def settled(self, ui: int, uo: int, uio: int) -> None:
        self.pins.seen = ui, uo, uio
        self._go("settled")

    def apply(self, ui: int) -> tuple[int, int]:
        outside = 0xFF
        for bit, level in self.pins.ui.items():
            ui = ui & ~(1 << bit) | level << bit
        for bit, level in self.pins.uio.items():
            outside = outside & ~(1 << bit) | level << bit
        return ui, outside


# --- a run -----------------------------------------------------------------------------------------------------------------------


def run(levels: dict[int, dict[int, int]], given: list[dict], cycles: int) -> tuple[bytes, list[str]]:
    ui, driven = REST, []
    for c in range(cycles):
        for bit, level in levels.get(c, {}).items():
            ui = ui & ~(1 << bit) | level << bit
        driven.append(ui)
    refused: set[int] = set()
    while True:  # only the model knows which accesses to a memory it refuses; the next pointer depends on it
        given_actions = [a for a in actions(driven, refused) if a.cycle < cycles]
        out, records = once(given_actions, driven, given, cycles)
        seen = {int(r.split()[1]) - (DATA_ACCESS_CYCLES - 1) * (r.split()[2][0] == "d") for r in records if r.endswith(" refused")}
        if seen == refused:
            return out, records
        refused = seen


def once(given_actions: list[Action], driven: list[int], given: list[dict], cycles: int) -> tuple[bytes, list[str]]:
    # The serial port as it is at the pins; no device drives ui[4] to ui[6].
    chip = Chip([UNWRITTEN] * MEMORY_WORDS, {}, given_actions)
    devices = Devices(given)
    for _ in range(RESET):
        devices.next()
        devices.settled(devices.apply(REST)[0], 0xFF, devices.apply(REST)[1])
    out = bytearray()
    for c in range(cycles):
        devices.next()
        chip.pins[c] = devices.apply(driven[c])
        chip._cycle(c)  # `shown` is what the pins had in cycle c; `uo` can already be that of the next cycle, after a stop
        del chip.pins[c]
        both = chip.levels[c]
        out += bytes((both & 255, both >> 8, *chip.shown, 0))
        devices.settled(both & 255, chip.shown[0], both >> 8)
    return bytes(out), chip.records


def main(folder: Path, files: list[str]) -> None:
    for file in files:
        scenario = yaml.safe_load(Path(file).read_text())
        host = host_of(scenario)
        cycles, given = scenario["max_cycles"], scenario.get("peers") or []
        pins, records = run(host.levels, given, cycles)
        name = folder / scenario["name"]
        levels = [[c, *item] for c, bits in sorted(host.levels.items()) for item in bits.items()]
        name.with_suffix(".json").write_text(json.dumps({"name": scenario["name"], "cycles": cycles, "host": levels, "peers": given}))
        name.with_suffix(".bin").write_bytes(pins)
        name.with_suffix(".trace").write_text("".join(r + "\n" for r in records))


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2:])
