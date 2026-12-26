"""spec/isa.md written down once for the closure checker and for the proof. Written from the text of the specification, not from
tools/asm. Three parts:

  DECODE     section 3: word -> (kind, fields)
  SEMANTICS  sections 4 and 5: what one instruction of ONE thread does to time, D, registers and PC, as a relation between the
             state before and after. What comes from outside (levels, FIFOs, data memory, flags) is an arbitrary value.
  ANALYSIS   section 7.3: "must hold", the new bounds, the successors, and the closure conditions on an annotation

`BUG` names one planted bug, or None. Each `bug(...)` is a place where a control breaks the rule.
"""
from __future__ import annotations

import functools
from dataclasses import dataclass
from typing import Any, Callable

from terms import And, Implies, Ite, Max, Min, Not, Or, symbolic

BUG: str | None = None
BUGS_SEEN: set[str] = set()


def bug(name: str) -> bool:
    BUGS_SEEN.add(name)
    return BUG == name


WORD = 65536
HALF = 32768

# --- DECODE: the table of section 3, copied by hand -------------------------------------------------

ENCODING = {
    "SET": "0000 muss aabb ccdd", "OUT": "0001 kuss aabb ccdd", "WAIT": "0010 evss lltt t000", "CFG": "0011 rrrr iiii iiii",
    "LDI": "0100 ddd0 iiii iiii", "LDIH": "0100 ddd1 iiii iiii", "ADDI": "0101 ddd0 iiii iiii", "CMPI": "0101 ddd1 iiii iiii",
    "MOV": "0110 0000 ddds ss00", "ADD": "0110 0001 ddds ss00", "SUB": "0110 0010 ddds ss00", "AND": "0110 0011 ddds ss00",
    "OR": "0110 0100 ddds ss00", "XOR": "0110 0101 ddds ss00", "SHL": "0110 0110 ddds ss00", "SHR": "0110 0111 ddds ss00",
    "CRC": "0110 1000 ddds ss00", "SWAP": "0110 1001 ddds ss00", "CMP": "0110 1010 ddds ss00", "LTU": "0110 1011 ddds ss00",
    "GET": "0111 00dd d000 0ppp", "PUT": "0111 01ss s000 0ppp", "PULL": "0111 1000 0000 0000", "PUSH": "0111 1001 0000 0000",
    "BIT": "0111 1010 0000 0000", "IN": "0111 1011 ll00 0000", "JR": "0111 1100 sss0 0000", "HALT": "0111 1101 0000 0000",
    "JMP": "1000 cccc aaaa aaaa", "DJNZ": "1001 0rrr aaaa aaaa", "JAL": "1001 1rrr aaaa aaaa", "LD": "1010 0ddd ssso oooo",
    "ST": "1010 1ddd ssso oooo", "NOW": "1011 nnnn nnnn nnnn", "ADV": "1100 nnnn nnnn nnnn", "ANDI": "1101 ddd0 iiii iiii",
    "TSTI": "1101 ddd1 iiii iiii",
}  # fmt: skip
ILLEGAL_FROM = {"GET": ("p", 5), "PUT": ("p", 2), "CFG": ("r", 11)}  # section 5: selectors and registers without a name
WIDTH = {k: {c: e.replace(" ", "").count(c) for c in e if c.isalpha()} for k, e in ENCODING.items()}


def matches(word: int, encoding: str) -> bool:
    return all(c not in "01" or int(c) == word >> 15 - i & 1 for i, c in enumerate(encoding.replace(" ", "")))


@functools.cache
def decode(word: int) -> tuple[str, dict[str, int]]:
    rows = [k for k, e in ENCODING.items() if matches(word, e)]
    assert len(rows) <= 1, f"{word:04x} matches {rows}"
    if not rows:
        return "ILLEGAL", {}
    kind, fields = rows[0], {}
    for i, c in enumerate(ENCODING[kind].replace(" ", "")):
        if c.isalpha():
            fields[c] = fields.get(c, 0) * 2 + (word >> 15 - i & 1)
    if kind in ILLEGAL_FROM and fields[ILLEGAL_FROM[kind][0]] >= ILLEGAL_FROM[kind][1]:
        return "ILLEGAL", {}
    return kind, fields


# --- SEMANTICS --------------------------------------------------------------------------------------


