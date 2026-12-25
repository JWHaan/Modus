"""W12: what test_data.py and test_certificates.py share. In a module with a name of its own, because one pytest process may load the `conftest` of several packages."""
from __future__ import annotations

import w12_host
from oracle.judge import judge
from oracle.trace import PinTrace

I2C_100K = {40: 250, 30: 150, 50: 50, 90: 300, 60: 300}  # LOW - OFS, HIGH / 2, OFS, LOW, HIGH: from 90/60/50 to 300/300/50


# Each rate that the host may set, by test/programs/README.md: cycles per bit, cycles in half a clock period, kHz. The first number is the one that the program is assembled for.
RATES = {"uart": [521, *range(60, 521)], "spi": [15, *range(8, 15)], "i2c": [400, 100]}


def change(name: str, rate: int):
    """What the host does for this rate: a function from the assembled value of an `LDW ... in` to the new one, or to None if the README does not name the assembled value.

    The tests set every rate through this function, so none of them can use a rate that test_rates_can_be_changed_and_stay_certified does not check."""
    assert rate in RATES[name], f"{name}: the rate {rate} is not in RATES"
    if name == "i2c":
        return I2C_100K.get if rate == 100 else {v: v for v in I2C_100K}.get
    return lambda value: w12_host.scaled(value, RATES[name][0], rate)


def accept(levels: dict[str, list[int]], check: dict, quiet: list[str], what: str) -> None:
    others = {"id": "others", "protocol": "quiet", "pins": {"all": quiet}, "config": {"level": 1}}
    findings = judge({"name": "random", "checks": [{"id": "bus", **check}, others]}, PinTrace.from_levels(levels))
    text = "\n".join(f"{f['code']} in cycle {f['cycle'] - 1}: {f['message']}; expected {f['expected']}, got {f['actual']}\n{f['window']}" for f in findings)
    assert not findings, f"{what}\n{text}"
