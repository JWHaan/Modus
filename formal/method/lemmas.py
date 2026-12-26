"""Lemmas 1 and 2 of spec/isa.md section 7.2 with the 16-bit wrap, the bit-level facts that the step proof uses, and the table of section 7.4.

`queries()` gives (name, solvers, text, expected answer). LEMMA_BUGS are the controls: each must turn an `unsat` into `sat`.
"""
from __future__ import annotations

import rules
from rules import And, Implies, Ite, Max, Not, Or, d16
from step_proof import Query

LEMMA_BUGS = ["l1_window_4", "l1_no_wrap_guard", "l2_first_look_12", "l2_later_look_3", "l2_limit_by_order", "l2_no_open_flag", "l2_start_14", "bv_and_is_or",
              "bv_ldih_keeps_low", "bv_addi_no_overflow"]  # fmt: skip
BUG = None


def bug(name):
    assert name in LEMMA_BUGS
    return BUG == name


def lemma1():
    """SET, OUT. `new` is the 16-bit D'. The hardware compares only 16-bit numbers; D' as a cycle is sigma + d(D', sigma)."""
    window = 4 if bug("l1_window_4") else 5
    hw = lambda c: d16(new, c) <= window  # noqa: E731

    def base():
        q = Query()
        sigma, new, eps, c = q.const("sigma"), q.const("new", 0, 65535), q.const("eps"), q.const("c")
        return q, sigma, new, eps, c, sigma + d16(new, sigma)

    # On time if and only if sigma <= D' - 2, and then the last slot is D' - 5 to D' - 2 and the pins change in D'.
    q, sigma, new, eps, c, due = base()
    slot = due - 5 + (sigma - due + 5) % 4
    q.add(rules.first_slot(sigma, eps, hw, [sigma, slot, eps - 4]))
    ontime = d16(new, eps) >= 2
    good = And(
        Implies(ontime, sigma <= due - 2), Implies(sigma <= due - 2, ontime),
        Implies(ontime, And(due - 5 <= eps, eps <= due - 2, eps + d16(new, eps) == due)), Implies(Not(ontime), eps == sigma),
    )  # fmt: skip
    yield "lemma1", q, good
    # It ends: the first slot exists. The witness is `slot` if it is not over yet, else sigma.
    q, sigma, new, eps, c, due = base()
    witness = Ite(sigma <= due - 2, slot := due - 5 + (sigma - due + 5) % 4, sigma)
    good = And((witness - sigma) % 4 == 0, witness >= sigma, hw(witness), Implies(And((c - sigma) % 4 == 0, c >= sigma, c < witness), Not(hw(c))))
    yield "lemma1_ends", q, good
    # The number that the program means, D + step without a wrap, is D' if it is -32,768 to 32,767 away. Section 7.3 asks for less.
    q, sigma, new, eps, c, due = base()
    meant = q.const("meant")
    q.add(new == meant % 65536)
    if not bug("l1_no_wrap_guard"):
        q.add(And(sigma - 13 <= meant, meant <= sigma + 32767))
    yield "lemma1_true_cycle", q, due == meant


