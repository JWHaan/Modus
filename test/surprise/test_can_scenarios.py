"""The scenarios of CAN against an ideal node and against a dead design. They need the host of the bench, so they are not in oracle/tests."""
from pathlib import Path

import pytest
import yaml

from oracle.can_device import CanNode
from oracle.judge import judge
from oracle.tests import can_wave as wave
from oracle.tests.can_wave import RESET
from oracle.tests.test_can import play
from oracle.trace import PinTrace
from test.programs.w12_host import ProgramHost
from test.tb.loader import Host

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = sorted((ROOT / "test/scenarios").glob("w13_can_*.yaml"))
BIT = 120
AFTER = 240  # a result is in RX this long after the bit that completes it (test/surprise/can.md)


class HostWithoutProgram(ProgramHost):
    """The host script of a scenario; the program is not there, so nothing is loaded."""

    def load(self, arguments):
        self.at += 45_000 if not arguments else 25_000


def host_times(scenario):
    """(host, cycles of the `tx` commands, cycle in which each word of a read leaves RX)."""
    script = scenario["plusargs"]["host"]
    host = HostWithoutProgram(script, ROOT, "programs/can.hex", True)
    tx_at, at = [], 0
    for part in (p.split() for p in script.split(";")):
        if part[0] == "at":
            at = int(part[1])
        elif part[0] == "tx":
            tx_at.append(at)
    pops = []
    plain_host = Host("", ROOT, None)
    for part in (p.split() for p in script.split(";")):
        if part[0] == "at":
            plain_host.at = int(part[1])
        elif part[0] == "read" and part[1] == "0x1E":
            plain_host.read(0x1E, int(part[2]))
            pops += [last - 23 * 16 + 4 for last in plain_host.edges[-1]]
    return host, tx_at, pops


class Ideal:
    """A node that does exactly what test/surprise/can.md asks, at the typical times."""

    def __init__(self, scenario, tx_at):
        check = next(c for c in scenario["checks"] if c["protocol"] == "can")
        self.frames = check["expect"]["frames"]
        peer = next(p for p in scenario["peers"] if p["kind"] == "can_node")
        self.peer = peer["config"]
        self.incoming = list(self.peer.get("frames", []))
        self.sender = any("send" in f for f in self.frames)  # can_send hears the frames of others and says nothing
        self.words_at = list(tx_at)
        self.results = []  # (cycle in which the word is in RX, word)

    def run(self, cycles):
        node = CanNode(self.peer)
        tx, rx = [], [1]
        plan, todo = {}, list(self.frames)
        quiet, sending = 0, None
        for c in range(cycles):
            level = plan.pop(c, 1)
            tx.append(level)
            now = node.step({"tx": level})["rx"]
            quiet = quiet + 1 if rx[c] else 0
            if sending is not None:
                sending = self.watch(sending, c, rx[c], plan)
            elif todo and "send" in todo[0] and self.words_at and c > self.words_at[0] + 3000 and quiet >= 17 * BIT:
                frame = todo.pop(0)["send"]
                self.words_at.pop(0)
                bits = wave.whole(frame["id"], frame["data"])
                for k, bit in enumerate(bits):
                    for i in range(BIT):
                        plan[c + 1 + k * BIT + i] = int(bit)
                sending = (c + 1, bits, len(wave.on_wire(frame["id"], frame["data"])))
            elif todo and "receive" in todo[0] and self.incoming and c == self.incoming[0]["at"]:
                want, frame = todo.pop(0), self.incoming.pop(0)
                if not self.sender:
                    self.receive(want, frame, plan)
            rx.append(now)
        assert not todo, f"the ideal node did not reach {todo}"
        return tx, rx[:-1]

    def watch(self, sending, c, level, plan):
        sof, bits, length = sending
        k, offset = divmod(c - sof, BIT)
        if offset != 90 or k < 0:
            return sending
        if k <= 12 and bits[k] == "1" and level == 0:
            for later in [t for t in plan if t > c]:
                del plan[later]
            # The winner's frame has at most 130 bits; the word is due 2,000 cycles after its end.
            self.results.append((c + AFTER, 3))
            return None
        if k == length + 1:
            self.results.append((sof + (k + 1) * BIT + AFTER, 1 if level == 0 else 2))
            return None
        return sending

    def receive(self, want, frame, plan):
        identifier, data, at = frame["id"], frame["data"], frame["at"]
        starts = wave.edges(frame.get("bit_cycles", 120), 200)
        bits = wave.on_wire(identifier, data, frame.get("crc_xor", 0))

        def word(plain_bits, value):
            k = len(wave.stuff(wave.plain(identifier, data)[:plain_bits]))
            self.results.append((at + starts[k] + AFTER, value))

        words = [(12, identifier), (19, len(data))]
        for i in range(0, len(data), 2):
            pair = data[i:i + 2]
            words.append((19 + 8 * (i + len(pair)), int.from_bytes(bytes(pair), "big")))
        if want["outcome"] == "stuff_error":
            text = wave.plain(identifier, data)
            size = [len(wave.stuff(text[:k])) for k in range(len(text) + 1)]
            stuffed = [size[k] - 1 for k in range(1, len(size)) if size[k] - size[k - 1] == 2]  # places on the wire
            wrong = stuffed[frame.get("stuff_bit", 0)]
            for count, value in words:  # a word whose last bit came before the wrong one is reported
                if size[count - 1] < wrong:
                    self.results.append((at + starts[size[count - 1] + 1] + AFTER, value))
            self.results.append((at + starts[wrong + 1] + AFTER, 3))
            return
        for count, value in words:
            word(count, value)
        slot = len(bits) + 1
        good = want["outcome"] == "ack"
        self.results.append((at + starts[slot + 1] + AFTER, 1 if good else 2))
        if good:
            for c in range(at + starts[slot], at + starts[slot + 1]):
                plan[c] = 0


