"""Core and pin layer in the chip. "Done when: Properties P1 to P4 pass. Names, files and ports are those of spec/architecture.md."

The programs run in tt_um_jwhaan_modus itself, from its program memory; the levels are those at its pads. Every number is worked out here from
isa.md sections 4 and 5.1 and ARCH 5, with the criteria V1, V2, V4 and V5 of ARCH 10.2. All four threads run side by side, so each boundary is judged for each."""
import functools
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "model")]
import w6_rtl  # noqa: E402
from w2_bench import CFG, HALT, NOP, SET, WAIT, get, ldw, map_in, map_out, op  # noqa: E402
from w6_rtl import chip  # noqa: E402
from factory import env  # noqa: E402
from factory.gates.common import macro_file  # noqa: E402
from factory.testing import candidate_root  # noqa: E402

TOP = "tt_um_jwhaan_modus"
FIRST = [4, 5, 6, 7]  # `run` is 1 from cycle 1 on: the first slot in or after 1 + 3 (ARCH, port `run`)
THREADS = range(4)

# --- names, files, ports and wires ----------------------------------------------------------------

INPUTS = dict(clk=1, rst_n=1, ui_in=8, uio_in=8, host_miso=1, x_thread=2, act_valid=1, act_delay=2, act_touch=4, act_level=4, act_drive=4, snap_valid=1, snap_age=4,
              look_lane=2, cfg_valid=1, cfg_reg=3, cfg_data=5, stop=4)
OUTPUTS = dict(uo_out=8, uio_out=8, uio_oe=8, snap=4, look=13, cfg_refused=1, host_pins=3)
FROM_CORE = ["clk", "rst_n", *list(INPUTS)[5:], "snap", "look", "cfg_refused"]


@functools.cache
def _design() -> dict:
    assert (candidate_root() / "src" / "pins.v").is_file(), "src/pins.v does not exist; ARCH section 2 names it"
    folder = w6_rtl.BUILD[0] / "structure"
    folder.mkdir(exist_ok=True)
    files = "\n".join(f"read_verilog -sv -I{candidate_root() / 'src'} {f}" for f in w6_rtl.sources() if w6_rtl.MACRO not in f.name)
    (folder / "make.ys").write_text(f"read_verilog -lib {macro_file('stub', w6_rtl.MACRO)}\n{files}\nhierarchy -check -top {TOP}\nproc\nopt_clean\nwrite_json design.json\n")
    w6_rtl.command([env.tool("yosys"), "-q", "-s", folder / "make.ys"], folder)
    return json.loads((folder / "design.json").read_text())["modules"]


def test_ports():
    """The port table of modus_pins, all of it and nothing else, and no parameter. Bug: a port that the proofs or W7 do not find, or of a wrong width."""
    module = _design().get("modus_pins")
    assert module, f"the chip does not contain modus_pins; it has {sorted(_design())}"
    actual = {name: (port["direction"], len(port["bits"])) for name, port in module["ports"].items()}
    expected = {n: ("input", w) for n, w in INPUTS.items()} | {n: ("output", w) for n, w in OUTPUTS.items()}
    differ = {n: f"expected {expected.get(n)}, got {actual.get(n)}" for n in {*actual, *expected} if actual.get(n) != expected.get(n)}
    assert not differ, f"modus_pins: {differ}"
    assert not module.get("parameter_default_values"), "modus_pins: expected no parameter"


def test_file():
    """ARCH section 2: modus_pins is in src/pins.v, which info.yaml lists. The planted bugs of formal/manifest.yaml need `module modus_pins` and `module modus_core`
    exactly once in their files, with one space, comments included. Bug: proofs that cannot show that they can fail."""
    for name in ("pins", "core"):
        path = candidate_root() / "src" / f"{name}.v"
        assert path.is_file(), f"src/{name}.v does not exist"
        count = path.read_text().count(f"module modus_{name}")
        assert count == 1, f"src/{name}.v: expected the text 'module modus_{name}' once, found it {count} times"
    listed = env.load_yaml(candidate_root() / "info.yaml")["project"]["source_files"]
    assert "pins.v" in listed, f"info.yaml: source_files {listed} lacks pins.v"


def test_wires_in_the_top():
    """ARCH "Module interfaces": u_pins in the top, each port on the port of u_core or of the chip with the same name. Bugs: the constants of W5 left in the place of
    `snap`, `look` or `cfg_refused`; crossed or swapped wires; chip outputs that do not come straight from the pin layer."""
    top = _design()[TOP]
    pins, core = (top["cells"].get(name, {}) for name in ("u_pins", "u_core"))
    assert pins.get("type") == "modus_pins", f"top: expected u_pins to be a modus_pins, got {pins.get('type')}"
    for port in FROM_CORE:
        assert pins["connections"][port] == core["connections"][port], f"top: {port} of u_pins and u_core are different nets: {pins['connections'][port]} and {core['connections'][port]}"
    for port in ("clk", "ui_in", "uio_in", "uo_out", "uio_out", "uio_oe"):
        assert pins["connections"][port] == top["ports"][port]["bits"], f"top: {port} of u_pins is not the port {port} of the chip"
    host = top["cells"].get("u_host")  # from W7 on
    expected = host["connections"]["host_miso"] if host else ["1"]
    assert pins["connections"]["host_miso"] == expected, f"top: host_miso of u_pins: expected {expected}, got {pins['connections']['host_miso']}"


