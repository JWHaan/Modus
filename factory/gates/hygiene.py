"""hygiene: refuse code that can hide something from the tools that judge it.

Every construct refused here makes one tool see a different design than another does, silences a
message, or names a block after a protocol. The scan works on tokens, so words in comments and
strings do not count; pragmas, which live in comments, are looked for there.
"""
from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

from factory import env
from factory.gates import rust, verilog
from factory.gates.common import (
    HEADER_SUFFIXES,
    VERILOG_SUFFIXES,
    CandidateError,
    Context,
    GateError,
    Report,
    gate,
    macro_file,
    read_text,
    read_yaml,
    rel,
)
from factory.result import Finding

# Tooling that is not part of the candidate, present when the root is a working checkout.
_NOT_CANDIDATE = {".git", ".tools", ".venv", ".factory"}
_TEXT_SUFFIXES = set(VERILOG_SUFFIXES + HEADER_SUFFIXES) | set(
    ".py .rs .lock .yaml .yml .json .toml .cfg .ini .md .txt .hex .mem .asm .s .inc .sby .tcl .sdc .sh .csv .mk".split()
)
_TEXT_ONLY_DIRS = {"src", "tools", "model", "programs", "spec"}

_PRAGMA = re.compile(
    r"\b(?:lint_(?:off|on|save|restore)|(?:translate|synthesis|synth|coverage|tracing)_(?:off|on)"
    r"|(?:full|parallel)_case)\b",
    re.I,
)
# Verilator itself treats every comment that starts with its name as a pragma.
_VERILATOR_COMMENT = re.compile(r"/[/*]\s*verilator\b", re.I)
_TOOL_COMMENT = re.compile(
    r"/[/*]\s*(?:pragma|(?:synopsys|synthesis|cadence|ambit|exemplar|altera|xilinx)\s+"
    r"(?:off|on|attribute|black_?box|syn_\w+))\b",
    re.I,
)
_DIRECTIVES = {"define", "default_nettype", "timescale", "include", "ifndef", "endif"}
_CONDITIONALS = {"ifdef", "ifndef", "else", "elsif", "endif", "undef", "undefineall"}
# Defined by a tool or by its command line. Verilator then ignores a `define.
_TOOL_MACROS = {"SYNTHESIS", "VERILATOR", "YOSYS", "COCOTB_SIM", "TOP"}
# A macro is a value: names, numbers and these, with balanced brackets.
_MACRO_OPERATORS = set("( ) [ ] { } + - * / % & | ^ ~ ! < > ? : , == != <= >=".split())
_THREE_STATE = """inout tri tri0 tri1 triand trior trireg wand wor supply0 supply1 pullup pulldown bufif0 bufif1
    notif0 notif1 tran tranif0 tranif1 rtran rtranif0 rtranif1 nmos pmos cmos rnmos rpmos rcmos
    highz0 highz1 strong0 strong1 pull0 pull1 weak0 weak1""".split()
_BANNED_WORDS = {
    **dict.fromkeys(_THREE_STATE, "a wire inside the chip has one driver that is always on; select with a multiplexer"),
    "initial": "registers have no initial value in silicon; use rst_n",
    "final": "it only exists in simulation",
    "force": "it only exists in simulation",
    "release": "it only exists in simulation",
    "deassign": "it only exists in simulation",
    "specify": "delays come from the layout, not from the source",
    "specparam": "delays come from the layout, not from the source",
    "bind": "it changes other modules from outside",
    "defparam": "it changes other modules from outside; pass parameters with #(...)",
    "assume": "it would weaken the formal proofs",
    "restrict": "it would weaken the formal proofs",
    "casex": "it hides unknown values in simulation; use casez or case",
    "===": "it can hide unknown values in simulation; use ==",
    "!==": "it can hide unknown values in simulation; use !=",
}
_TEST_BENCH_SCOPES = {"tb", "dut", "g_pad"}

