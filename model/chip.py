"""The chip, one cycle at a time.

"ISA" is spec/isa.md and "ARCH" is spec/architecture.md. A cycle has two halves here: everything in it sees the
state at its beginning, then `_end_of_cycle` does what takes effect at the clock edge. Cycles are true cycle numbers;
only `D` and `T` count modulo 65,536.
"""
import functools
from dataclasses import dataclass, field

from .inputs import ACCESSES, MEMORY_WORDS, Action, InputError
from .isa_table import INSTRUCTIONS, THREAD_PERIOD_CLOCKS, THREADS

LATE, ILL, UNDER, OVER, PIN = 1, 2, 4, 8, 16  # STAT[4:0]
FIFO_WORDS = 4
HOST_PIN = 5  # uo[5]
OLDEST = 13  # age of the oldest cycle in which WAIT can find an event
DATA_ACCESS_CYCLES = 32
STEP_REGISTER = {1: 5, 2: 6, 3: 7}  # A, B, C

RELEASE = "z"
KEEP = None
TOGGLE = "t"

Level = int | str  # 0, 1 or RELEASE


@functools.cache
def decode(word: int) -> tuple[str, dict[str, int]]:
    """Name and fields of an instruction. The name is empty if the word is illegal."""
    for item in INSTRUCTIONS:
        if word & item.mask == item.value:
            fields = {}
            for letter, mask, _ in item.fields:
                value = 0
                for bit in range(15, -1, -1):
                    if mask >> bit & 1:
                        value = value << 1 | word >> bit & 1
                fields[letter] = value
            unnamed = {"GET": fields.get("p", 0) > 4, "PUT": fields.get("p", 0) > 1, "CFG": fields.get("r", 0) > 10}
            return ("", {}) if unnamed.get(item.name) else (item.name, fields)
    return "", {}


def difference(deadline: int, cycle: int) -> int:
    """d(D', c) of ISA 4.1."""
    return (deadline - cycle + 0x8000) % 0x10000 - 0x8000


@dataclass
class Shifter:
    """Threshold, order and automatic transfer of OSR or ISR."""

    bits: int = 16
    msb: bool = False
    auto: bool = False


def shifter(value: int) -> Shifter:
    return Shifter((value & 15) + 1, bool(value >> 4 & 1), bool(value >> 5 & 1))


@dataclass
class Current:
    """The instruction from its first fetch to its last slot."""

    pc: int
    word: int
    sigma: int
    deadline: int = 0  # D' as a true cycle
    faults: int = 0
    looked: int = 0  # WAIT: the next cycle to look at
    changed: tuple[int, str] | None = None  # cycle and place of a pwrite that gave its address another word


@dataclass
class Thread:
    """All state that has a start value (ISA section 2)."""

    number: int
    pc: int = 0
    r: list[int] = field(default_factory=lambda: [0] * 8)
    d: int = 0
    osr: int = 0
    ocnt: int = 16
    isr: int = 0
    icnt: int = 0
    s: int = 0
    lb: int = 0
    z: bool = False
    to: bool = False
    ls: list[Level] = field(default_factory=lambda: [1] * 4)
    out_pin: list[int | None] = field(default_factory=lambda: [None] * 4)
    in_pin: list[int] = field(default_factory=lambda: [0] * 4)
    out_shift: Shifter = field(default_factory=Shifter)
    in_shift: Shifter = field(default_factory=Shifter)
    in_lane: int = 0
    faults: int = 0
    tx: list[int] = field(default_factory=list)
    rx: list[int] = field(default_factory=list)
    halted: bool = False
    current: Current | None = None
    snapshots: list[tuple[int, int, list[int]]] = field(default_factory=list)  # ε, cycle, pins of the lanes
    actions: list[tuple[int, dict[int, Level]]] = field(default_factory=list)  # cycle, level for each pin
    load: int | None = None  # slot of the last LD
    record: int = 0  # index of its last record


