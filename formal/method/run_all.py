"""The full run: `.venv/bin/python formal/method/run_all.py`, about 5 minutes. Exit code 0 only if every part gives what it must.

`--long` compares and tries much more. Results: .factory/method/results.json. The quick part, which every commit runs, is fast.py."""
from __future__ import annotations

import collections
import copy
import hashlib
import json
import random
import re
import sys
import time

import checker
import corpus
import effects
import lemmas
import replay
import rules
import rust_side
import solve
import step_proof
from solve import HERE, OUT, ROOT, ask

sys.path += [str(ROOT), str(ROOT / "test/timing")]
import yaml  # noqa: E402
from model.chip import decode as model_decode  # noqa: E402
from w4_random import program as w4_program  # noqa: E402

LONG = "--long" in sys.argv
RESULTS: dict = {}
FAILED: list[str] = []
RULE_BUGS = sorted(set(re.findall(r'bug\("(\w+)"\)', (HERE / "rules.py").read_text())))


def report(part: str, ok: bool, text: str, **details) -> None:
    RESULTS[part] = {"ok": ok, "text": text, **details}
    (OUT / ("results_long.json" if LONG else "results.json")).write_text(json.dumps(RESULTS, indent=1))
    if not ok:
        FAILED.append(part)
    print(f"[{time.time() - BEGIN:5.0f} s] {'ok  ' if ok else 'FAIL'} {part}: {text}", flush=True)


def decoding() -> None:
    table = yaml.safe_load((ROOT / "spec/isa.yaml").read_text())["instructions"]
    encodings = {i["name"]: i["encoding"] for i in table}
    wrong = [] if encodings == {k: e.replace(" ", "") for k, e in rules.ENCODING.items()} else ["spec/isa.yaml has another table"]
    kinds = collections.Counter()
    for word in range(65536):
        kind, f = rules.decode(word)
        kinds[kind] += 1
        name, fields = model_decode(word)
        if (name or "ILLEGAL", fields) != (kind, f) or any(not 0 <= v < 2 ** rules.WIDTH[kind][c] for c, v in f.items()):
            wrong.append(f"{word:04x}")
    report("decode", not wrong,
           f"65,536 words, {len(kinds) - 1} instructions, {kinds['ILLEGAL']} illegal words; {len(wrong)} differences to isa.yaml and the model",
           wrong=wrong[:9])  # fmt: skip


def proofs() -> None:
    n, wrong = ask(lemmas.queries())
    table = lemmas.exhaustive()
    report("lemmas", not wrong and not table, f"{n} queries, {len(wrong)} wrong answers; 65,536 numbers looked at, {len(table)} wrong", wrong=wrong + table[:9])
    n, wrong = ask(step_proof.queries())
    report("step", not wrong, f"{n} queries, {len(wrong)} wrong answers", wrong=wrong)


def proof_controls() -> None:
    caught, missed = {}, []
    for name in lemmas.LEMMA_BUGS:
        lemmas.BUG = name
        queries = [q for q in lemmas.queries() if q[3] == "unsat" and not q[0].endswith(("cvc5", "bitwuzla"))]
        caught[name] = [q[0] for q, a in zip(queries, solve.run([(f"bug_{name}_{q[0]}", *q[1:3]) for q in queries])) if a == "sat"]
    lemmas.BUG = None
    for name in RULE_BUGS:
        rules.BUG = name
        queries = [q for q in step_proof.queries() if q[0].endswith("_z3")]
        caught[name] = [q[0] for q, a in zip(queries, solve.run([(f"bug_{name}_{q[0]}", *q[1:3]) for q in queries])) if a == "sat"]
    rules.BUG = None
    missed = [name for name, by in caught.items() if not by]
    report("proof controls", not missed, f"{len(caught)} wrong rules, {len(caught) - len(missed)} make a query fail", missed=missed, caught=caught)


def apply_function(program) -> None:
    count = 200 if LONG else 16
    n, wrong = effects.compare(program, 1, count)
    report("apply", not wrong, f"{n:,} effects ({count} states before, every word) of the real assembler and of rules.py, {len(wrong)} differences", wrong=wrong[:5])


def all_sources() -> dict[str, list[str]]:
    rng = random.Random(20261227)
    return {
        "programs": [p.read_text() for p in sorted((ROOT / "programs").glob("*.asm"))],
        "tests": corpus.sources(),
        "random": ["\n".join(w4_program(rng)) + "\n" for _ in range(200_000 if LONG else 20_000)],
    }


