"""Reference waveforms of a 1-Wire line, written from the sheet without any code of the checker or the device.

A wave is a list of steps (who, cycles): who pulls the line low, "h" the host, "d" the device, "b" both, "-" nobody.
"""
from __future__ import annotations

US = 60  # cycles
PIN = 4

NOMINAL = {"reset": 500 * US, "wait": 30 * US, "presence": 120 * US, "after": 350 * US, "one": 6 * US, "zero": 60 * US,
           "read": 6 * US, "hold": 30 * US, "slot": 70 * US, "idle": 200, "tail": 100 * US}


def crc8(data: list[int]) -> int:
    """The bitwise method of the sheet, on the bits of one long number."""
    register = 0
    stream = "".join(f"{byte:08b}"[::-1] for byte in data)
    for bit in stream:
        feedback = int(bit) ^ (register % 2)
        register = register // 2 ^ (0x8C if feedback else 0)
    return register


def steps(transactions: list[dict], **changed: int) -> list[tuple[str, int]]:
    """Each transaction is {"presence": bool, "ops": [("w" or "r", [bytes]) or ("s", "0001")]}; "s" are status slots."""
    t = {**NOMINAL, **changed}
    out = [("-", t["idle"])]
    for one in transactions:
        out.append(("h", t["reset"]))
        if one["presence"]:
            out += [("-", t["wait"]), ("d", t["presence"]), ("-", t["after"])]
        else:
            out.append(("-", t["wait"] + t["presence"] + t["after"]))
        for kind, data in one.get("ops", []):
            bits = data if kind == "s" else "".join(f"{byte:08b}"[::-1] for byte in data)
            for bit in bits:
                out += slot("w" if kind == "w" else "r", bit, t)
    return [*out, ("-", t["tail"])]


def slot(kind: str, bit: str, t: dict) -> list[tuple[str, int]]:
    if kind == "w":
        low = t["one"] if bit == "1" else t["zero"]
        return [("h", low), ("-", t["slot"] - low)]
    if bit == "1":
        return [("h", t["read"]), ("-", t["slot"] - t["read"])]
    return [("h", 1), ("b", t["read"] - 1), ("d", t["hold"] - t["read"]), ("-", t["slot"] - t["hold"])]


def levels(wave: list[tuple[str, int]], reset_cycles: int = 3) -> dict[str, list[int]]:
    who = "-" * reset_cycles + "".join(w * n for w, n in wave)
    host, device = [int(w in "hb") for w in who], [int(w in "db") for w in who]
    return {"rst_n": [0] * reset_cycles + [1] * (len(who) - reset_cycles), f"uio[{PIN}]": [int(w == "-") for w in who],
            f"uio_oe[{PIN}]": host, f"uio_out[{PIN}]": [0] * len(who), f"peer_oe[{PIN}]": device}