@dataclass
class State:
    """One thread between two instructions. `eps` is the last slot of the instruction before (for the first one: 4 before its slot)."""

    pc: Any
    eps: Any  # a true cycle number, it never wraps
    d: Any  # the register D, 16 bits
    due: Any  # the true cycle that D means. The hardware has no such thing: it exists only for the proof
    r: Callable[[Any], Any]  # register number -> 16 bits


@dataclass
class Free:
    """What the instruction set leaves open in one step: found by the environment, or defined by a search."""

    eps: Any  # the last slot
    tstar: Any  # WAIT: the cycle that it finds
    value: Any  # a register value that comes from outside (GET except D, LD) or from bits (AND, OR, XOR, CRC)
    taken: Any  # JMP: whether the condition holds


@dataclass
class Step:
    allowed: Any  # whether section 4 and 5 allow this step
    after: State
    late: Any
    pin_cycle: Any  # SET, OUT: the cycle in which the pins change
    moved: Any  # how far the program means D to move, or None if this instruction sets it (WAIT, NOW, PUT D)


def d16(deadline, cycle):
    """d(D', c) of section 4.1."""
    return (deadline - cycle + HALF) % WORD - HALF


def first_slot(sigma, eps, holds, witnesses):
    """`eps` is the first slot from sigma on in which `holds` is true. "No slot before" is a statement about all of them:
    with numbers each one is looked at; in the proof it is used only for the slots `witnesses`, so less is assumed."""
    found = And((eps - sigma) % 4 == 0, eps >= sigma, holds(eps))
    if symbolic(sigma, eps):
        none = [Implies(And((c - sigma) % 4 == 0, c >= sigma, c < eps), Not(holds(c))) for c in witnesses]
        return And(found, *none)
    return found and not any(holds(c) for c in range(sigma, eps, 4))


def step_register(f):
    return f["s"] + 4


def execute(kind: str, f: dict, s: State, free: Free) -> Step:
    """One instruction. `kind` is a name of section 3."""
    sigma = s.eps + 4
    next_pc = (s.pc + 1) % 256
    eps, d, due, r, pc = sigma, s.d, s.due, s.r, next_pc
    allowed, late, pin_cycle, moved = True, False, None, 0

    if kind in ("SET", "OUT", "WAIT"):
        added = Ite(f["s"] == 0, 0, s.r(step_register(f)))
        new = (s.d + added) % WORD
        meant = sigma + d16(new, sigma)  # section 4.1: D' as a cycle
        eps = free.eps
        if kind == "WAIT":
            late = sigma - meant > 13
            start = Ite(late, sigma - 13, meant)
            limit = s.r(f["t"])
            # The levels are arbitrary, so any cycle can be the first that matches, up to the limit if there is one.
            allowed = And(free.tstar >= start, Or(f["t"] == 0, free.tstar <= start + limit),
                          first_slot(sigma, eps, lambda c: c >= free.tstar + 2, [eps - 4]))
            d, due, moved = free.tstar % WORD, free.tstar, None
        else:
            slot = meant - 5 + (sigma - meant + 5) % 4  # the slot among D' - 5 to D' - 2 in the proof of lemma 1
            allowed = first_slot(sigma, eps, lambda c: d16(new, c) <= 5, [slot, eps - 4])
            ahead = d16(new, eps)
            late = ahead < 2
            pin_cycle = Ite(late, eps + 2, eps + ahead)
            d, due, moved = new, meant, added
    elif kind == "NOW":
        d, due, moved = (sigma % WORD + f["n"]) % WORD, sigma + f["n"], None
    elif kind == "ADV":
        d, due, moved = (s.d + f["n"]) % WORD, s.due + f["n"], f["n"]
    elif kind == "PUT":
        # PUT D: any cycle that D can mean will do, because nothing is known about the lag afterwards.
        d, due = Ite(f["p"] == 0, s.r(f["s"]), s.d), Ite(f["p"] == 0, s.r(f["s"]), s.due)
        moved = None if not symbolic(f["p"]) and f["p"] == 0 else Ite(f["p"] == 0, s.r(f["s"]) - s.due, 0)
    elif kind == "JMP":
        go = Or(f["c"] == 0, free.taken)
        pc = Ite(go, f["a"], next_pc)
    elif kind == "JR":
        pc = s.r(f["s"]) % 256
    elif kind in ("HALT", "ILLEGAL"):
        allowed = False  # there is no next instruction

    written = f.get("d", f.get("r")) if kind in WRITES else None
    if written is not None:
        value, extra = result(kind, f, s, free, next_pc)
        allowed = And(allowed, extra)
        r = lambda k: Ite(k == written, value, s.r(k))  # noqa: E731
        if kind == "DJNZ":
            pc = Ite(value == 0, next_pc, f["a"])
        elif kind == "JAL":
            pc = f["a"]
    return Step(allowed, State(pc, eps, d, due, r), late, pin_cycle, moved)