def lemma2():
    """WAIT as the hardware does it (architecture.md section 5.3): it sees only a window of cycles in each slot, knows D' and time modulo
    65,536, has one flag that says that D' has passed, and finds the limit by equality. Proved: this finds the t* of section 4.5.

    Claim at the beginning of slot c: if c > sigma, no cycle from D' to c - 6 is a candidate, and the flag says D' <= c - 6."""

    def base():
        q = Query()
        sigma, due, c, flag = q.const("sigma"), q.const("due"), q.const("c"), q.const("flag", sort="Bool")
        match, limited, lim = q.fun("matches", 1, "Bool"), q.const("limited", sort="Bool"), q.const("lim", 0, 65535)
        q.add(And(sigma <= due + (14 if bug("l2_start_14") else 13), due <= sigma + 32767), "the conditions of section 7.3")
        q.add(And(c >= sigma, (c - sigma) % 4 == 0))
        new = due % 65536
        hit = lambda t: Or(match(t), And(limited, t == due + lim))  # section 4.5  # noqa: E731
        ahead = d16(new, c)
        first = 12 if bug("l2_first_look_12") else 13
        oldest = Ite(c == sigma, first, 4 if bug("l2_later_look_3") else 5)
        in_window = lambda t: And(c - oldest <= t, t <= c - 2)  # noqa: E731
        counts = lambda t: Or(False if bug("l2_no_open_flag") else flag, ahead <= t - c)  # noqa: E731
        at_limit = lambda t: (t % 65536 - new) % 65536 == lim  # noqa: E731
        if bug("l2_limit_by_order"):
            at_limit = lambda t: d16(t % 65536, new) >= d16(lim, 0)  # noqa: E731
        seen = lambda t: And(in_window(t), counts(t), Or(match(t), And(limited, at_limit(t))))  # noqa: E731
        q.add(Implies(c == sigma, Not(flag)))
        q.add(Implies(And(c > sigma, flag), due <= c - 6))
        q.add(Implies(And(c > sigma, Not(flag)), due >= c - 5))
        before = lambda u: Implies(And(c > sigma, due <= u, u <= c - 6), Not(hit(u)))  # noqa: E731
        return q, sigma, due, c, flag, match, limited, lim, hit, ahead, seen, before, at_limit

    # Nothing found: the claim holds in the next slot.
    q, sigma, due, c, flag, match, limited, lim, hit, ahead, seen, before, at_limit = base()
    u = q.const("u")
    q.add(And(before(u), Not(seen(u))))
    flag2, c2 = Or(flag, ahead <= -2), c + 4
    good = And(Implies(flag2, due <= c2 - 6), Implies(Not(flag2), due >= c2 - 5), Implies(And(due <= u, u <= c2 - 6), Not(hit(u))))
    yield "lemma2_goes_on", q, good
    # The oldest candidate in the window is t*, the slot is the first one from t* + 2 on, and the lag is bounded.
    q, sigma, due, c, flag, match, limited, lim, hit, ahead, seen, before, at_limit = base()
    u, t = q.const("u"), q.const("t")
    q.add(seen(t))
    for x in (u, due + lim):
        q.add(And(before(x), Implies(x < t, Not(seen(x)))))
    good = And(
        t >= due, Or(match(t), And(limited, t == due + lim)), Implies(And(due <= u, u < t), Not(match(u))), Implies(limited, t <= due + lim),
        Implies(limited, And(Implies(at_limit(t), t == due + lim), Implies(t == due + lim, at_limit(t)))),  # TO
        c >= t + 2, Or(c == sigma, c - 4 < t + 2), 2 <= c - t, c - t <= Max(sigma - due, 5),
    )  # fmt: skip
    yield "lemma2_exact", q, good
    # It does not miss the end: in the first slot from t* + 2 on, t* is seen.
    q, sigma, due, c, flag, match, limited, lim, hit, ahead, seen, before, at_limit = base()
    t = q.const("t")
    q.add(And(hit(t), t >= due, c >= t + 2, Or(c == sigma, c - 4 < t + 2)))
    yield "lemma2_ends", q, seen(t)


def rule_of_thumb():
    """The table of section 7.4: the smallest a that meets "must hold" after n ordinary instructions."""
    rows = {"set_set": (-2, -2, 4, 0), "wait_set": (5, -2, 4, 7), "set_wait": (-2, 13, 4, -15), "wait_wait": (5, 13, 4, -8)}
    for name, (h, latest, _, plus) in rows.items():
        q = Query()
        n, a = q.const("n", 0), q.const("a", 0)
        holds, least = h + 4 * n + 4 - a <= latest, Max(0, 4 * (n + 1) + plus)
        yield f"thumb_{name}", q, And(Implies(holds, a >= least), Implies(a >= least, holds))
        if name in ("set_wait", "wait_wait"):
            q = Query()
            n = q.const("n", 0)
            edge = 2 if name == "set_wait" else 1
            zero = Max(0, 4 * (n + 1) + plus) == 0
            yield f"thumb_{name}_zero", q, And(Implies(zero, n <= edge), Implies(n <= edge, zero))


