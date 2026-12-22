"""spec: the instruction set, the bit budgets, the seven design questions and the module interfaces.

`cycles` of an instruction is the number of clocks from its start to the start of the next
instruction of the same thread, when it does not wait. It is a multiple of `thread_period_clocks`,
because a thread can only start an instruction in its own slot.

A loop in budgets.yaml carries one bit. Its path is every instruction that one bit costs. The gate
recomputes the clocks per bit from the two rates, and the slots the path needs from isa.yaml.
"""
from __future__ import annotations

import re
from itertools import combinations
from pathlib import Path

from factory.gates.common import Context, Report, gate, read_text, read_yaml
from factory.result import Finding

ISA, BUDGETS, ARCHITECTURE = "spec/isa.yaml", "spec/budgets.yaml", "spec/architecture.md"
GROUPS = ("time", "pin_out", "pin_in", "edges", "shift", "compute", "flow", "data")
_INSTRUCTION = {"name", "group", "encoding", "operands", "cycles", "description"}
_LOOP = {"bit_rate_hz", "clock_hz", "max_error_ppm", "path", "notes"}
_PIN_GROUPS = {"pin_out", "pin_in", "edges", "shift"}
# Lowest rate worth budgeting (None: only this exact rate) and largest rate error a peer accepts.
# UART 115,200 baud is the example of HANDOFF.md section 4; I2C standard mode is 100 kHz; low-speed
# USB is 1.5 Mbit/s with 1.5 % tolerance. 2 % is the clock error that receivers are tested with.
LOOPS = {
    "uart_tx": (115_200, 20_000),
    "uart_rx": (115_200, 20_000),
    "spi_controller": (1, 20_000),
    "i2c_controller": (100_000, 20_000),
    "usb_low_speed": (1_500_000, 15_000),
}
MIN_WORDS = 40
INTERFACES = "Module interfaces"
_UNDECIDED = re.compile(r"\b(TBD|TODO|unclear)\b", re.I)


@gate
def run(ctx: Context, report: Report) -> list[Finding]:
    isa = read_yaml(ctx.root, ctx.root / ISA)
    findings = check_isa(isa)
    if findings:
        return findings  # budgets computed from a broken instruction set mean nothing
    budgets = read_yaml(ctx.root, ctx.root / BUDGETS)
    report.metrics["instructions"] = len(isa["instructions"])
    findings += _check_budgets(isa, budgets, ctx.policy["chip"]["clock_hz"], report)
    findings += _check_architecture(ctx.root)
    return findings


def _positive(value: object) -> bool:
    return type(value) is int and value > 0


def check_isa(isa: dict) -> list[Finding]:
    """What is wrong with an instruction set. Everything made from isa.yaml needs an empty answer."""
    found: list[Finding] = []

    def bad(code: str, message: str) -> None:
        found.append(Finding(code, message, ISA))

    if isa.get("word_bits") != 16:
        bad("ISA_WORD_BITS", "word_bits must be 16")
    for key in ("threads", "thread_period_clocks"):
        if not _positive(isa.get(key)):
            bad("ISA_FIELD", f"{key} must be a positive integer")
    instructions = isa.get("instructions")
    if not isinstance(instructions, list) or not instructions:
        bad("ISA_EMPTY", "instructions must be a non-empty list")
        return found
    for index, instruction in enumerate(instructions):
        for code, message in _check_instruction(instruction, isa.get("thread_period_clocks")):
            name = instruction.get("name") if isinstance(instruction, dict) else None
            bad(code, f"instruction {name or index}: {message}")
    if found:
        return found
    names = [i["name"] for i in instructions]
    for name in sorted({n for n in names if names.count(n) > 1}):
        bad("ISA_DUPLICATE", f"two instructions are called {name}")
    for group in GROUPS:
        if group not in {i["group"] for i in instructions}:
            bad("ISA_GROUP_MISSING", f"no instruction in group {group}")
    for a, b in combinations(instructions, 2):
        if word := common_word(a["encoding"], b["encoding"]):
            bad("ISA_OVERLAP", f"{a['name']} and {b['name']} both match the word {word}")
    return found