WRITES = {"LDI", "LDIH", "ADDI", "ANDI", "MOV", "ADD", "SUB", "AND", "OR", "XOR", "SHL", "SHR", "CRC", "SWAP", "GET", "LD", "DJNZ", "JAL"}


def result(kind, f, s, free, next_pc):
    """Section 5: the new value of the register, and what is known about it if it is a free value."""
    rd = s.r(f["d"]) if "d" in f else None
    rs = s.r(f["s"]) if "s" in f and kind != "GET" else None
    value16 = And(free.value >= 0, free.value < WORD)
    if kind == "LDI":
        return f["i"], True
    if kind == "LDIH":
        return 256 * f["i"] + rd % 256, True
    if kind == "ADDI":
        return (rd + Ite(f["i"] >= 128, f["i"] - 256, f["i"])) % WORD, True
    if kind == "MOV":
        return rs, True
    if kind == "ADD":
        return (rd + rs) % WORD, True
    if kind == "SUB":
        return (rd - rs) % WORD, True
    if kind == "SHL":
        return (2 * rs) % WORD, True
    if kind == "SHR":
        return rs // 2, True
    if kind == "SWAP":
        return 256 * (rs % 256) + rs // 256, True
    if kind == "DJNZ":
        return (s.r(f["r"]) - 1) % WORD, True
    if kind == "JAL":
        return next_pc, True
    if kind == "GET":
        return Ite(f["p"] == 0, s.d, free.value), value16
    if kind in ("AND", "ANDI"):
        other = f["i"] if kind == "ANDI" else rs
        if symbolic(rd, other):  # what lemma `bits_and` proves for all bits is all that is used
            return free.value, And(value16, free.value <= rd, free.value <= other)
        return free.value, free.value == rd & other
    if kind in ("OR", "XOR") and not symbolic(rd, rs):
        return free.value, free.value == (rd | rs if kind == "OR" else rd ^ rs)
    if kind == "CRC" and not symbolic(rd, rs):
        return free.value, free.value in (rd >> 1, rd >> 1 ^ rs)
    return free.value, value16  # OR, XOR, CRC, LD: any 16-bit value


def start_state(entry, sigma) -> State:
    """Section 2: registers and D are 0. The first slot is any cycle."""
    return State(entry, sigma - 4, 0, 0, lambda k: 0)


# --- ANALYSIS ---------------------------------------------------------------------------------------


@dataclass
class Bounds:
    """The annotation of one address, or the output of one instruction."""

    late_inf: Any  # H is +infinity
    late: Any  # H
    early_inf: Any  # L is -infinity
    early: Any  # L
    low: Callable[[Any], Any]
    high: Callable[[Any], Any]
    known: Callable[[Any], Any]  # register -> whether it can hold only addresses of `back`
    back: Callable[[Any], Any]  # register -> set of return addresses


@dataclass
class Pair:
    """An LDW: its register and the range that is declared."""

    d: Any
    low: Any
    high: Any


def single(address):
    """The set with one address: a number with one bit, or a predicate."""
    return (lambda x: x == address) if symbolic(address) else 1 << address


def must_hold(kind: str, f: dict, b: Bounds):
    """The column "Must hold", and for JR the rule about its register."""
    if kind == "JR":
        return True if bug("jr_unknown_allowed") else b.known(f["s"])
    if kind not in ("SET", "OUT", "WAIT"):
        return True
    low, high = Ite(f["s"] == 0, 0, b.low(step_register(f))), Ite(f["s"] == 0, 0, b.high(step_register(f)))
    if bug("step_range_swapped"):
        low = high
    if bug("early_uses_low_step"):
        high = low
    latest = 13 if kind == "WAIT" else -2
    if bug("wait_latest_14") and kind == "WAIT":
        latest = 14
    if bug("set_latest_minus_1") and kind != "WAIT":
        latest = -1
    earliest = -32768 if bug("earliest_1_more") else -32767
    late_ok = b.late + 4 - low <= latest
    early_ok = b.early + 4 - high >= earliest
    if bug("no_early_bound"):
        early_ok = True
    if bug("start_without_the_slot"):
        late_ok = b.late - low <= latest
    if bug("infinite_h_passes"):
        return And(Or(b.late_inf, late_ok), Not(b.early_inf), early_ok)
    return And(Not(b.late_inf), late_ok, Not(b.early_inf), early_ok)