_BANNED_IMPORTS = {"oracle", "factory", "cocotb", "cocotb_tools", "pytest", "_pytest", "ctypes", "atexit", "importlib"}
_BANNED_ATTRIBUTES = {"_exit", "settrace", "setprofile", "import_module"}
_BANNED_CALLS = {"exec", "eval", "__import__"}


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    rtl = check_rtl(ctx)
    python = [f for path in _python_files(ctx.root) for f in _check_python(ctx.root, path)]
    report.metrics["verilog_files"] = len(_verilog_files(ctx.root))
    report.metrics["python_files"] = len(_python_files(ctx.root))
    crates = rust.check(ctx.root)
    report.metrics["rust_files"] = len(rust.files(ctx.root))
    return _check_files(ctx.root) + _check_bytecode(ctx.root) + rtl + python + crates


def require_clean_rtl(ctx: Context) -> None:
    """Gates that run or prove the design call this: they are safe even without `hygiene` before them."""
    findings = check_rtl(ctx)
    if findings:
        first = findings[0]
        raise GateError("RTL_NOT_CLEAN", f"refusing to run this source: {first.code} {first.message} ({first.file})")


def require_clean_rust(root: Path) -> None:
    """The same for whoever builds the assembler: a manifest can name code that runs during the build."""
    if findings := rust.check(root):
        first = findings[0]
        raise GateError("RUST_NOT_CLEAN", f"refusing to build this crate: {first.code} {first.message} ({first.file})")


# --- files ----------------------------------------------------------------------------------------


def _walk(root: Path) -> Iterator[Path]:
    for path in sorted(root.iterdir()):
        if path.name in _NOT_CANDIDATE:
            continue
        yield path
        if path.is_dir() and not path.is_symlink():
            yield from (p for p in sorted(path.rglob("*")) if "__pycache__" not in p.parts)


def _check_files(root: Path) -> list[Finding]:
    findings = []
    for path in _walk(root):
        name = rel(root, path)
        if path.is_symlink():
            findings.append(Finding("HYG_SYMLINK", f"{name} is a symbolic link", name))
        elif path.is_file() and (
            path.suffix.lower() in _TEXT_SUFFIXES or Path(name).parts[0] in _TEXT_ONLY_DIRS
        ):
            try:
                clean = "\0" not in path.read_bytes().decode("utf-8")
            except UnicodeDecodeError:
                clean = False
            if not clean:
                findings.append(Finding("HYG_NOT_UTF8", f"{name} is not UTF-8 text", name))
    return findings


def _check_bytecode(root: Path) -> list[Finding]:
    """Python runs a .pyc file instead of the source beside it, and nobody can read one.

    A working checkout has harmless ones of its own, so there only the files that git tracks count.
    """
    if (root / ".git").exists():
        listing = env.run([env.tool("git"), "ls-files", "-z"], cwd=root, timeout=60)
        if listing.returncode != 0:
            raise GateError("GIT_FAILED", f"cannot list the tracked files: {listing.output[-300:]}")
        names = [Path(name) for name in listing.output.split("\0") if name]
    else:
        names = [p.relative_to(root) for p in root.rglob("*") if p.relative_to(root).parts[0] not in _NOT_CANDIDATE]
    return [
        Finding("HYG_BYTECODE", f"{name} is compiled Python, which would run instead of its source", str(name))
        for name in sorted(names)
        if "__pycache__" in [part.lower() for part in name.parts] or name.suffix.lower() in (".pyc", ".pyo")
    ]


def _files(root: Path, tops: tuple[str, ...], suffixes: tuple[str, ...]) -> list[Path]:
    found = [p for top in tops for p in sorted((root / top).rglob("*"))]
    return [p for p in found if p.is_file() and not p.is_symlink() and p.suffix.lower() in suffixes]


def _verilog_files(root: Path) -> list[Path]:
    return _files(root, ("src",), VERILOG_SUFFIXES + HEADER_SUFFIXES)


# --- Verilog --------------------------------------------------------------------------------------


