"""A small Verilog scanner: enough structure for hygiene, without a full parser.

Comments and strings are separated from code first, because words inside them are not code, but
pragmas live in comments. Anything the scanner cannot place is reported as a problem, not ignored,
and it never skips code: only a complete attribute on one line, `(* name, name = value *)`, is taken out.
Every method takes time in proportion to the file, because the scan runs in the process that judges.
"""
from __future__ import annotations

import functools
import re
from collections.abc import Iterator
from dataclasses import dataclass, field

KEYWORDS = frozenset(
    """accept_on alias always always_comb always_ff always_latch and assert assign assume automatic
    before begin bind bins binsof bit break buf bufif0 bufif1 byte case casex casez cell chandle
    checker class clocking cmos config const constraint context continue cover covergroup coverpoint
    cross deassign default defparam design disable dist do edge else end endcase endchecker endclass
    endclocking endconfig endfunction endgenerate endgroup endinterface endmodule endpackage
    endprimitive endprogram endproperty endspecify endsequence endtable endtask enum event eventually
    expect export extends extern final first_match for force foreach forever fork forkjoin function
    generate genvar global highz0 highz1 if iff ifnone ignore_bins illegal_bins implements implies
    import incdir include initial inout input inside instance int integer interconnect interface
    intersect join join_any join_none large let liblist library local localparam logic longint
    macromodule matches medium modport module nand negedge nettype new nexttime nmos nor
    noshowcancelled not notif0 notif1 null or output package packed parameter pmos posedge primitive
    priority program property protected pull0 pull1 pulldown pullup pulsestyle_ondetect
    pulsestyle_onevent pure rand randc randcase randsequence rcmos real realtime ref reg reject_on
    release repeat restrict return rnmos rpmos rtran rtranif0 rtranif1 s_always s_eventually
    s_nexttime s_until s_until_with scalared sequence shortint shortreal showcancelled signed small
    soft solve specify specparam static string strong strong0 strong1 struct super supply0 supply1
    sync_accept_on sync_reject_on table tagged task this throughout time timeprecision timeunit tran
    tranif0 tranif1 tri tri0 tri1 triand trior trireg type typedef union unique unique0 unsigned until
    until_with untyped use uwire var vectored virtual void wait wait_order wand weak weak0 weak1 while
    wildcard wire with within wor xnor xor""".split()
)
_VARIABLE_TYPES = frozenset("reg logic bit integer int byte shortint longint time".split())
_STATEMENT_ENDS = frozenset(
    "; ) begin end generate endgenerate endmodule endcase endfunction endtask else".split()
)
_TAKES_NAME = frozenset("`define `undef `ifdef `ifndef `elsif `default_nettype".split())
# Directives and their arguments, in tokens. A `define takes the rest of its line. An `include stays.
_DIRECTIVE_TOKENS = {"`include": 2, "`default_nettype": 2, "`timescale": 6, "`ifndef": 2, "`endif": 1}
_BLOCK_WORDS = frozenset({"begin", "generate"} | {word for word in KEYWORDS if word.startswith("end")})
_DECLARES_MODULE = frozenset("module macromodule interface program package class".split())

_LEX = re.compile(
    r"""(?P<space>\s+)
      | (?P<comment>//[^\n]*|/\*.*?\*/)
      | (?P<string>"(?:\\[^\n]|[^"\\\n])*")
      | (?P<attribute>\(\*(?![ \t]*\)))
      | (?P<escaped>\\[^\s]+)
      | (?P<ident>[A-Za-z_][\w$]*)
      | (?P<system>\$[\w$]*)
      | (?P<directive>`[A-Za-z_]\w*)
      | (?P<number>\d[\d_]*|'[sS]?[bodhBODH][ \t]*[\w?]+|'[01xXzZ])
      | (?P<op>``|===|!==|::|[=!<>]=|.)""",
    re.X | re.S,
)
_ATTRIBUTE_ITEM = r'([A-Za-z_][\w$]*)(?:[ \t]*=[ \t]*(?:"[^"\\\n]*"|[\w\']+))?'
_ATTRIBUTE = re.compile(rf"\(\*[ \t]*{_ATTRIBUTE_ITEM}(?:[ \t]*,[ \t]*{_ATTRIBUTE_ITEM})*[ \t]*\*\)")
# What can stand before the first or a further label of a case.
_BEFORE_LABEL = frozenset(") ; , end endcase".split())


@dataclass(frozen=True)
class Token:
    kind: str  # ident, escaped, system, directive, number, string, op
    text: str
    line: int


@dataclass(frozen=True)
class Problem:
    code: str
    message: str
    line: int


