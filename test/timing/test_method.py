"""W4: the machine-checked proof of the timing method (formal/method), and that it is about the analysis of this assembler.

formal/method proves for all programs: if an annotation is closed under the rules of section 7.3, no timed instruction is late. Here its
solver queries run again, and its closure checker looks at what this assembler found for the shipped programs and for random ones.

Bugs: a rule in timing.rs that lets a late program pass, even if w4_rules.py has the same mistake; a proof or a checker that would pass
anything. Five wrong rules and three wrong assemblers are planted for that. The full run is in formal/method/README.md.
"""
from __future__ import annotations

import json
import random

import pytest
from w4_random import program as random_program

from factory import testing

SOURCES = 1500  # about a quarter is accepted
COMPARED = 400  # of these, the unchanged assembler must say the same as the copy that prints
WRONG_ASSEMBLERS = ["wait_max_4", "djnz_no_write", "join_with_min"]  # planted by formal/method/rust_side.py


def method(*arguments: object, stdin: str | None = None) -> str:
    done = testing.run_tool(testing.candidate_root(), ["formal/method/fast.py", *map(str, arguments)], stdin=stdin, timeout=300)
    assert done.returncode == 0, f"fast.py {arguments[0]} ended with {done.returncode}: {(done.stderr + done.stdout)[-3000:]}"
    return done.stdout


@pytest.fixture(scope="module")
def shipped() -> dict[str, str]:
    return {p.name: p.read_text() for p in sorted((testing.candidate_root() / "programs").glob("*.asm"))}


@pytest.fixture(scope="module")
def sources(shipped) -> list[str]:
    rng = random.Random(77)
    return [*shipped.values(), *("\n".join(random_program(rng)) + "\n" for _ in range(SOURCES))]


@pytest.fixture(scope="module")
def look(tmp_path_factory, sources):
    """Builds a copy of the assembler that prints its analysis, perhaps with a planted bug, and checks all sources with it."""

    def look(*bug: str) -> list[dict | None]:
        folder = tmp_path_factory.mktemp("copy")
        method("copy", folder, *bug)
        answers = json.loads(method("closure", testing.build_assembler(folder, folder / "build"), stdin="\0".join(sources)))
        assert len(answers) == len(sources)
        return answers

    return look


@pytest.fixture(scope="module")
def true_copy(look):
    return look()


def broken(answer: dict) -> list[str]:
    return [text for entry in answer["entries"] for text in entry["broken"]]


def test_the_proof(tmp_path):
    found = json.loads(method("proof", tmp_path))
    assert found["same_encodings"], "formal/method/rules.py and spec/isa.yaml have different encodings"
    # 48 and 126 when this was written. Fewer means that a part of the proof is gone.
    for part, least in (("lemmas", 48), ("step", 126)):
        count, wrong = found[part]
        assert count >= least and not wrong, f"{part}: {count} queries, wrong answers: {wrong}"
    assert not found["numbers"], f"facts about 16-bit numbers that are false: {found['numbers']}"
    assert len(found["caught"]) == 5
    missed = [rule for rule, queries in found["caught"].items() if not queries]
    assert not missed, f"the proof also passes with these wrong rules: {missed}"


def test_shipped_and_random_programs_are_closed(shipped, sources, true_copy):
    refused = [name for name, answer in zip(shipped, true_copy) if not answer or not answer["entries"]]
    assert shipped and not refused, f"programs/ without a checked entry: {refused or 'all, there are no programs'}"
    accepted = [(source, answer) for source, answer in zip(sources, true_copy, strict=True) if answer and answer["entries"]]
    assert len(accepted) >= 300, f"only {len(accepted)} accepted programs"
    assert all(entry["addresses"] for _, answer in accepted for entry in answer["entries"])
    wrong = [(source, broken(answer)) for source, answer in accepted if broken(answer)]
    assert not wrong, f"{len(wrong)} accepted programs are not closed under section 7.3, the first: {wrong[0][1]}\n{wrong[0][0]}"


def test_the_copy_is_the_shipped_assembler(checker, sources, true_copy):
    """The printer sits in a copy. Verdict, words and start_lag_max must be those of the assembler itself."""
    events = 0
    for source, answer in list(zip(sources, true_copy, strict=True))[:COMPARED]:
        folder = checker.folder()
        (folder / "in.asm").write_text(source)
        done = checker.run(folder)
        assert (done.returncode == 0) == bool(answer), f"exit code {done.returncode}, the copy: {answer}\n{done.stderr}\n{source}"
        if not answer:
            continue
        assert [int(word, 16) for word in (folder / "out.hex").read_text().split()] == answer["words"], source
        threads = json.loads((folder / "out.cert.json").read_text())["threads"]
        certified = [(t["entry"], {str(e["address"]): e["start_lag_max"] for e in t["events"]}) for t in threads]
        assert certified == [(e["entry"], e["lags"]) for e in answer["entries"]], source
        events += sum(len(lags) for _, lags in certified)
    assert events >= 200, f"only {events} events compared"


@pytest.mark.parametrize("bug", WRONG_ASSEMBLERS)
def test_a_wrong_assembler_is_caught(look, true_copy, bug):
    answers = [(wrong, true) for wrong, true in zip(look(bug), true_copy, strict=True) if wrong and wrong["entries"]]
    assert any(broken(wrong) for wrong, _ in answers), f"{bug}: the checker accepts all {len(answers)} annotations"
    slipped = [wrong for wrong, true in answers if not true and not broken(wrong)]
    assert not slipped, f"{bug}: {len(slipped)} programs that only the wrong assembler accepts pass the checker, the first: {slipped[0]}"