def check_rtl(ctx: Context) -> list[Finding]:
    """Every rule about src/ and info.yaml."""
    findings = _check_source_list(ctx)
    scans = {}
    for path in _verilog_files(ctx.root):
        try:
            scans[rel(ctx.root, path)] = verilog.scan(read_text(ctx.root, path))
        except CandidateError as exc:
            findings += exc.findings
    macros, bad_macros = _check_macros(scans)
    scopes = set(_TEST_BENCH_SCOPES)
    for scan in scans.values():
        scopes |= set(scan.modules) | {scan.code.text(inst) for _, inst in scan.code.instances()}
    for name, scan in scans.items():
        findings += _check_scan(ctx, name, scan, macros, scopes)
    return findings + bad_macros


def _check_macros(scans: dict[str, verilog.Scan]) -> tuple[set[str], list[Finding]]:
    """The macros that may be used, and what is wrong with the definitions."""
    valued: set[str] = set()  # an empty macro only marks an include guard
    defined: set[str] = set()
    findings = []
    for name, scan in scans.items():
        for i, macro, body in _definitions(scan):
            line = scan.tokens[i].line
            if macro in defined:
                message = f"macro {macro} is defined twice in src/: which value counts depends on the tool"
                findings.append(Finding("HYG_MACRO", message, name, line))
            if problem := _macro_problem(macro, body):
                findings.append(Finding("HYG_MACRO", f"macro {macro} {problem}", name, line))
            defined.add(macro)
            valued |= {macro} if body else set()
    return valued, findings


def _definitions(scan: verilog.Scan) -> Iterator[tuple[int, str, list[verilog.Token]]]:
    """Index, name and body of every `define. A name on the next line counts as missing."""
    end = 0
    for i, token in enumerate(scan.tokens):
        if i >= end and token.text == "`define":
            end = i + 1
            while end < len(scan.tokens) and scan.tokens[end].line == token.line:
                end += 1
            yield i, scan.text(i + 1) if end > i + 1 else "", scan.tokens[i + 2 : end]


def _macro_problem(name: str, body: list[verilog.Token]) -> str | None:
    """Why a macro could join with the text around it into something this scanner has not seen."""
    if not re.fullmatch(r"[A-Za-z_]\w*", name):
        return "needs a plain name on the same line"
    if name in _DIRECTIVES | _CONDITIONALS | _TOOL_MACROS or name.startswith("__"):
        return "has a name that belongs to the tools"
    depth = 0
    for token in body:
        plain = (
            token.kind in ("number", "system")
            or (token.kind == "op" and token.text in _MACRO_OPERATORS)
            or (token.kind == "ident" and token.text not in verilog.KEYWORDS)
            or (token.kind == "directive" and token.text[1:] not in _DIRECTIVES | _CONDITIONALS)
        )
        if not plain:
            return f"contains `{token.text}`; a macro may only hold a value, on one line"
        depth += (token.text in ("(", "[", "{")) - (token.text in (")", "]", "}"))
        if depth < 0:
            break
    if depth:
        return "has unbalanced brackets"
    if body and {body[0].text, body[-1].text} & {"*", "/"}:
        return "begins or ends with an operator that could join with its neighbour"
    return None


def _check_source_list(ctx: Context) -> list[Finding]:
    info = "info.yaml"
    if not (ctx.root / "src").is_dir() and not (ctx.root / info).exists():
        return []  # a package without RTL, such as the specification alone
    try:
        project = read_yaml(ctx.root, ctx.root / info).get("project")
    except CandidateError as exc:
        return exc.findings
    listed = project.get("source_files") if isinstance(project, dict) else None
    if not isinstance(listed, list) or not listed or not all(isinstance(s, str) for s in listed):
        return [Finding("HYG_SOURCE_LIST", "info.yaml needs a non-empty project.source_files list", info)]
    present = {rel(ctx.root / "src", p) for p in _files(ctx.root, ("src",), VERILOG_SUFFIXES)}
    findings = [
        Finding("HYG_SOURCE_LIST", f"src/{n} is not listed in info.yaml", f"src/{n}")
        for n in sorted(present - set(listed))
    ]
    findings += [
        Finding("HYG_SOURCE_LIST", f"info.yaml lists {n}, which is not a Verilog file in src/", info)
        for n in sorted(set(listed) - present)
    ]
    if len(set(listed)) != len(listed):
        findings.append(Finding("HYG_SOURCE_LIST", "info.yaml lists a file twice", info))
    return findings


