"""A private copy of the assembler that can print its analysis. The shipped one in tools/asm is only read.

The logic of the copy is that of the original: the two files dump_*.rs are appended and one line is added to the list of commands. For the
controls a copy gets one planted bug on top. If timing.rs or main.rs changes so that the printer no longer fits, `copy` or the build stops with
an error. Then dump_timing.rs and the texts below need a new look: nothing here may be skipped."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import solve
from solve import HERE, ROOT

SOURCE = "tools/asm"
COMMAND = '        ["disasm", hex] => disassemble(hex),\n'
# What the printer relies on without the compiler noticing a change: that `check` judges exactly the result of `analyse` from the entry, that a
# state has no other parts, and that the second word of an LDW is an operation of its own.
FITS = [
    "pub fn check(program: &Program) -> Result<Vec<Thread>, Error> {\n    let mut code = Code::new(program);\n",
    "        let start = program.base + entry.word;\n        let inputs = code.analyse(start);\n        if let Some(fault) = code.fault(&inputs) {\n",
    """struct State {
    /// H and L of the lag; None is an infinite bound.
    high: Option<i32>,
    low: Option<i32>,
    ranges: [Range; 8],
    /// The return addresses that a register can hold; None if it can hold anything else.
    returns: [Option<Addresses>; 8],
}
""",
    "            ops[program.base + load.word + 1] = Some(Op::Load(usize::from(load.register), range));\n",
]
# name: (text in timing.rs, what replaces it). Each text must occur exactly once, and the result must build without a warning.
MUTANTS = {
    "set_h_minus_3": ("Op::PinOut { .. } => (Some(-2), Some(-5))", "Op::PinOut { .. } => (Some(-3), Some(-5))"),
    "set_l_minus_4": ("Op::PinOut { .. } => (Some(-2), Some(-5))", "Op::PinOut { .. } => (Some(-2), Some(-4))"),
    "wait_max_4": ("h.max(5)", "h.max(4)"),
    "wait_l_3": ("h.max(5)), Some(2))", "h.max(5)), Some(3))"),
    "adv_off_by_one": ("input.high.map(|h| h + 4 - n)", "input.high.map(|h| h + 3 - n)"),
    "put_d_keeps_bounds": ("Op::PutD => (None, None)", "Op::PutD => (input.high.map(|h| h + 4), input.low.map(|l| l + 4))"),
    "ldih_always_keeps_low_byte": ("if low >> 8 == high >> 8 { (low & 255, high & 255) } else { (0, 255) }", "(low & 255, high & 255)"),
    "addi_without_overflow": ("if low >= UNKNOWN.0 && high <= UNKNOWN.1 { (low, high) } else { UNKNOWN }", "(low, high)"),
    "djnz_no_write": ("Op::Write(d) | Op::Djnz(d, _) | Op::Jal(d, _) => (d, UNKNOWN)", "Op::Djnz(d, _) if d < 8 => return state,\n            Op::Write(d) | Op::Djnz(d, _) | Op::Jal(d, _) => (d, UNKNOWN)"),
    "ld_no_write": ('"SWAP" | "GET" | "LD" =>', '"SWAP" | "GET" =>'),
    "get_no_write": ('"SWAP" | "GET" | "LD" =>', '"SWAP" | "LD" =>'),
    "join_with_min": ("self.high.zip(other.high).map(|(a, b)| a.max(b))", "self.high.zip(other.high).map(|(a, b)| a.min(b))"),
    "join_low_with_max": ("self.low.zip(other.low).map(|(a, b)| a.min(b))", "self.low.zip(other.low).map(|(a, b)| a.max(b))"),
    "ranges_not_joined": ("*range = (range.0.min(new.0), range.1.max(new.1));", "*range = (range.0, range.1.max(new.1));"),
    "branch_only_target": ("            Op::Branch(a) | Op::Djnz(_, a) => {\n                visit(after(at));", "            Op::Branch(a) | Op::Djnz(_, a) => {"),
    "return_sets_not_joined": ("a[i] | b[i]", "a[i] | (b[i] & 0)"),
    "wait_latest_14": ("const LATEST_WAIT: i32 = 13;", "const LATEST_WAIT: i32 = 14;"),
    "set_latest_minus_1": ("const LATEST_PIN_OUT: i32 = -2;", "const LATEST_PIN_OUT: i32 = -1;"),
    "step_uses_high": ("(self.high.map(|h| h + 4 - low), self.low.map(|l| l + 4 - high))", "(self.high.map(|h| h + 4 - high.max(low)), self.low.map(|l| l + 4 - high))"),
    "ldw_uses_only_the_value": ("let range = (i32::from(load.low), i32::from(load.high));", "let range = (i32::from(load.value), i32::from(load.value));"),
    "widening_stops_too_early": ("while !changed.is_empty() {", "while !changed.is_empty() && count < 12 {"),
}  # fmt: skip


def once(text: str, part: str, file: str, what: str) -> None:
    if text.count(part) != 1:
        raise SystemExit(f"formal/method: {what} no longer fits tools/asm/src/{file}, where this text must occur once and occurs "
                         f"{text.count(part)} times:\n{part}\nSee formal/method/README.md, \"If timing.rs changes\".")  # fmt: skip


def copy(folder: Path, mutant: str | None = None) -> None:
    """Writes the copy to `folder`/tools/asm, where the factory's own function can build it."""
    crate = folder / SOURCE
    shutil.rmtree(crate, ignore_errors=True)
    shutil.copytree(ROOT / SOURCE / "src", crate / "src")
    for name in ("Cargo.toml", "Cargo.lock"):
        shutil.copy(ROOT / SOURCE / name, crate / name)
    timing, main = crate / "src/timing.rs", crate / "src/main.rs"
    text = timing.read_text()
    for part in FITS:
        once(text, part, "timing.rs", "the printer")
    if mutant:
        old, new = MUTANTS[mutant]
        once(text, old, "timing.rs", f"the planted bug {mutant}")
        text = text.replace(old, new)
    timing.write_text(text + (HERE / "dump_timing.rs").read_text())
    text = main.read_text()
    once(text, COMMAND, "main.rs", "the printer")
    text = text.replace(COMMAND, COMMAND + '        [c @ ("dump" | "effects")] => extra(c).map_err(|e| e.to_string()),\n')
    main.write_text(text + (HERE / "dump_main.rs").read_text())


def cargo(root: Path, out: Path) -> Path:
    """Builds `root`/tools/asm as the tests do: confined, without network, and a warning is an error."""
    if str(ROOT) not in sys.path:
        sys.path.append(str(ROOT))
    from factory import testing

    return testing.build_assembler(root, out)


def build(mutant: str | None = None) -> Path:
    folder = solve.OUT / "rust" / (mutant or "true_copy")
    copy(folder, mutant)
    return cargo(folder, folder / "build")


def dump(program: Path, sources: list[str]) -> list[dict | None]:
    done = subprocess.run(["nice", "-n", "5", str(program), "dump"], input="\0".join(sources), capture_output=True, text=True, check=True)
    found = [json.loads(line) for line in done.stdout.splitlines()]
    assert len(found) == len(sources), (len(found), len(sources), done.stderr[-500:])
    return found
