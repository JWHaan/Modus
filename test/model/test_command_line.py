"""The command line, the input files and the text of the output: ARCH "Trace"."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from w2_bench import HALT, NOP, launch, names_line, run  # noqa: E402

EXAMPLE = "3014\nb008\n0040\n"  # CFG OUT0, uo4 / NOW 8 / SET L0=0
EXPECTED = ["I 8 8 0 00 3014 - 0000 00", "I 12 12 0 01 b008 - 0014 00", "I 16 16 0 02 0040 - 0014 00", "P 20 ef 00 00"]


def call(folder: Path, programs: list[tuple[str, str]], pins: str = "", host: str = "4 run 1\n", cycles: str = "100"):
    """`programs` has (@BASE or nothing, contents). Returns the finished process and the --out path."""
    folder.mkdir(exist_ok=True)
    arguments = []
    for i, (base, text) in enumerate(programs):
        (folder / f"prog{i}.hex").write_bytes(text.encode())
        arguments += ["--program", f"{folder / f'prog{i}.hex'}{base}"]
    (folder / "pins.txt").write_bytes(pins.encode())
    (folder / "host.txt").write_bytes(host.encode())
    out = folder / "out.txt"
    arguments += ["--pins", str(folder / "pins.txt"), "--host", str(folder / "host.txt"), "--cycles", cycles, "--out", str(out)]
    return launch(arguments), out


def accepted(folder: Path, *args, **kwargs) -> list[str]:
    done, out = call(folder, *args, **kwargs)
    assert done.returncode == 0, f"{args} {kwargs}: expected exit code 0, got {done.returncode}, {done.stderr!r}"
    return out.read_bytes().decode("ascii").splitlines()


def refused(folder: Path, places: list[tuple[str, int]], *args, **kwargs) -> str:
    """Exit code 2, one line on stderr that names the file and the line, and no output file. Returns the line on stderr.
    `places` has more than one (file, line) only if two lines break the rule together."""
    done, out = call(folder, *args, **kwargs)
    about = f"{args} {kwargs}"
    assert done.returncode == 2, f"{about}: expected exit code 2, got {done.returncode}, stderr {done.stderr[-400:]!r}"
    assert not out.exists(), f"{about}: an output file was written"
    message = done.stderr.removesuffix("\n")
    assert message.strip() and "\n" not in message, f"{about}: expected one line on stderr, got {done.stderr[-400:]!r}"
    if places:
        assert names_line(message, places), f"{about}: expected the file and line of one of {places} in {message!r}"
    return message


def test_the_example_of_the_specification(tmp_path):
    """The four records of ARCH "Trace", "Output", byte for byte; then ffff at 03 halts the thread. P comes before I."""
    lines = accepted(tmp_path, [("", EXAMPLE)])
    assert lines == [*EXPECTED, "I 20 20 0 03 ffff - 0014 02"], f"got {lines}"


def test_where_the_run_ends(tmp_path):
    """Records have cycles below N: ε = N - 1 is in, ε = N is not. N from 1. Bug: one cycle too many or too few."""
    for cycles, count in (("1", 0), ("8", 0), ("9", 1), ("16", 2), ("17", 3), ("20", 3), ("21", 5)):
        lines = accepted(tmp_path, [("", EXAMPLE)], host="" if cycles == "1" else "4 run 1\n", cycles=cycles)
        assert lines == [*EXPECTED, "I 20 20 0 03 ffff - 0014 02"][:count], f"--cycles {cycles}: got {lines}"


def test_spelling_of_the_input_files(tmp_path):
    """Comments, empty lines, several spaces, upper and lower case, a last line without its end. Bug: a strict split."""
    program = "; first\n\n  3014 ; CFG\nB008\n   ; nothing\n0040"
    host = "\n; start\n  4   run    1  ; go\n6 dwrite 0A bEEf\n46 dread 0a"
    pins = "0  FF   fF;\n\n30 a5 5A ; x\n"
    lines = accepted(tmp_path, [("", program)], pins, host)
    assert lines == ["H 6 dwrite 0a beef done", *EXPECTED, "I 20 20 0 03 ffff - 0014 02", "H 46 dread 0a beef"], f"got {lines}"


def test_several_programs_and_their_bases(tmp_path):
    """BASE is decimal and 0 if left out; the last word may be at 255; two files may touch. Bug: a hexadecimal BASE."""
    host = "2 entry 0 0A\n4 entry 1 ff\n6 run 3\n"
    lines = accepted(tmp_path, [("@10", "6000\n"), ("@11", "7d00\n"), ("", "6000\n" * 10), ("@255", "7D00\n")], host=host)
    assert lines == ["I 9 9 1 ff 7d00 - 0000 00", "I 12 12 0 0a 6000 r0=0000 0000 00", "I 16 16 0 0b 7d00 - 0000 00"], f"got {lines}"


def test_faults_are_results_and_not_errors(tmp_path):
    """The same run twice gives the same bytes, and results such as faults are not errors: exit code 0."""
    first = run(tmp_path / "a", [0xE000], ["4 run 1"], 30)
    second = run(tmp_path / "b", [0xE000], ["4 run 1"], 30)
    assert first.text == second.text == "I 8 8 0 00 e000 - 0000 02\n", f"got {first.text!r} and {second.text!r}"


@pytest.mark.parametrize("bad", ["600", "60000", "60g0", "0x60", "6000 6000", "-600", "6_00", "é000"])
def test_bad_program_line(tmp_path, bad):
    """One word of exactly 4 hexadecimal digits per line. Bugs: int(text, 16), which takes 0x, _ and signs; a line number that
    does not count comments and empty lines."""
    refused(tmp_path, [("prog0.hex", 13)], [("", "; x\n\n" + "6000\n" * 10 + bad + "\n6000\n")])


# (programs, the lines that break the rule). Comments in front keep the line apart from addresses and counts of words.
@pytest.mark.parametrize("programs,places", [
    ([("", "; x\n" * 40 + "6000\n" * 257)], [("prog0.hex", 297)]),  # the 257th word
    ([("@255", "; x\n" * 40 + "6000\n6000\n")], [("prog0.hex", 42)]),
    ([("", "6000\n"), ("@250", "; x\n" * 40 + "6000\n" * 7)], [("prog1.hex", 47)]),  # address 256 is in the second file
    # Only address 100 is in both files: it is the first word of one and the fifth of the other.
    ([("@100", "; x\n" * 40 + "6000\n" * 2), ("@96", "; x\n" * 70 + "6000\n" * 5)], [("prog0.hex", 41), ("prog1.hex", 75)]),
    ([("@96", "; x\n" * 70 + "6000\n" * 5), ("@100", "; x\n" * 40 + "6000\n" * 2)], [("prog0.hex", 75), ("prog1.hex", 41)]),
    ([("", "; x\n" * 40 + "6000\n"), ("", "; x\n" * 70 + "6000\n")], [("prog0.hex", 41), ("prog1.hex", 71)]),
], ids=["257 words", "past 255", "second file past 255", "overlap", "overlap, other order", "same place"])  # fmt: skip
def test_bad_program_place(tmp_path, programs, places):
    """Every word must be below address 256, and two files must not overlap, even with equal words. Of an overlap either line may
    be named. Bugs: addresses modulo 256, a message without the file or the line, the wrong one of two files."""
    refused(tmp_path, places, programs)


@pytest.mark.parametrize("base", ["@x", "@", "@-1", "@256", "@0x10", "@1_0"])
def test_bad_base(tmp_path, base):
    """BASE is a decimal number, and a word at 256 does not fit. The error is in the argument, which has no line, so only the file is
    asked for. Bugs: int(text, 0) or int(text), which take 0x, _ and signs; an error that does not say which --program it is."""
    message = refused(tmp_path, [], [("@200", "6000\n"), (base, "6000\n")])
    assert "prog1.hex" in message, f"--program FILE{base}: expected the name prog1.hex in {message!r}"


@pytest.mark.parametrize("bad", [
    "8 ff ff", "7 ff ff", "100 ff ff", "20 ff", "20 ff ff ff", "20 f ff", "20 ff fff", "20 0x ff", "20 fg ff", "x ff ff", "-20 ff ff", "2_0 ff ff", "20.0 ff ff",
])  # fmt: skip
def test_bad_pins_line(tmp_path, bad):
    """Rising cycles from 0 to N - 1 and twice two digits. The last line before has cycle 8. Bug: any check left out."""
    refused(tmp_path, [("pins.txt", 13)], [("", EXAMPLE)], "; x\n" * 10 + "0 ff ff\n8 00 00\n" + bad + "\n")


@pytest.mark.parametrize("bad", [
    "40", "40 go 1", "40 run", "40 run 1 1", "40 run 10", "40 run g", "40 entry 4 00", "40 entry 0", "40 entry 0 100", "40 tx 0 12345", "40 tx 4 1234",
    "40 tx 0 0x12", "40 tx 0 1_23", "40 tx 0", "40 rx", "40 rx 4", "40 rx 0 0", "40 stat 4", "40 clear 0", "40 clear 0 001", "40 clear 5 01", "40 pread",
    "40 pread 100", "40 pwrite 00", "40 pwrite 00 10000", "40 dread zz", "40 dwrite 100 0000", "100 rx 0", "x rx 0", "4_0 rx 0", "40.5 rx 0",
    "21 rx 0", "20 rx 0", "18 rx 0", "27 run 0", "61 dread 00", "61 pwrite 00 0000",
])  # fmt: skip
def test_bad_host_line(tmp_path, bad):
    """Unknown actions, wrong fields, and the distances: 2 cycles after any action (the last one is in 20), 8 between two `run`
    (the last one is in 20), and k + 40 <= N for a memory access. Bug: any of these checks left out."""
    refused(tmp_path, [("host.txt", 13)], [("", EXAMPLE)], host="; x\n" * 10 + "4 run 0\n20 run 1\n" + bad + "\n")


def test_first_cycle_and_order_of_the_host_file(tmp_path):
    """Host cycles begin at 1; 40 cycles must follow a memory access. Bug: a limit that is off by one."""
    refused(tmp_path / "zero", [("host.txt", 71)], [("", EXAMPLE)], host="; x\n" * 70 + "0 run 1\n")
    for action in ("pread 00", "pwrite 00 0000", "dread 00", "dwrite 00 0000"):
        refused(tmp_path / "early", [("host.txt", 72)], [("", EXAMPLE)], host="; x\n" * 70 + f"10 {action}\n49 rx 0\n")
    # Two `run` that are too close, with another action between them.
    refused(tmp_path / "runs", [("host.txt", 73)], [("", EXAMPLE)], host="; x\n" * 70 + "20 run 1\n22 rx 0\n26 run 0\n")
    # The least distances that are allowed.
    host = "1 run 1\n3 rx 0\n5 rx 0\n9 run 0\n11 dread 00\n51 dwrite 00 0001\n91 pread 00\n"
    lines = accepted(tmp_path / "good", [("", "7d00\n")], host=host, cycles="131")
    expected = ["H 3 rx 0 0000", "I 4 4 0 00 7d00 - 0000 00", "H 5 rx 0 0000", "H 11 dread 00 0000", "H 51 dwrite 00 0001 done", "H 91 pread 00 7d00"]
    assert lines == expected, f"got {lines}"


@pytest.mark.parametrize("cycles", ["0", "-5", "x", "1.5", ""])
def test_bad_number_of_cycles(tmp_path, cycles):
    """N is a decimal number from 1."""
    refused(tmp_path, [], [("", EXAMPLE)], host="", cycles=cycles)


@pytest.mark.parametrize("missing", ["--program", "--pins", "--host", "--cycles", "--out"])
def test_every_option_is_required(tmp_path, missing):
    """ARCH: all options are required. An unknown option and a file that does not exist are errors too,
    and the message names the file that is missing."""
    files = {"--program": "p.hex", "--pins": "pins.txt", "--host": "host.txt"}
    (tmp_path / "p.hex").write_text(f"{NOP:04x}\n{HALT:04x}\n")
    (tmp_path / "pins.txt").write_text("")
    (tmp_path / "host.txt").write_text("4 run 1\n")
    options = {**{k: str(tmp_path / v) for k, v in files.items()}, "--cycles": "30", "--out": str(tmp_path / "out.txt")}
    full = [part for pair in options.items() for part in pair]
    done = launch(full)
    assert done.returncode == 0, f"all options: expected exit code 0, got {done.returncode}, {done.stderr!r}"
    (tmp_path / "out.txt").unlink()
    cases = [[part for k, v in options.items() if k != missing for part in (k, v)], [*full, "--other", "1"]]
    if missing in files:
        cases.append([str(tmp_path / "nothing.txt") if part == options[missing] else part for part in full])
    for arguments in cases:
        done = launch(arguments)
        lines = done.stderr.strip().split("\n")
        assert done.returncode == 2 and len(lines) == 1 and lines[0], f"{arguments}: expected exit code 2 and one line, got {done.returncode}, {done.stderr!r}"
        assert not (tmp_path / "out.txt").exists(), f"{arguments}: an output file was written"
        if str(tmp_path / "nothing.txt") in arguments:
            assert "nothing.txt" in lines[0], f"{arguments}: expected the name nothing.txt in {lines[0]!r}"
