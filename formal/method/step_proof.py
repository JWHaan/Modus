"""The induction step of lemma 3 for ANY program, one query for each kind of instruction.

Program memory and annotation are uninterpreted functions of the address, so nothing is said about their contents except the
closure conditions. Each condition holds for all addresses, registers and values; a query uses the instances that it needs. Leaving out an
instance only weakens what is assumed, so `unsat` stays right.

  assumed    the claim of lemma 3 in the state before; closure at the address of the instruction; sections 4 and 5
  refuted    the instruction is late, or pins or D are not where the program means them, or the claim fails in the state after
"""
from __future__ import annotations

import rules
from rules import And, Bounds, Free, Implies, Ite, Max, Not, Or, Pair, State
from terms import Term, text

KINDS = [k for k in rules.ENCODING if k != "HALT"]  # HALT and illegal words have no next state and are not timed
CASES = [*KINDS, "LDW1", "LDW2"]
REGISTERS = {"SET": ["s4"], "OUT": ["s4"], "WAIT": ["s4", "t"], "PUT": ["s"], "JR": ["s"], "DJNZ": ["r"], "JAL": ["r"], "GET": ["d"], "LDI": ["d"],
             "LDIH": ["d"], "ADDI": ["d"], "ANDI": ["d"], "CFG": [], "IN": [], "JMP": [], "NOW": [], "ADV": []}  # fmt: skip


class Query:
    def __init__(self):
        self.lines, self.asserts = [], []

    def const(self, name, low=None, high=None, sort="Int"):
        self.lines.append(f"(declare-const {name} {sort})")
        x = Term(name, sort)
        if low is not None:
            self.add(low <= x if not isinstance(low, int) else x >= low)
        if high is not None:
            self.add(x <= high)
        return x

    def fun(self, name, arity, sort="Int"):
        self.lines.append(f"(declare-fun {name} ({' '.join(['Int'] * arity)}) {sort})")
        return lambda *a: Term(f"({name} {' '.join(map(text, a))})", sort)

    def add(self, x, why=None):
        if x is not True:
            self.asserts.append((f"; {why}\n" if why else "") + f"(assert {text(x)})")

    def text(self, last=None):
        asserts = self.asserts + ([f"; the conclusion is wrong\n(assert {text(last)})"] if last is not None else [])
        return "\n".join(["(set-logic ALL)", *self.lines, *asserts, "(check-sat)", ""])


def contains(back, value):
    return back(value)


