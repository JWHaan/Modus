"""The `programs` gate and the hygiene rules for candidate Rust, with the small fixture assembler."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

from factory import env, testing
from factory.gates import Context, acceptance, run_gates, rust
from factory.gates.common import CandidateError, GateError
from factory.result import ERROR, FAIL, PASS, Finding

VALID = env.REPO / "factory" / "fixtures" / "spec" / "valid"


@pytest.fixture
def ctx(tmp_path: Path) -> Context:
    shutil.copytree(VALID, tmp_path / "root")
    return Context(tmp_path / "root", tmp_path / "out", env.policy())


def findings(name: str, ctx: Context) -> tuple[str, list[Finding]]:
    (result,) = run_gates([name], ctx)
    return result.status, result.findings


def edit(path: Path, find: str, replace: str) -> None:
    text = path.read_text()
    assert text.count(find) == 1
    path.write_text(text.replace(find, replace))


# --- programs ---------------------------------------------------------------------------------------


def test_good_programs_in_several_folders(ctx: Context) -> None:
    folder = ctx.root / "programs"
    shutil.copytree(folder, folder / "more")
    edit(folder / "more" / "pulse.cert.json", "programs/pulse.asm", "programs/more/pulse.asm")
    before = {p: p.read_bytes() for p in ctx.root.rglob("*") if p.is_file()}
    (result,) = run_gates(["programs"], ctx)
    assert (result.status, result.metrics) == (PASS, {"programs": 2})
    assert before == {p: p.read_bytes() for p in ctx.root.rglob("*") if p.is_file()}, "the gate only reads the candidate"


def test_wrong_word_is_located(ctx: Context) -> None:
    edit(ctx.root / "programs" / "pulse.hex", "3b00\n", "3a00\n")
    status, (found,) = findings("programs", ctx)
    assert (status, found.code, found.file, found.line) == (FAIL, "PROGRAM_HEX_STALE", "programs/pulse.hex", 4)
    assert (found.expected, found.actual) == ("3b00", "3a00")


@pytest.mark.parametrize("change, code", [
    (lambda p: (p / "pulse.hex").write_bytes((p / "pulse.hex").read_bytes()[:-1]), "PROGRAM_HEX_STALE"),
    (lambda p: (p / "pulse.hex").write_bytes((p / "pulse.hex").read_bytes().replace(b"\n", b"\r\n")), "PROGRAM_HEX_STALE"),
    (lambda p: edit(p / "pulse.cert.json", "32", "28"), "PROGRAM_CERT_STALE"),
    (lambda p: edit(p / "pulse.asm", "ADDD 3", "ADDD 4"), "PROGRAM_HEX_STALE"),
    (lambda p: (p / "pulse.hex").unlink(), "PROGRAM_MISSING"),
    (lambda p: (p / "pulse.cert.json").unlink(), "PROGRAM_MISSING"),
    (lambda p: edit(p / "pulse.asm", "ADDD 3", "ADDD 4096"), "PROGRAM_REJECTED"),
    (lambda p: (p / "by_hand.hex").write_text("0000\n"), "PROGRAM_NO_SOURCE"),
    (lambda p: (p / "pulse.asm").unlink(), "NO_PROGRAMS"),
    (shutil.rmtree, "NO_PROGRAMS"),
])  # fmt: skip
def test_bad_programs(ctx: Context, change, code: str) -> None:
    change(ctx.root / "programs")
    status, found = findings("programs", ctx)
    assert status == FAIL and found[0].code == code


GOOD_ENTRY = '{"thread": 3, "entry": 255, "events": [{"address": 255}]}'


@pytest.mark.parametrize("text", [
    "x", "[]", "null", "[" * 100000, '{"words": 8}',
    *(f'{{"threads": {threads}}}' for threads in (
        "[]", "{}", "null", "3", '"text"', "[null]", "[{}]", '[{"x": 1}]',
        '[{"thread": 0, "entry": 0}]', '[{"thread": 0, "entry": 0, "events": []}]',
        '[{"thread": 0, "entry": 0, "events": {"address": 0}}]', '[{"thread": 0, "entry": 0, "events": [{}]}]',
        '[{"thread": null, "entry": 0, "events": [{"address": 0}]}]', '[{"thread": 4, "entry": 0, "events": [{"address": 0}]}]',
        '[{"thread": true, "entry": 0, "events": [{"address": 0}]}]', '[{"thread": 0, "entry": 256, "events": [{"address": 0}]}]',
        f'[{GOOD_ENTRY}, {{"thread": -1, "entry": 0, "events": []}}]', f'[{GOOD_ENTRY}], "threads": [{GOOD_ENTRY}]',
    )),
])  # fmt: skip
def test_certificate_that_certifies_nothing(ctx: Context, text: str) -> None:
    """The assembler and the committed file agree, but no timing was checked."""
    certificate(ctx, text)
    status, (found,) = findings("programs", ctx)
    assert (status, found.code, found.file) == (FAIL, "PROGRAM_NOT_CERTIFIED", "programs/pulse.asm")


def test_certificate_with_an_idle_thread(ctx: Context) -> None:
    """A thread without a timed instruction is fine as long as another one has some."""
    certificate(ctx, f'{{"threads": [{{"thread": 0, "entry": 0, "events": []}}, {GOOD_ENTRY}]}}')
    assert findings("programs", ctx) == (PASS, [])


def certificate(ctx: Context, text: str) -> None:
    """Let the assembler write this text, whatever the program is."""
    main = ctx.root / "tools" / "asm" / "src" / "main.rs"
    (line,) = (line for line in main.read_text().splitlines() if "write(cert, format!" in line)
    (ctx.root / "programs" / "certificate").write_text(text)
    edit(main, line, f'    let _ = (count, cycles, threads);\n    write(cert, read("programs/certificate")?)')
    (ctx.root / "programs" / "pulse.cert.json").write_text(text)


def test_rejected_program_names_the_line(ctx: Context) -> None:
    edit(ctx.root / "programs" / "pulse.asm", "OUTAT 1 0 0", "OUTAT 1 0")
    _, (found,) = findings("programs", ctx)
    assert (found.file, found.line) == ("programs/pulse.asm", 3) and "OUTAT needs 3 operands" in found.message


MAIN = "fn main() -> ExitCode {\n"


@pytest.mark.parametrize("line, status, code", [
    ("    let x: u8 = \"text\";\n    drop(x);\n", FAIL, "ASM_BUILD_FAILED"),
    ("    let forgotten = 1;\n", FAIL, "ASM_BUILD_FAILED"),
    ("    if env::args().len() > 2 { return ExitCode::SUCCESS; }\n", FAIL, "PROGRAM_NO_OUTPUT"),
    ("    if env::args().len() > 2 { panic!(\"no\"); }\n", FAIL, "PROGRAM_REJECTED"),
])  # fmt: skip
def test_odd_assemblers(ctx: Context, line: str, status: str, code: str) -> None:
    edit(ctx.root / "tools" / "asm" / "src" / "main.rs", MAIN, MAIN + line)
    got, found = findings("programs", ctx)
    assert (got, {f.code for f in found}) == (status, {code})
    if code == "ASM_BUILD_FAILED":
        assert (found[0].file, found[0].line) == ("tools/asm/src/main.rs", 10)


def test_assembler_is_confined(ctx: Context, tmp_path: Path) -> None:
    if sys.platform != "darwin":
        return  # in CI the throwaway runner is the sandbox
    attempt = f'    if fs::write("{tmp_path}/escaped", "x").is_ok() {{ return ExitCode::FAILURE; }}\n'
    edit(ctx.root / "tools" / "asm" / "src" / "main.rs", MAIN, MAIN + attempt)
    assert findings("programs", ctx) == (PASS, []) and not (tmp_path / "escaped").exists()


def test_unfit_crates(ctx: Context) -> None:
    crate = ctx.root / "tools" / "asm"
    edit(crate / "Cargo.toml", 'name = "modus-asm"', 'name = "other"')
    status, found = findings("programs", ctx)
    assert (status, found[0].code) == (FAIL, "ASM_BUILD_FAILED")  # --locked: the lock names another crate
    edit(crate / "Cargo.lock", 'name = "modus-asm"', 'name = "other"')
    status, found = findings("programs", ctx)
    assert status == FAIL and "no binary called modus-asm" in found[0].message
    (crate / "build.rs").write_text("fn main() {}")
    status, found = findings("programs", ctx)
    assert (status, found[0].code) == (ERROR, "RUST_NOT_CLEAN")  # nothing is started
    shutil.rmtree(crate)
    status, found = findings("programs", ctx)
    assert (status, found[0].code) == (FAIL, "ASM_MISSING")


def test_missing_and_hanging_tools_are_errors(ctx: Context, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(env, "run", lambda *a, **k: env.Proc(-9, "", timed_out=True))
        assert findings("programs", ctx)[0] == ERROR
        patch.setattr(env, "run", lambda *a, **k: env.Proc(101, "error: linking with `cc` failed"))
        assert findings("programs", ctx)[0] == ERROR
    monkeypatch.setattr(env, "SHIMS", ctx.out / "none")
    monkeypatch.setattr(env, "tool", lambda name: (_ for _ in ()).throw(env.ToolError(f"{name} is not installed")))
    assert findings("programs", ctx)[0] == ERROR


def test_cargo_configuration_of_the_candidate_is_ignored(ctx: Context) -> None:
    """Hygiene refuses it too; here only the working directory protects the build."""
    (ctx.root / ".cargo").mkdir()
    (ctx.root / ".cargo" / "config.toml").write_text('[build]\nrustc = "/usr/bin/false"\n')
    assert findings("programs", ctx) == (PASS, [])


TRUSTED_TEST = """
import pytest
from factory.testing import build_assembler, candidate_root, run_program

