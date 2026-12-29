"""Reference waveforms of PS/2, written from the sheet without any code of the checker or the host.

A wave is a list of pieces (cycles, who), and `who` names the lines that are pulled low meanwhile: "c" and "d" by the device, "C" and "D" by
the host. The times are cycles at 60 MHz: 2,400 are 40 us, 1,200 are 20 us.
"""
from __future__ import annotations

CLK, DATA = 2, 3
HALF, QUARTER = 2400, 1200
Piece = tuple[int, str]


def frame(byte: int, parity: int | None = None, stop: str = "1") -> str:
    """The 11 bits of a frame in the order on the wire. The parity makes the number of ones odd."""
    data = "".join("1" if byte & 1 << k else "0" for k in range(8))
    odd = (data.count("1") + 1) % 2 if parity is None else parity
    return f"0{data}{odd}{stop}"


def send(bits: str, low: int = HALF, high: int = HALF, setup: int = QUARTER, clocks: int = 11) -> list[Piece]:
    """The device sends: DATA moves `setup` cycles before CLK falls. After `clocks` clocks it stops with both lines released."""
    out = []
    for k, bit in enumerate(bits[:clocks]):
        d = "d" if bit == "0" else ""
        if k:
            out.append((high - setup, "d" if bits[k - 1] == "0" else ""))
        out += [(setup, d), (low, "c" + d)]
    return out


def ask(length: int = 7200, overlap: int = 600) -> list[Piece]:
    """The host stops the device and asks to send."""
    return [(length - overlap, "C"), (overlap, "CD")]


def receive(bits: str, wait: int = 3600, low: int = HALF, high: int = HALF, hold: int = 60, setup: int = QUARTER, release: int = QUARTER) -> list[Piece]:
    """`bits` are the 11 bits of the frame of the host, or more if DATA is still low where the stop bit belongs. The device makes as many clocks
    and acknowledges in the last one. A `hold` above `low` moves DATA after the rising edge."""
    line = ["D" if b == "0" else "" for b in bits]
    out = [(wait, line[0])]
    last = len(bits) - 2
    for k in range(last + 1):
        late = max(hold - low, 0)
        out += [(hold, "c" + line[k]), (low - hold, "c" + line[k + 1])] if hold <= low else [(low, "c" + line[k]), (late, line[k])]
        out += [(high - late, line[k + 1])] if k < last else [(high - late - setup, line[k + 1]), (setup, "d" + line[k + 1])]
    return [*out, (low, "cd"), (release, "d")]


def levels(pieces: list[Piece]) -> dict[str, list[int]]:
    reset = 3
    sides = {name: [0] * reset for name in "cdCD"}
    for cycles, who in pieces:
        for name in "cdCD":
            sides[name] += [int(name in who)] * cycles
    n = len(sides["c"])
    wave = {"rst_n": [0] * reset + [1] * (n - reset)}
    for pin, device, host in ((CLK, "c", "C"), (DATA, "d", "D")):
        wave[f"uio[{pin}]"] = [1 - (a | b) for a, b in zip(sides[device], sides[host])]
        wave[f"uio_oe[{pin}]"], wave[f"peer_oe[{pin}]"] = sides[device], sides[host]
        wave[f"uio_out[{pin}]"], wave[f"peer_out[{pin}]"] = [0] * n, [0] * n
    return wave
