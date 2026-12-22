"""Shared result types. Every gate returns a GateResult; anything but PASS blocks."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

PASS = "pass"
FAIL = "fail"  # the candidate is wrong
ERROR = "error"  # the check itself could not run; blocks exactly like FAIL

_XML_BAD = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd]")


@dataclass
class Finding:
    code: str  # stable, upper snake case, e.g. UART_BIT_TIMING
    message: str  # one sentence a person can act on
    file: str | None = None  # repo-relative
    line: int | None = None
    cycle: int | None = None
    signal: str | None = None
    expected: object = None
    actual: object = None
    scenario: str | None = None
    window: str | None = None  # small ASCII waveform or log excerpt


@dataclass
class GateResult:
    gate: str
    status: str
    findings: list[Finding] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    artifacts: list[str] = field(default_factory=list)
    duration_s: float = 0.0

    def __post_init__(self) -> None:
        if self.status not in (PASS, FAIL, ERROR):
            raise ValueError(f"unknown gate status {self.status!r}")
        if self.status == PASS and self.findings:
            raise ValueError(f"gate {self.gate} cannot pass with findings")

    @property
    def ok(self) -> bool:
        return self.status == PASS

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "GateResult":
        d = dict(d)
        d["findings"] = [Finding(**f) for f in d.get("findings", [])]
        return cls(**d)


def verdict(results: list[GateResult], required: list[str]) -> bool:
    """True only if every required gate ran exactly once and passed. An empty set never passes."""
    names = [r.gate for r in results]
    return bool(required) and sorted(names) == sorted(required) and all(r.ok for r in results)


def write_json(results: list[GateResult], path: Path) -> None:
    path.write_text(json.dumps([r.to_dict() for r in results], indent=2, default=str) + "\n")


def write_junit(results: list[GateResult], path: Path) -> None:
    def clean(text: object) -> str:
        return _XML_BAD.sub("?", str(text))

    suite = ET.Element(
        "testsuite",
        name="modus-factory",
        tests=str(len(results)),
        failures=str(sum(r.status == FAIL for r in results)),
        errors=str(sum(r.status == ERROR for r in results)),
    )
    for r in results:
        case = ET.SubElement(suite, "testcase", classname="gate", name=r.gate, time=f"{r.duration_s:.3f}")
        if not r.ok:
            first = r.findings[0].message if r.findings else "no finding recorded"
            node = ET.SubElement(case, "failure" if r.status == FAIL else "error", message=clean(first))
            node.text = clean("\n".join(f"{f.code}: {f.message}" for f in r.findings))
    ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)
