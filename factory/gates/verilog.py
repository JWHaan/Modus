"""A small Verilog scanner: enough structure for hygiene, without a full parser.

Comments and strings are separated from code first, because words inside them are not code, but
pragmas live in comments. Anything the scanner cannot place is reported as a problem, not ignored.
"""
from __future__ import annotations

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
_DECLARES_MODULE = frozenset("module macromodule interface program package class".split())

_LEX = re.compile(
    r"""(?P<space>\s+)
      | (?P<comment>//[^\n]*|/\*.*?\*/)
      | (?P<string>"(?:\\.|[^"\\\n])*")
      | (?P<attribute>\(\*(?!\s*\)))
      | (?P<escaped>\\[^\s]+)
      | (?P<ident>[A-Za-z_][\w$]*)
      | (?P<system>\$[\w$]*)
      | (?P<directive>`[A-Za-z_]\w*)
      | (?P<number>\d[\d_]*|'[sS]?[bodhBODH]\s*[\w?]+|'[01xXzZ])
      | (?P<op>``|===|!==|::|[=!<>]=|.)""",
    re.X | re.S,
)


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
                found[self.text(name)] = name
        return found

    def close(self, i: int) -> int:
        """Index just after the bracket that closes the one at `i`."""
        depth = 0
        for j in range(i, len(self.tokens)):
            text = self.tokens[j].text if self.tokens[j].kind == "op" else ""
            depth += (text in ("(", "[", "{")) - (text in (")", "]", "}"))
            if text and depth == 0:
                return j + 1
        return len(self.tokens)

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
        for i, token in enumerate(self.tokens):
            typed = token.kind == "ident" and token.text in _VARIABLE_TYPES
            custom = self.is_name(i) and self.starts_statement(i) and self.is_name(i + 1)
            if not (typed or custom):
                continue
            if self.text(i - 1) in ("parameter", "localparam", "automatic"):
                continue
            if self.text(i - 1) == "(" and self.text(i - 2) == "for":
                continue
            j = i + 1
            while j < len(self.tokens):
                text = self.text(j)
                if text in ("(", "[", "{"):
                    j = self.close(j)
                    continue
                if text in (";", ")"):
                    break
                if text == "=":
                    yield i
                    break
                j += 1

    def hierarchical_references(self) -> Iterator[int]:
        """Index of the first name in every dotted reference such as a.b or a[1].b."""
        for i, token in enumerate(self.tokens):
            if token.text != "." or not (self.is_name(i - 1) or self.text(i - 1) == "]"):
                continue
            j = i - 1
            while self.text(j) == "]":
                depth = 0
                while j >= 0:
                    depth += (self.text(j) == "]") - (self.text(j) == "[")
                    j -= 1
                    if depth == 0:
                        break
            if self.is_name(j) and self.text(j - 1) != ".":
                yield j


def scan(text: str) -> Scan:
    result = Scan()
    if re.search(r"\r(?!\n)", text):
        result.problems.append(Problem("HYG_AMBIGUOUS", "bare carriage return: tools disagree on line ends", 1))
    pos, line = 0, 1
    in_attribute = False
    depth = 0
    want_name = False
    while pos < len(text):
        if in_attribute and depth == 0 and text.startswith("*)", pos):
            in_attribute, pos = False, pos + 2
            continue
        match = _LEX.match(text, pos)
        assert match is not None  # the last alternative matches any character
        kind, body = str(match.lastgroup), match[0]
        if kind == "comment":
            result.comments.append(Token(kind, body, line))
            if body.startswith("//") and body.rstrip("\r").endswith("\\"):
                message = "line comment ends in a backslash: tools disagree on what follows"
                result.problems.append(Problem("HYG_AMBIGUOUS", message, line))
        elif kind == "attribute":
            in_attribute, depth, want_name = True, 0, True
        elif in_attribute:
            if want_name and kind in ("ident", "escaped"):
                result.attributes.append((body, line, len(result.tokens)))
                want_name = False
            elif body in "([{":
                depth += 1
            elif body in ")]}":
                depth -= 1
            elif body == "," and depth == 0:
                want_name = True
        elif kind != "space":
            if body == '"' or (body == "/" and text.startswith("/*", pos)):
                result.problems.append(Problem("HYG_AMBIGUOUS", "unterminated string or comment", line))
            result.tokens.append(Token(kind, body, line))
        line += body.count("\n")
        pos = match.end()
    if in_attribute:
        result.problems.append(Problem("HYG_AMBIGUOUS", "unterminated attribute", line))
    return result
