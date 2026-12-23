"""python -m model --program FILE[@BASE] ... --pins FILE --host FILE --cycles N --out FILE"""
import argparse
import sys
from pathlib import Path
from typing import NoReturn

from .chip import Chip
from .inputs import InputError, decimal, read_host, read_pins, read_programs


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise InputError(message)


def main() -> int:
    parser = _Parser(prog="model", allow_abbrev=False)
    parser.add_argument("--program", action="append", required=True, metavar="FILE[@BASE]")
    for name in ("--pins", "--host", "--cycles", "--out"):
        parser.add_argument(name, required=True)
    try:
        options = parser.parse_args()
        cycles = decimal(options.cycles, "--cycles", "N")
        if cycles < 1:
            raise InputError("--cycles: N must be at least 1")
        program = read_programs(options.program)
        pins = read_pins(options.pins, cycles)
        host = read_host(options.host, cycles)
        records = Chip(program, pins, host).simulate(cycles)
        try:
            Path(options.out).write_bytes("".join(f"{record}\n" for record in records).encode("ascii"))
        except (OSError, ValueError) as error:
            raise InputError(f"{options.out}: cannot be written: {error}") from error
    except InputError as error:
        print(" ".join(str(error).splitlines()), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
