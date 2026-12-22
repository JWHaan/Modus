"""python -m oracle judge SCENARIO.yaml DUMP.vcd --json OUT.json --junit OUT.xml

Exit code 0: accepted. 1: rejected. 2: could not judge.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import yaml

from oracle.check import ConfigError
from oracle.judge import SIGNALS, judge_by_check
from oracle.trace import PinTrace

ACCEPTED, REJECTED, ERROR = 0, 1, 2


class _Loader(yaml.SafeLoader):
    """Refuses a key that is written twice. YAML would keep the last one and drop, say, a list of checks."""

    def compose_mapping_node(self, anchor: str | None) -> yaml.MappingNode:
        node = super().compose_mapping_node(anchor)
        seen = []
        for key, _ in node.value:
            if key.value in seen:
                raise ConfigError(f"line {key.start_mark.line + 1} repeats the key {key.value!r}")
            seen.append(key.value)
        return node


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="oracle", description="Judge a waveform against a scenario.")
    command = parser.add_subparsers(dest="command", required=True).add_parser("judge")
    command.add_argument("scenario", type=Path)
    command.add_argument("dump", type=Path)
    command.add_argument("--json", type=Path)
    command.add_argument("--junit", type=Path)
    args = parser.parse_args(argv)
    reports = [p for p in (args.json, args.junit) if p]
    try:
        for path in reports:
            path.unlink(missing_ok=True)  # a stale report must not survive a crash
        by_check = judge_by_check(yaml.load(args.scenario.read_text(), _Loader), PinTrace.from_vcd(args.dump, signals=SIGNALS))
        error = None
    except Exception as e:  # whatever went wrong, the design was not judged
        by_check, error = {}, f"{type(e).__name__}: {e}"

    findings = [f for fs in by_check.values() for f in fs]
    if error:  # an empty list would read as accepted
        findings = [{"code": "ORACLE_ERROR", "message": error, "file": None, "line": None, "cycle": None, "signal": None,
                     "expected": None, "actual": None, "scenario": None, "window": None}]
    code = ERROR if error else REJECTED if findings else ACCEPTED
    verdict = {ACCEPTED: "accepted", REJECTED: "rejected", ERROR: "error"}[code]
    try:
        if args.json:
            args.json.write_text(json.dumps({"verdict": verdict, "error": error, "findings": findings}, indent=2) + "\n")
        if args.junit:
            _write_junit(args.junit, by_check, error)
    except Exception as e:
        print(f"oracle: cannot write the report: {e}", file=sys.stderr)
        return ERROR
    for f in findings if not error else []:
        print(f"{f['code']} at cycle {f['cycle']}: {f['message']}\n{f['window']}\n")
    print(f"oracle: {verdict}" + (f": {error}" if error else ""))
    return code


def _write_junit(path: Path, by_check: dict[str, list[dict]], error: str | None) -> None:
    suite = ET.Element("testsuite", name="oracle", tests=str(len(by_check) or 1),
                       failures=str(sum(map(bool, by_check.values()))), errors=str(int(error is not None)))
    if error:
        ET.SubElement(ET.SubElement(suite, "testcase", classname="oracle", name="judge"), "error", message=error)
    for check_id, findings in by_check.items():
        case = ET.SubElement(suite, "testcase", classname="oracle", name=check_id)
        if findings:
            node = ET.SubElement(case, "failure", message=findings[0]["message"])
            node.text = "\n\n".join(f"{f['code']}: {f['message']}\n{f['window']}" for f in findings)
    ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