def read_words(scenario):
    spi = next(c for c in scenario["checks"] if c["id"] == "host_reads")
    out = []
    for frame in spi["expect"]["frames"]:
        miso = frame["miso"][1:]
        out.append([miso[k + 1] << 8 | miso[k + 2] for k in range(0, len(miso), 3)])
    return out


def test_there_are_scenarios():
    assert len(SCENARIOS) == 16


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_an_ideal_node_passes_the_scenario(path):
    scenario = yaml.safe_load(path.read_text())
    host, tx_at, pops = host_times(scenario)
    assert scenario["max_cycles"] <= 250_000
    assert max(host.at, *host.levels) + 3 <= scenario["max_cycles"]
    for echo in (c for c in scenario["checks"] if c["protocol"] == "uart"):
        frames = len(echo["expect"]["bytes"]) * 10 * echo["config"]["cycles_per_bit"]
        assert echo["config"]["idle_cycles"][0] + frames < scenario["max_cycles"], "the run ends before the echo does"
    node = Ideal(scenario, tx_at)
    tx, rx = node.run(scenario["max_cycles"])
    levels = {"rst_n": [0] * RESET + [1] * len(tx), "uo_out[6]": [1] * RESET + tx, "ui_in[7]": [1] * RESET + rx}
    check = next(c for c in scenario["checks"] if c["protocol"] == "can")
    assert check["pins"] == {"tx": "uo_out[6]", "rx": "ui_in[7]"}
    trace = PinTrace.from_levels(levels)
    assert judge({"name": path.stem, "checks": [check]}, trace) == []

    # The words that the scenario wants to read, and that each is there when the host takes it.
    words = read_words(scenario)
    reads = [int(c.split()[1], 0) for c in scenario["plusargs"]["host"].split(";") if c.split()[0] == "read"]
    assert len(reads) == len(words)
    other = 0x40 if "uart.hex" in scenario["plusargs"]["host"] else 0  # STAT of the threads 0 and 1: run or not
    status = {0x10: other, 0x11: other, 0x12: 0x40, 0x02: 0}
    assert all(value == status[register] for register, frame in zip(reads, words) if register != 0x1E for value in frame)
    got = [w for register, frame in zip(reads, words) if register == 0x1E for w in frame]
    assert got == [value for _, value in node.results]
    assert len(pops) == len(got)
    for (ready, _), pop in zip(node.results, pops):
        assert ready <= pop, (ready, pop)
    for i, (ready, _) in enumerate(node.results):
        waiting = sum(1 for r, _ in node.results[:i + 1]) - sum(1 for p in pops if p <= ready)
        assert waiting <= 4, f"RX would overflow at cycle {ready}"


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_a_dead_design_fails_the_scenario(path):
    scenario = yaml.safe_load(path.read_text())
    check = next(c for c in scenario["checks"] if c["protocol"] == "can")
    peer = next(p for p in scenario["peers"] if p["kind"] == "can_node")
    _, rx = play(CanNode(peer["config"]), scenario["max_cycles"])
    n = len(rx)
    levels = {"rst_n": [0] * RESET + [1] * n, "uo_out[6]": [1] * (n + RESET), "ui_in[7]": [1] * RESET + rx}
    found = judge({"name": path.stem, "checks": [check]}, PinTrace.from_levels(levels))
    assert [f["code"] for f in found][0] in ("CAN_MISSING_FRAME", "CAN_ACK_MISSING", "CAN_OUTCOME")


@pytest.mark.parametrize("path", [p for p in SCENARIOS if "receive" in p.stem], ids=lambda p: p.stem)
def test_a_receiver_has_its_time_after_a_pulse(path):
    """A start of frame at least 240 cycles after a pulse began. A pulse after a frame with a wrong stuff bit is one that
    the sender sees too: its start of frame comes at least 1,314 cycles after it."""
    config = next(p for p in yaml.safe_load(path.read_text())["peers"] if p["kind"] == "can_node")["config"]
    frames = config["frames"]
    for begin, length in config.get("pulses", []):
        before = [f for f in frames if f["at"] <= begin]
        for frame in (f for f in frames if f["at"] > begin):
            assert frame["at"] - begin >= 240
            if before and before[-1].get("stuff_error"):
                assert frame["at"] - (begin + length) >= 1314


@pytest.mark.parametrize("path", [p for p in SCENARIOS if "send" in p.stem], ids=lambda p: p.stem)
def test_no_sender_has_to_see_a_level_just_before_its_start_of_frame(path):
    """A program waits 2,040 cycles and need not see a dominant level in the last 60 of them. So no quiet time between two
    dominant levels of the others may end there."""
    scenario = yaml.safe_load(path.read_text())
    config = next(p for p in scenario["peers"] if p["kind"] == "can_node")["config"]
    _, rx = play(CanNode(config), scenario["max_cycles"])
    quiet = [len(run) for run in "".join(map(str, rx)).split("0")[1:-1]]
    assert not [n for n in quiet if 2040 - 60 <= n < 2040]
