"""The attacks of the independent review: `.venv/bin/python formal/method/review.py`, about 3 minutes. Exit code 0 only if every part gives
what it must. Results: .factory/method/review.json.

Nothing here is needed for the proof. The wrong rules and wrong chips are put over the functions of rules.py from outside, so they are not in its BUG list."""
from __future__ import annotations

import collections
import copy
import hashlib
import json
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import checker
import corpus
import replay
import rules
import rust_side
import solve
import step_proof
from rules import And, Bounds, Implies, Ite, Max, Min, Not, Or, State
from solve import OUT, ROOT

sys.path += [str(ROOT), str(ROOT / "test/timing")]
import w4_rules  # noqa: E402  (the second assembler of the project's tests, written from the text of the spec)
from model.inputs import Action  # noqa: E402
from w4_random import program as w4_program  # noqa: E402

RESULTS, FAILED, BEGIN = {}, [], time.time()
TRUE = {n: getattr(rules, n) for n in ("transfer", "execute", "must_hold", "fixed_successors", "entry_ok", "edge", "result", "back_inside")}


def report(part, ok, text, **details):
    RESULTS[part] = {"ok": ok, "text": text, **details}
    (OUT / "review.json").write_text(json.dumps(RESULTS, indent=1))
    if not ok:
        FAILED.append(part)
    print(f"[{time.time() - BEGIN:5.0f} s] {'ok  ' if ok else 'FAIL'} {part}: {text}", flush=True)


# --- wrong rules of the analysis --------------------------------------------------------------------


def change(b: Bounds, **new) -> Bounds:
    return Bounds(**{**b.__dict__, **new})


def put(old, k0, value):
    return lambda k: Ite(k == k0, value, old(k))


def new_range(kinds, make):
    """`make(f, before)` gives another (low, high) for the written register."""
    def transfer(kind, f, pc, b, pair=None):
        out = TRUE["transfer"](kind, f, pc, b, pair)
        if kind not in kinds or pair is not None:
            return out
        d = f.get("d", f.get("r"))
        low, high = make(f, b, d)
        return change(out, low=put(out.low, d, low), high=put(out.high, d, high))
    return {"transfer": transfer}


def new_lag(kinds, make):
    def transfer(kind, f, pc, b, pair=None):
        out = TRUE["transfer"](kind, f, pc, b, pair)
        return make(f, b, out) if kind in kinds else out
    return {"transfer": transfer}


def strict_ldw(out, ann, k, x, *, reached, second, own_pair):
    good = TRUE["edge"](out, ann, k, x, reached=reached, second=second, own_pair=own_pair)
    return And(good, rules.range_inside(out, ann, k))


def no_wrap_after_255(kind, f, pc):
    return [(c, a if a is f.get("a") else pc + 1) for c, a in TRUE["fixed_successors"](kind, f, pc)]