@dataclass
class Scan:
    tokens: list[Token] = field(default_factory=list)
    comments: list[Token] = field(default_factory=list)
    attributes: list[tuple[str, int, int]] = field(default_factory=list)  # name, line, next token index
    problems: list[Problem] = field(default_factory=list)

    def text(self, i: int) -> str:
        return self.tokens[i].text if 0 <= i < len(self.tokens) else ""

    def is_name(self, i: int) -> bool:
        if not 0 <= i < len(self.tokens):
            return False
        token = self.tokens[i]
        return token.kind == "escaped" or (token.kind == "ident" and token.text not in KEYWORDS)

    @property
    def modules(self) -> dict[str, int]:
        """Declared module names and the index of each name token."""
        found = {}
        for i, token in enumerate(self.tokens):
            if token.kind == "ident" and token.text in ("module", "macromodule"):
                name = i + 1
                while self.text(name) in ("automatic", "static"):
                    name += 1
                found[self.text(name).removeprefix("\\")] = name  # \\x and x are the same name
        return found

    @functools.cached_property
    def code(self) -> Scan:
        """The same without directives. They may stand in the middle of a statement, and rules that look at the
        neighbours of a token must see the neighbours that the tools see."""
        kept, skip_to, define_line = [], 0, 0
        for i, token in enumerate(self.tokens):
            if i < skip_to or token.line == define_line:
                continue
            if token.text == "`define":
                define_line = token.line
                continue
            length = _DIRECTIVE_TOKENS.get(token.text, 0)
            skip_to = i + length
            if not length or token.text == "`include":
                kept.append(token)
        return Scan(kept)

    def ends_statement(self, i: int) -> bool:
        """True if a new statement or item can begin after token `i`."""
        label = self.is_name(i) and self.text(i - 1) == ":" and self.text(i - 2) in _BLOCK_WORDS
        return label or self.text(i) in _BLOCK_WORDS or self.text(i) in (";", "`include")

    @functools.cached_property
    def _brackets(self) -> tuple[dict[int, int], dict[int, int]]:
        """The index of the closing bracket of each opening one, and the other way round."""
        closes, opens, waiting = {}, {}, []
        for i, token in enumerate(self.tokens):
            if token.kind == "op" and token.text in ("(", "[", "{"):
                waiting.append(i)
            elif token.kind == "op" and token.text in (")", "]", "}") and waiting:
                opens[i] = waiting.pop()
                closes[opens[i]] = i
        return closes, opens

    def balanced(self) -> bool:
        """True if every bracket and every `case` that begins here also ends here, and the other way round."""
        closes, opens = self._brackets
        brackets = sum(token.kind == "op" and token.text in ("(", "[", "{", ")", "]", "}") for token in self.tokens)
        words = [token.text for token in self.tokens if token.kind == "ident"]
        return brackets == len(closes) + len(opens) and sum(map(words.count, ("case", "casez", "casex"))) == words.count("endcase")

    def macro_types(self, macros: set[str]) -> Iterator[int]:
        """Indices of macros that stand where the type of an instance or a variable does."""
        for i, token in enumerate(self.tokens):
            if token.kind == "directive" and token.text[1:] in macros and self.starts_statement(i):
                if self.is_name(i + 1) or self.text(i + 1) == "#":
                    yield i

    def close(self, i: int) -> int:
        """Index just after the bracket that closes the one at `i`."""
        return self._brackets[0].get(i, len(self.tokens) - 1) + 1

    def starts_statement(self, i: int) -> bool:
        if self.text(i - 1) in _TAKES_NAME:
            return False
        if i == 0 or self.text(i - 1) in _STATEMENT_ENDS or self.tokens[i - 1].kind == "directive":
            return True
        return self.is_name(i - 1) and self.text(i - 2) == ":"  # after a block label

    def instances(self) -> Iterator[tuple[int, int]]:
        """Token indices of (module name, instance name) for every instantiation."""
        for i in range(len(self.tokens)):
            if not (self.is_name(i) and self.starts_statement(i)):
                continue
            j = i + 1
            if self.text(j) == "#" and self.text(j + 1) == "(":
                j = self.close(j + 1)
            while self.is_name(j):
                after = j + 1
                while self.text(after) == "[":
                    after = self.close(after)
                if self.text(after) != "(":
                    break
                yield i, j
                after = self.close(after)
                j = after + 1 if self.text(after) == "," else len(self.tokens)

    def delays(self) -> Iterator[int]:
        """Token indices of every `#` that is not a parameter list."""
        overrides = {i + 1 for i, _ in self.instances()}
        for i, token in enumerate(self.tokens):
            if token.text != "#" or token.kind != "op":
                continue
            if self.text(i + 1) == "(":
                if i in overrides or self._in_module_header(i):
                    continue
            yield i

    def _in_module_header(self, i: int) -> bool:
        """True if token `i` follows `module <name>`, possibly with package imports between."""
        j = i - 1
        while self.text(j) == ";":
            while j > 0 and self.text(j) != "import":
                j -= 1
                if self.text(j) in (";", ")"):
                    return False
            j -= 1
        return self.text(j - 1) in _DECLARES_MODULE | {"automatic", "static"}

    def initialised_variables(self) -> Iterator[int]:
        """Indices of variable declarations with an initial value, which silicon does not have."""
        header = 0  # the end of the last parameter list of a module: only its first entry must say `parameter`
        for i, token in enumerate(self.tokens):
            if token.text == "#" and self.text(i + 1) == "(" and self._in_module_header(i):
                header = max(header, self.close(i + 1))
            if i < header:
                continue
            typed = token.kind == "ident" and token.text in _VARIABLE_TYPES
            custom = self.is_name(i) and self.starts_statement(i) and self.is_name(i + 1)
            if not (typed or custom):
                continue
            if self.text(i - 1) in ("parameter", "localparam", "automatic"):
                continue
            if self.text(i - 1) == "(" and self.text(i - 2) == "for":
                continue
            if self.text(self._declaration_ends[i + 1]) == "=":
                yield i

    @functools.cached_property
    def _declaration_ends(self) -> list[int]:
        """For each token, the next `=`, `;` or `)` that is not inside brackets opened after it."""
        ends = [len(self.tokens)] * (len(self.tokens) + 1)
        for i in reversed(range(len(self.tokens))):
            text = self.text(i)
            ends[i] = i if text in ("=", ";", ")") else ends[self.close(i) if text in ("(", "[", "{") else i + 1]
        return ends

    def undriven_values(self) -> Iterator[int]:
        """Indices of numbers with a z or ? digit, except a ? in the label of a casez: a wildcard there."""
        cases: list[tuple[str, int]] = []
        depth = 0
        for i, token in enumerate(self.tokens):
            if token.kind == "op":
                depth += (token.text in ("(", "[", "{")) - (token.text in (")", "]", "}"))
            elif token.text in ("case", "casez", "casex"):
                cases.append((token.text, depth))
            elif token.text == "endcase" and cases:
                cases.pop()
            elif token.kind == "number":
                digits = token.text.partition("'")[2].lower()
                size = i > 0 and self.tokens[i - 1].kind == "number"  # 4'b1? is two tokens
                label = cases[-1:] == [("casez", depth)] and (
                    self.text(i - 1 - size) in _BEFORE_LABEL and self.text(i + 1) in (",", ":")
                )
                if "z" in digits or ("?" in digits and not label):
                    yield i

    def hierarchical_references(self) -> Iterator[int]:
        """Index of the first name in every dotted reference such as a.b or a[1].b."""
        for i, token in enumerate(self.tokens):
            if token.text != "." or not (self.is_name(i - 1) or self.text(i - 1) == "]"):
                continue
            j = i - 1
            while self.text(j) == "]":
                j = self._brackets[1].get(j, 0) - 1
            if self.is_name(j) and self.text(j - 1) != ".":
                yield j