def _check_scan(ctx: Context, name: str, scan: verilog.Scan, macros: set[str], scopes: set[str]) -> list[Finding]:
    found: list[tuple[int, str, str]] = [(p.line, p.code, p.message) for p in scan.problems]
    policy_macros = ctx.policy["chip"]["macros"]

    for comment in scan.comments:
        for pattern in (_PRAGMA, _VERILATOR_COMMENT, _TOOL_COMMENT):
            hit = pattern.search(comment.text)
            if hit:
                found.append((comment.line, "HYG_PRAGMA", f"tool pragma in a comment: {hit[0].strip()!r}"))
                break
    for attribute, line, target in scan.attributes:
        # A hard macro has no contents we can give, so its declaration must be a black box.
        macro_stub = attribute == "blackbox" and scan.text(target) == "module" and scan.text(target + 1) in policy_macros
        if attribute not in ctx.policy["hygiene"]["allowed_attributes"] and not macro_stub:
            found.append((line, "HYG_ATTRIBUTE", f"attribute (* {attribute} *) can hide or change logic"))
    declared = scan.modules
    for i in declared.values():
        if not scan.is_name(i):
            message = "write the name of a module right after `module`, not in a macro or another file"
            found.append((scan.tokens[i - 1].line, "HYG_AMBIGUOUS", message))
    for macro in sorted(set(declared) & set(policy_macros)):
        # The RTL gates use the trusted declaration, so nobody would see what else is in this file.
        trusted = verilog.scan(macro_file("stub", macro).read_text())
        if _without_nettype(scan) != _without_nettype(trusted):
            path = macro_file("stub", macro).relative_to(env.REPO)
            message = f"declare {macro} exactly as {path} does, without its comments and with nothing else in the file"
            found.append((scan.tokens[declared[macro]].line, "HYG_MACRO_FILE", message))

    allowed_system = set(ctx.policy["hygiene"]["allowed_system_functions"])
    for i, token in enumerate(scan.tokens):
        if token.text in _BANNED_WORDS and token.kind in ("ident", "op"):
            found.append((token.line, "HYG_CONSTRUCT", f"`{token.text}` is not allowed: {_BANNED_WORDS[token.text]}"))
        elif token.text in ("import", "export") and scan.tokens[i + 1 : i + 2] and scan.tokens[i + 1].kind == "string":
            found.append((token.line, "HYG_CONSTRUCT", "DPI is not allowed: it calls code outside the design"))
        elif token.text == "``":
            found.append((token.line, "HYG_CONSTRUCT", "token pasting (``) is not allowed: it hides names"))
        elif token.kind == "system" and token.text not in allowed_system:
            found.append((token.line, "HYG_SYSTEM_CALL", f"{token.text} is not in allowed_system_functions"))
    code = scan.code
    in_definitions = verilog.Scan([token for *_, body in _definitions(scan) for token in body])
    for part in (code, in_definitions):
        for i in part.undriven_values():
            message = f"{part.text(i)}: no wire in the chip floats, and synthesis would pick a value; ? is fine as a casez label"
            found.append((part.tokens[i].line, "HYG_FLOATING", message))
    for i in code.delays():
        found.append((code.tokens[i].line, "HYG_CONSTRUCT", "`#` delay: silicon does not have it (parameters are fine as #(...))"))
    for i in code.initialised_variables():
        message = f"`{code.text(i)}` declaration with an initial value: silicon does not have it; use rst_n"
        found.append((code.tokens[i].line, "HYG_INITIAL_VALUE", message))
    for i in code.hierarchical_references():
        if code.text(i) in scopes:
            message = f"reference into another module through `{code.text(i)}.`; connect a port instead"
            found.append((code.tokens[i].line, "HYG_HIERARCHY", message))
    for i in code.macro_types(macros):
        message = f"write out the module or type: {code.text(i)} hides what {code.text(i + 1)} is"
        found.append((code.tokens[i].line, "HYG_AMBIGUOUS", message))
    if not code.balanced():
        message = "every bracket and every `case` must end in the file in which it begins"
        found.append((code.tokens[-1].line, "HYG_INCLUDE", message))
    # Every file is a row of whole statements, so an `include cannot join two halves that look harmless.
    for i, token in enumerate(code.tokens):
        if token.text == "`include" and i and not code.ends_statement(i - 1):
            found.append((token.line, "HYG_INCLUDE", "`include must stand between two statements, not inside one"))
    if code.tokens and not code.ends_statement(len(code.tokens) - 1):
        message = "a file must end where a statement ends: an `include would join it with what follows"
        found.append((code.tokens[-1].line, "HYG_INCLUDE", message))

    found += _check_directives(ctx, name, scan, macros)
    found += _check_names(ctx, name, scan)
    return [Finding(code, message, name, line) for line, code, message in sorted(set(found))]