WRONG_RULES = {
    "JAL leaves the old range": new_range(["JAL"], lambda f, b, d: (b.low(d), b.high(d))),
    "DJNZ: [lo - 1, hi - 1], 0 forgotten": new_range(["DJNZ"], lambda f, b, d: (b.low(d) - 1, b.high(d) - 1)),
    "SHL: twice the range, no overflow": new_range(["SHL"], lambda f, b, d: (2 * b.low(f["s"]), 2 * b.high(f["s"]))),
    "SHR: half of rd, not of rs": new_range(["SHR"], lambda f, b, d: (b.low(d) // 2, b.high(d) // 2)),
    "ADD: sum of the ranges, no overflow": new_range(["ADD"], lambda f, b, d: (b.low(d) + b.low(f["s"]), b.high(d) + b.high(f["s"]))),
    "SUB: difference of the ranges, no borrow": new_range(["SUB"], lambda f, b, d: (b.low(d) - b.high(f["s"]), b.high(d) - b.low(f["s"]))),
    "AND: at least the smaller low end": new_range(["AND"], lambda f, b, d: (Min(b.low(d), b.low(f["s"])), Min(b.high(d), b.high(f["s"])))),
    "OR: at most the greater high end": new_range(["OR"], lambda f, b, d: (0, Max(b.high(d), b.high(f["s"])))),
    "ANDI: below i, not at most i": new_range(["ANDI"], lambda f, b, d: (0, Min(Ite(f["i"] == 0, 0, f["i"] - 1), b.high(d)))),
    "ADDI: clamps at 65,535": new_range(["ADDI"], lambda f, b, d: (
        lambda i: (Max(0, b.low(d) + i), Min(65535, b.high(d) + i)))(Ite(f["i"] >= 128, f["i"] - 256, f["i"]))),
    "LDIH: compares only the low bytes": new_range(["LDIH"], lambda f, b, d:
        (lambda same: (256 * f["i"] + Ite(same, b.low(d) % 256, 0), 256 * f["i"] + Ite(same, b.high(d) % 256, 255)))(b.low(d) % 256 <= b.high(d) % 256)),
    "GET: a word is below 32,768": new_range(["GET"], lambda f, b, d: (0, 32767)),
    "WAIT: H uses the high end of the step": new_lag(["WAIT"], lambda f, b, o: change(o, late=Max(b.late + 4 - Ite(f["s"] == 0, 0, b.high(f["s"] + 4)), 5))),
    "WAIT with a limit: H at most 5": new_lag(["WAIT"], lambda f, b, o: change(o, late=Ite(f["t"] == 0, o.late, 5))),
    "PUT OSR loses the lag, PUT D keeps it": new_lag(["PUT"], lambda f, b, o: change(o, late_inf=Or(b.late_inf, f["p"] == 1), early_inf=Or(b.early_inf, f["p"] == 1))),
    "NOW: H one slot too small for n >= 4": new_lag(["NOW"], lambda f, b, o: change(o, late=Ite(f["n"] >= 4, o.late - 1, o.late))),
    "PUSH costs no slot": new_lag(["PUSH"], lambda f, b, o: change(o, late=b.late)),
    "ADV: L forgets the slot": new_lag(["ADV"], lambda f, b, o: change(o, early=o.early + 4)),
    "SET: L bound 3 cycles too weak": {"must_hold": lambda kind, f, b: TRUE["must_hold"](kind, f, change(b, early=b.early + 3) if kind == "SET" else b)},
    "WAIT: no upper bound needed with a limit": {"must_hold":
        lambda kind, f, b: Or(TRUE["must_hold"](kind, f, b), f["t"] != 0) if kind == "WAIT" else TRUE["must_hold"](kind, f, b)},
    "after 255 comes 256": {"fixed_successors": no_wrap_after_255},
    "JMP: always taken if the condition code is odd": {"fixed_successors":
        lambda kind, f, pc: [(True, f["a"]), (f["c"] % 2 == 0, (pc + 1) % 256)] if kind == "JMP" else TRUE["fixed_successors"](kind, f, pc)},
    "entry: registers are known return addresses": {"entry_ok": lambda ann, k: And(ann.late_inf, ann.early_inf, ann.low(k) <= 0, 0 <= ann.high(k))},
    "entry: every register is 1 or more": {"entry_ok": lambda ann, k: And(ann.late_inf, ann.early_inf, ann.low(k) <= 1, 0 <= ann.high(k), Not(ann.known(k)))},
}  # fmt: skip


# --- wrong chips: the same rules, another machine ---------------------------------------------------


def machine(kinds, make):
    def execute(kind, f, s, free):
        step = TRUE["execute"](kind, f, s, free)
        return make(kind, f, s, free, step) if kind in kinds else step
    return {"execute": execute}


def after(step, **new):
    out = copy.copy(step)
    out.after = State(**{**step.after.__dict__, **new})
    return out


def allowed(step, x):
    out = copy.copy(step)
    out.allowed = x
    return out


def wrong_wait(slack):
    def make(kind, f, s, free, step):
        sigma = s.eps + 4
        return allowed(step, And(free.tstar >= s.due + Ite(f["s"] == 0, 0, s.r(f["s"] + 4)),
            rules.first_slot(sigma, free.eps, lambda c: c >= free.tstar + slack, [free.eps - 4])))
    return make


WRONG_CHIPS = {
    "SET ends when d(D', c) <= 6": machine(["SET"],
        lambda kind, f, s, free, step: allowed(step, (lambda new, sigma: And((free.eps - sigma) % 4 == 0, free.eps >= sigma, rules.d16(new, free.eps) <= 6,
            Or(free.eps == sigma, rules.d16(new, free.eps - 4) > 6)))((s.d + Ite(f["s"] == 0, 0, s.r(f["s"] + 4))) % 65536, s.eps + 4))),
    "WAIT ends from t* + 3 on": machine(["WAIT"], wrong_wait(3)),
    "WAIT ends from t* + 1 on": machine(["WAIT"], wrong_wait(1)),
    "a taken DJNZ costs two slots": machine(["DJNZ"], lambda kind, f, s, free, step: after(step, eps=Ite(step.after.r(f["r"]) == 0, s.eps + 4, s.eps + 8))),
    "LD costs two slots": machine(["LD"], lambda kind, f, s, free, step: after(step, eps=s.eps + 8)),
    "DJNZ jumps at 0": machine(["DJNZ"], lambda kind, f, s, free, step: after(step, pc=Ite(step.after.r(f["r"]) == 0, f["a"], (s.pc + 2) % 256))),
    "JAL stores its own address": machine(["JAL"], lambda kind, f, s, free, step: after(step, r=lambda k: Ite(k == f["r"], s.pc, s.r(k)))),
    "ADV adds only 11 bits": machine(["ADV"], lambda kind, f, s, free, step: after(step, d=(s.d + f["n"] % 2048) % 65536)),
    "CMPI writes its register": machine(["CMPI"], lambda kind, f, s, free, step: after(step, r=lambda k: Ite(k == f["d"], f["i"], s.r(k)))),
    "SHL also changes the register beside rd": machine(["SHL"], lambda kind, f, s, free, step: after(step, r=lambda k: Ite(k == f["d"] - f["d"] % 2 + (1 - f["d"] % 2), 0, step.after.r(k)))),
    "NOW takes T one cycle later": machine(["NOW"], lambda kind, f, s, free, step: after(step, d=(step.after.d + 1) % 65536)),
    "OUT leaves D when it has a step": machine(["OUT"], lambda kind, f, s, free, step: after(step, d=s.d)),
}  # fmt: skip


def with_patch(patch, action):
    for name, new in patch.items():
        setattr(rules, name, new)
    try:
        return action()
    finally:
        for name, old in TRUE.items():
            setattr(rules, name, old)


def wrong_ones(title, table):
    caught, jobs = {}, []
    for n, (name, patch) in enumerate(table.items()):
        queries = with_patch(patch, lambda: [q for q in step_proof.queries() if q[0].endswith("_z3")])
        jobs += [(name, (f"review_{title.replace(' ', '_')}_{n}_{q[0]}", *q[1:3])) for q in queries]
    for (name, job), answer in zip(jobs, solve.run([j for _, j in jobs])):
        caught.setdefault(name, [])
        if answer == "sat":
            caught[name].append(job[0].split("_step_")[1])
        elif answer != "unsat":
            caught[name].append(f"{job[0]}: {answer}")
    missed = [n for n, by in caught.items() if not by or any(":" in x for x in by)]
    report(title, not missed, f"{len(caught)} tried, {len(caught) - len(missed)} make a query fail", missed=missed, caught=caught)


# --- vacuity: the premises of each step together with a state that really matters -------------------


def corners():
    """Each of these must be possible under the premises, otherwise the proof says nothing about it."""
    def var(name):
        return step_proof.Term(name)

    def boolean(name):
        return step_proof.Term(name, "Bool")

    eps, eps2, d, due, k, pc = (var(n) for n in ("eps", "eps2", "d", "due", "k", "pc"))
    far = 7 * 65536 + 11
    h_inf, l_inf, h, l = (step_proof.Term(f"({n} pc)", s) for n, s in (("h_inf", "Bool"), ("l_inf", "Bool"), ("h", "Int"), ("l", "Int")))
    finite = And(Not(h_inf), Not(l_inf))
    reg = lambda x: var(f"(r {x})")  # noqa: E731
    step = "(+ f_s 4)"
    timed = [("wrap of D", And(finite, d == 65530, eps > far, var("f_s") == 1, reg(step) == 40)), ("time beyond 2^32", And(finite, eps > 2**32)),
             ("no step", And(finite, var("f_s") == 0)), ("tight H", And(finite, eps - due == h, h > l)), ("tight L", And(finite, eps - due == l, h > l))]  # fmt: skip
    for kind in ("SET", "OUT"):
        yield from ((kind, n, x) for n, x in timed)
        yield kind, "starts 30,000 cycles early", And(finite, var("f_s") == 2, reg(step) == 30000, eps2 > eps + 29000)
        yield kind, "starts in the last good slot", And(finite, var("f_s") == 0, eps + 4 == due - 2, h == -6)
    yield from (("WAIT", n, x) for n, x in timed)
    yield "WAIT", "waits longer than the counter", And(finite, eps2 > eps + 200000, var("f_t") == 0)
    yield "WAIT", "limit 65,535 reached", And(finite, var("f_t") == 3, var("f_s") == 0, reg("f_t") == 65535, var("tstar") == due + 65535)
    yield "WAIT", "starts 13 late", And(finite, var("f_s") == 0, eps + 4 == due + 13, eps2 == eps + 4)
    yield "ADDI", "overflow", And(k == var("f_d"), reg("f_d") == 65535, var("f_i") == 1)
    yield "ADDI", "below zero", And(k == var("f_d"), reg("f_d") == 3, var("f_i") == 200)
    yield "ADDI", "a real range", And(k == var("f_d"), var("(low pc f_d)") == 5, var("(high pc f_d)") == 9, var("f_i") == 255)
    yield "LDIH", "one high byte", And(k == var("f_d"), var("(low pc f_d)") == 517, var("(high pc f_d)") == 530)
    yield "LDIH", "two high bytes", And(k == var("f_d"), var("(low pc f_d)") == 250, var("(high pc f_d)") == 260)
    yield "DJNZ", "ends", And(reg("f_r") == 1, var("f_a") != pc + 1)
    yield "DJNZ", "goes on from 0", And(reg("f_r") == 0)
    yield "JMP", "not taken", And(var("f_c") == 9, Not(boolean("taken")), var("f_a") != pc + 1)
    yield "JMP", "taken", And(var("f_c") == 9, boolean("taken"), var("f_a") != pc + 1)
    yield "JR", "returns", And(reg("f_s") == 77, pc == 3)
    yield "JAL", "at address 255", And(pc == 255, k == var("f_r"), var("f_a") == 9, boolean("(known 9 f_r)"))
    yield "MOV", "of a return address", And(k == var("f_d"), var("f_d") != var("f_s"), boolean("(known pc f_s)"))
    yield "GET", "D", And(var("f_p") == 0, k == var("f_d"), d == 60000)
    yield "PUT", "D", And(var("f_p") == 0, finite)
    yield "PUT", "OSR", And(var("f_p") == 1, finite)
    yield "MOV", "at address 255", And(pc == 255, finite)
    yield "LDW1", "patched", And(k == var("f_d"), var("ldw_value") == 700, var("ldw_assembled") == 50)
    yield "LDW2", "patched", And(k == var("f_d"), var("ldw_value") == 700, var("ldw_assembled") == 50)
    yield "LDW2", "other register", And(k != var("f_d"), finite)


def vacuity():
    built = {c: step_proof.build(c) for c in step_proof.CASES}
    jobs = [(f"review_corner_{i}", "z3", built[case][0].text(And(built[case][1], x))) for i, (case, _, x) in enumerate(corners())]
    names = [f"{case}: {name}" for case, name, _ in corners()]
    wrong = [f"{n}: {a}" for n, a in zip(names, solve.run(jobs)) if a != "sat"]
    report("premises can be met in the corners", not wrong, f"{len(jobs)} corner cases, {len(wrong)} impossible", wrong=wrong, cases=names)


def sentence_of_7_3():
    """"Every register is in its range", also between the two words of an LDW: false, and true if the host changed nothing."""
    q, _ = with_patch({"edge": strict_ldw}, lambda: step_proof.build("LDW1"))
    k, i = step_proof.Term("k"), step_proof.Term("f_i")
    q.add(k == step_proof.Term("f_d"))
    inside = And(step_proof.Term("(low (+ pc 1) k)") <= i, i <= step_proof.Term("(high (+ pc 1) k)"))
    same = step_proof.Term("ldw_value") == step_proof.Term("ldw_assembled")
    answers = solve.run([("review_7_3_patched", "z3", q.text(Not(inside))), ("review_7_3_not_patched", "z3", q.text(And(same, Not(inside))))])
    report("the sentence of section 7.3", answers == ["sat", "unsat"], f"a counterexample with a patched LDW: {answers[0]}, without a patch: {answers[1]}")


# --- wrong assemblers that the author did not try ---------------------------------------------------

MUTANTS = {
    "jal_keeps_range": ("            _ => return state,\n        };\n        state.ranges[register] = range;",
        "            _ => return state,\n        };\n        if !matches!(self, Op::Jal(..)) { state.ranges[register] = range; }"),
    "swap_no_write": ('"CRC" | "SWAP" | "GET"', '"CRC" | "GET"'),
    "shl_as_shr": ('"SHR" => Op::Shr', '"SHR" | "SHL" if word != 0 => Op::Shr'),
    "shr_of_rd": ("Op::Shr(d, s) => (d, (input.ranges[s].0 >> 1, input.ranges[s].1 >> 1))",
        "Op::Shr(d, s) => (d, { let s = if s < 8 { d } else { s }; (input.ranges[s].0 >> 1, input.ranges[s].1 >> 1) })"),
    "andi_bits_of_the_high_end": ("(0, i.min(input.ranges[d].1))", "(0, i & input.ranges[d].1)"),
    "mov_keeps_return_addresses": ("        state.ranges[register] = range;\n        state.returns",
        "        state.ranges[register] = range;\n        if matches!(self, Op::Mov(..)) { return state; }\n        state.returns"),
    "jump_into_ldw_allowed": ("matches!(self.ops[to], Some(Op::Load(..))) && to != address + 1", "matches!(self.ops[to], Some(Op::Load(..))) && to == 999"),
    "jr_unknown_allowed": ("matches!(op, Op::Jr(register) if input.returns[register].is_none())", "matches!(op, Op::Jr(register) if register == 99)"),
    "leaving_the_file_allowed": ("if self.ops[to].is_none() {\n                    found", "if self.ops[to].is_none() && to == 999 {\n                    found"),
    "entry_lag_0": ("State { high: None, low: None, ranges: [(0, 0); 8]", "State { high: Some(0), low: Some(0), ranges: [(0, 0); 8]"),
    "early_bound_forgotten": ("low.is_none_or(|l| l < EARLIEST)", "low.is_some_and(|l| l < -900_000)"),
    "step_register_beside": ("self.ranges[STEP_REGISTERS - 1 + step]", "self.ranges[STEP_REGISTERS - 1 + step % 3]"),
    "widening_keeps_low_end": ("*range = UNKNOWN;", "*range = (range.0, UNKNOWN.1 / 2);"),
}  # fmt: skip

BY_HAND = """
.thread 0
LDW r0, 300
NOW 8
SET +A
JMP hop
LDW A, 20 in 10..40
HALT
hop: LDW B, 50
SET +B
HALT
|.thread 0
JMP x
LDW A, 20
x: HALT
|.thread 0
NOW 4095
LDI A, 255
LDIH A, 255
SET
SET +A
HALT
|.thread 0
.equ N 40
LDI r1, 7
NOW 60
JAL r1, sub
HALT
sub: LDI A, 200
MOV A, r1
SET +A
JR r1
|.thread 0
JAL A, sub
HALT
sub: NOW 8
SET +A
JR A
|.thread 0
LDI r1, 3
JAL r2, sub
HALT
sub: MOV r2, r1
JR r2
|.thread 0
LDI A, 200
SWAP A, A
NOW 30
SET
SET +A
HALT
|.thread 0
LDI r1, 200
LDI A, 1
SHR A, r1
NOW 30
SET
SET +A
HALT
|.thread 0
LDI r1, 200
SHR B, A
LDI A, 100
SHL A, A
NOW 30
SET
SET +A
HALT
|.thread 0
SET
HALT
|.thread 0
NOP
JR r1
|.thread 0
NOW 8
SET
NOP
|.thread 0
LDI A, 20
NOW 30
SET
SET +B
HALT
|.thread 0
.word 0x8002
.word 0x4a05
.word 0x4b00
HALT
|.thread 0
LDI A, 14
ANDI A, 9
LDIH A, 0
NOW 30
SET
SET +A
HALT
"""


def crossing():
    """Programs that go from address 255 to 0, and return addresses at the end of the memory."""
    yield "\n".join([".thread 0", "JMP go", "back: NOW 20", "SET +A", "HALT", *["NOP"] * 249, "go: NOW 8", "SET", "NOP"]) + "\n"  # 256 words
    yield "\n".join([".thread 1", "JMP go", "sub: LDI A, 30", "JR r1", *["NOP"] * 250, "go: NOW 8", "SET", "JAL r1, sub"]) + "\n"  # returns to 0
    yield "\n".join([".org 250", ".thread 2", "NOW 8", "a: SET", "LDI A, 40", "SET +A", "SET +A", "JMP a"]) + "\n"


def all_sources():
    rng = random.Random(987654321)  # another seed than run_all.py
    tests = corpus.sources()
    programs = [p.read_text() for p in sorted((ROOT / "programs").glob("*.asm"))]
    return [x.strip("\n") + "\n" for x in BY_HAND.split("|")] + list(crossing()) + programs + tests + ["\n".join(w4_program(rng)) + "\n" for _ in range(4000)]


def source_differences(text, found):
    """Words, entries and LDW ranges that the assembler handed to the analysis against a second reading of the source, or None if that reader
    does not know the syntax."""
    try:
        parsed = w4_rules.assemble(text.split("\n"))
    except Exception:  # noqa: BLE001  only a part of the language
        return None
    loads = sorted([a, *v[:4]] for a, v in parsed.loads.items())
    return [n for n, a, b in (("words", parsed.words, found["words"]), ("base", parsed.base, found["base"]), ("loads", loads, sorted(found["loads"])),
                              ("entries", [list(e) for e in parsed.entries], [[e["thread"], e["entry"]] for e in found["entries"]])) if a != b]  # fmt: skip


def assemblers(sources):
    rust_side.MUTANTS.update(MUTANTS)
    built = {name: rust_side.build(name) for name in MUTANTS}
    true = rust_side.build()
    good = rust_side.dump(true, sources)
    counts, slipped = {}, {}
    for name, program in built.items():
        found = [(t, x, g) for t, x, g in zip(sources, rust_side.dump(program, sources), good) if x and x["entries"]]
        bad = [any(checker.check(*a) for a in checker.from_dump(x)) for _, x, _ in found]
        counts[name] = f"{sum(bad)} of {len(found)}"
        slipped[name] = [t for (t, _, g), b in zip(found, bad) if not b and not g]
    missed = [n for n, c in counts.items() if c.startswith("0 ")]
    report("wrong assemblers of the review", not missed and not any(slipped.values()),
           f"{len(counts)} tried, {len(counts) - len(missed)} make annotations that the checker refuses. Refused by the true one, "
           f"accepted by a wrong one and passed by the checker: {sum(map(len, slipped.values()))}",
           missed=missed, refused=counts, slipped={k: v[:2] for k, v in slipped.items() if v})  # fmt: skip
    return true, good


def second_reading(sources, good):
    read, unknown, wrong, narrow, seen = 0, 0, [], 0, 0
    for text, x in zip(sources, good):
        if not x or not x["entries"]:
            continue
        differences = source_differences(text, x)
        if differences is None:
            unknown += 1
            continue
        read += 1
        if differences:
            wrong.append([differences, text])
        ranged = [l for l in x["loads"] if l[3] < l[4]]
        if ranged:  # a parser that hands on only the value: the checker cannot see it, this comparison must
            narrow += 1
            seen += bool(source_differences(text, {**x, "loads": [[a, d, v, v, v] for a, d, v, *_ in x["loads"]]}))
    report("second reading of the sources", not wrong and read > 500 and narrow > 20 and seen == narrow,
           f"{read} accepted sources have the same words, entries and LDW ranges in the second reader, {len(wrong)} differ, {unknown} are not in its language; {seen} of {narrow} dropped LDW ranges are seen", wrong=wrong[:3])


def shipped_assembler(sources, good):
    """The unchanged assembler, built from tools/asm: the same verdict and words as the copy with the printer, and the lags in its certificate
    are those of the checked annotation."""
    program, wrong, events, accepted = rust_side.cargo(ROOT, OUT / "rust/unchanged"), [], 0, 0
    with tempfile.TemporaryDirectory(dir=OUT) as folder:
        folder = Path(folder)
        for text, x in zip(sources, good):
            for old in ("a.hex", "a.json"):
                (folder / old).unlink(missing_ok=True)
            (folder / "a.asm").write_text(text)
            done = subprocess.run([str(program), "build", str(folder / "a.asm"), "-o", str(folder / "a.hex"), "--cert", str(folder / "a.json")], capture_output=True)
            if (done.returncode == 0) != bool(x):
                wrong.append(["verdict", text])
            if done.returncode or not x:
                continue
            accepted += 1
            if [int(w, 16) for w in (folder / "a.hex").read_text().split()] != x["words"]:
                wrong.append(["words", text])
            certificate = json.loads((folder / "a.json").read_text())
            for thread, (words, entry, _, states) in zip(certificate["threads"], checker.from_dump(x), strict=True):
                lags = {}
                for a, s in states.items():
                    kind, f = rules.decode(words[a])
                    if kind in ("SET", "OUT", "WAIT"):
                        lags[a] = (kind, s[0] + 4 - (s[2][f["s"] + 4][0] if f["s"] else 0))
                events += len(lags)
                if thread["entry"] != entry or {e["address"]: (e["instruction"], e["start_lag_max"]) for e in thread["events"]} != lags:
                    wrong.append(["certificate", text])
    report("unchanged assembler", not wrong and accepted > 300,
           f"{len(sources)} sources, {accepted} accepted: same verdict and words as the copy, "
           f"and start_lag_max of {events} events is that of the checked annotation; {len(wrong)} differences",
           wrong=wrong[:3])  # fmt: skip


def forged():
    """Annotations and lists that must be refused, made by hand."""
    unknown, zero = [[0, 65535]] * 8, [[0, 0]] * 8
    none = [None] * 8
    nop, halt, jr = 0x6000, 0x7D00, 0x7C20
    ldw = {0: 0x4205, 1: 0x4300, 2: halt}
    start = [None, None, zero, none]
    r1 = lambda lo, hi: [[0, 0], [lo, hi], *[[0, 0]] * 6]  # noqa: E731
    between, end = [None, None, r1(5, 5), none], lambda lo, hi: [None, None, r1(lo, hi), none]  # noqa: E731
    good = {0: start, 1: between, 2: end(5, 6)}
    cases = {
        "the good one": (ldw, 0, [[0, 1, 5, 5, 6]], good, False),
        "one LDW twice, the wide range first": (ldw, 0, [[0, 1, 5, 5, 6], [0, 1, 5, 5, 5]], {**good, 2: end(5, 5)}, True),
        "range after the LDW too small": (ldw, 0, [[0, 1, 5, 5, 6]], {**good, 2: end(5, 5)}, True),
        "LDW of another register": (ldw, 0, [[0, 2, 5, 5, 6]], good, True),
        "value outside its range": (ldw, 0, [[0, 1, 5, 6, 7]], good, True),
        "entry in the middle of an LDW": (ldw, 1, [[0, 1, 5, 5, 6]], {1: start, 2: end(0, 6)}, True),
        "no address at all": (ldw, 0, [], {}, True),
        "JR with an empty set at the entry": ({0: jr}, 0, [], {0: [None, None, zero, [None, 0, *[None] * 6]]}, True),
        "JR with an unknown register": ({0: jr}, 0, [], {0: start}, True),
        "walks out of the file": ({0: nop}, 0, [], {0: start}, True),
        "walks from 255 to 0, where no annotation is": ({255: nop, 0: halt}, 255, [], {255: start}, True),
        "walks from 255 to 0": ({255: nop, 0: halt}, 255, [], {255: start, 0: start}, False),
        "empty range": ({0: nop, 1: halt}, 0, [], {0: start, 1: [None, None, [[1, 0]] * 8, none]}, True),
        "SET with -infinity": ({0: 0x0000, 1: halt}, 0, [], {0: start, 1: [-2, -5, zero, none]}, True),
        "annotated address without a word": ({0: halt}, 0, [], {0: start, 9: [None, None, unknown, none]}, True),
    }
    wrong = [name for name, (*arguments, refuse) in cases.items() if bool(checker.check(*arguments)) != refuse]
    report("forged inputs of the checker", not wrong, f"{len(cases)} cases, {len(wrong)} with the wrong verdict", wrong=wrong)


# --- the model where run_all.py does not go: long waits, big limits, address 255 -----------------------


def long_runs():
    count, wrong, longest, first = {}, [], 0, 248
    for t, limit in enumerate((65535, 65534, 32768, 32767, 300, 0)):
        lines = [f"LDW r4, {limit}", "LDW A, 32000", "CFG IN0, ui1", "NOW 0", "WAIT L0=0, to=r4", "ADV 9", "WAIT L0=1, edge, to=r4",
            "ADV 40", "SET +A", "SET +A", "SET +A", "NOW 1", "WAIT L0=0", "SET +A", "HALT"]
        memory = {(first + i) % 256: w for i, w in enumerate(w4_rules.assemble(lines).words)}  # it goes from 255 to 0
        # The input is 1 for ever, except for a pulse after more than one turn of the 16-bit counter.
        pins = {0: (0xFF, 0xFF), 150_000: (0, 0), 150_003: (0xFF, 0xFF), 330_000: (0, 0)}
        records = replay.Chip([memory.get(a, 0xFFFF) for a in range(256)], pins,
            [Action(1, "entry", (t % 4, first), "e"), Action(3, "run", (1 << t % 4,), "r")]).simulate(340_000)
        wrong += replay.follow(records, memory, {t % 4: first}, None, {}, count)
        longest = max(longest, *(int(r.split()[2]) - int(r.split()[1]) for r in records if r[0] == "I"))
    report("model: waits longer than the counter, past address 255", not wrong and longest > 65536,
           f"6 runs of 340,000 cycles, longest instruction {longest} cycles, {count.get('WAIT')} WAIT, {len(wrong)} differences",
           wrong=wrong[:4], count=count)  # fmt: skip


def pins():
    """rules.execute says in which cycle a pin changes; run_all.py never compares that with the model. Here each toggle is looked up."""
    compared, wrong = 0, []
    rng = random.Random(3)
    for a in (4, 5, 6, 7, 8, 9, 10, 11, 12, 33, 1001, 32000):
        for n in range(1, 24):
            text = [".thread 0", "CFG OUT0, uo0", f"LDW A, {a}", f"NOW {n}", "SET L0=0", "e: SET L0=t, +A", "SET L0=t, +A", "SET L0=t, +A", "JMP e"]
            p = w4_rules.assemble(text)
            words = dict(enumerate(p.words))
            t = rng.randrange(4)
            begin = rng.choice([3, 4, 5, 6, 65536 - 100])
            end = begin + (400 if a < 1001 else 5 * a)
            host = [Action(1, "entry", (t, 0), "e"), Action(begin, "run", (1 << t,), "r")]
            records = replay.Chip([words.get(x, 0xFFFF) for x in range(256)], {}, host).simulate(end)
            changes = {int(r.split()[1]) for r in records if r[0] == "P"}
            state, regs = None, [0] * 8
            for r in records:
                if r[0] != "I":
                    continue
                _, sigma, eps, _, pc, w, reg, d, _ = r.split(" ")
                state = state or rules.start_state(0, int(sigma))
                kind, f = rules.decode(int(w, 16))
                step = rules.execute(kind, f, state, rules.Free(int(eps), int(eps) - 2, int(reg[3:], 16) if reg != "-" else 0, True))
                if reg != "-":
                    regs[int(reg[1])] = int(reg[3:], 16)
                if kind == "SET" and f["m"] and step.pin_cycle < end - 8:
                    compared += 1
                    if step.pin_cycle not in changes:
                        wrong.append(f"A={a} NOW {n}: {r}: no pin change in {step.pin_cycle}")
                state = State(step.after.pc, int(eps), int(d, 16), step.after.due, list(regs).__getitem__)
    report("model: cycle of the pin change", not wrong and compared > 1000,
           f"{compared} toggles, on time and late, {len(wrong)} not in the cycle that rules.py gives",
           wrong=wrong[:4])  # fmt: skip


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT / "tools/asm/src").iterdir()}
    wrong_ones("wrong rules of the review", WRONG_RULES)
    wrong_ones("wrong chips", WRONG_CHIPS)
    vacuity()
    sentence_of_7_3()
    forged()
    long_runs()
    pins()
    texts = all_sources()
    program, dumped = assemblers(texts)
    second_reading(texts, dumped)
    chosen = random.Random(1).sample(range(30, len(texts)), 1500)
    shipped_assembler([texts[i] for i in [*range(30), *chosen]], [dumped[i] for i in [*range(30), *chosen]])
    assert before == {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT / "tools/asm/src").iterdir()}
    print(f"{'FAILED: ' + ', '.join(FAILED) if FAILED else 'all parts gave what they must'} ({time.time() - BEGIN:.0f} s)")
    sys.exit(bool(FAILED))