def sweep(program, sources) -> list[dict]:
    accepted = []
    for name, texts in sources.items():
        found = [x for x in rust_side.dump(program, texts) if x and x["entries"]]  # a .raw file has no entry and promises nothing
        entries, addresses, infinite, wrong = 0, 0, 0, []
        for x in found:
            for arguments in checker.from_dump(x):
                entries += 1
                addresses += len(arguments[3])
                infinite += any(None in s[:2] and any(x is not None for x in s[:2]) for s in arguments[3].values())  # one side was widened
                broken = checker.check(*arguments)
                if broken:
                    wrong.append({"program": x, "broken": broken[:5]})
        accepted += found
        ok = not wrong and entries > 0
        report(f"closure of {name}", ok,
               f"{len(texts)} sources, {len(found)} accepted with .thread, "
               f"{entries} entries ({infinite} with a bound that was widened) with {addresses} addresses: {len(wrong)} not closed",
               wrong=wrong[:3])  # fmt: skip
    return accepted


def tamper(accepted) -> None:
    """Each change makes one claim of a good annotation stronger. Not every such annotation is wrong, but nearly all are."""
    rng, tried, caught = random.Random(7), collections.Counter(), collections.Counter()
    for x in rng.sample(accepted, min(len(accepted), 1500)):
        for words, entry, loads, states in checker.from_dump(x):
            seconds = {a + 1 for a, *_ in loads}
            for what in ("H - 1", "L + 1", "low + 1", "high - 1", "one return address less", "one address less"):
                new = copy.deepcopy(states)
                a = rng.choice([a for a in new if a not in seconds])
                s, k = new[a], rng.randrange(8)
                if what == "H - 1":
                    s[0] = 10**6 if s[0] is None else s[0] - 1
                elif what == "L + 1":
                    s[1] = -(10**6) if s[1] is None else s[1] + 1
                elif what == "low + 1":
                    s[2][k][0] += 1
                elif what == "high - 1":
                    s[2][k][1] -= 1
                elif what == "one address less":
                    del new[a]
                else:
                    places = [(a, k) for a, s in new.items() for k in range(8) if s[3][k]]
                    if not places:
                        continue
                    a, k = rng.choice(places)
                    new[a][3][k] &= new[a][3][k] - 1
                tried[what] += 1
                caught[what] += bool(checker.check(words, entry, loads, new))
    ok = all(caught[w] >= 0.95 * tried[w] for w in tried) and len(tried) == 6
    report("tampered annotations", ok, ", ".join(f"{w}: {caught[w]} of {tried[w]} refused" for w in tried))


def wrong_assemblers(program, sources) -> None:
    texts = sources["programs"] + sources["tests"] + sources["random"][:4000]
    built = {name: rust_side.build(name) for name in rust_side.MUTANTS}
    good = [bool(x) for x in rust_side.dump(program, texts)]
    counts, slipped = {}, []
    for name, wrong in built.items():
        found = [(x, g) for x, g in zip(rust_side.dump(wrong, texts), good) if x and x["entries"]]
        answers = [(any(checker.check(*a) for a in checker.from_dump(x)), g) for x, g in found]
        counts[name] = f"{sum(r for r, _ in answers)} of {len(found)}"
        slipped.append(sum(not r and not g for r, g in answers))
    missed = [n for n, c in counts.items() if c.startswith("0 ")]
    report("wrong assemblers", not missed,
           f"{len(counts)} assemblers with a planted bug, {len(counts) - len(missed)} make annotations that the checker refuses. "
           f"Programs that the true assembler refuses, a wrong one accepts and the checker lets pass: {sum(slipped)}",
           missed=missed, refused=counts)  # fmt: skip