def _without_nettype(scan: verilog.Scan) -> tuple[list[str], list[str]]:
    words = [t.text for i, t in enumerate(scan.tokens) if "`default_nettype" not in (t.text, scan.text(i - 1))]
    return words, [attribute for attribute, _, _ in scan.attributes]


def _check_directives(ctx: Context, name: str, scan: verilog.Scan, macros: set[str]) -> list[tuple[int, str, str]]:
    found = []
    guard = _guard_tokens(name, scan)
    nettype = None
    module_names = set(scan.modules.values())
    for i, token in enumerate(scan.tokens):
        word = token.text[1:]
        if i in module_names and nettype != "none":
            message = f"module {token.text} needs `default_nettype none before it, so typing errors are caught"
            found.append((token.line, "HYG_NETTYPE", message))
        if token.kind != "directive":
            continue
        if word in _CONDITIONALS and i not in guard:
            expected = _guard_name(name)
            message = f"`{word}: tools would see different designs; only an include guard named {expected} is allowed"
            found.append((token.line, "HYG_CONDITIONAL", message))
        elif word not in _DIRECTIVES and word not in macros and word not in _CONDITIONALS:
            found.append((token.line, "HYG_DIRECTIVE", f"`{word} is neither an allowed directive nor defined in src/"))
        elif word == "default_nettype":
            nettype = scan.text(i + 1)
            if nettype != "none" and not module_names:
                found.append((token.line, "HYG_NETTYPE", "a file without modules must not change `default_nettype"))
        elif word == "include" and not _include_ok(ctx.root, name, scan, i):
            message = "`include must give the plain name of a .vh, .svh, .v or .sv file directly in src/, without a folder"
            found.append((token.line, "HYG_INCLUDE", message))
    return found


def _guard_name(name: str) -> str:
    return re.sub(r"\W", "_", Path(name).name).upper()


def _guard_tokens(name: str, scan: verilog.Scan) -> set[int]:
    """Indices of the directives of an include guard around the whole file, if it is a real one.

    The name must come from the file name: `ifndef SYNTHESIS would look the same and hide code.
    """
    last = len(scan.tokens) - 1
    real = (
        scan.text(0) == "`ifndef"
        and scan.text(2) == "`define"
        and scan.text(1) == scan.text(3)
        and scan.text(1).strip("_").upper() == _guard_name(name).strip("_")
        and scan.text(last) == "`endif"
    )
    return {0, last} if real else set()


def _include_ok(root: Path, name: str, scan: verilog.Scan, i: int) -> bool:
    if i + 1 >= len(scan.tokens) or scan.tokens[i + 1].kind != "string":
        return False
    target = scan.text(i + 1)[1:-1]
    # Tools also look in their working directory and beside the including file. Only one may have it.
    elsewhere = {root / target, (root / name).parent / target} - {root / "src" / target}
    return (
        re.fullmatch(r"\w[\w.-]*", target) is not None
        and Path(target).suffix in VERILOG_SUFFIXES + HEADER_SUFFIXES
        and (root / "src" / target).is_file()
        and not any(path.exists() for path in elsewhere)
    )