# --- P1 and P3: V1 and V4 --------------------------------------------------------------------------


def _slot(thread: int, cycle: int) -> int:
    return cycle + (thread - cycle) % 4


def _judge_set(run, t: int, name: str, sigma: int, due: int, instruction: dict, was: str, level: str) -> None:
    gap = due - sigma
    about = f"thread {t}, {name}: SET with σ = {sigma}, D' = {due}, D' - σ = {gap}"
    end = sigma if gap <= 5 else _slot(t, due - 5)
    assert (instruction["start"], instruction["end"]) == (sigma, end), f"{about}: expected σ, ε = {sigma}, {end}, got {instruction['start']}, {instruction['end']}"
    late = int(gap < 2)
    assert instruction["faults"] == late, f"{about}: expected faults {late} (1 is LATE), got {instruction['faults']}"
    assert instruction["D"] == due % 65536, f"{about}: expected D = {due % 65536}, got {instruction['D']}"
    cycle = sigma + 2 if late else due
    actual = run.pin(name, cycle - 1), run.pin(name, cycle)
    assert actual == (was, level), f"{about}: expected {was} in cycle {cycle - 1} and {level} in {cycle}, got {actual}; all changes: {run.changes(name)}"


@pytest.mark.parametrize("gap", range(-3, 10))
def test_deadline_boundary(tmp_path, gap):
    """V1: D' - σ from -3 to 9 on a uo and a uio pin. On time from 2 on, else LATE and a change in σ + 2. Bugs: LATE for 2 or not for 1; δ off by one for one distance; an action
    of a late instruction that is lost; a wait that ends one slot early or late."""
    programs = {t: [map_out(0, f"uo{t}"), map_out(1, f"uio{t}"), op("NOW", n=gap + 4), SET("00--"), HALT] for t in THREADS}
    run = chip(tmp_path, programs, 60)
    for t in THREADS:
        now = FIRST[t] + 8
        made = run.instructions(t)
        assert len(made) == 5, f"thread {t}: expected 5 instructions, got {made}"
        for name, was in ((f"uo{t}", "1"), (f"uio{t}", "z")):
            _judge_set(run, t, name, now + 4, now + 4 + gap, made[3], was, "0")
            changes = run.changes(name)
            assert len(changes) == 1, f"thread {t}: expected one change of {name}, got {changes}"


@pytest.mark.parametrize("gap", [-1, 1, 2, 3, 4, 5, 6, 9])
def test_deadline_at_the_wrap_of_the_counter(tmp_path, gap):
    """V4: the same with D' and T around 65,535. Two waits of about 32,760 cycles lead there. Bugs: an unsigned comparison; a deadline far ahead taken for a late one."""
    sigma = [65532 + t for t in THREADS]  # the slot of the last SET
    programs = {}
    for t in THREADS:
        base = FIRST[t] + 5 * 4  # the slot of NOW, after one CFG and four words that load A and B
        second = sigma[t] - 6  # D' of the second wait, which ends in σ - 8
        first_wait = second - 32760
        # ADV cannot go back, so for a negative gap the last D' comes from NOW, in slot σ - 4
        last = op("NOW", n=4 + gap) if gap < 0 else op("ADV", n=6 + gap)
        programs[t] = [map_out(0, f"uo{t}"), *ldw(5, first_wait - base), *ldw(6, second - first_wait), op("NOW", n=0), SET("----", "A"), SET("----", "B"), last, SET("0---"), HALT]
    run = chip(tmp_path, programs, 65580, first=65500)
    for t in THREADS:
        made = [i for i in run.instructions(t) if i["pc"] % 64 == len(programs[t]) - 2]
        assert len(made) == 1, f"thread {t}: expected the SET in cycle {sigma[t]}, got {run.instructions(t)}"
        _judge_set(run, t, f"uo{t}", sigma[t], sigma[t] + gap, made[0], "1", "0")


# --- P4 and P3: V2, V3 and V5 ----------------------------------------------------------------------


def _pulses(cycles: dict[int, int], base: int = 0) -> list[tuple[int, int, int]]:
    """Pins file in which each cycle c of `cycles` has the 16 levels cycles[c], and every other one `base`."""
    lines = {0: base}
    for c, levels in cycles.items():
        lines[c] = levels
        lines.setdefault(c + 1, base)
    return [(c, v & 255, v >> 8) for c, v in sorted(lines.items())]


