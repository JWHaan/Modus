# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
"""Magic's report against the signed list: only the errors of the two memories, in their places, all of them.

The list is Magic's own report of trial layout 3 (26 Dec 2026).
"""

import importlib.util
import json
import re
from types import SimpleNamespace

import pytest
from test_steps import plugin  # noqa: F401
from world import PLUGIN, H, W

SOURCE = (PLUGIN / "known_errors.py").read_text()
LIST = (PLUGIN / "known_magic_errors.rpt").read_text()
TOTAL = 58587
METAL = "Metal2 minimum area < 5760 (M2.d)"
RULE = f"{'-' * 40}\n"
PLACES = {name: tuple(round(v * 1000) for v in i["location"]) for m in json.loads((PLUGIN / "config_fragment.json").read_text())["MACROS"].values() for name, i in m["instances"].items()}


def load(source=SOURCE):
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("known_errors", None))
    exec(compile(source, "known_errors.py", "exec"), module.__dict__)
    return module


ke = load()
_, KNOWN, _ = ke.read_report(LIST)


def write(boxes, cell="tt_um_jwhaan_modus", count=None):
    """A report as drc.tcl of LibreLane writes it."""
    text = f"{cell}\n{RULE}"
    for rule, found in boxes.items():
        text += f"{rule}\n{RULE}" + "".join(" " + " ".join(f"{v / 1000:.3f}um" for v in box) + "\n" for box in found) + RULE
    count = sum(map(len, boxes.values())) if count is None else count
    return text + f"[INFO] COUNT: {count}\n[INFO] Should be divided by 3 or 4\n\n"


def changed(rule=METAL, add=(), drop=()):
    found = [box for box in KNOWN.get(rule, []) if box not in drop]
    return {**KNOWN, rule: [*found, *add]}


def test_the_list_holds_only_errors_inside_the_memories():
    """So it can never forgive an error of our own logic. 29,293 boxes in one memory, 29,294 in the other."""
    count = dict.fromkeys(PLACES, 0)
    for found in KNOWN.values():
        for box in found:
            inside = [n for n, (x, y) in PLACES.items() if x <= box[0] and y <= box[1] and box[2] <= x + W and box[3] <= y + H]
            assert len(inside) == 1, box
            count[inside[0]] += 1
    assert count == {"u_pmem": 29293, "u_dmem": 29294} and sum(count.values()) == TOTAL
    assert write(KNOWN) == LIST


def test_the_memories_swapped_give_no_difference():
    """Real variation: Magic cut 9 and 10 boxes differently in the two memories. The area is the same, so nothing is reported."""
    step = PLACES["u_dmem"][0] - PLACES["u_pmem"][0]
    middle = PLACES["u_dmem"][0]
    swapped = {rule: [(b[0] + d, b[1], b[2] + d, b[3]) for b in found for d in [-step if b[0] >= middle else step]] for rule, found in KNOWN.items()}
    assert {r: set(f) for r, f in swapped.items()} != {r: set(f) for r, f in KNOWN.items()}
    assert ke.compare(write(swapped), LIST) == ([], [])