def _check_instruction(item: object, period: object) -> list[tuple[str, str]]:
    if not isinstance(item, dict) or not _INSTRUCTION <= set(item) <= _INSTRUCTION | {"words"}:
        return [("ISA_FIELD", f"needs exactly {sorted(_INSTRUCTION)}, and may add words")]
    problems = []
    if not isinstance(item["name"], str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", item["name"]):
        problems.append(("ISA_FIELD", "name must be an identifier"))
    if item["group"] not in GROUPS:
        problems.append(("ISA_GROUP", f"group must be one of {', '.join(GROUPS)}"))
    if not isinstance(item["description"], str) or not item["description"].strip():
        problems.append(("ISA_FIELD", "description is empty"))
    if item.get("words", 1) not in (1, 2) or isinstance(item.get("words"), bool):
        problems.append(("ISA_FIELD", "words must be 1 or 2"))
    if not _positive(item["cycles"]) or (_positive(period) and item["cycles"] % period):
        problems.append(("ISA_CYCLES", f"cycles must be a positive multiple of thread_period_clocks ({period})"))
    encoding, operands = item["encoding"], item["operands"]
    if not isinstance(encoding, str) or not re.fullmatch(r"[01A-Za-z]{16}", encoding):
        problems.append(("ISA_ENCODING", "encoding must be text of 16 characters: 0, 1 or a field letter"))
    elif not isinstance(operands, dict) or not all(isinstance(v, str) and v.strip() for v in operands.values()):
        problems.append(("ISA_OPERANDS", "operands must describe each field letter"))
    elif set(operands) != set(encoding) - set("01"):
        problems.append(("ISA_OPERANDS", f"operands defines {sorted(map(str, operands))}, encoding uses"
                         f" {sorted(set(encoding) - set('01'))}"))  # fmt: skip
    return problems


def common_word(a: str, b: str) -> str | None:
    """A word that both encodings match, or None if some fixed bit tells them apart."""
    word = ""
    for x, y in zip(a, b, strict=True):
        if x in "01" and y in "01" and x != y:
            return None
        word += x if x in "01" else y if y in "01" else "0"
    return word


def _check_budgets(isa: dict, budgets: dict, clock_hz: int, report: Report) -> list[Finding]:
    loops = budgets.get("loops")
    if not isinstance(loops, dict) or set(loops) != set(LOOPS):
        return [Finding("BUDGET_LOOPS", f"loops must hold exactly {', '.join(LOOPS)}", BUDGETS)]
    period = isa["thread_period_clocks"]
    instructions = {i["name"]: i for i in isa["instructions"]}
    findings = []
    for name, loop in loops.items():
        problems, numbers = _check_loop(name, loop, instructions, period, clock_hz)
        findings += [Finding(code, f"loop {name}: {message}", BUDGETS) for code, message in problems]
        report.metrics[name] = numbers
    return findings


def _check_loop(
    name: str, loop: object, instructions: dict, period: int, clock_hz: int
) -> tuple[list[tuple[str, str]], dict]:
    if not isinstance(loop, dict) or set(loop) != _LOOP:
        return [("BUDGET_FIELD", f"needs exactly {sorted(_LOOP)}")], {}
    rate, limit, path = loop["bit_rate_hz"], loop["max_error_ppm"], loop["path"]
    if not _positive(rate) or type(limit) not in (int, float) or not 0 <= limit < 1e6:
        return [("BUDGET_FIELD", "bit_rate_hz must be a positive integer, max_error_ppm a number")], {}
    problems = []
    lowest, tolerance = LOOPS[name]
    if loop["clock_hz"] != clock_hz:
        problems.append(("BUDGET_CLOCK", f"clock_hz must be {clock_hz}, as in policy.yaml"))
    if rate < lowest or (name == "usb_low_speed" and rate != lowest):
        problems.append(("BUDGET_RATE", f"bit_rate_hz is {rate}, but this protocol needs {lowest}"))
    if limit > tolerance:
        problems.append(("BUDGET_RATE", f"max_error_ppm is {limit}, but a peer only accepts {tolerance}"))

    cycles_per_bit = max(1, round(clock_hz / rate))
    error_ppm = abs(clock_hz / cycles_per_bit - rate) / rate * 1e6
    if error_ppm > limit:
        problems.append(("BUDGET_RATE", f"{cycles_per_bit} cycles per bit is {error_ppm:.0f} ppm off, limit {limit}"))
    slots = cycles_per_bit // period
    if not isinstance(path, list) or not path or not all(
        isinstance(s, dict) and set(s) == {"instr", "count"} and _positive(s["count"]) for s in path
    ):
        return [*problems, ("BUDGET_PATH", "path must list {instr, count} with positive counts")], {}
    unknown = sorted({str(s["instr"]) for s in path} - set(instructions))
    if unknown:
        return [*problems, ("BUDGET_PATH", f"isa.yaml has no instruction {', '.join(unknown)}")], {}
    if not _PIN_GROUPS & {instructions[s["instr"]]["group"] for s in path}:
        problems.append(("BUDGET_PATH", "the path never touches a pin"))
    needed = sum(s["count"] * instructions[s["instr"]]["cycles"] // period for s in path)
    if needed > slots:
        problems.append(("BUDGET_OVERRUN", f"the path needs {needed} instruction slots, one bit has {slots}"))
    numbers = {
        "bit_rate_hz": rate, "cycles_per_bit": cycles_per_bit, "error_ppm": round(error_ppm, 1),
        "slots_per_bit": slots, "slots_needed": needed,
    }  # fmt: skip
    return problems, numbers


def _check_architecture(root: Path) -> list[Finding]:
    text = read_text(root, root / ARCHITECTURE)
    parts = re.split(r"^##[ \t]+(.*)$", text, flags=re.M)
    sections: dict[str, list[tuple[str, int]]] = {}
    interfaces = ""
    line = parts[0].count("\n") + 1
    for title, body in zip(parts[1::2], parts[2::2], strict=True):
        if match := re.match(r"Question (\d+)\b", title):
            sections.setdefault(match[1], []).append((body, line))
        elif title.strip() == INTERFACES:
            interfaces += body
        line += body.count("\n")
    findings = []
    if not re.search(r"\bsrc/[\w/]+\.s?v\b", interfaces) or _UNDECIDED.search(interfaces):
        message = f"`## {INTERFACES}` must fix the name, file in src/ and ports of each module: tests and proofs are written from it"
        findings.append(Finding("INTERFACES_OPEN", message, ARCHITECTURE))
    for number in map(str, range(1, 8)):
        found = sections.get(number, [])
        if len(found) != 1:
            message = f"needs one heading `## Question {number}`, has {len(found)}"
            findings.append(Finding("QUESTION_MISSING", message, ARCHITECTURE))
            continue
        body, line = found[0]
        words = len(re.findall(r"\w[\w'-]*", body))
        if words < MIN_WORDS:
            message = f"question {number} is answered in {words} words, {MIN_WORDS} are needed"
            findings.append(Finding("QUESTION_THIN", message, ARCHITECTURE, line))
        if hit := _UNDECIDED.search(body):
            message = f"question {number} is not decided: it says {hit[0]!r}"
            findings.append(Finding("QUESTION_OPEN", message, ARCHITECTURE, line))
    return findings
