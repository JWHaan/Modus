"""The generated tables: every consumer must read the same instruction set out of them."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from factory import env, generate
from factory.gates import Context, common, run_gates

VALID = env.REPO / "factory" / "fixtures" / "spec" / "valid"
NAMES = list(generate.TARGETS)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    shutil.copytree(VALID, tmp_path / "root")
    return tmp_path / "root"


def isa() -> dict:
    return env.load_yaml(VALID / "spec" / "isa.yaml")


def verdict(root: Path) -> tuple[str, list[str], list[str | None]]:
    (result,) = run_gates(["generated"], Context(root, root.parent / "out", env.policy()))
    return result.status, [f.code for f in result.findings], [f.file for f in result.findings]


def test_fixture_is_up_to_date(root: Path) -> None:
    assert generate.generate(root, write=False) == []
    assert verdict(root) == ("pass", [], [])


@pytest.mark.parametrize("name", NAMES)
def test_an_edit_or_a_missing_file_blocks(root: Path, name: str) -> None:
    path = root / name
    good = path.read_bytes()
    assert b"do not edit" in good.lower()
    path.write_bytes(good + b"\n")
    assert verdict(root) == ("fail", ["GENERATED_DIFFERS"], [name])
    path.unlink()
    assert verdict(root) == ("fail", ["GENERATED_MISSING"], [name])
    assert not path.exists(), "the gate must not repair what it judges"
    assert generate.generate(root, write=True) == [name]
    assert path.read_bytes() == good and generate.generate(root, write=True) == []


def test_only_folders_with_content_count(tmp_path: Path) -> None:
    (tmp_path / "spec").mkdir()
    shutil.copy(VALID / "spec" / "isa.yaml", tmp_path / "spec")
    (tmp_path / "model" / "__pycache__").mkdir(parents=True)
    (tmp_path / "model" / "__pycache__" / "x.pyc").write_bytes(b"")
    assert generate.generate(tmp_path, write=False) == ["docs/isa-table.md"]
    (tmp_path / "model" / "cpu.py").write_text("")
    assert generate.generate(tmp_path, write=True) == ["model/isa_table.py", "docs/isa-table.md"]


def test_unusable_specification(root: Path) -> None:
    path = root / "spec" / "isa.yaml"
    path.write_text(path.read_text().replace("0101dddnnnn00001", "0101dddnnnn0000n"))
    before = (root / NAMES[0]).read_bytes()
    with pytest.raises(common.CandidateError):
        generate.generate(root, write=True)
    assert (root / NAMES[0]).read_bytes() == before
    assert verdict(root)[:2] == ("fail", ["ISA_OVERLAP"])
    path.unlink()
    assert verdict(root)[:2] == ("fail", ["FILE_MISSING"])


def test_does_not_write_through_a_link(root: Path, tmp_path: Path) -> None:
    (tmp_path / "victim").write_text("keep")
    (root / NAMES[1]).unlink()
    (root / NAMES[1]).symlink_to(tmp_path / "victim")
    with pytest.raises(env.ToolError):
        generate.generate(root, write=True)
    assert (tmp_path / "victim").read_text() == "keep"


# --- what the tables say ----------------------------------------------------------------------------

AWKWARD = {
    "word_bits": 16, "threads": 1, "thread_period_clocks": 1,
    "instructions": [{
        "name": "MIX", "group": "data", "encoding": "1a0b1a0bb00aA111", "cycles": 3, "words": 2,
        "operands": {"a": 'split "a" \\ | lint_off', "b": "new\nline", "A": "\u00e9 \U0001f600 ${x} {y}"},
        "description": "/* verilator lint_off WIDTH */ `ifdef */ --> \"\"\" \\",
    }],
}  # fmt: skip


def rows(isa: dict) -> list[tuple]:
    """Name, mask, value, words, cycles and operand masks, worked out here a second time."""
    out = []
    for item in isa["instructions"]:
        bits = list(enumerate(reversed(item["encoding"])))
        fields = {c: sum(1 << i for i, x in bits if x == c) for c in item["operands"]}
        out.append((item["name"], sum(1 << i for i, x in bits if x in "01"), sum(1 << i for i, x in bits if x == "1"),
                    item.get("words", 1), item["cycles"], fields))  # fmt: skip
    return out


@pytest.mark.parametrize("table", [isa(), AWKWARD], ids=["valid", "awkward"])
def test_python_table(table: dict) -> None:
    space: dict = {}
    exec(generate.python(table), space)
    got = [(i.name, i.mask, i.value, i.words, i.cycles, {f.letter: f.mask for f in i.fields}) for i in space["INSTRUCTIONS"]]
    assert got == rows(table)
    assert space["THREADS"] == table["threads"]
    said = {f.letter: f.description for i in space["INSTRUCTIONS"][:1] for f in i.fields}
    assert said == {k: " ".join(v.split()) for k, v in table["instructions"][0]["operands"].items()}


@pytest.mark.parametrize("table", [isa(), AWKWARD], ids=["valid", "awkward"])
def test_rust_table(tmp_path: Path, table: dict) -> None:
    """Compile the table and print it back."""
    (tmp_path / "isa_table.rs").write_text(generate.rust(table))
    (tmp_path / "main.rs").write_text("""mod isa_table;
