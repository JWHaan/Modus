"""Reference waveforms of CAN 2.0A, written from the sheet without any code of the checker or the device.

A `Bus` collects what the design drives on TX and what others drive on the bus. RX is the wired AND of both, with the
loop delay of the transceiver on the design's share. All cycles count from the end of reset.
"""
from __future__ import annotations


TX, RX = "uo_out[6]", "ui_in[7]"
RESET = 3


def crc(bits: str) -> str:
    """The 15 bits of the checksum in the order on the wire, by a mirrored shift register."""
    register = 0
    for bit in bits:
        feed = (register ^ int(bit)) & 1
        register >>= 1
        if feed:
            register ^= 0x4CD1  # 0x4599 read backwards
    return "".join("1" if register >> k & 1 else "0" for k in range(15))


def plain(identifier: int, data: list[int]) -> str:
    head = "0" + format(identifier, "011b") + "000" + format(len(data), "04b")
    return head + "".join(format(byte, "08b") for byte in data)


def stuff(bits: str) -> str:
    out = ""
    for bit in bits:
        out += bit
        if out.endswith("00000"):
            out += "1"
        elif out.endswith("11111"):
            out += "0"
    return out


def on_wire(identifier: int, data: list[int], crc_xor: int = 0) -> str:
    """Stuffed, from the start of frame to the last bit of the CRC."""
    body = plain(identifier, data)
    check = format(int(crc(body), 2) ^ crc_xor, "015b")
    return stuff(body + check)


def whole(identifier: int, data: list[int]) -> str:
    """With CRC delimiter, ACK slot, ACK delimiter and end of frame, all recessive."""
    return on_wire(identifier, data) + "1" * 10


def edges(period: float | str, count: int) -> list[int]:
    """Where each bit begins. "fast" and "slow" are one cycle short or long in every third bit: a sender in whole cycles
    cannot go further and keep every distance between two edges within 0.5 % or 1 cycle."""
    if period == "fast":
        return [k * 120 - k // 3 for k in range(count + 1)]
    if period == "slow":
        return [k * 120 + k // 3 for k in range(count + 1)]
    return [round(k * period) for k in range(count + 1)]


class Bus:
    def __init__(self, loop: int = 8) -> None:
        self.loop = loop
        self.tx: list[tuple[int, int]] = []  # [begin, end) of dominant levels of the design
        self.other: list[tuple[int, int]] = []  # the same of everybody else, as seen on the bus
        self.end = 0  # of the last thing on the bus

    def drive(self, who: list, begin: int, bits: str, starts: list[int]) -> None:
        for k, bit in enumerate(bits):
            if bit == "0":
                who.append((begin + starts[k], begin + starts[k + 1]))

    def send(self, at: int, identifier: int, data: list[int], period: float | str = 120, ack: tuple | None = (0, 0),
             stop_after: int | None = None) -> int:
        """The design sends from `at` on, and stops after `stop_after` bits. `ack` is (begin, end) against the slot on the bus."""
        bits = whole(identifier, data)
        starts = edges(period, len(bits))
        self.drive(self.tx, at, bits[:stop_after], starts)
        if ack is not None and stop_after is None:
            slot = len(bits) - 9
            begin = at + self.loop  # the receivers follow the bus, which is later than TX
            self.other.append((begin + starts[slot] + ack[0], begin + starts[slot + 1] + ack[1]))
        self.end = max(self.end, at + starts[-1])
        return at + starts[-1]

    def rival(self, at: int, identifier: int, data: list[int], period: float = 120) -> int:
        """Another node sends on the bus from `at` on; nobody acknowledges it."""
        bits = whole(identifier, data)
        starts = edges(period, len(bits))
        self.drive(self.other, at, bits, starts)
        self.end = max(self.end, at + starts[-1])
        return at + starts[-1]

    def receive(self, at: int, identifier: int, data: list[int], period: float = 120, ack: tuple | None = (0, 0),
                crc_xor: int = 0, late: int = 0, bits: str | None = None) -> int:
        """Another node sends; the design acknowledges from `ack[0]` after the slot begins to `ack[1]` after it ends."""
        bits = (on_wire(identifier, data, crc_xor) if bits is None else bits) + "1" * 10
        starts = edges(period, len(bits))
        self.drive(self.other, at, bits, starts)
        for k in range(1, len(bits)):
            if late and bits[k] == "1" and bits[k - 1] == "0":
                self.other.append((at + starts[k], at + starts[k] + late))
        if ack is not None and not crc_xor:
            slot = len(bits) - 9
            self.tx.append((at + starts[slot] + ack[0], at + starts[slot + 1] + ack[1]))
        self.end = max(self.end, at + starts[-1])
        return at + starts[-1]

    def levels(self, tail: int = 1500) -> dict[str, list[int]]:
        n = self.end + tail
        tx, other = [1] * n, [1] * n
        for line, spans in ((tx, self.tx), (other, self.other)):
            for begin, end in spans:
                line[begin:end] = [0] * len(line[begin:end])
        rx = [(tx[c - self.loop] if c >= self.loop else 1) & other[c] for c in range(n)]
        return {"rst_n": [0] * RESET + [1] * n, TX: [1] * RESET + tx, RX: [1] * RESET + rx}
