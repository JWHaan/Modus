"""W4: random programs with branches, loops, subroutines, WAIT, computed steps and ranges, judged by spec/isa.md section 7.

Bugs: whatever the directed tests did not think of, above all two rules that work alone and not together; a checker that knows
the programs of the other tests. The programs come from fixed seeds. For each good one the test also builds two neighbours for each
LDW of a step register: with its least value (good) and one cycle below it (bad).
"""
from __future__ import annotations

import re

import pytest
from w4_random import programs
from w4_rules import assemble, is_clear, judge

GROUPS, COUNT = 10, 120


@pytest.mark.parametrize("seed", range(GROUPS))
def test_random_programs(checker, seed):
    checker.program  # without an assembler nothing else needs to be worked out
    good = bad = pairs = 0
    for source, program in programs(1000 + seed, COUNT):
        verdict = judge(program)
        if verdict.problems:
            checker.refuses(source, verdict=verdict)
            bad += 1
            continue
        checker.accepts(source, verdict)
        good += 1
        for patch in {p["address"]: p for t in verdict.threads for p in t["patches"] if p["least"]}.values():
            n = program.line(patch["address"])
            # With two entries the largest of the least values is the one that all of them accept.
            least = max(p["least"] for t in verdict.threads for p in t["patches"] if p["address"] == patch["address"])
            for value in (least, least - 1):
                text = re.sub(r"(LDW \w+),.*", rf"\1, {value}", source[n - 1])
                neighbour = [*source[: n - 1], text, *source[n:]]
                if not is_clear(assemble(neighbour)):
                    continue
                if value == least:
                    checker.accepts(neighbour)
                else:
                    checker.refuses(neighbour)
                    pairs += 1
    # The mixture is fixed by the seed. This fails only if somebody changes the generator so that it proves little.
    assert good >= 15 and bad >= 40 and pairs >= 10, f"seed {seed}: {good} good, {bad} bad, {pairs} pairs"