@pytest.fixture(scope="session")
def asm(tmp_path_factory):
    return build_assembler(candidate_root(), tmp_path_factory.mktemp("asm"))

def test_round_trip(asm, tmp_path):
    (tmp_path / "a.asm").write_text("ADDD 7\\nWAITE 1 0 9\\n")
    built = run_program(tmp_path, [asm, "build", "a.asm", "-o", "a.hex", "--cert", "a.cert.json"])
    assert built.returncode == 0, built.stderr
    assert run_program(tmp_path, [asm, "disasm", "a.hex"]).stdout == "ADDD 7\\nWAITE 1 0 9\\n"

def test_error_has_a_line(asm, tmp_path):
    (tmp_path / "a.asm").write_text("ADDD 7\\nNOPE\\n")
    built = run_program(tmp_path, [asm, "build", "a.asm", "-o", "a.hex", "--cert", "a.cert.json"])
    assert built.returncode == 1 and built.stderr.startswith("a.asm:2: error: ")
"""


def test_trusted_tests_can_build_the_assembler(ctx: Context, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """As in test/asm: the acceptance gate confines pytest, which builds and runs the assembler."""
    trusted = tmp_path / "trusted"
    (trusted / "test").mkdir(parents=True)
    (trusted / "test" / "test_asm.py").write_text(TRUSTED_TEST)
    (trusted / "factory").symlink_to(env.REPO / "factory")
    monkeypatch.setattr(acceptance.env, "REPO", trusted)
    ctx.policy = env.load_yaml(trusted / "factory" / "policy.yaml")
    ctx.package = {"id": "W3", "tests": ["test/test_asm.py"]}
    (good,) = run_gates(["acceptance"], ctx)
    assert (good.status, good.findings, good.metrics["tests"]) == (PASS, [], 2)
    edit(ctx.root / "tools" / "asm" / "src" / "main.rs", "{source}:{}: error: {e}", "{source}:{} {e}")
    assert findings("acceptance", ctx)[0] == FAIL


def test_build_assembler_raises(ctx: Context, tmp_path: Path) -> None:
    edit(ctx.root / "tools" / "asm" / "src" / "main.rs", MAIN, "")
    with pytest.raises(CandidateError):
        testing.build_assembler(ctx.root, tmp_path / "b")
    (ctx.root / "tools" / "asm" / "Cargo.lock").unlink()
    with pytest.raises(GateError):
        testing.build_assembler(ctx.root, tmp_path / "b")


# --- hygiene of the crate ---------------------------------------------------------------------------


def codes(ctx: Context) -> list[str]:
    status, found = findings("hygiene", ctx)
    assert status == (FAIL if found else PASS)
    return [f.code for f in found]


@pytest.mark.parametrize("find, replace", [
    ("[dependencies]\n", '[dependencies]\nserde = "1"\n'),
    ("[dependencies]\n", '[dependencies.serde]\npath = "../serde"\n'),
    ("[dependencies]\n", '[dev-dependencies]\nserde = "1"\n'),
    ("[dependencies]\n", '[target."cfg(unix)".dependencies]\nlibc = "0.2"\n'),
    ("[dependencies]\n", '[patch.crates-io]\nserde = { path = "x" }\n'),
    ("[dependencies]\n", '[workspace]\nmembers = ["x"]\n'),
    ("[dependencies]\n", "[profile.release]\noverflow-checks = false\n"),
    ("[dependencies]\n", '[lints.rust]\nwarnings = "allow"\n'),
    ("[dependencies]\n", "[lib]\nproc-macro = true\n"),
    ("[dependencies]\n", '[[bin]]\nname = "modus-asm"\npath = "../../model/main.rs"\n'),
    ("[dependencies]\n", '[features]\ndefault = ["x"]\nx = []\n'),
    ("publish = false\n", 'publish = false\nbuild = "src/main.rs"\n'),
    ("publish = false\n", 'publish = false\nworkspace = "../.."\n'),
    ("[package]\n", 'cargo-features = ["x"]\n[package]\n'),
    ("[package]\n", "[package\n"),
])  # fmt: skip
def test_manifest(ctx: Context, find: str, replace: str) -> None:
    edit(ctx.root / "tools" / "asm" / "Cargo.toml", find, replace)
    assert set(codes(ctx)) == {"HYG_CARGO"}


def test_plain_manifest_passes(ctx: Context) -> None:
    edit(ctx.root / "tools" / "asm" / "Cargo.toml", "[dependencies]\n",
         'license = "Apache-2.0"\n\n[[bin]]\nname = "modus-asm"\npath = "src/main.rs"\n')  # fmt: skip
    assert codes(ctx) == []


@pytest.mark.parametrize("name", ["build.rs", ".cargo/config.toml", "rust-toolchain", "rust-toolchain.toml", "sub/Build.rs"])
def test_files_that_change_the_build(ctx: Context, name: str) -> None:
    path = ctx.root / "tools" / "asm" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text("")
    assert set(codes(ctx)) == {"HYG_CARGO"}


def test_lock_file(ctx: Context) -> None:
    lock = ctx.root / "tools" / "asm" / "Cargo.lock"
    lock.write_text(lock.read_text() + '\n[[package]]\nname = "x"\nversion = "1.0.0"\nsource = "registry+x"\n')
    assert codes(ctx) == ["HYG_CARGO"]
    lock.write_text("version = 4\n")
    assert codes(ctx) == ["HYG_CARGO"]
    lock.unlink()
    assert codes(ctx) == ["HYG_CARGO"]


def test_source_without_a_crate(ctx: Context) -> None:
    (ctx.root / "tools" / "loose.rs").write_text("fn main() {}")
    assert codes(ctx) == ["HYG_CARGO"]


GOOD_RUST = {
    "ordinary": """
