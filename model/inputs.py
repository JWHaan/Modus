"""The input files of the model: spec/architecture.md, "Trace", "Input"."""
import re
from pathlib import Path
from typing import NamedTuple

MEMORY_WORDS = 256
UNWRITTEN = 0xFFFF  # program words that no file gives

ACCESSES = ("pread", "pwrite", "dread", "dwrite")
_FIELDS = {
    "run": ("mask",),
    "entry": ("thread", "address"),
    "tx": ("thread", "word"),
    "rx": ("thread",),
    "stat": ("thread",),
    "clear": ("thread", "faults"),
    "pread": ("address",),
    "pwrite": ("address", "word"),
    "dread": ("address",),
    "dwrite": ("address", "word"),
}


class InputError(Exception):
    """A broken rule of the section "Trace". The message names the file and, if there is one, the line."""


class Action(NamedTuple):
    cycle: int
    kind: str
    values: tuple[int, ...]
    place: str  # FILE:LINE, for messages


def decimal(text: str, place: str, name: str) -> int:
    if not re.fullmatch("[0-9]{1,18}", text):
        raise InputError(f"{place}: {name} must be a decimal number, not {text!r}")
    return int(text)


def _digits(text: str, count: int, place: str, name: str) -> int:
    if not re.fullmatch(f"[0-9a-fA-F]{{{count}}}", text):
        raise InputError(f"{place}: {name} must have {count} hexadecimal digits, not {text!r}")
    return int(text, 16)


def _hexadecimal(text: str, highest: int, place: str, name: str) -> int:
    if not re.fullmatch("[0-9a-fA-F]+", text) or int(text, 16) > highest:
        raise InputError(f"{place}: {name} must be a hexadecimal number up to {highest:x}, not {text!r}")
    return int(text, 16)


def _lines(path: str) -> list[tuple[str, list[str]]]:
    """The place and the fields of each line that has any."""
    try:
        data = Path(path).read_bytes()
    except (OSError, ValueError) as error:
        raise InputError(f"{path}: cannot be read: {error}") from error
    found = []
    for number, raw in enumerate(data.split(b"\n"), 1):
        place = f"{path}:{number}"
        if not raw.isascii():
            raise InputError(f"{place}: the line is not ASCII text")
        fields = [field for field in raw.decode("ascii").split(";")[0].split(" ") if field]
        if fields:
            found.append((place, fields))
    return found


def read_programs(arguments: list[str]) -> list[int]:
    """The program memory made from all FILE[@BASE]."""
    memory = [UNWRITTEN] * MEMORY_WORDS
    owner: dict[int, str] = {}
    for argument in arguments:
        path, at, base = argument.rpartition("@") if "@" in argument else (argument, "", "0")
        address = decimal(base, path, "BASE")
        if address >= MEMORY_WORDS:
            raise InputError(f"{path}: BASE must be below {MEMORY_WORDS}, not {base}")
        for place, fields in _lines(path):
            if len(fields) != 1:
                raise InputError(f"{place}: expected one word")
            word = _digits(fields[0], 4, place, "a word")
            if address >= MEMORY_WORDS:
                raise InputError(f"{place}: the program does not fit into the memory")
            if address in owner:
                raise InputError(f"{place}: the address of this word is already used by {owner[address]}")
            memory[address], owner[address] = word, place
            address += 1
    return memory


def read_pins(path: str, cycles: int) -> dict[int, tuple[int, int]]:
    """Cycle: the levels of `ui_in` and of the outside of `uio` from then on."""
    levels: dict[int, tuple[int, int]] = {}
    last = -1
    for place, fields in _lines(path):
        if len(fields) != 3:
            raise InputError(f"{place}: expected CYCLE UI UIO")
        cycle = decimal(fields[0], place, "CYCLE")
        if not last < cycle < cycles:
            raise InputError(f"{place}: the cycles must rise and be below --cycles")
        levels[cycle] = _digits(fields[1], 2, place, "UI"), _digits(fields[2], 2, place, "UIO")
        last = cycle
    return levels


def _value(field: str, text: str, place: str) -> int:
    if field == "mask":
        return _digits(text, 1, place, "MASK")
    if field == "faults":
        bits = _digits(text, 2, place, "BITS")
        if bits > 0x1F:
            raise InputError(f"{place}: BITS has only the five faults, not {text!r}")
        return bits
    if field == "thread":
        thread = decimal(text, place, "the thread")
        if thread > 3:
            raise InputError(f"{place}: there is no thread {text}")
        return thread
    if field == "address":
        return _hexadecimal(text, 0xFF, place, "ADDR")
    return _hexadecimal(text, 0xFFFF, place, "WORD")


def read_host(path: str, cycles: int) -> list[Action]:
    actions: list[Action] = []
    earliest, earliest_run = 1, 1
    for place, (first, *rest) in _lines(path):
        cycle = decimal(first, place, "the cycle")
        if not rest or rest[0] not in _FIELDS:
            raise InputError(f"{place}: expected one of the actions {', '.join(_FIELDS)}")
        kind, *texts = rest
        names = _FIELDS[kind]
        if len(texts) != len(names):
            raise InputError(f"{place}: {kind} has the wrong number of fields")
        values = tuple(_value(name, text, place) for name, text in zip(names, texts))
        if cycle >= cycles:
            raise InputError(f"{place}: the cycle must be below --cycles")
        if cycle < earliest:
            raise InputError(f"{place}: too early, the first cycle allowed here is {earliest}")
        earliest = cycle + 2
        if kind == "run":
            if cycle < earliest_run:
                raise InputError(f"{place}: too soon after the last run, the first cycle allowed here is {earliest_run}")
            earliest_run = cycle + 8
        if kind in ACCESSES:
            if cycle + 40 > cycles:
                raise InputError(f"{place}: an access to a memory needs 40 cycles before the end of the run")
            earliest = cycle + 40
        actions.append(Action(cycle, kind, values, place))
    return actions
