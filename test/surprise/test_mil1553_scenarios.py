"""The host commands in the scenarios of MIL-STD-1553 fit what the controller sends. They need the host of the bench, so they are not in oracle/tests."""
import pytest
import yaml

from oracle.tests import mil1553_wave as w
from oracle.tests.test_mil1553 import ROOT, SCENARIOS, terminal
from test.tb.loader import Host


def _timed(scenario):
    """(cycle of the last `at`, command) for each command of the host."""
    at = 0
    for command in (c.split() for c in scenario["plusargs"]["host"].split(";")):
        at = int(command[1]) if command[0] == "at" else at
        yield at, command


def results(scenario, device):
    """(cycle, word) for each RX word that test/surprise/mil1553.md asks for, from what the controller sends."""
    out = []
    tx = [word for command in scenario["plusargs"]["host"].split(";") if command.split()[0] == "tx"
          for word in (int(x, 0) for x in command.split()[2:])]
    own, queue = tx[0], tx[1:]
    written = [at for at, command in _timed(scenario) if command[0] == "tx" for _ in command[2:]][1:]
    peer = next(p for p in scenario["peers"] if p["kind"] == "mil1553_controller")
    replies = scenario["checks"][0]["expect"]["replies"]
    for message, start, reply_words in zip(peer["config"]["messages"], device.starts, replies):
        command, data = message["command"], message.get("data", [])
        sync, parity = message.get("bad_sync", []), message.get("bad_parity", [])
        bad = {*sync, *parity, *(word for word, _ in message.get("bad_manchester", []))}
        bad |= {word for word, _ in message.get("gaps", [])}
        address = command >> 11
        if 0 in bad or address not in (own >> 11, 31):
            assert reply_words is None
            continue
        out.append((start + w.WORD, command))
        code = 2 if address == 31 else 0
        count = command & 31
        if command >> 10 & 1:
            sent, queue = queue[:count], queue[count:]
            ready, written = written[:count], written[count:]
            assert all(at + 1000 <= start for at in ready), f"a word for TX comes too late for cycle {start}"
            assert reply_words == [own, *sent]
            out.append((start + w.WORD + 1200, 0))  # the code: bit 0 message error, bit 1 broadcast
            continue
        good = 0
        while good < min(count, len(data)) and good + 1 not in bad:
            out.append((start + (good + 2) * w.WORD, data[good]))
            good += 1
        if good != count or len(data) != count:
            code |= 1
        out.append((start + (len(data) + 1) * w.WORD + 1200, code))
        assert reply_words == (None if code else [own])
    assert queue == [], "a word for TX that no transmit command takes"
    return out


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_the_reads_of_the_host_find_their_words(path):
    """Each word is there before its read begins, no more than 4 wait, and TX words come before their command."""
    check_the_reads(yaml.safe_load(path.read_text()))


def check_the_reads(scenario):
    _, device = terminal(scenario, 720)
    pending = results(scenario, device)
    commands = [c.split() for c in scenario["plusargs"]["host"].split(";")]
    plain = [" ".join(c) for c in commands if c[0] not in ("load", "entry", "speed")]
    Host("; ".join(plain), ROOT, None)  # raises if an `at` comes too late for the frames before it
    frames = [f["miso"] for c in scenario["checks"] if c["id"] == "host_reads" for f in c["expect"]["frames"]]
    reads = 0  # read frames so far, in the order of the script
    other = 0x40 if "uart.hex" in scenario["plusargs"]["host"] else 0  # STAT of the threads 0 and 1: run or not
    status = {0x10: other, 0x11: other, 0x12: 0x40, 0x02: 0}
    for at, c in _timed(scenario):
        if c[0] == "read" and int(c[1], 0) != 0x1E:
            value = status[int(c[1], 0)]
            assert frames[reads] == [0xFF, *[0xFF, value >> 8, value & 255] * int(c[2])], f"read at {at}"
            reads += 1
        elif c[0] == "read":
            count = int(c[2])
            assert sum(cycle < at + 2000 for cycle, _ in pending) <= 4, f"RX overflows before cycle {at}"
            taken, pending = pending[:count], pending[count:]
            assert len(taken) == count and all(cycle < at for cycle, _ in taken), f"read at {at}: {taken}"
            assert frames[reads] == [0xFF, *(b for _, v in taken for b in (0xFF, v >> 8, v & 255))], f"read at {at}"
            reads += 1
    assert reads == len(frames)
    assert pending == [], "results that the host never reads"


@pytest.mark.parametrize("old, new", [
    ("0x12, 0x34", "0x12, 0x35"),  # a wrong word in a frame of the host
    ("at 89000; read", "at 82000; read"),  # a read before its words are there
    ("at 78000; read 0x1E 4", "at 78000; read 0x1E 3"),  # a result that is left over
    ("at 90200; tx", "at 91100; tx"),  # a TX word too close to its command
])
def test_a_planted_mistake_in_a_scenario_is_found(old, new):
    text = (ROOT / "test/scenarios/w13_mil1553_normal.yaml").read_text()
    assert old in text
    with pytest.raises(AssertionError):
        check_the_reads(yaml.safe_load(text.replace(old, new)))


def test_the_load_is_over_before_the_first_word():
    """171 words of the program, and 85 of uart.asm beside it, take this long on the host link."""
    for path in SCENARIOS:
        scenario = yaml.safe_load(path.read_text())
        script = scenario["plusargs"]["host"]
        sizes = [85, 171] if "uart" in script else [171]
        host = Host("; ".join(f"write 5 {' '.join(['0'] * size)}" for size in sizes), ROOT, None)
        first = int(script.split("at ")[1].split(";")[0])
        assert host.at + 2000 < first, path.stem
