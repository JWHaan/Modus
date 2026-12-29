"""Bus partners that run inside the simulation, next to the design (cocotb).

    peers = [{"kind": "i2c_target", "pins": {"scl": "uio[2]", "sda": "uio[3]"}, "config": {"address": 0x50}}]
    await oracle.peers.start(dut, peers)

A peer looks at the settled level of cycle n, in the middle of the clock, and answers right after the
next rising edge, like a chip with one input register. It drives only `peer_oe`/`peer_out` and its own
bits of `ui_in`. A test bench that writes `ui_in` itself must keep the bits that a peer owns.
Peers stimulate; they never judge. The verdict comes from the waveform.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Coroutine
from fractions import Fraction

import cocotb
from cocotb.triggers import FallingEdge, ReadWrite, RisingEdge

from oracle import can_device, devices, jtag_device, mdio_device, mil1553_device, ps2_device
from oracle.check import ConfigError, choice, fields, integer, words
from oracle.devices import peer

_PIN = re.compile(r"^(uio|ui_in|uo_out)\[([0-7])\]$")


async def start(dut, peers: list[dict]) -> None:
    """Check every entry, put all peer pins at rest and start one task per peer."""
    if not isinstance(peers, list):
        raise ConfigError("peers must be a list")
    pins = _Pins(dut)
    tasks = []
    for peer in peers:
        p = fields(peer, "peer", ("kind", "pins"), {"config": {}})
        if not isinstance(p["kind"], str) or p["kind"] not in KINDS:
            raise ConfigError(f"unknown peer kind {p['kind']!r}")
        run, reads, drives = KINDS[p["kind"]]
        named = fields(p["pins"], f"pins of {p['kind']}", reads + drives, {})
        for role, pin in named.items():
            pins.claim(role, pin, role in drives)
        tasks.append(run(pins, named, p["config"]))
    # `apply` keeps the bits of ui_in that no peer owns, so what the bench gives them must have arrived: the first
    # wait is for its `initial` block at time 0, the second for a value written just before (Icarus shows it later).
    await ReadWrite()
    await ReadWrite()
    pins.apply()
    for task in tasks:
        cocotb.start_soon(task)


class _Pins:
    """The pins as the peers see them. One object for all peers, because they share vectors."""

    def __init__(self, dut) -> None:
        self.dut = dut
        self.oe = self.out = 0
        self.driven: set[str] = set()
        self.ui_in: dict[int, int] = {}  # bits owned by peers

    def claim(self, role: str, pin: object, drives: bool) -> None:
        m = _PIN.match(pin) if isinstance(pin, str) else None
        if not m or (drives and m[1] == "uo_out"):
            raise ConfigError(f"{pin!r} cannot be the {role} pin of a peer")
        if not drives:
            return
        if pin in self.driven:
            raise ConfigError(f"{pin} is driven twice")
        self.driven.add(pin)
        if m[1] == "ui_in":
            self.ui_in[int(m[2])] = 1

    async def settled(self) -> None:
        """Wait until the levels of the current cycle can be read."""
        await FallingEdge(self.dut.clk)

    async def next_cycle(self) -> None:
        """Wait until the outputs of the next cycle can be set."""
        await RisingEdge(self.dut.clk)

    async def out_of_reset(self) -> None:
        await self.settled()
        while str(self.dut.rst_n.value) != "1":
            await self.settled()

    def read(self, pin: str) -> int | None:
        """0, 1, or None while the level is undefined."""
        name, index = _split(pin)
        level = str(getattr(self.dut, "pad" if name == "uio" else name).value)[7 - index]
        return int(level) if level in "01" else None

    def drive(self, pin: str, level: int | None) -> None:
        """Drive 0 or 1. None lets go of a bidirectional pin; an input pin then rests at 1."""
        name, index = _split(pin)
        mask = 1 << index
        if name == "ui_in":
            self.ui_in[index] = 1 if level is None else level
        else:
            self.oe = self.oe & ~mask if level is None else self.oe | mask
            self.out = self.out | mask if level == 1 else self.out & ~mask
        self.apply()

    def apply(self) -> None:
        self.dut.peer_oe.value = self.oe
        self.dut.peer_out.value = self.out
        if self.ui_in:
            # A bit that nobody has set yet reads x, for example at time 0. It becomes 0 and does not stay x.
            value = int("".join(bit if bit == "1" else "0" for bit in str(self.dut.ui_in.value)), 2)
            for index, level in self.ui_in.items():
                value = value & ~(1 << index) | level << index
            self.dut.ui_in.value = value


def _split(pin: str) -> tuple[str, int]:
    m = _PIN.match(pin)
    return m[1], int(m[2])


def _i2c_target(pins: _Pins, named: dict[str, str], config: dict) -> Coroutine:
    """A register file of 256 bytes, like a small EEPROM.

    The first byte written sets the register pointer, further bytes are stored, reads return registers
    from the pointer on. `nack_byte` n refuses the n-th byte it receives in a transfer (0 = address).
    `stretch_cycles` holds SCL low for that long after each acknowledge clock; the controller only
    notices it when that is longer than its own low time.
    """
    c = fields(config, "i2c_target config", ("address",), {"registers": [], "stretch_cycles": 0, "nack_byte": None})
    integer(c["address"], "address", 0, 0x7F)
    integer(c["stretch_cycles"], "stretch_cycles", 0)
    if c["nack_byte"] is not None:
        integer(c["nack_byte"], "nack_byte", 0)
    given = words(c["registers"], "registers", 8) if c["registers"] != [] else []
    if len(given) > 256:
        raise ConfigError("registers has more than 256 entries")
    registers = given + [0] * (256 - len(given))
    return _run_i2c_target(pins, named["scl"], named["sda"], c, registers)


async def _run_i2c_target(pins: _Pins, scl_pin: str, sda_pin: str, config: dict, registers: list[int]) -> None:
    pointer = 0
    reading = False  # the controller reads from us
    received = 0  # bytes received in this transfer, address included
    bits: list[int] = []  # bits sampled in the current byte, acknowledge included
    listening = False  # between START and STOP, until something is refused
    held = 0  # cycles left of clock stretching
    await pins.out_of_reset()
    scl, sda = 1, 1
    while True:
        await pins.settled()
        was_scl, was_sda = scl, sda
        scl, sda = pins.read(scl_pin), pins.read(sda_pin)
        await pins.next_cycle()
        if held:
            held -= 1
            if not held:
                pins.drive(scl_pin, None)
        if was_scl == 1 and scl == 1 and was_sda != sda:
            listening, reading, received, bits = sda == 0, False, 0, []
            pins.drive(sda_pin, None)
        elif not listening:
            continue
        elif was_scl == 0 and scl == 1:
            bits.append(1 if sda is None else sda)
        elif was_scl == 1 and scl == 0:
            if len(bits) == 8:  # the acknowledge clock comes next
                if reading:
                    pins.drive(sda_pin, None)
                    continue
                byte = int("".join(map(str, bits)), 2)
                if config["nack_byte"] == received or (received == 0 and byte >> 1 != config["address"]):
                    listening = False  # until the next START
                    continue
                if received == 1:
                    pointer = byte
                elif received > 1:
                    registers[pointer] = byte
                    pointer = (pointer + 1) % 256
                received += 1
                pins.drive(sda_pin, 0)
            elif len(bits) == 9:
                if reading:
                    pointer = (pointer + 1) % 256
                    listening = bits[8] == 0  # after a NACK the controller will stop
                elif received == 1:
                    reading = bits[7] == 1
                bits = []
                pins.drive(sda_pin, 0 if reading and listening and not registers[pointer] >> 7 else None)
                if config["stretch_cycles"]:
                    pins.drive(scl_pin, 0)
                    held = config["stretch_cycles"]
            elif reading and bits:
                pins.drive(sda_pin, None if registers[pointer] >> (7 - len(bits)) & 1 else 0)


def _spi_target(pins: _Pins, named: dict[str, str], config: dict) -> Coroutine:
    """Returns the words of `miso` one after another, across all frames, then zeros."""
    c = fields(config, "spi_target config", ("mode", "miso"), {"bits": 8, "msb_first": True})
    integer(c["mode"], "mode", 0, 3)
    integer(c["bits"], "bits", 1, 64)
    choice(c["msb_first"], "msb_first", (True, False))
    values = words(c["miso"], "miso", c["bits"])
    order = range(c["bits"] - 1, -1, -1) if c["msb_first"] else range(c["bits"])
    stream = [value >> i & 1 for value in values for i in order]
    return _run_spi_target(pins, named, c["mode"], c["bits"], stream)


async def _run_spi_target(pins: _Pins, named: dict[str, str], mode: int, bits: int, stream: list[int]) -> None:
    idle, cpha = mode >> 1, mode & 1
    shift_to = 1 - idle if cpha else idle  # SCK level after the edge that shifts; the other edge samples
    position = 0  # bits the controller has sampled

    def show_bit() -> None:
        pins.drive(named["miso"], stream[position] if position < len(stream) else 0)

    await pins.out_of_reset()
    cs, sck = 1, pins.read(named["sck"])
    while True:
        await pins.settled()
        was_cs, was_sck = cs, sck
        cs, sck = pins.read(named["cs"]), pins.read(named["sck"])
        await pins.next_cycle()
        if cs == 1 and was_cs != 1:
            position = -(-position // bits) * bits  # an unfinished word is lost
            pins.drive(named["miso"], None)
        elif cs == 0 and was_cs == 1:
            show_bit()  # with CPHA 0 the first bit must be there before the first clock edge
        elif cs == 0 and None not in (sck, was_sck) and sck != was_sck:
            if sck == shift_to:
                show_bit()
            else:
                position += 1


def _uart_sender(pins: _Pins, named: dict[str, str], config: dict) -> Coroutine:
    """Sends `bytes` back to back, starting `delay_cycles` after reset.

    A positive `baud_offset_percent` means a faster sender. Within a frame every edge lies on the cycle
    nearest to its ideal distance from the start edge, so there is no jitter beyond that rounding.
    """
    c = fields(config, "uart_sender config", ("cycles_per_bit", "bytes"), {
        "data_bits": 8, "parity": "none", "stop_bits": 1, "lsb_first": True, "baud_offset_percent": 0,
        "delay_cycles": 0})
    integer(c["data_bits"], "data_bits", 5, 9)
    choice(c["parity"], "parity", ("none", "even", "odd"))
    choice(c["stop_bits"], "stop_bits", (1, 2))
    choice(c["lsb_first"], "lsb_first", (True, False))
    integer(c["delay_cycles"], "delay_cycles", 0)
    cycles, offset = c["cycles_per_bit"], c["baud_offset_percent"]
    if type(cycles) not in (int, float) or not 1 <= cycles < 1e9:
        raise ConfigError(f"cycles_per_bit must be a number of at least 1, not {cycles!r}")
    if type(offset) not in (int, float) or not -50 <= offset <= 50:
        raise ConfigError(f"baud_offset_percent must be a number from -50 to 50, not {offset!r}")
    period = Fraction(str(cycles)) / (1 + Fraction(str(offset)) / 100)
    line: list[tuple[int, int]] = []  # (cycle, level)
    begin = c["delay_cycles"]
    for value in words(c["bytes"], "bytes", c["data_bits"]):
        data = [value >> i & 1 for i in range(c["data_bits"])]
        frame = [0, *(data if c["lsb_first"] else data[::-1])]
        if c["parity"] != "none":
            frame.append(sum(data) % 2 ^ (c["parity"] == "odd"))
        frame += [1] * c["stop_bits"]
        line += [(begin + round(k * period), level) for k, level in enumerate(frame)]
        begin += round(len(frame) * period)
    return _run_uart_sender(pins, named["data"], line)


async def _run_uart_sender(pins: _Pins, pin: str, line: list[tuple[int, int]]) -> None:
    pins.drive(pin, 1)
    await pins.out_of_reset()
    now = -1
    for cycle, level in line:
        while now < cycle:
            await pins.next_cycle()
            now += 1
        pins.drive(pin, level)
    # The line ends in a stop bit, so it now rests at 1.


# kind: (peer, pins it only reads, pins it drives)
KINDS: dict[str, tuple[Callable[[_Pins, dict, dict], Coroutine], tuple[str, ...], tuple[str, ...]]] = {
    "i2c_target": (_i2c_target, (), ("scl", "sda")),
    "spi_target": (_spi_target, ("cs", "sck"), ("miso",)),
    "uart_sender": (_uart_sender, (), ("data",)),
    "onewire_device": (peer(devices.OneWireDevice), (), ("dq",)),
    "swd_target": (peer(devices.SwdTarget), ("swclk",), ("swdio",)),
    "dali_gear": (peer(devices.DaliGear), ("tx",), ("rx",)),
    "nec_remote": (peer(devices.NecRemote), (), ("ir",)),
    "can_node": (peer(can_device.CanNode), ("tx",), ("rx",)),
    "mdio_controller": (peer(mdio_device.MdioController), (), ("mdc", "mdio")),
    "mil1553_controller": (peer(mil1553_device.Mil1553Controller), ("txp", "txn"), ("rxp", "rxn")),
    "jtag_chain": (peer(jtag_device.JtagChain), ("tck", "tms", "tdi"), ("tdo",)),
    "ps2_host": (peer(ps2_device.Ps2Host), ("clk",), ("clk", "data")),
}
