"""The quick part of the checks, for test/timing/test_method.py: it calls this file as a program, never imports it, and judges the JSON.

    fast.py proof OUT                 all queries of lemmas.py and step_proof.py, and five planted wrong rules
    fast.py copy FOLDER [BUG]         writes the copy of the assembler with the printer, and with a planted bug of rust_side.py, to FOLDER/tools/asm
    fast.py closure PROGRAM           sources on stdin, separated by a zero byte: what the built copy finds, and what the closure checker says
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

import checker
import lemmas
import rules
import rust_side
import solve
import step_proof

# One for each part of the rules: a limit, the bounds after an instruction, the registers, where execution can go, where paths meet.
WRONG_RULES = ["set_latest_minus_1", "wait_max_4", "ldw_range_is_its_low_end", "djnz_only_target", "join_with_min"]


def proof(out: str) -> dict:
    solve.OUT = Path(out)
    table = yaml.safe_load((solve.ROOT / "spec/isa.yaml").read_text())["instructions"]
    caught = {}
    for rules.BUG in WRONG_RULES:
        rules.BUGS_SEEN.clear()
        queries = [(f"{rules.BUG}_{q[0]}", *q[1:]) for q in step_proof.queries() if q[0].endswith("_z3")]
        assert rules.BUG in rules.BUGS_SEEN, f"rules.py has no place for the wrong rule {rules.BUG}"
        caught[rules.BUG] = [q[0] for q, answer in zip(queries, solve.run([q[:3] for q in queries]), strict=True) if answer == "sat"]
    rules.BUG = None
    return {
        "same_encodings": {i["name"]: i["encoding"] for i in table} == {k: e.replace(" ", "") for k, e in rules.ENCODING.items()},
        "lemmas": solve.ask(lemmas.queries()), "numbers": lemmas.exhaustive()[:9], "step": solve.ask(step_proof.queries()), "caught": caught,
    }  # fmt: skip


def closure(program: str) -> list[dict | None]:
    """For each source null if the assembler refuses it, else its words and for each entry the broken conditions and the greatest start lags."""
    answers = []
    for found in rust_side.dump(Path(program), sys.stdin.read().split("\0")):
        entries = []
        for words, entry, loads, states in checker.from_dump(found) if found else ():
            lags = {}
            for address, (high, _, ranges, _) in states.items():
                kind, f = rules.decode(words[address])
                if kind in ("SET", "OUT", "WAIT"):
                    lags[address] = None if high is None else high + 4 - (ranges[f["s"] + 4][0] if f["s"] else 0)
            entries.append({"entry": entry, "addresses": len(states), "lags": lags, "broken": checker.check(words, entry, loads, states)[:5]})
        answers.append({"words": found["words"], "entries": entries} if found else None)
    return answers


if __name__ == "__main__":
    command, *arguments = sys.argv[1:]
    if command == "copy":
        rust_side.copy(Path(arguments[0]), *arguments[1:])
    else:
        print(json.dumps({"proof": proof, "closure": closure}[command](*arguments)))