def transfer(kind: str, f: dict, pc, b: Bounds, pair: Pair | None = None) -> Bounds:
    """The bounds after the instruction. `pair` is given for the second word of an LDW."""
    late_inf, late, early_inf, early = b.late_inf, b.late + 4, b.early_inf, b.early + 4
    if kind in ("SET", "OUT"):
        late_inf, late = False, -3 if bug("set_h_minus_3") else -2
        early_inf, early = False, -4 if bug("set_l_minus_4") else -5
    elif kind == "WAIT":
        low = Ite(f["s"] == 0, 0, b.low(step_register(f)))
        late = Max(b.late + 4 - low, 4 if bug("wait_max_4") else 5)
        if bug("wait_h_always_5"):
            late = 5
        early_inf, early = False, 3 if bug("wait_l_3") else 2
    elif kind == "NOW":
        late_inf, late = False, -f["n"] - (4 if bug("now_minus_4") else 0)
        early_inf, early = False, -f["n"]
    elif kind == "ADV":
        off = 1 if bug("adv_off_by_one") else 0
        late, early = b.late + 4 - f["n"] - off, b.early + 4 - f["n"]
        if bug("adv_resets_infinity"):
            late_inf = False
    elif kind == "PUT":
        keep = bug("put_d_keeps_bounds")
        late_inf = b.late_inf if keep else Or(b.late_inf, f["p"] == 0)
        early_inf = b.early_inf if keep else Or(b.early_inf, f["p"] == 0)
    elif bug("other_costs_3"):
        late = b.late + 3
    if kind == "JMP" and bug("branch_is_free"):
        late = b.late

    if kind not in WRITES:
        return Bounds(late_inf, late, early_inf, early, b.low, b.high, b.known, b.back)

    d = f.get("d", f.get("r"))
    low, high, known, back = 0, 65535, False, (lambda x: False) if symbolic(pc) else 0
    unchanged = False
    if pair is not None:
        d, low, high = pair.d, pair.low, pair.high
        if bug("ldw_range_is_its_low_end"):
            high = low
    elif kind == "LDI":
        low = high = f["i"]
    elif kind == "LDIH":
        a, z = b.low(d), b.high(d)
        same = True if bug("ldih_always_keeps_low_byte") else a // 256 == z // 256
        low, high = 256 * f["i"] + Ite(same, a % 256, 0), 256 * f["i"] + Ite(same, z % 256, 255)
    elif kind == "ANDI":
        low, high = 0, Min(f["i"], b.high(d))
        if bug("andi_keeps_low"):
            low = Min(f["i"], b.low(d))
    elif kind == "ADDI":
        i = f["i"] if bug("addi_unsigned") else Ite(f["i"] >= 128, f["i"] - 256, f["i"])
        a, z = b.low(d) + i, b.high(d) + i
        fits = True if bug("addi_without_overflow") else And(a >= 0, z <= 65535)
        low, high = Ite(fits, a, 0), Ite(fits, z, 65535)
    elif kind == "MOV":
        low, high = b.low(f["s"]), b.high(f["s"])
        unchanged = d == f["s"]
        if bug("mov_keeps_return_addresses"):
            unchanged = True
            return Bounds(late_inf, late, early_inf, early, lambda k: Ite(k == d, low, b.low(k)), lambda k: Ite(k == d, high, b.high(k)), b.known, b.back)
    elif kind == "SHR":
        low, high = b.low(f["s"]) // 2, b.high(f["s"]) // 2
        if bug("shr_rounds_up"):
            low = (b.low(f["s"]) + 1) // 2
    elif kind == "JAL":
        known, back = True, single((pc + (2 if bug("jal_returns_one_later") else 1)) % 256)
    if (kind == "DJNZ" and bug("djnz_no_write")) or (kind == "LD" and bug("ld_no_write")) or (kind == "GET" and bug("get_no_write")) \
            or (kind == "SWAP" and bug("swap_no_write")) or (kind == "CRC" and bug("crc_no_write")):
        return Bounds(late_inf, late, early_inf, early, b.low, b.high, b.known, b.back)
    if bug("write_keeps_return_addresses") and kind != "JAL":
        known, back = b.known(d), b.back(d)
    here = lambda k: And(k == d, Not(unchanged))  # noqa: E731
    return Bounds(
        late_inf, late, early_inf, early,
        lambda k: Ite(here(k), low, b.low(k)), lambda k: Ite(here(k), high, b.high(k)),
        lambda k: Ite(here(k), known, b.known(k)), lambda k: Ite(here(k), back, b.back(k)),
    )  # fmt: skip


