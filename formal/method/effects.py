"""The transfer function `apply`, `successors` and the conditions of the real assembler (tools/asm/src/timing.rs) against rules.py: for every one
of the 65,536 words and the second word of LDW, from many states before. The states are edge cases and random ones, not all."""
from __future__ import annotations

import random
import subprocess
from pathlib import Path

import rules
from checker import bounds, successors

EDGE = [0, 1, 2, 4, 5, 9, 40, 127, 128, 129, 255, 256, 257, 511, 512, 32766, 32767, 32768, 65279, 65280, 65407, 65408, 65409, 65534, 65535]
LAGS = [None, None, -40000, -32772, -32771, -32770, -32768, -4099, -7, -6, -5, -2, -1, 0, 1, 2, 5, 9, 10, 13, 40, 32767, 70000]


def random_state(rng: random.Random):
    def value():
        return rng.choice(EDGE) if rng.random() < 0.6 else rng.randrange(65536)

    ranges = []
    for _ in range(8):
        a, b = sorted((value(), value()))
        if rng.random() < 0.4:  # often in one block of 256, or a single value
            b = min(65535, rng.choice([a, a | 255, a + rng.randrange(300)]))
        ranges.append((a, b))
    if rng.random() < 0.7:  # steps for which the lag is near a limit
        s = rng.choice([5, 6, 7])
        low = rng.choice(LAGS[2:])
        a = min(65535, max(0, low + 4 - rng.choice([-2, -1, 13, 14, -3])))
        lag = (low, rng.choice([None, low, low - 3, a - 32771, a - 32772, a - 32770]))
        ranges[s] = (a, rng.choice([a, min(65535, a + 5)]))
    else:
        lag = (rng.choice(LAGS), rng.choice(LAGS))
    sets = [rng.choice([None, 0, 1 << rng.randrange(256), 1 | 1 << 255, rng.getrandbits(256) & rng.getrandbits(256) & rng.getrandbits(256)]) for _ in range(8)]
    return [*lag, ranges, sets]


def show(x) -> str:
    return "null" if x is None else str(x)


def show_set(s) -> str:
    return "null" if s is None else f'"{s:064x}"'


def expected(kind, f, pc, state, b, pair=None) -> str:
    out = rules.transfer(kind, f, pc, b, pair)
    changed = []
    for k in ([] if kind not in rules.WRITES else [pair.d if pair else f.get("d", f.get("r"))]):  # rules.transfer changes no other register
        new = (out.low(k), out.high(k)), out.back(k) if out.known(k) else None
        if new != (state[2][k], state[3][k]):
            changed.append(f"{k}:{new[0][0]},{new[0][1]},{show_set(new[1])}")
    to = ",".join(map(str, sorted(set(successors(kind, f, pc, b)))))
    lag = f"{show(None if out.late_inf else out.late)} {show(None if out.early_inf else out.early)}"
    return f"{lag}|{' '.join(changed)}|{to}|{'good' if rules.must_hold(kind, f, b) else 'bad'}"


# Only these fields can matter to rules.py; the others are cut off so that equal cases are computed once.
RELEVANT = {"SET": "s", "OUT": "s", "WAIT": "s", "CFG": "", "LD": "d", "ST": "", "IN": "", "CMPI": "", "TSTI": "", "CMP": "", "LTU": "", "GET": "d", "PUT": "p"}


def keys():
    table = []
    for word in range(65536):
        kind, f = rules.decode(word)
        table.append((kind, tuple((c, v) for c, v in f.items() if c in RELEVANT.get(kind, f))))
    return table


def compare(program: Path, seed: int, count: int) -> tuple[int, list[str]]:
    """How many effects were compared, and the first differences."""
    rng, table, wrong, compared = random.Random(seed), keys(), [], 0
    cases = [(rng.choice([0, 1, 7, 63, 64, 127, 128, 254, 255, rng.randrange(256)]), random_state(rng)) for _ in range(count)]
    lines = [f"{pc} {show(h)} {show(l)} {' '.join(f'{a} {b}' for a, b in r)} {' '.join('null' if x is None else f'{x:064x}' for x in s)}" for pc, (h, l, r, s) in cases]
    run = subprocess.Popen(["nice", "-n", "5", str(program), "effects"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    run.stdin.write("\n".join(lines))
    run.stdin.close()
    for pc, state in cases:
        b, known = bounds(state), {}
        for word, key in enumerate(table):
            if key not in known:
                known[key] = expected(key[0], dict(key[1]), pc, state, b)
            got = run.stdout.readline().rstrip("\n")
            if got != known[key]:
                wrong.append(f"address {pc}, word {word:04x} {key}, state {state}: assembler {got}, rules {known[key]}")
        for d in range(8):
            want = expected("LDIH", {"d": d, "i": 0}, pc, state, b, rules.Pair(d, *state[2][0]))
            got = run.stdout.readline().rstrip("\n")
            if got != want:
                wrong.append(f"address {pc}, second word of LDW r{d}, state {state}: assembler {got}, rules {want}")
        compared += 65536 + 8
        if len(wrong) > 20:
            run.kill()
            break
    else:
        assert run.stdout.read() == ""
    run.wait()
    return compared, wrong