def build(case: str, start_only: bool = False):
    """The query (premises) and the conclusion. `start_only`: a timed instruction in its first slot, without assuming that it ever ends."""
    q = Query()
    kind = {"LDW1": "LDI", "LDW2": "LDIH"}.get(case, case)
    # The annotation, by address.
    reached, second = q.fun("reached", 1, "Bool"), q.fun("second", 1, "Bool")
    h_inf, h, l_inf, l = q.fun("h_inf", 1, "Bool"), q.fun("h", 1), q.fun("l_inf", 1, "Bool"), q.fun("l", 1)
    low, high, known, back = q.fun("low", 2), q.fun("high", 2), q.fun("known", 2, "Bool"), q.fun("back", 3, "Bool")
    annotation = lambda p: Bounds(h_inf(p), h(p), l_inf(p), l(p), lambda k: low(p, k), lambda k: high(p, k), lambda k: known(p, k),  # noqa: E731
                                  lambda k: lambda x: back(p, k, x))  # fmt: skip
    # The state before.
    pc, eps, d, due, reg = q.const("pc", 0, 255), q.const("eps"), q.const("d", 0, 65535), q.const("due"), q.fun("r", 1)
    before = State(pc, eps, d, due, reg)
    # The word.
    f = {c: q.const(f"f_{c}", 0, 2**w - 1) for c, w in rules.WIDTH[kind].items()}
    if kind in rules.ILLEGAL_FROM:
        c, first = rules.ILLEGAL_FROM[kind]
        q.add(f[c] < first, "selectors and registers without a name are illegal")
    pair, checked = None, f
    if case in ("LDW1", "LDW2"):
        v, lo, hi = q.const("ldw_value", 0, 65535), q.const("ldw_low", 0, 65535), q.const("ldw_high", 0, 65535)
        q.add(And(lo <= v, v <= hi), "premise of section 7.1: the host wrote a value of the declared range before the start")
        pair = Pair(f["d"], lo, hi)
        q.add(f["i"] == (v % 256 if case == "LDW1" else v // 256))
        # The checker sees the word that the assembler wrote, the thread executes the one that the host wrote. Closure speaks of the first.
        w = q.const("ldw_assembled", 0, 65535)
        q.add(And(lo <= w, w <= hi))
        checked = {**f, "i": q.const("assembled_i", 0, 255)}
        q.add(checked["i"] == (w % 256 if case == "LDW1" else w // 256))
        q.add(pc <= 254 if case == "LDW1" else pc >= 1)
    # What the instruction set leaves open, and any register and address for the conclusion.
    free = Free(q.const("eps2"), q.const("tstar"), q.const("value"), q.const("taken", sort="Bool"))
    k = q.const("k", 0, 7)

    # The claim before.
    here = annotation(pc)
    q.add(reached(pc), "the claim before")
    q.add(rules.lag_claim(before, here))
    q.add(second(pc) if case == "LDW2" else Not(second(pc)))
    looked = [k]
    for name in REGISTERS.get(kind, [c for c in "ds" if c in f]):
        looked.append(f["s"] + 4 if name == "s4" else f[name])
    for x in looked:
        # The bounds of the register of an LDW are not claimed between its two words: with a patched value they need not hold there.
        claim = rules.register_claim(before, here, x, contains)
        if case == "LDW2":
            v16 = And(reg(x) >= 0, reg(x) < 65536)
            claim = Ite(x == f["d"], And(v16, reg(x) % 256 == v % 256), claim)
        q.add(claim)
    # Closure at pc.
    q.add(rules.must_hold(kind, checked, here), "closure: must hold")
    out = rules.transfer(kind, checked, pc, here, pair if case == "LDW2" else None)
    step = rules.execute(kind, f, before, free)
    after = step.after
    value = after.r(k)
    succ = rules.fixed_successors(kind, checked, pc)
    if kind == "JR":
        x = reg(f["s"]) % 256
        q.add(Implies(back(pc, f["s"], reg(f["s"])), reg(f["s"]) <= 255), "a set of return addresses holds only addresses")
        succ = [(And(known(pc, f["s"]), back(pc, f["s"], x)), x)]
    if case == "LDW1":
        q.add(second(pc + 1), "the next word belongs to this LDW")
    for condition, to in succ:
        own = pair if case == "LDW1" else None
        inside = rules.edge(out, annotation(to), k, value, reached=reached(to), second=second(to), own_pair=own)
        q.add(Implies(condition, inside), "closure: this successor")
    if start_only:
        sigma = eps + 4
        meant = due + Ite(f["s"] == 0, 0, reg(f["s"] + 4))
        latest = meant + 13 if kind == "WAIT" else meant - 2
        good = [sigma <= latest, meant <= sigma + 32767, sigma + rules.d16(meant % 65536, sigma) == meant]  # what lemmas 1 and 2 ask for
        return q, And(*good, Not(step.late)) if kind == "WAIT" else And(*good)  # a late SET or OUT is known only in its last slot
    q.add(step.allowed, "sections 4 and 5")

    # The conclusion.
    there = annotation(after.pc)
    good = [Not(step.late), reached(after.pc), after.pc >= 0, after.pc <= 255, rules.lag_claim(after, there), after.d >= 0, after.d <= 65535]
    claim_after = rules.register_claim(after, there, k, contains)
    if case == "LDW1":
        half = And(value >= 0, value < 65536, value % 256 == v % 256)
        good += [after.pc == pc + 1, second(after.pc), Ite(k == pair.d, half, claim_after)]
    else:
        good += [Not(second(after.pc)), claim_after]
    if step.moved is not None and kind != "PUT":
        good.append(after.due == due + step.moved)  # section 7.4: only steps and ADV move D
    if kind == "PUT":
        good.append(Implies(f["p"] != 0, after.due == due))
    if kind in ("SET", "OUT"):
        good += [step.pin_cycle == after.due, 2 <= after.due - after.eps, after.due - after.eps <= 5]
    if kind == "WAIT":
        meant = due + Ite(f["s"] == 0, 0, reg(f["s"] + 4))
        lag = after.eps - free.tstar
        good += [free.tstar >= meant, 2 <= lag, lag <= Max(eps + 4 - meant, 5)]
    return q, And(*good)


TIMED = ["SET", "OUT", "WAIT"]


def queries():
    """(name, solver, text, expected). Twice `unsat`, and `sat` for the premises together with a good step: they do not contradict each other."""
    for case, (q, good) in [("entry", build_entry()), *((c, build(c)) for c in CASES), *((f"{c}_start", build(c, True)) for c in TIMED)]:
        for solver in ("z3", "cvc5"):
            yield f"step_{case}_{solver}", solver, q.text(Not(good)), "unsat"
        yield f"step_{case}_sat", "z3", q.text(good), "sat"


def build_entry():
    """The base of the induction."""
    q = Query()
    second = q.const("second_entry", sort="Bool")
    h_inf, l_inf = q.const("h_inf_e", sort="Bool"), q.const("l_inf_e", sort="Bool")
    h, l, low, high, known, back = q.const("h_e"), q.const("l_e"), q.fun("low_e", 1), q.fun("high_e", 1), q.fun("known_e", 1, "Bool"), q.fun("back_e", 2, "Bool")
    entry, sigma, k = q.const("entry", 0, 255), q.const("sigma"), q.const("k", 0, 7)
    ann = Bounds(h_inf, h, l_inf, l, low, high, known, lambda k: lambda x: back(k, x))
    q.add(And(Not(second), rules.entry_ok(ann, k)))
    start = rules.start_state(entry, sigma)
    return q, And(rules.lag_claim(start, ann), rules.register_claim(start, ann, k, contains), Not(second))