def scan(text: str) -> Scan:
    result = Scan()
    if re.search(r"\r(?!\n)", text):
        result.problems.append(Problem("HYG_AMBIGUOUS", "bare carriage return: tools disagree on line ends", 1))
    pos, line = 0, 1
    directive_line = 0  # the last line with a directive
    while pos < len(text):
        match = _LEX.match(text, pos)
        assert match is not None  # the last alternative matches any character
        kind, body = str(match.lastgroup), match[0]

        def problem(message: str, code: str = "HYG_AMBIGUOUS") -> None:
            result.problems.append(Problem(code, message, line))

        if kind == "attribute":
            if whole := _ATTRIBUTE.match(text, pos):
                body = whole[0]
                names = re.finditer(_ATTRIBUTE_ITEM, body[2:-2])
                result.attributes += [(m[1], line, len(result.tokens)) for m in names]
            else:
                # Tools end it elsewhere, or never, if it is inside a macro. Read on as if it were code.
                problem("an attribute must be complete on one line, with plain names: (* name, name = value *)")
                kind, body = "op", "("
                result.tokens.append(Token(kind, body, line))
        elif kind == "comment":
            result.comments.append(Token(kind, body, line))
            if body.startswith("//") and body.rstrip("\r").endswith("\\"):
                problem("line comment ends in a backslash: tools disagree on what follows")
            if "\n" in body and directive_line == line:
                problem("a comment that starts beside a directive must end on the same line")
        elif kind != "space":
            result.tokens.append(Token(kind, body, line))
            before = text[pos - 1] if pos else " "
            after = text[pos + len(body)] if pos + len(body) < len(text) else " "
            if body == '"' or (body == "/" and after == "*"):
                problem("unterminated string or comment")
                break  # everything after it is a guess
            if kind == "escaped":
                problem(f"escaped name {body}: tools take it for the same name without the backslash", "HYG_ESCAPED")
            elif kind == "directive":
                directive_line = line
                if re.match(r"[\w$'`]", before):
                    problem(f"{body} must not touch the word before it: they could join")
            elif kind == "op" and body in ("`", "\\"):
                problem(f"stray {body}: tools disagree on what follows")
            elif body == "'" and after not in "({":
                problem("' without the digits of a number on the same line")
            elif result.text(len(result.tokens) - 2) == "`define" and after == "(":
                problem(f"macro {body} takes arguments; use a function or a parameter", "HYG_MACRO")
        line += body.count("\n")
        pos += len(body)
    return result