FIRST = KNOWN[METAL][0]
LEFT = (FIRST[0] - 5, FIRST[1], FIRST[2], FIRST[3])
LOGIC = (900000, 400000, 900160, 400160)  # in our own logic
ALONE = next(b for b in KNOWN[METAL] if sum(b[0] < c[2] and c[0] < b[2] and b[1] < c[3] and c[1] < b[3] for c in KNOWN[METAL]) == 1)
HALVES = [(ALONE[0], ALONE[1], ALONE[0] + 5, ALONE[3]), (ALONE[0] + 5, ALONE[1], ALONE[2], ALONE[3])]
EDGE = next(b for b in KNOWN[METAL] if b[0] // ke.TILE < b[2] // ke.TILE and b[1] // ke.TILE == b[3] // ke.TILE)
WIDE = (EDGE[0], EDGE[1], EDGE[2] + 5, EDGE[3])  # its part in the first square of the search is known, the rest is not
TINY = (ALONE[0], ALONE[1], ALONE[0] + 1, ALONE[1] + 1)


# Planted bugs are tried on a part of the list, because each needs the whole table again.
PART = {rule: sorted({*found[:60], *([ALONE, EDGE] if rule == METAL else [])}) for rule, found in KNOWN.items()}


def differences(module, known=KNOWN):
    """(new, missing) for each changed report."""

    def changed(rule=METAL, add=(), drop=()):
        return {**known, rule: [*(box for box in known[rule] if box not in drop), *add]}

    reports = {
        "nothing changed": known,
        "in our logic": changed(add=[LOGIC]),
        "in a memory, another place": changed(add=[(300000, 100000, 300160, 100160)]),
        "one error 5 nm larger": changed(add=[LEFT], drop=[FIRST]),
        "a new rule at a known place": {**known, "Metal4 spacing < 210 (M4.b)": [FIRST]},
        "a known rule at the place of another": changed("Can't overlap those layers", add=[ALONE]),
        "one error gone": changed(drop=[ALONE]),
        "one error cut in two": changed(add=HALVES, drop=[ALONE]),
        "a half gone": changed(add=HALVES[:1], drop=[ALONE]),
        "a rule gone": {r: f for r, f in known.items() if r != METAL},
        "over a large area": changed(add=[(0, 0, 1724160, 710640)]),
        "a square nanometre outside": changed(add=[(900000, 400000, 900001, 400001)]),
        "a known place, again": changed(add=[TINY]),
        "beyond the edge of a square": changed(add=[WIDE]),
    }
    listed = write(known)
    return {name: tuple(map(len, module.compare(write(boxes), listed))) for name, boxes in reports.items()}


def wanted(known=KNOWN):
    return {**WANTED, "a rule gone": (0, len(set(known[METAL])))}


WANTED = {
    "nothing changed": (0, 0),
    "in our logic": (1, 0),
    "in a memory, another place": (1, 0),
    "one error 5 nm larger": (1, 0),
    "a new rule at a known place": (1, 0),
    "a known rule at the place of another": (1, 0),
    "one error gone": (0, 1),
    "one error cut in two": (0, 0),
    "a half gone": (0, 1),
    "a rule gone": None,
    "over a large area": (1, 0),
    "a square nanometre outside": (1, 0),
    "a known place, again": (0, 0),
    "beyond the edge of a square": (1, 0),
}


def test_every_difference_is_seen():
    """On the whole list, and on the part that the planted bugs are tried on."""
    assert differences(ke) == wanted()
    assert differences(ke, PART) == wanted(PART)


BAD = {
    "empty": "",
    "only a name": "tt_um_jwhaan_modus\n",
    "cut off in a list": LIST[: len(LIST) // 2],
    "cut off after a list": LIST[: LIST.index("[INFO]")],
    "wrong count": write(KNOWN, count=TOTAL - 1),
    "another cell": write(KNOWN, cell="tt_um_other"),
    "a line that is no box": LIST.replace(" 230.440um", " about 230.440um", 1),
    "a box without an area": write(changed(add=[(5, 5, 5, 9)])),
    "a rule without boxes": write({**KNOWN, "x": []}),
    "more after the count": LIST + "Metal1 width\n",
}


def refusals(module):
    accepted = []
    for name, text in BAD.items():
        try:
            module.compare(text, LIST)
        except module.ReportError:
            continue
        except Exception:  # a crash is no clear refusal
            pass
        accepted.append(name)
    return accepted


def test_unreadable_reports_are_refused():
    assert refusals(ke) == []


BUGS = {
    "missing places forgiven": ("for box in uncovered(listed.get(r, []), seen.get(r, []))]", "for box in []]"),
    "new places forgiven": ("for box in uncovered(seen.get(r, []), listed.get(r, []))]", "for box in []]"),
    "only listed rules looked at": ("sorted(set(seen) | set(listed))", "sorted(set(listed))"),
    "touching is enough": ("        if rest:\n", "        if rest == [piece]:\n"),
    "a side of the rest forgotten": ("parts = [(x0, y0, x1, b0), (x0, b1, x1, y1), (x0, b0, a0, b1), (a1, b0, x1, b1)]", "parts = [(x0, y0, x1, b0), (x0, b1, x1, y1), (a1, b0, x1, b1)]"),
    "text compared, not areas": ("for hole in index.get(tile, ()):", "for hole in ():"),
    "only the first square looked at": ("            return False\n    return True", "            return False\n        return True\n    return True"),
    "count not checked": ("or int(counted[1]) != total", ""),
    "cell not checked": ("if cell != known_cell:", "if False:"),
    "the end not checked": ("if any(line.strip()", "if False and any(line.strip()"),
    "rules mixed": ("uncovered(seen.get(r, []), listed.get(r, []))", "uncovered(seen.get(r, []), [b for f in listed.values() for b in f])"),
    "box without area accepted": ("if box[0] >= box[2] or box[1] >= box[3]:", "if False:"),
}


@pytest.mark.parametrize("name", BUGS)
def test_planted_bug(name):
    old, new = BUGS[name]
    assert SOURCE.count(old) == 1
    broken = load(SOURCE.replace(old, new))
    try:
        assert differences(broken, PART) != wanted(PART) or refusals(broken)
    except broken.ReportError:
        pass


@pytest.fixture
def step(plugin, tmp_path):  # noqa: F811
    """The step in a run directory, and a function that puts Magic's report there."""
    ours = tmp_path / "66-modus-comparemagicerrors"
    ours.mkdir()

    def run(text, count=None, folders=("65-magic-drc",)):
        for folder in folders:
            (tmp_path / folder / "reports").mkdir(parents=True, exist_ok=True)
            (tmp_path / folder / "reports" / "drc.magic.rpt").write_text(text)
        step = plugin.CompareMagicErrors({})
        step.step_dir = str(ours)
        count = int(re.search(r"COUNT: (\d+)", text)[1]) if count is None else count
        return step.run(SimpleNamespace(metrics={"magic__drc_error__count": count}))[1], (ours / "differences.txt").read_text()

    run.error = plugin.StepException
    return run


def test_step(step):
    name = "magic__drc_error__count"
    assert step(LIST) == ({name: 0, f"{name}__all": TOTAL, f"{name}__new": 0, f"{name}__missing": 0}, "")
    metrics, text = step(write(changed(add=[LOGIC], drop=[ALONE])))
    assert metrics == {name: 2, f"{name}__all": TOTAL, f"{name}__new": 1, f"{name}__missing": 1}
    assert text.splitlines()[0] == f"new: 900.000 400.000 900.160 400.160 um: {METAL}"
    assert text.splitlines()[1].startswith("missing: ")


def test_step_fails_when_nothing_is_known(step):
    with pytest.raises(step.error, match="found 0"):
        step(LIST, folders=())
    with pytest.raises(step.error, match="its report has"):
        step(LIST, count=TOTAL + 1)
    with pytest.raises(step.error, match="count does not say so"):
        step(LIST.replace("COUNT: 58587", "COUNT: 1"))
    with pytest.raises(step.error, match="found 2"):
        step(LIST, folders=("65-magic-drc", "80-magic-drc"))
