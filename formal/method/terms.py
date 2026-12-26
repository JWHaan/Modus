"""Numbers that are either Python integers or SMT terms, so that one source text of a rule serves the checker and the proof.

With plain numbers every function below computes. With a `Term` it builds SMT-LIB text over the unbounded integers.
"""
from __future__ import annotations


class Term:
    __slots__ = ("text", "sort")

    def __init__(self, text: str, sort: str = "Int"):
        self.text, self.sort = text, sort

    def __repr__(self) -> str:
        return self.text

    def __add__(self, o): return op("+", self, o)
    def __radd__(self, o): return op("+", o, self)
    def __sub__(self, o): return op("-", self, o)
    def __rsub__(self, o): return op("-", o, self)
    def __neg__(self): return op("-", 0, self)
    def __mul__(self, o):
        assert not isinstance(o, Term), "only linear arithmetic"
        return op("*", self, o)
    __rmul__ = __mul__
    def __le__(self, o): return op("<=", self, o, "Bool")
    def __lt__(self, o): return op("<", self, o, "Bool")
    def __ge__(self, o): return op(">=", self, o, "Bool")
    def __gt__(self, o): return op(">", self, o, "Bool")
    def __eq__(self, o): return op("=", self, o, "Bool")
    def __ne__(self, o): return Not(self == o)
    __hash__ = None
    def __bool__(self):
        raise TypeError("an SMT term has no truth value in Python: use And, Or, Not, Ite")
    def __mod__(self, o): return op("mod", self, o)
    def __floordiv__(self, o): return op("div", self, o)  # for a positive divisor SMT-LIB and Python agree


def text(x) -> str:
    if isinstance(x, Term):
        return x.text
    if isinstance(x, bool):
        return "true" if x else "false"
    return str(x) if x >= 0 else f"(- {-x})"


def op(name, a, b, sort="Int") -> Term:
    return Term(f"({name} {text(a)} {text(b)})", sort)


def And(*xs):
    xs = [x for x in xs if x is not True]
    if any(x is False for x in xs):
        return False
    return True if not xs else xs[0] if len(xs) == 1 else Term(f"(and {' '.join(map(text, xs))})", "Bool")


def Or(*xs):
    xs = [x for x in xs if x is not False]
    if any(x is True for x in xs):
        return True
    return False if not xs else xs[0] if len(xs) == 1 else Term(f"(or {' '.join(map(text, xs))})", "Bool")


def Not(x):
    return Term(f"(not {x.text})", "Bool") if isinstance(x, Term) else not x


def Implies(a, b):
    return Or(Not(a), b)


def Ite(c, a, b):
    if not isinstance(c, Term):
        return a if c else b
    if callable(a) or callable(b):  # sets of addresses in the proof are predicates
        return lambda x: Ite(c, a(x), b(x))
    if a is b:
        return a
    boolean = isinstance(a, bool) or (isinstance(a, Term) and a.sort == "Bool")
    return Term(f"(ite {c.text} {text(a)} {text(b)})", "Bool" if boolean else "Int")


def Min(a, b):
    return Ite(a <= b, a, b)


def Max(a, b):
    return Ite(a >= b, a, b)


def symbolic(*xs) -> bool:
    return any(isinstance(x, Term) for x in xs)