def bit_level():
    """Real 16-bit logic, for all values. `bits_and` is the only thing that the step proof takes from here; the others prove the rows for ranges a
    second time, without the integer arithmetic of the step proof."""
    head = "(set-logic QF_BV)\n(declare-const r (_ BitVec 16))(declare-const lo (_ BitVec 16))(declare-const hi (_ BitVec 16))\n" \
           "(declare-const i (_ BitVec 8))(declare-const y (_ BitVec 16))\n(assert (bvule lo r))(assert (bvule r hi))\n"  # fmt: skip
    wide = lambda x: f"((_ zero_extend 2) {x})"  # noqa: E731

    def inside(value, low, high):
        return head + f"(assert (not (and (bvule {low} {value}) (bvule {value} {high}))))\n(check-sat)\n"

    zi = "((_ zero_extend 8) i)"
    logic = "bvor" if bug("bv_and_is_or") else "bvand"
    yield "bits_and", head + f"(assert (not (and (bvule ({logic} r y) r) (bvule ({logic} r y) y))))\n(check-sat)\n"
    yield "bits_andi", inside(f"(bvand r {zi})", "#x0000", f"(ite (bvule {zi} hi) {zi} hi)")
    same = "true" if bug("bv_ldih_keeps_low") else "(= ((_ extract 15 8) lo) ((_ extract 15 8) hi))"
    a, z = f"(concat i (ite {same} ((_ extract 7 0) lo) #x00))", f"(concat i (ite {same} ((_ extract 7 0) hi) #xff))"
    yield "bits_ldih", inside("(concat i ((_ extract 7 0) r))", a, z)
    yield "bits_shr", inside("(bvlshr r #x0001)", "(bvlshr lo #x0001)", "(bvlshr hi #x0001)")
    si = "((_ sign_extend 10) i)"
    a, z = f"(bvadd {wide('lo')} {si})", f"(bvadd {wide('hi')} {si})"
    fits = "true" if bug("bv_addi_no_overflow") else f"(and (bvsge {a} (_ bv0 18)) (bvsle {z} (_ bv65535 18)))"
    cut = lambda x: f"((_ extract 15 0) {x})"  # noqa: E731
    yield "bits_addi", inside("(bvadd r ((_ sign_extend 8) i))", f"(ite {fits} {cut(a)} #x0000)", f"(ite {fits} {cut(z)} #xffff)")
    # The countdown of SET and OUT in 16-bit logic: x = D' - c. While x > 5 (signed) the next slot has x - 4, still at least 2 and smaller.
    yield "bits_countdown", ("(set-logic QF_BV)\n(declare-const x (_ BitVec 16))\n(define-fun next () (_ BitVec 16) (bvsub x #x0004))\n(assert (bvsgt x #x0005))\n"
                             "(assert (not (and (bvsge next #x0002) (bvslt next x))))\n(check-sat)\n")  # fmt: skip


def queries():
    """(name, solver, text, expected). Every integer query goes to two solvers, and its premises alone must be satisfiable."""
    for source in (lemma1(), lemma2(), rule_of_thumb()):
        for name, q, good in source:
            for solver in ("z3", "cvc5"):
                yield f"{name}_{solver}", solver, q.text(Not(good)), "unsat"
            yield f"{name}_sat", "z3", q.text(good), "sat"
    for name, text in bit_level():
        for solver in ("bitwuzla", "z3"):
            yield f"{name}_{solver}", solver, text, "unsat"


def exhaustive() -> list[str]:
    """Facts about one 16-bit number, looked at for all 65,536 values: integer formulas of rules.py mean the bit operations."""
    wrong = []
    for x in range(65536):
        signed = x - 65536 if x >> 15 else x
        facts = {
            "d(D', c) is the difference read as a signed number": d16(x, 0) == signed,
            "half": x // 2 == x >> 1, "SWAP": 256 * (x % 256) + x // 256 == (x & 255) << 8 | x >> 8, "low byte": x % 256 == x & 255,
            "high byte": x // 256 == x >> 8, "SHL": (2 * x) % 65536 == x << 1 & 0xFFFF,
        }  # fmt: skip
        wrong += [f"{name}: {x}" for name, ok in facts.items() if not ok]
    return wrong