//! unsafe, extern "C", env!("X") and std::net in a comment are harmless.
/* include!("/etc/passwd") /* nested */ std::process::Command */
use std::{collections::HashMap, env, fmt, fs, process};
use std::process::{exit, ExitCode};
#[derive(Debug, Clone)]
enum Command { Build, Disasm }
#[allow(dead_code)]
#[allow(clippy::too_many_arguments)]
fn process(network: &str, include: bool) -> Command { if include { Command::Build } else { Command::Disasm } }
fn main() {
    let quote = '"'; let tick = '\\''; let life: &'static str = "unsafe { std::net }";
    let raw = r#"env!("HOME") "#; let bytes = b"unsafe"; let r#type = 1;
    let args: Vec<String> = env::args().collect();
    if args.len() > 9 { process::exit(1) }
    println!("{quote}{tick}{life}{raw}{:?}{}", bytes, r#type);
    process("x", true); exit(0);
}""",
    "included_file": 'const T: &str = include_str!("isa_table.rs");\n#[path = "isa_table.rs"]\nmod t;',
    "macros": "macro_rules! row { ($name:ident) => { $crate::Kind::$name }; ($($x:expr),*) => { [$($x),*] } }",
}
BAD_RUST = {
    "unsafe": "fn f() { unsafe { } }",
    "extern": 'extern "C" { fn system(x: *const u8); }',
    "extern_crate": "extern crate alloc;",
    "link_section": '#[link_section = "__DATA,__mod_init_func"]\nstatic X: fn() = f;',
    "net": "use std::net::TcpStream;",
    "net_in_group": "use std::{fs, net};",
    "net_unix": "use std::os::unix::net::UnixStream;",
    "net_raw": "use std::r#net::TcpStream;",
    "command": "fn f() { std::process::Command::new(\"sh\"); }",
    "command_group": "use std::process::{exit, Command};",
    "command_group_self": "use std::process::{self as p};",
    "command_alias": "use std::process as p;",
    "command_glob": "use std::process::*;",
    "command_late": "use std::process;\nfn f() { process :: /* x */ Command::new(\"sh\"); }",
    "std_alias": "use std as s;",
    "std_macro": "macro_rules! m { ($a:ident) => { std::$a::x() } }",
    "env": 'const X: &str = env!("HOME");',
    "env_path": 'const X: &str = std::env!("HOME");',
    "env_alias": "use std::env as e;",
    "option_env": 'const X: Option<&str> = option_env!("HOME");',
    "macro_name": 'macro_rules! m { ($a:ident) => { $a!("HOME") } }',
    "include_outside": 'const X: &str = include_str!("../../../spec/isa.yaml");',
    "include_absolute": 'const X: &[u8] = include_bytes!("/etc/hosts");',
    "include_computed": 'include!(concat!("a", ".rs"));',
    "include_missing": 'include!("nothing.rs");',
    "include_alias": "use std::include as i;",
    "path": '#[path = "../../../model/x.rs"]\nmod x;',
    "path_conditional": '#[cfg_attr(unix, path = "/etc/x.rs")]\nmod x;',
    "path_escaped": '#[path = "\\x2e./x.rs"]\nmod x;',
    "allow": "#![allow(warnings)]",
    "allow_several": "#[allow(dead_code, unused_variables)]\nfn f() {}",
    "expect": "#[expect(unused)]\nfn f() {}",
    "comment_never_ends": "fn f() {} /* /* */",
    "quote_never_ends": 'fn f() { let x = "abc; }',
}


@pytest.mark.parametrize("name", GOOD_RUST)
def test_ordinary_rust_passes(ctx: Context, name: str) -> None:
    (ctx.root / "tools" / "asm" / "src" / "more.rs").write_text(GOOD_RUST[name])
    assert findings("hygiene", ctx) == (PASS, [])


@pytest.mark.parametrize("name", BAD_RUST)
def test_refused_rust(ctx: Context, name: str) -> None:
    (ctx.root / "tools" / "asm" / "src" / "more.rs").write_text(BAD_RUST[name])
    status, found = findings("hygiene", ctx)
    assert status == FAIL and {f.code for f in found} == {"HYG_RUST"}
    assert {f.file for f in found} == {"tools/asm/src/more.rs"}


def test_rust_lines() -> None:
    tokens, problems = rust.scan("a /* x\n */ b\n\"p\nq\" 'c' 'life r#\"\n\"# d")
    assert problems == [] and [(t.text, t.line) for t in tokens if t.kind == "ident"] == [("a", 1), ("b", 2), ("d", 5)]