def raw_program(rng: random.Random) -> list[int]:
    """Any instructions, mostly refused by the assembler, to try the semantics also where instructions are late."""
    def word(kind, **fixed):
        f = {c: fixed.get(c, rng.randrange(2**w)) for c, w in rules.WIDTH[kind].items()}
        bits, value = {c: rules.WIDTH[kind][c] for c in f}, 0
        for c in rules.ENCODING[kind].replace(" ", ""):
            if c.isalpha():
                bits[c] -= 1
            value = value * 2 + (f[c] >> bits[c] & 1 if c.isalpha() else int(c))
        return value

    words = [word("LDI", d=r, i=rng.randrange(60)) for r in (4, 5, 6, 7)] + [word("NOW", n=rng.randrange(40))]
    kinds = [k for k in rules.ENCODING if k != "HALT"]
    while len(words) < 60:
        kind = rng.choice(kinds)
        fixed = {}
        if kind in rules.WRITES and rng.random() < 0.85:
            fixed["r" if kind in ("DJNZ", "JAL") else "d"] = rng.randrange(4)
        if kind in ("JMP", "DJNZ", "JAL"):
            fixed["a"] = rng.randrange(64)
        if kind in ("NOW", "ADV"):
            fixed["n"] = rng.choice([rng.randrange(40), rng.randrange(40), rng.randrange(4096)]) if rng.random() < 0.95 else 4095
        if kind == "PUT":
            fixed["p"] = rng.choice([1, 1, 1, 0])
        if kind == "GET":
            fixed["p"] = rng.randrange(5)
        if kind == "CFG":
            fixed["r"] = rng.randrange(11)
        if kind == "WAIT" and rng.random() < 0.5:
            fixed["t"] = 4
        words.append(word(kind, **fixed))
    return words + [word("JMP", c=0, a=5)] * 4


def runs(accepted) -> None:
    rng = random.Random(11)
    count, wrong, n = {}, [], 0
    for x in rng.sample(accepted, min(len(accepted), 6000 if LONG else 500)):
        entries = {e["thread"]: a for e, a in zip(x["entries"], checker.from_dump(x))}  # the last entry of each thread
        starts = {t: a[1] for t, a in entries.items()}
        words = replay.patch(next(iter(entries.values()))[0], x["loads"], rng)
        records = replay.run(words, starts, rng, 2500)
        wrong += replay.follow(records, words, starts, {t: a[3] for t, a in entries.items()}, {a + 1: d for a, d, *_ in x["loads"]}, count)
        n += 1
    total = sum(v for k, v in count.items() if k != "late")
    report("model runs, accepted programs", not wrong and count["late"] == 0,
           f"{n} programs, {total} instructions: every state inside its annotation, {count['late']} late, {len(wrong)} differences",
           wrong=wrong[:5])  # fmt: skip
    count, wrong, n = {}, [], 0
    for _ in range(4000 if LONG else 250):
        raw = raw_program(rng)
        words, starts = dict(enumerate(raw)), {t: rng.choice([0, 0, 5]) for t in rng.sample(range(4), rng.randint(1, 4))}
        wrong += replay.follow(replay.run(words, starts, rng, 3000), words, starts, None, {}, count)
        n += 1
    missing = [k for k in rules.ENCODING if k != "HALT" and not count.get(k)]
    total = sum(v for k, v in count.items() if k != "late")
    report("model runs, any program", not wrong and not missing and count["late"] > 100,
           f"{n} programs, {total} instructions, {count['late']} late: {len(wrong)} are not a step of rules.py; never executed: {missing or 'none'}",
           wrong=wrong[:5], count=count)  # fmt: skip


def between_the_words(program) -> None:
    """The one place where the claim of lemma 3 is false as it is written. It does no harm: see README.md."""
    x = rust_side.dump(program, [".thread 0\nLDW r1, 5 in 5..6\nHALT\n"])[0]
    words, entry, loads, states = next(checker.from_dump(x))
    words = {**words, 0: words[0] + 1}  # the host writes 6, which the source allows
    records = replay.run(words, {0: entry}, random.Random(1), 40)
    strict = replay.follow(records, words, {0: entry}, {0: states}, {}, {})
    weaker = replay.follow(records, words, {0: entry}, {0: states}, {1: 1}, {})
    report("between the words of an LDW", bool(strict) and not weaker,
           f"after the first word {records[0].split()[6]}, the analysis says {states[1][2][1]}",
           found=strict)  # fmt: skip


if __name__ == "__main__":
    BEGIN = time.time()
    OUT.mkdir(parents=True, exist_ok=True)
    assert rules.BUG is None and lemmas.BUG is None
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT / "tools/asm/src").iterdir()}
    decoding()
    proofs()
    proof_controls()
    program = rust_side.build()
    apply_function(program)
    sources = all_sources()
    accepted = sweep(program, sources)
    tamper(accepted)
    runs(accepted)
    between_the_words(program)
    wrong_assemblers(program, sources)
    assert before == {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT / "tools/asm/src").iterdir()}
    print(f"{'FAILED: ' + ', '.join(FAILED) if FAILED else 'all parts gave what they must'} ({time.time() - BEGIN:.0f} s)")
    sys.exit(bool(FAILED))
