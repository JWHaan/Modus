"""The closure checker: is an annotation of a real program closed under the rules of section 7.3?

It uses rules.py with plain numbers, the very functions that step_proof.py proves right for all programs. It does not look for the annotation and knows
no rounds and no widening: any annotation that passes is a proof for this program, wherever it came from.

Input: the memory words of the file, the entry, the LDW with their ranges, and for each address that is annotated
[H or None, L or None, eight (lo, hi), eight sets as numbers with 256 bits or None].
"""
from __future__ import annotations

import rules
from rules import Bounds, Pair

ALL = (1 << 256) - 1


def bounds(state) -> Bounds:
    high, low, ranges, sets = state
    return Bounds(
        high is None, 0 if high is None else high, low is None, 0 if low is None else low,
        lambda k: ranges[k][0], lambda k: ranges[k][1], lambda k: sets[k] is not None, lambda k: sets[k] or 0,
    )  # fmt: skip


def well_formed(state) -> bool:
    high, low, ranges, sets = state
    whole = lambda x: type(x) is int  # noqa: E731
    return (
        (high is None or whole(high)) and (low is None or whole(low)) and len(ranges) == len(sets) == 8
        and all(len(r) == 2 and whole(r[0]) and whole(r[1]) for r in ranges) and all(s is None or whole(s) and 0 <= s <= ALL for s in sets)
    )  # fmt: skip


def successors(kind, f, pc, b: Bounds) -> list[int]:
    if kind == "JR":
        found = b.back(f["s"]) if b.known(f["s"]) else 0
        return [a for a in range(256) if found >> a & 1]
    return [a for condition, a in rules.fixed_successors(kind, f, pc) if condition]


def check(words: dict[int, int], entry: int, loads: list, states: dict[int, list]) -> list[str]:
    """All broken conditions; an empty list means that the program is proved."""
    broken = []
    first, second = {}, {}
    for a, d, value, low, high in loads:
        ok = 0 <= a <= 254 and 0 <= low <= value <= high <= 65535 and a not in first and a not in second and a + 1 not in first
        ok = ok and [rules.decode(words[x]) if x in words else None for x in (a, a + 1)] == [("LDI", {"d": d, "i": value % 256}), ("LDIH", {"d": d, "i": value // 256})]
        if not ok:
            broken.append(f"{a}: this is no LDW with the value {value} in {low}..{high}")
            continue
        first[a] = second[a + 1] = Pair(d, low, high)
    if any(not (0 <= a <= 255 and well_formed(s)) for a, s in states.items()):
        return [*broken, "the annotation is not well formed"]
    notes = {a: bounds(s) for a, s in states.items()}
    if entry not in notes or entry in second or entry not in words:
        broken.append(f"{entry}: the entry has no annotation or no word, or is inside an LDW")
    elif not all(rules.entry_ok(notes[entry], k) for k in range(8)):
        broken.append(f"{entry}: the annotation does not cover the start of a thread")
    for pc, b in notes.items():
        if pc not in words:
            broken.append(f"{pc}: annotated, but the file has no word there")
            continue
        kind, f = rules.decode(words[pc])
        if not rules.must_hold(kind, f, b):
            broken.append(f"{pc}: {kind}: must hold")
        out = rules.transfer(kind, f, pc, b, second.get(pc))
        for to in successors(kind, f, pc, b):
            if to not in notes or to not in words:
                broken.append(f"{pc}: {kind}: its successor {to} has no annotation or no word")
                continue
            # The first word of an LDW is an LDI, so its only successor is the second word.
            for k in range(8):
                if not rules.edge(out, notes[to], k, None, reached=True, second=to in second, own_pair=first.get(pc)):
                    broken.append(f"{pc}: {kind}: its output is not inside the annotation of {to} (register {k})")
                    break
    return broken


def from_dump(found: dict):
    """The arguments of `check` for each entry of one program that the private copy of the assembler printed."""
    words = {found["base"] + i: w for i, w in enumerate(found["words"])}
    for entry in found["entries"]:
        states = {int(a): [h, l, ranges, [None if s is None else int(s, 16) for s in sets]] for a, (h, l, ranges, sets) in entry["states"].items()}
        yield words, entry["entry"], found["loads"], states