@pytest.mark.parametrize("edge", [False, True])
@pytest.mark.parametrize("back", range(10, 17))
def test_wait_boundary_and_snapshot(tmp_path, back, edge):
    """V2 and P4: σ - D' from 10 to 16. A match in cycle D' is found up to 13. From 14 on LATE is set, the pulse is not seen, and the one 9 cycles after σ is the result.
    A second lane, 1 only in these two cycles, shows in S which cycle the snapshot has: GET one slot after the WAIT gives the old S, two slots after it the new one.
    Bugs: a history that is one cycle short; LATE at 13 or not at 14; a snapshot of ε instead of t*, or of the cycle beside it."""
    programs = {t: [map_in(0, f"ui{t}"), map_in(1, f"uio{t}"), map_in(2, "ui7"), map_in(3, "ui7"), op("NOW", n=20 - back), NOP, NOP, NOP, NOP, WAIT(0, 1, edge=edge), get(1, "S"), get(2, "S"), HALT] for t in THREADS}
    levels: dict[int, int] = {}
    now = [FIRST[t] + 16 for t in THREADS]
    for t in THREADS:
        for c in (now[t] + 20 - back, now[t] + 20 + 9):
            levels[c] = levels.get(c, 0) | 0x101 << t
    run = chip(tmp_path, programs, 90, _pulses(levels))
    for t in THREADS:
        sigma, due = now[t] + 20, now[t] + 20 - back
        late = back > 13
        found = sigma + 9 if late else due
        end = max(sigma, _slot(t, found + 2))
        about = f"thread {t}: WAIT with σ = {sigma}, D' = {due}, σ - D' = {back}, pulses in {due} and {sigma + 9}"
        wait, old, new = run.instructions(t)[9:12]
        actual = wait["start"], wait["end"], wait["D"], wait["faults"]
        assert actual == (sigma, end, found, int(late)), f"{about}: expected σ, ε, D, faults = {(sigma, end, found, int(late))}, got {actual}"
        assert old["data"] == "0000", f"{about}: GET S in ε + 4: expected the old snapshot 0000, got {old['data']}"
        assert new["data"] == "0003", f"{about}: GET S in ε + 8: expected 0003, the levels of cycle {found}, got {new['data']}"


@pytest.mark.parametrize("phase", range(4))
@pytest.mark.parametrize("width", [1, 2, 3, 4])
def test_wait_finds_both_edges_of_a_pulse(tmp_path, width, phase):
    """V3: a pulse of 1 to 4 cycles in every phase, found with `edge` at its rise and then at its fall. Bugs: only one cycle of each slot is looked at; an edge between
    two slots is missed; D is the cycle in which the core sees the edge."""
    rise = 60 + phase
    programs = {t: [map_in(0, f"uio{4 + t}"), op("NOW", n=0), WAIT(0, 1, edge=True), WAIT(0, 0, edge=True), HALT] for t in THREADS}
    run = chip(tmp_path, programs, 100, _pulses({c: 0xF000 for c in range(rise, rise + width)}))
    for t in THREADS:
        actual = [i["D"] for i in run.instructions(t)[2:4]]
        assert actual == [rise, rise + width], f"thread {t}: a pulse from cycle {rise} to {rise + width - 1}: expected D = {[rise, rise + width]}, got {actual}"


@pytest.mark.parametrize("offset", [-1, 0, 1])
@pytest.mark.parametrize("gap", range(-1, 10))
def test_snapshot_of_a_set(tmp_path, gap, offset):
    """V5 and P4: a level that is 1 only in cycle D' (late: ε + 2), or only in the cycle before or after it. A CFG INn right after the SET moves the lane away. Bugs: a snapshot
    of ε or of the cycle in which the pin changes plus the synchroniser; the mapping of the instruction after it."""
    programs = {t: [map_in(0, f"uio{t}"), op("NOW", n=gap + 4), SET("----"), map_in(0, "ui7"), get(1, "S"), HALT] for t in THREADS}
    taken = {t: FIRST[t] + 8 + max(gap, 2) for t in THREADS}
    levels: dict[int, int] = {}
    for t in THREADS:
        levels[taken[t] + offset] = levels.get(taken[t] + offset, 0) | 0x100 << t  # lanes that nobody mapped are on ui[0], which stays 0
    run = chip(tmp_path, programs, 60, _pulses(levels))
    for t in THREADS:
        actual, expected = run.instructions(t)[4]["data"], f"{int(offset == 0):04x}"
        assert actual == expected, f"thread {t}: SET with D' - σ = {gap}, uio[{t}] is 1 only in cycle {taken[t] + offset}, the snapshot is of cycle {taken[t]}: GET S: expected {expected}, got {actual}"


def test_a_claimed_pin_is_refused_with_the_fault(tmp_path):
    """P6 through both blocks: two threads claim uo[1], thread 0 first; thread 3 claims uo[5]. Bug: `cfg_refused` that does not reach the core."""
    programs = {0: [map_out(0, "uo1"), NOP, NOP, HALT], 1: [map_out(0, "uo1"), op("NOW", n=10), SET("0---"), HALT], 3: [CFG("OUT0", 16 + 5), HALT]}
    run = chip(tmp_path, programs, 60)
    faults = {t: run.instructions(t)[0]["faults"] for t in programs}
    assert faults == {0: 0, 1: 16, 3: 16}, f"faults of the CFG by thread: expected 0, 16 (PIN), 16, got {faults}"
    assert run.changes("uo1") == [], f"uo[1] belongs to thread 0, which never moves it: expected no change, got {run.changes('uo1')}"