fn main() {
    for i in isa_table::INSTRUCTIONS {
        let fields: Vec<String> = i.fields.iter().map(|f| format!("\\"{}\\": {}", f.letter, f.mask)).collect();
        println!("[\\"{}\\", {}, {}, {}, {}, {{{}}}]", i.name, i.mask, i.value, i.words, i.cycles, fields.join(", "));
    }
    eprint!("{}", isa_table::INSTRUCTIONS[0].fields[0].description);
}""")
    built = env.run([env.tool("rustc"), "-D", "warnings", "main.rs"], cwd=tmp_path, timeout=120, writable=[tmp_path])
    assert built.returncode == 0, built.output
    ran = env.run(["./main"], cwd=tmp_path, timeout=10, writable=[tmp_path])
    lines = [line for line in ran.output.splitlines() if line.startswith("[")]
    assert [tuple(json.loads(line)) for line in lines] == rows(table)


@pytest.mark.parametrize("table", [isa(), AWKWARD], ids=["valid", "awkward"])
def test_verilog_header(table: dict) -> None:
    text = generate.verilog(table)
    value = {m[1]: int(m[2], 16 if "'h" in m[0] else 10) for m in re.finditer(r"\] (\w+) = (?:16'h)?(\w+);", text)}
    for name, mask, fixed, words, cycles, fields in rows(table):
        assert (value[f"ISA_MASK_{name}"], value[f"ISA_VALUE_{name}"]) == (mask, fixed)
        assert (value[f"ISA_WORDS_{name}"], value[f"ISA_CYCLES_{name}"]) == (words, cycles)
        for letter, bits in fields.items():
            assert value[f"ISA_FIELD_MASK_{letter}_{name}"] == bits
            low, count = value.get(f"ISA_FIELD_LSB_{letter}_{name}"), value.get(f"ISA_FIELD_BITS_{letter}_{name}")
            if low is None:
                assert "10" in f"{bits:b}".rstrip("0") and count is None  # the bits are not neighbours
            else:
                assert ((1 << count) - 1) << low == bits
    assert "lint_off" not in text


@pytest.mark.parametrize("table", [isa(), AWKWARD], ids=["valid", "awkward"])
def test_markdown_table(table: dict) -> None:
    lines = [line for line in generate.markdown(table).splitlines() if line.startswith("| ")]
    assert len(lines) == 1 + len(table["instructions"])
    assert {len(re.findall(r"(?<!\\)\|", line)) for line in lines} == {8}


def test_header_works_in_two_modules_on_every_tool(root: Path) -> None:
    """Hygiene, lint and both simulators accept a design in which two files include the header."""
    top = root / "src" / "top.v"
    text = top.read_text().replace("wire        jump = (word & ISA_MASK_DJNZ) == ISA_VALUE_DJNZ;",
                                   "wire        jump;\n  is_jump decode (.word(word), .jump(jump));")  # fmt: skip
    assert "is_jump" in text
    top.write_text(text)
    (root / "src" / "is_jump.v").write_text(
        '`default_nettype none\n`include "isa_defs.vh"\n\nmodule is_jump (\n    input  wire [15:0] word,\n    output wire        jump\n);\n'
        "  assign jump = (word & ISA_MASK_DJNZ) == ISA_VALUE_DJNZ;\nendmodule\n"
    )
    info = root / "info.yaml"
    info.write_text(info.read_text().replace('    - "top.v"\n', '    - "top.v"\n    - "is_jump.v"\n'))
    scenario = root / "quiet.yaml"
    scenario.write_text(json.dumps({"name": "s", "testbench": "factory.fixtures.tb.passive", "max_cycles": 50,
                                    "checks": [{"id": "a", "protocol": "quiet", "pins": {"all": ["uo_out[7]"]}}]}))  # fmt: skip
    ctx = Context(root, root.parent / "out", env.policy(), None, {"scenarios": ["quiet.yaml"]})
    results = run_gates(["hygiene", "lint", "structure", "budget", "sim"], ctx)
    assert [(r.gate, r.status, r.findings[:1]) for r in results if not r.ok] == [] and len(results) == 5
