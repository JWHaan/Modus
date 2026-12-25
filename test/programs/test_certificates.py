"""W12: what the certificates promise. isa.md section 7.6 has the keys; the rates are those of architecture.md section 10.2, V12."""
from __future__ import annotations

import pytest

from factory.testing import candidate_root
from w12_judge import RATES, change

NAMES = ["uart", "spi", "i2c"]


@pytest.mark.parametrize("name", NAMES)
def test_committed_files_are_built_from_the_source(programs, name):
    """Bug: the scenarios run a .hex that is not what the .asm says."""
    built = programs(name)
    for suffix in (".hex", ".cert.json"):
        path = candidate_root() / "programs" / (name + suffix)
        assert path.is_file(), f"programs/{name}{suffix} does not exist"
        assert path.read_bytes() == (built.folder / "programs" / (name + suffix)).read_bytes(), f"programs/{name}{suffix} is not what modus-asm makes of {name}.asm"


@pytest.mark.parametrize("name, pins", [("uart", {"uo4"}), ("spi", {"uio0", "uio1", "uio3"}), ("i2c", {"uio2", "uio3"})])
def test_every_entry_is_certified(programs, name, pins):
    """Bugs: an entry without a checked event, such as one that jumps away at once; a program that claims a pin of something else. Pins: architecture.md section 6."""
    threads = programs(name).certificate["threads"]
    assert threads, f"{name}: the certificate names no thread"
    empty = [(t["thread"], t["entry"]) for t in threads if not t["events"]]
    assert not empty, f"{name}: these (thread, entry) have no checked event: {empty}"
    claimed = {p for t in threads for p in t["pins"]}
    assert claimed == pins, f"{name}: expected the output pins {sorted(pins)}, the certificate has {sorted(claimed)}"


def test_spi_has_one_entry_for_each_mode(programs):
    """isa.md section 8.2: four `.thread 0` lines. Bug: a mode is missing, or shares its entry with another."""
    threads = programs("spi").certificate["threads"]
    entries = [t["entry"] for t in threads]
    assert [t["thread"] for t in threads] == [0] * 4 and len(set(entries)) == 4, f"expected 4 different entries of thread 0, got {[(t['thread'], t['entry']) for t in threads]}"
    for mode, thread in enumerate(threads):
        assert set(thread["pins"]) == {"uio0", "uio1", "uio3"}, f"mode {mode}: expected the pins uio0, uio1, uio3, got {thread['pins']}"


@pytest.mark.parametrize("name", NAMES)
def test_rates_can_be_changed_and_stay_certified(programs, name):
    """Every rate of RATES, which holds all rates of the scenarios and of test_data.py, in every `LDW ... in` of every entry.
    Bugs: the rate is a constant; a rate that the host may set lies outside the certified range, so nothing is proved for it."""
    program = programs(name)
    for thread in program.certificate["threads"]:
        place = f"{name}, thread {thread['thread']}, entry {thread['entry']}"
        found = [p for p in thread["patches"] if p["low"] < p["high"]]
        assert found, f"{place}: no `LDW ... in`, so the host cannot change the rate"
        for patch in found:
            for rate in RATES[name]:
                new = change(name, rate)(patch["value"])
                assert new is not None, f"{place}: the LDW at {patch['address']} holds {patch['value']}, which test/programs/README.md does not name"
                assert patch["low"] <= new <= patch["high"], f"{place}: the LDW at {patch['address']} is certified from {patch['low']} to {patch['high']}, the host needs {new} for the rate {rate}"


@pytest.mark.parametrize("name, limit", [("uart", 96), ("spi", 192), ("i2c", 96)])
def test_size(programs, name, limit):
    """The scenarios leave time to load this many words (test/programs/README.md)."""
    words = len(programs(name).words)
    assert words <= limit, f"{name}: expected at most {limit} words, got {words}"
