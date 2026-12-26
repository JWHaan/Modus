"""The semantics of rules.py and the claim of lemma 3 against runs of the model of the chip (model/chip.py).

Every instruction that a thread of the model executes must be a step that rules.execute allows (otherwise the proof is about something else than
the instruction set), and for accepted programs the state before it must be inside the annotation. This is a test, not a proof."""
from __future__ import annotations

import random
import sys

import checker
import rules
from rules import Free, State
from solve import ROOT

sys.path.append(str(ROOT))
from model.chip import Chip  # noqa: E402
from model.inputs import Action, read_host  # noqa: E402,F401


def inputs(rng: random.Random, cycles: int, busy: bool):
    """Levels at the pins and FIFO traffic."""
    pins, c = {}, 0
    while c < cycles:
        pins[c] = rng.getrandbits(8), rng.getrandbits(8)
        c += rng.choice([1, 1, 2, 3, 7, 30]) if busy else rng.choice([5, 60, 900])
    return pins


def run(words: dict[int, int], starts: dict[int, int], rng: random.Random, cycles: int) -> list[str]:
    memory = [words.get(a, 0xFFFF) for a in range(256)]
    host, k = [], 1
    for t, a in starts.items():
        host.append(Action(k, "entry", (t, a), f"entry {t}"))
        k += 2
    k += rng.randrange(4)
    if rng.random() < 0.3:  # so that T wraps while the program runs
        k += 65536 - rng.randrange(10, cycles)
    end = k + cycles
    host.append(Action(k, "run", (sum(1 << t for t in starts),), "run"))
    while k + 60 < end:
        k += rng.choice([2, 5, 40, 300])
        t = rng.choice(list(starts))
        host.append(Action(k, "tx", (t, rng.getrandbits(16)), "tx") if rng.random() < 0.6 else Action(k, "rx", (t,), "rx"))
    return Chip(memory, inputs(rng, end, rng.random() < 0.7), host).simulate(end)


def patch(words: dict[int, int], loads, rng: random.Random):
    """Section 6: the host may write another value from its range into each LDW."""
    words = dict(words)
    for a, d, value, low, high in loads:
        v = rng.choice([value, low, high, rng.randint(low, high)])
        words[a], words[a + 1] = words[a] & 0xFF00 | v % 256, words[a + 1] & 0xFF00 | v // 256
    return words


def follow(records: list[str], words, starts, annotated: dict[int, dict] | None, seconds: dict[int, int], count: dict) -> list[str]:
    """`annotated`: thread -> the annotation of its entry. `seconds`: address of the second word of an LDW -> its register."""
    wrong, states = [], {}
    for record in records:
        if record[0] != "I":
            continue
        _, sigma, eps, t, pc, word, register, d, faults = record.split(" ")
        sigma, eps, t, pc, word, d, faults = int(sigma), int(eps), int(t), int(pc, 16), int(word, 16), int(d, 16), int(faults, 16)
        if t not in states:
            states[t] = rules.start_state(starts[t], sigma), [0] * 8
        state, registers = states[t]
        kind, f = rules.decode(word)
        if state.pc != pc or word != words.get(pc, 0xFFFF) or state.eps + 4 != sigma:
            wrong.append(f"{record}: expected address {state.pc} and first slot {state.eps + 4}")
            break
        state.pc = pc
        if annotated is not None:
            note = annotated[t].get(pc)
            if note is None:
                wrong.append(f"{record}: this address has no annotation")
                break
            b = checker.bounds(note)
            inside = rules.lag_claim(state, b)
            for k in range(8):
                if seconds.get(pc) != k:
                    inside = inside and rules.register_claim(state, b, k, lambda back, v: v < 256 and bool(back >> v & 1))
            if not inside:
                wrong.append(f"{record}: the state {state.eps - state.due} {registers} is outside the annotation {note}")
        count[kind] = count.get(kind, 0) + 1
        if kind in ("HALT", "ILLEGAL"):
            del states[t]
            states[t] = State(None, eps, d, 0, None), registers  # nothing may follow
            continue
        written = None if register == "-" else (int(register[1]), int(register[3:], 16))
        value = written[1] if written else 0
        tstar = eps - 2 - (eps - 2 - d) % 65536  # the last cycle that D can mean
        steps = [rules.execute(kind, f, state, Free(eps, tstar, value, taken)) for taken in ((False, True) if kind == "JMP" else (False,))]
        step = steps[0]
        new = list(registers)
        if written:
            new[written[0]] = written[1]
        ok = step.allowed and step.after.eps == eps and step.after.d == d and bool(step.late) == bool(faults & 1)
        ok = ok and [step.after.r(k) for k in range(8)] == new and (written is not None) == (kind in rules.WRITES)
        if not ok:
            wrong.append(f"{record}: rules.execute does not allow this step from lag {state.eps - state.due}, registers {registers}")
            break
        if annotated is not None and step.late:
            wrong.append(f"{record}: LATE in an accepted program")
        count["late"] = count.get("late", 0) + bool(step.late)
        # For JMP both addresses are possible here; the next record says which one it was.
        states[t] = State(step.after.pc, eps, d, step.after.due, new.__getitem__), new
        if kind == "JMP":
            states[t][0].pc = Either(s.after.pc for s in steps)
    return wrong


class Either(set):
    """Equal to each of its members: the condition of a JMP is free in rules.py."""

    def __eq__(self, other):
        return other in self

    def __ne__(self, other):
        return other not in self

    __hash__ = None