class Chip:
    def __init__(self, program: list[int], pins: dict[int, tuple[int, int]], host: list[Action]):
        self.program, self.data = list(program), [0] * MEMORY_WORDS
        self.pins = pins
        self.host = {action.cycle: action for action in host}
        self.access: Action | None = None  # under way
        self.data_busy = False  # an LD or ST executes in this cycle
        self.run = 0
        self.entry = [0] * THREADS
        self.threads = [Thread(t) for t in range(THREADS)]
        self.owner: dict[int, int] = {}  # pin number of CFG OUTn: thread
        self.uo, self.uio, self.uio_oe = 0xFF, 0x00, 0x00
        self.shown = self.uo, self.uio, self.uio_oe  # what the last P record says
        self.outside = 0xFF, 0xFF
        self.levels: list[int] = []  # for each cycle: ui in the bits 0 to 7, uio in the bits 8 to 15
        self.records: list[str] = []
        self.new_faults = 0  # set by the instruction that executes in this cycle

    def simulate(self, cycles: int) -> list[str]:
        for cycle in range(cycles):
            self._cycle(cycle)
        return self.records

    def _runs(self, number: int) -> bool:
        return bool(self.run >> number & 1) and not self.threads[number].halted

    def _cycle(self, c: int) -> None:
        action = self.host.get(c)
        stopped = 0
        if action and action.kind == "run":
            stopped = self._set_run(action.values[0])
        elif action and action.kind == "entry":
            self.entry[action.values[0]] = action.values[1]
        self._pins(c)

        after = self.host.get(c + 1)
        room = after is not None and after.kind == "tx" and len(self.threads[after.values[0]].tx) < FIFO_WORDS
        popped = None
        if action and action.kind == "stat":
            self._host_record(c, action, f"{self._stat(action.values[0]):04x}")
        elif action and action.kind == "rx":
            thread = self.threads[action.values[0]]
            popped = thread if thread.rx else None
            self._host_record(c, action, f"{thread.rx[0] if thread.rx else 0:04x}")
        elif action and action.kind in ACCESSES:
            self.access = action

        all_run = all(self._runs(t) for t in range(THREADS))  # before a HALT in this cycle
        fetching = self.threads[(c + 3) % THREAD_PERIOD_CLOCKS]
        if self._runs(fetching.number) and fetching.current is None:
            fetching.current = Current(fetching.pc, self.program[fetching.pc], c + 3)
        thread = self.threads[c % THREAD_PERIOD_CLOCKS]
        self.new_faults, self.data_busy = 0, False
        record = None
        if self._runs(thread.number) and thread.current is not None:
            record = self._slot(thread, thread.current, c)
        if self.access:
            self._memory_access(c, self.access, all_run)
        if record is not None:
            thread.record = len(self.records)
            self.records.append(record)

        self._end_of_cycle(c, thread, after, room, popped, stopped)

    def _end_of_cycle(
        self, c: int, thread: Thread, after: Action | None, room: bool, popped: Thread | None, stopped: int
    ) -> None:
        if popped:
            popped.rx.pop(0)
        if after and after.kind == "tx" and room:
            self.threads[after.values[0]].tx.append(after.values[1])
        if after and after.kind == "clear":
            self.threads[after.values[0]].faults &= ~after.values[1]
        thread.faults |= self.new_faults
        for number in range(THREADS):
            if stopped >> number & 1:
                self._stop(c, number)

    # --- host -------------------------------------------------------------------------------------

    def _set_run(self, mask: int) -> int:
        """Returns the threads that stop."""
        for number in range(THREADS):
            if mask & ~self.run & 1 << number:
                self.threads[number].pc = self.entry[number]
        stopped = self.run & ~mask
        self.run = mask
        return stopped

    def _stop(self, c: int, number: int) -> None:
        thread = self.threads[number]
        load = thread.load
        if load is not None and c - load <= 2:  # the word was not in the register yet
            fields = self.records[thread.record].split(" ")
            fields[6] = fields[6][:3] + "----"
            self.records[thread.record] = " ".join(fields)
        self.threads[number] = Thread(number)
        for pin in [pin for pin, owner in self.owner.items() if owner == number]:
            del self.owner[pin]
            if pin < 8:
                self.uo |= 1 << pin
            else:
                self.uio &= ~(1 << pin - 8)
                self.uio_oe &= ~(1 << pin - 8)

    def _stat(self, number: int) -> int:
        thread = self.threads[number]
        running = self.run >> number & 1
        return thread.faults | thread.halted << 5 | running << 6 | len(thread.tx) << 7 | len(thread.rx) << 10

    def _host_record(self, c: int, action: Action, result: str) -> None:
        if action.kind in ACCESSES:
            address, *word = action.values
            values = [f"{address:02x}", *(f"{w:04x}" for w in word)]
        else:
            values = [str(value) for value in action.values]
        self.records.append(" ".join(["H", str(c), action.kind, *values, result]))

    def _memory_access(self, c: int, action: Action, all_run: bool) -> None:
        if action.kind in ("pread", "pwrite"):
            memory = self.program
            refused = c == action.cycle and all_run
            free = not self._runs((c + 3) % THREAD_PERIOD_CLOCKS)
        else:
            memory = self.data
            free = not self.data_busy
            refused = not free and c == action.cycle + DATA_ACCESS_CYCLES - 1
        if refused:
            result = "refused"
        elif not free:
            return
        elif len(action.values) == 1:
            result = f"{memory[action.values[0]]:04x}"
        else:
            address, word = action.values
            if memory is self.program and word != memory[address]:
                for thread in self.threads:
                    if thread.current and thread.current.pc == address:
                        thread.current.changed = c, action.place
            memory[address] = word
            result = "done"
        self._host_record(c, action, result)
        self.access = None

    # --- pins -------------------------------------------------------------------------------------

    def _pins(self, c: int) -> None:
        """The pin registers and the levels at the inputs in cycle c. ARCH 5.2 and "Trace"."""
        for thread in self.threads:
            for _, levels in (action for action in thread.actions if action[0] == c):
                for pin, level in levels.items():
                    self._change(pin, level)
            thread.actions = [action for action in thread.actions if action[0] > c]
        now = self.uo, self.uio, self.uio_oe
        if now != self.shown:
            self.records.append(f"P {c} {self.uo:02x} {self.uio:02x} {self.uio_oe:02x}")
            self.shown = now
        self.outside = self.pins.get(c, self.outside)
        ui, uio = self.outside
        self.levels.append(ui | (self.uio & self.uio_oe | uio & ~self.uio_oe) << 8)

    def _change(self, pin: int, level: Level) -> None:
        bit = 1 << pin % 8
        if pin < 8:
            self.uo = self.uo & ~bit if level == 0 else self.uo | bit
        elif level == RELEASE:
            self.uio_oe &= ~bit
        else:
            self.uio_oe |= bit
            self.uio = self.uio | bit if level else self.uio & ~bit

    def _level(self, pin: int, cycle: int) -> int:
        return self.levels[cycle] >> pin & 1 if cycle >= 0 else 1

    # --- one slot of a thread ---------------------------------------------------------------------

    def _slot(self, t: Thread, now: Current, c: int) -> str | None:
        """Executes in slot c. Returns the record if the instruction ends here."""
        name, f = decode(now.word)
        if c == now.sigma:
            self._show_snapshots(t, c)
            if name in ("SET", "OUT", "WAIT"):
                self._begin_timed(t, now, name, f, c)
        elif now.changed and now.changed[0] < c - 3:
            raise InputError(f"{now.changed[1]}: this pwrite changes the word of an instruction that waits")

        written = None
        if name in ("SET", "OUT"):
            ended = now.deadline - c <= 5
            if ended:
                self._drive(t, now, name, f, c)
        elif name == "WAIT":
            ended = self._look(t, now, f, c)
        else:
            ended = True
            t.pc = (now.pc + 1) % MEMORY_WORDS
            written = self._simple(t, now, name, f, c)
        now.faults |= self.new_faults
        if not ended:
            return None
        if name in ("SET", "OUT", "WAIT"):
            t.pc = (now.pc + 1) % MEMORY_WORDS
        t.current = None
        register = "-"
        if written is not None:
            t.r[written[0]] = written[1]
            register = f"r{written[0]}={written[1]:04x}"
        return f"I {now.sigma} {c} {t.number} {now.pc:02x} {now.word:04x} {register} {t.d:04x} {now.faults:02x}"

    def _show_snapshots(self, t: Thread, sigma: int) -> None:
        """ISA 4.3: S is the snapshot of the last timed instruction with ε + 8 <= σ."""
        for _, cycle, pins in (snapshot for snapshot in t.snapshots if snapshot[0] + 8 <= sigma):
            t.s = sum(self._level(pin, cycle) << lane for lane, pin in enumerate(pins))
        t.snapshots = [snapshot for snapshot in t.snapshots if snapshot[0] + 8 > sigma]

    def _begin_timed(self, t: Thread, now: Current, name: str, f: dict[str, int], sigma: int) -> None:
        step = t.r[STEP_REGISTER[f["s"]]] if f["s"] else 0
        now.deadline = sigma + difference(t.d + step, sigma)
        if name == "WAIT":
            if sigma - now.deadline > OLDEST:
                self.new_faults |= LATE
                now.deadline = sigma - OLDEST
            now.looked = now.deadline
        elif f["u"]:
            self._shift_in(t, t.s >> t.in_lane & 1)

    def _drive(self, t: Thread, now: Current, name: str, f: dict[str, int], c: int) -> None:
        """ISA 4.2, steps 3 to 5."""
        if name == "SET":
            codes = [(KEEP, 0, 1, TOGGLE if f["m"] else RELEASE)] * 4
        else:
            bit = self._take_bit(t, use_up=bool(f["k"]))
            codes = [(KEEP, bit, 1 - bit, RELEASE if bit else 0)] * 2 + [(KEEP, 0, 1, RELEASE)] * 2
        levels: dict[int, Level] = {}
        for lane, letter in enumerate("abcd"):
            level = codes[lane][f[letter]]
            if level is KEEP:
                continue
            if level == TOGGLE:
                level = RELEASE if t.ls[lane] == RELEASE else 1 - t.ls[lane]
            t.ls[lane] = level
            pin = t.out_pin[lane]
            if pin is not None:
                levels.setdefault(pin, level)  # the lower lane wins
        cycle = now.deadline
        if cycle - c < 2:
            self.new_faults |= LATE
            cycle = c + 2
        t.actions.append((cycle, levels))
        t.snapshots.append((c, cycle, list(t.in_pin)))
        t.d = now.deadline % 0x10000

    def _look(self, t: Thread, now: Current, f: dict[str, int], c: int) -> bool:
        """ISA 4.5: looks at all cycles up to c - 2 that were not looked at before. True if the WAIT ends."""
        pin, level = t.in_pin[f["l"]], f["v"]
        limit = now.deadline + t.r[f["t"]] if f["t"] else None
        for cycle in range(now.looked, c - 1):
            out_of_time = cycle == limit
            match = self._level(pin, cycle) == level and not (f["e"] and self._level(pin, cycle - 1) == level)
            if out_of_time or match:
                t.to = out_of_time
                t.d = cycle % 0x10000
                t.snapshots.append((c, cycle, list(t.in_pin)))
                return True
        now.looked = max(now.looked, c - 1)
        return False

    # --- shift registers, ISA 4.4 -----------------------------------------------------------------

    def _take_bit(self, t: Thread, use_up: bool) -> int:
        shift = t.out_shift
        if t.ocnt == shift.bits and shift.auto and t.tx:
            t.osr, t.ocnt = t.tx.pop(0), 0
        if t.ocnt == shift.bits:
            bit = 1
            self.new_faults |= UNDER
        else:
            bit = t.osr >> (shift.bits - 1 - t.ocnt if shift.msb else t.ocnt) & 1
            t.ocnt += use_up
        t.lb = bit
        return bit

    def _shift_in(self, t: Thread, bit: int) -> None:
        if t.icnt == 0:
            t.isr = 0
        t.isr = (t.isr << 1 | bit) & 0xFFFF if t.in_shift.msb else t.isr | bit << t.icnt
        t.icnt += 1
        t.lb = bit
        if t.icnt == t.in_shift.bits:
            t.icnt = 0
            if t.in_shift.auto:
                self._push(t)

    def _push(self, t: Thread) -> None:
        if len(t.rx) < FIFO_WORDS:
            t.rx.append(t.isr)
        else:
            self.new_faults |= OVER

    # --- the instructions of ISA section 5 --------------------------------------------------------

    def _simple(self, t: Thread, now: Current, name: str, f: dict[str, int], c: int) -> tuple[int, int] | None:
        """All effects but the register write, which is returned as (register, value)."""
        match name:
            case "":
                self.new_faults |= ILL
                t.halted = True
            case "HALT":
                t.halted = True
            case "NOW":
                t.d = (c + f["n"]) % 0x10000
            case "ADV":
                t.d = (t.d + f["n"]) % 0x10000
            case "CFG":
                self._configure(t, f["r"], f["i"])
            case "GET":
                return f["d"], (t.d, t.osr, t.isr, t.s, t.number)[f["p"]]
            case "PUT" if f["p"] == 0:
                t.d = t.r[f["s"]]
            case "PUT":
                t.osr, t.ocnt = t.r[f["s"]], 0
            case "PULL":
                if t.tx:
                    t.osr, t.ocnt = t.tx.pop(0), 0
                else:
                    t.ocnt = t.out_shift.bits
                    self.new_faults |= UNDER
            case "PUSH":
                self._push(t)
                t.icnt = 0
            case "BIT":
                self._take_bit(t, use_up=True)
            case "IN":
                self._shift_in(t, t.s >> f["l"] & 1)
            case "JMP":
                if self._condition(t, f["c"]):
                    t.pc = f["a"]
            case "DJNZ":
                count = (t.r[f["r"]] - 1) % 0x10000
                if count:
                    t.pc = f["a"]
                return f["r"], count
            case "JAL":
                t.pc = f["a"]
                return f["r"], (now.pc + 1) % MEMORY_WORDS
            case "JR":
                t.pc = t.r[f["s"]] % MEMORY_WORDS
            case "LD" | "ST":
                self.data_busy = True
                address = (t.r[f["s"]] + f["o"]) % MEMORY_WORDS
                if name == "ST":
                    self.data[address] = t.r[f["d"]]
                else:
                    t.load = c
                    return f["d"], self.data[address]
            case _:
                return self._compute(t, name, f)
        return None

    def _condition(self, t: Thread, code: int) -> bool:
        bits_left = t.ocnt < t.out_shift.bits
        return bool((
            True, t.z, not t.z, t.to, not t.to, t.lb, not t.lb, not t.tx, len(t.rx) == FIFO_WORDS, bits_left,
            t.s & 1, t.s & 2, t.s & 4, t.s & 8, t.tx, bits_left or t.tx,
        )[code])  # fmt: skip

    def _compute(self, t: Thread, name: str, f: dict[str, int]) -> tuple[int, int] | None:
        """ISA 5.2."""
        rd = t.r[f["d"]]
        operand = f["i"] if "i" in f else t.r[f["s"]]
        match name:
            case "CMPI" | "CMP":
                t.z = rd == operand
                return None
            case "TSTI":
                t.z = rd & operand == 0
                return None
            case "LTU":
                t.z = rd < operand
                return None
            case "LDI" | "MOV":
                return f["d"], operand
            case "LDIH":
                return f["d"], operand << 8 | rd & 0xFF
            case "SWAP":
                return f["d"], (operand & 0xFF) << 8 | operand >> 8
            case "CRC":
                return f["d"], rd >> 1 ^ (operand if rd & 1 ^ t.lb else 0)
            case "ADDI":
                result = rd + (operand ^ 0x80) - 0x80
            case "ADD":
                result = rd + operand
            case "SUB":
                result = rd - operand
            case "ANDI" | "AND":
                result = rd & operand
            case "OR":
                result = rd | operand
            case "XOR":
                result = rd ^ operand
            case "SHL":
                result = operand << 1
            case "SHR":
                result = operand >> 1
            case _:
                raise AssertionError(f"spec/isa.yaml has an instruction {name} that the model does not know")
        result %= 0x10000
        t.z = result == 0
        return f["d"], result

    def _configure(self, t: Thread, register: int, value: int) -> None:
        """ISA 5.4."""
        if register < 4:
            pin = value & 15
            if not value >> 4 & 1:
                t.out_pin[register] = None
            elif pin == HOST_PIN or self.owner.get(pin, t.number) != t.number:
                self.new_faults |= PIN
            else:
                self.owner[pin] = t.number
                t.out_pin[register] = pin
                t.ls[register] = 1 if pin < 8 else RELEASE
        elif register < 8:
            t.in_pin[register - 4] = value & 15
        elif register == 8:
            t.out_shift = shifter(value)
            t.ocnt = t.out_shift.bits
        elif register == 9:
            t.in_shift = shifter(value)
            t.icnt = 0
        else:
            t.in_lane = value & 3