def fixed_successors(kind: str, f: dict, pc) -> list:
    """All successors except those of JR. A JMP whose condition is a symbol has both: only "always" has one."""
    after = (pc + 1) % 256
    if kind in ("HALT", "ILLEGAL", "JR"):
        return []
    if kind == "JAL":
        return [(True, f["a"])]
    if kind == "JMP":
        both = False if bug("jmp_only_target") else f["c"] != 0
        return [(True, f["a"]), (both, after)]
    if kind == "DJNZ":
        return [(True, f["a"]), (not bug("djnz_only_target"), after)]
    return [(True, after)]


def range_inside(out: Bounds, ann: Bounds, k):
    return And(ann.low(k) <= out.low(k), out.high(k) <= ann.high(k))


def lag_inside(out: Bounds, ann: Bounds):
    late = Or(ann.late_inf, And(Not(out.late_inf), out.late <= ann.late))
    early = Or(ann.early_inf, And(Not(out.early_inf), ann.early <= out.early))
    if bug("join_with_min"):  # H takes the smaller of two paths: the annotation is below the output
        late = Or(ann.late_inf, And(Not(out.late_inf), out.late >= ann.late))
    if bug("early_not_joined"):
        early = True
    return And(late, early)


def back_inside(out: Bounds, ann: Bounds, k, x=None):
    """Known return addresses must be a superset of those that arrive. `x`: the one address that the proof looks at."""
    if bug("return_sets_not_joined"):
        return Implies(ann.known(k), out.known(k))
    if x is None:
        return not ann.known(k) or bool(out.known(k) and out.back(k) & ~ann.back(k) == 0)
    return Implies(ann.known(k), And(out.known(k), Implies(out.back(k)(x), ann.back(k)(x))))


def edge(out: Bounds, ann: Bounds, k, x, *, reached, second, own_pair):
    """The output is inside the annotation of one successor, for register k (and in the proof the one address x).
    `second`: the successor is the second word of an LDW. `own_pair`: this instruction is the first word of that LDW, else None."""
    if own_pair is None:
        entry, skipped = Not(second), False
        if bug("ldw_second_word_reachable"):
            entry = True
    else:  # nothing is claimed about the register of the LDW between its two words, so its range need not be inside
        entry, skipped = True, And(second, k == own_pair.d)
    return And(reached, entry, lag_inside(out, ann), Or(skipped, range_inside(out, ann, k)), back_inside(out, ann, k, x))


def entry_ok(ann: Bounds, k):
    """The annotation of the entry covers the start of a thread: no bound on the lag, registers 0, no return address."""
    if bug("entry_lag_zero"):
        return And(ann.late >= 0, ann.early <= 0, ann.low(k) <= 0, 0 <= ann.high(k), Not(ann.known(k)))
    return And(ann.late_inf, ann.early_inf, ann.low(k) <= 0, 0 <= ann.high(k), Not(ann.known(k)))


# --- the claim of lemma 3 about one state -----------------------------------------------------------


def lag_claim(s: State, b: Bounds):
    lag = s.eps - s.due
    return And(s.d == s.due % WORD, Or(b.late_inf, lag <= b.late), Or(b.early_inf, b.early <= lag))


def register_claim(s: State, b: Bounds, k, contains):
    v = s.r(k)
    return And(v >= 0, v < WORD, b.low(k) <= v, v <= b.high(k), Implies(b.known(k), contains(b.back(k), v)))