# Where camel case starts a new word: dataOut, UARTTx, UARTtx.
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[A-Z][A-Z])(?=[a-z])")


def protocol_word(name: str, words: set[str]) -> str | None:
    """The first of `words` that is a whole word of `name`, also when digits follow it, as in spiTx2."""
    for part in re.split(r"[^A-Za-z0-9]+", name):
        starts = {0, len(part), *(m.start() for m in _CAMEL.finditer(part))}
        ends = starts | {m.start() for m in re.finditer(r"\d+", part) if m.end() in starts}
        for word in sorted(words):
            if any(part.lower().startswith(word, s) and s + len(word) in ends for s in starts):
                return word
    return None


def _check_names(ctx: Context, name: str, scan: verilog.Scan) -> list[tuple[int, str, str]]:
    words = set(ctx.policy["hygiene"]["protocol_words"])
    signal_words = words - set(ctx.policy["hygiene"]["module_only_words"])

    found = []
    for part in Path(name).with_suffix("").parts[1:]:
        if word := protocol_word(part, words):
            found.append((1, "HYG_PROTOCOL_NAME", f"file name contains the protocol word {word!r}"))
    code = scan.code
    blocks = {code.tokens[i] for pair in code.instances() for i in pair}
    blocks |= {scan.tokens[i] for i in scan.modules.values() if scan.is_name(i)}
    for token in scan.tokens:
        if token.kind not in ("ident", "escaped", "directive") or token.text in verilog.KEYWORDS:
            continue
        if word := protocol_word(token.text, words if token in blocks else signal_words):
            message = f"{token.text} contains the protocol word {word!r}; no hardware may belong to one protocol"
            found.append((token.line, "HYG_PROTOCOL_NAME", message))
    return found


# --- Python ---------------------------------------------------------------------------------------


def _python_files(root: Path) -> list[Path]:
    everything = [p for top in ("tools", "model") for p in sorted((root / top).rglob("*")) if p.is_file()]
    return [
        p for p in everything
        if not p.is_symlink() and (p.suffix.lower() in (".py", ".pyw") or b"python" in p.read_bytes()[:80].split(b"\n")[0])
    ]  # fmt: skip


def _check_python(root: Path, path: Path) -> list[Finding]:
    name = rel(root, path)
    try:
        tree = ast.parse(read_text(root, path), filename=name)
    except CandidateError as exc:
        return exc.findings
    except (SyntaxError, ValueError) as exc:
        return [Finding("HYG_PYTHON_SYNTAX", f"{name} does not parse: {exc}", name, getattr(exc, "lineno", None))]
    findings = []
    for node in ast.walk(tree):
        bad = _banned_python(node)
        if bad:
            message = f"{bad} is not allowed in candidate code: it can reach the checks or fake a result"
            findings.append(Finding("HYG_PYTHON", message, name, getattr(node, "lineno", None)))
    return findings


def _banned_python(node: ast.AST) -> str | None:
    if isinstance(node, ast.Import):
        modules = [alias.name for alias in node.names]
    elif isinstance(node, ast.ImportFrom):
        module = "" if node.level else (node.module or "")
        modules = [f"{module}.{alias.name}".lstrip(".") if module else "" for alias in node.names]
        if bad := next((a.name for a in node.names if a.name in _BANNED_ATTRIBUTES), None):
            return bad
    else:
        if isinstance(node, ast.Attribute) and node.attr in _BANNED_ATTRIBUTES:
            return node.attr
        if isinstance(node, ast.Name) and node.id in _BANNED_CALLS:
            return node.id
        return None
    for module in modules:
        if module.split(".")[0] in _BANNED_IMPORTS or module.startswith("unittest.mock"):
            return f"import of {module}"
    return None
