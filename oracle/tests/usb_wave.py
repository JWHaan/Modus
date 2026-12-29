"""Reference packets of low-speed USB, written from the sheet without any code of the checker.

A wave is a list of pieces (cycles, state): "J", "K", "0" (both low), "1" (both high) and "-" (nobody drives). The CRC is worked out as a division
of polynomials, not as a shift register.
"""
from __future__ import annotations

DP, DM = 4, 5
Piece = tuple[int, str]


def bits_of(value: int, width: int) -> str:
    return "".join("1" if value & 1 << k else "0" for k in range(width))


def remainder(bits: str, width: int, polynomial: int) -> int:
    """(bits x^width + all ones above the message) modulo the polynomial, over GF(2)."""
    value = int(bits + "0" * width, 2) if bits else 0
    value ^= ((1 << width) - 1) << len(bits) if bits else (1 << width) - 1
    full = 1 << width | polynomial
    while value.bit_length() > width:
        value ^= full << value.bit_length() - width - 1
    return value


def check_bits(bits: str, width: int) -> str:
    left = remainder(bits, width, {5: 0x05, 16: 0x8005}[width])
    return format(left ^ (1 << width) - 1, f"0{width}b")


def pid(code: int) -> str:
    return bits_of(code | (15 - code) << 4, 8)


def token(code: int, address: int, endpoint: int) -> str:
    body = bits_of(address, 7) + bits_of(endpoint, 4)
    return pid(code) + body + check_bits(body, 5)


def data(code: int, values: list[int]) -> str:
    body = "".join(bits_of(v, 8) for v in values)
    return pid(code) + body + check_bits(body, 16)


def stuff(bits: str) -> str:
    out = ""
    for bit in bits:
        out += bit
        if out.endswith("111111"):
            out += "0"
    return out


def on_wire(packet: str) -> str:
    return stuff("00000001" + packet)


def pieces(wire: str, bit: int = 40, rest: int = 40, se0: int = 80, last: int = 40) -> list[Piece]:
    """NRZI: a 0 changes the state, a 1 keeps it."""
    out: list[Piece] = [(rest, "J")]
    state = "J"
    for b in wire:
        state = state if b == "1" else "K" if state == "J" else "J"
        out.append((bit, state))
    return [*out, (se0, "0"), (last, "J")]


def levels(given: list[Piece]) -> dict[str, list[int]]:
    states = "---" + "".join(state * cycles for cycles, state in given)
    n = len(states)
    oe = [int(s != "-") for s in states]
    dp, dm = [int(s in "K1") for s in states], [int(s in "J1") for s in states]
    wave = {"rst_n": [0] * 3 + [1] * (n - 3)}
    for pin, line in ((DP, dp), (DM, dm)):
        wave |= {f"uio[{pin}]": [v if e else 1 for v, e in zip(line, oe)], f"uio_oe[{pin}]": list(oe), f"uio_out[{pin}]": line, f"peer_oe[{pin}]": [0] * n}
    return wave
