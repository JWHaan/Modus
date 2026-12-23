"""modus_fifo alone, against the table of ARCH "Module interfaces", "modus_fifo", and ARCH section 4.2."""
import itertools
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import w5_rtl  # noqa: E402

RESET = (0, 0, 0, 0, 0)


def judge(folder: Path, operations: list[tuple[int, int, int, int, int]]) -> None:
    """Operations are (rst_n, clear, push, pop, wdata). The queue below is the table: what counts is `count` at the beginning of the cycle."""
    (folder / "ops.txt").write_text("".join(f"{r} {c} {u} {o} {w:04x}\n" for r, c, u, o, w in operations))
    w5_rtl.start("fifo_bench.v", "fifo_bench", folder, {"ops": folder / "ops.txt", "log": folder / "log.txt"})
    lines = (folder / "log.txt").read_text().split("\n")[:-1]
    assert len(lines) == len(operations), f"expected {len(operations)} cycles, the simulation wrote {len(lines)}"
    queue: list[int] = []
    for i, ((rst_n, clear, push, pop, wdata), line) in enumerate(zip(operations, lines)):
        about = f"cycle {i}, after {operations[max(0, i - 6):i]} (rst_n, clear, push, pop, wdata)"
        count, rdata = line.split()
        if rst_n:  # in a cycle of reset the value depends on the kind of reset, which is free
            assert count == str(len(queue)), f"{about}: expected count {len(queue)}, got {count}"
            if queue:
                assert rdata == f"{queue[0]:04x}", f"{about}: expected the first word {queue[0]:04x} on rdata in the same cycle, got {rdata}"
        if not rst_n or clear:
            queue = []
            continue
        full, empty = len(queue) == 4, not queue
        if pop and not empty:
            queue.pop(0)
        if push and not full:
            queue.append(wdata)


def test_every_operation_in_every_state(tmp_path):
    """All 8 combinations of clear, push and pop with 0 to 4 words, at each of the 4 places where the first word can lie, then emptied word
    by word. Bugs: a push into a full FIFO that is kept because of a pop in the same cycle; a pop of an empty one that takes the
    word pushed in the same cycle; clear that loses to push; pointers that wrap wrongly; words out of order."""
    operations = [RESET, RESET]
    word = itertools.count(0x1001, 0x0357)
    for place, held, clear, push, pop in itertools.product(range(4), range(5), (0, 1), (0, 1), (0, 1)):
        operations += [RESET]
        for _ in range(place):
            operations += [(1, 0, 1, 0, next(word) & 0xFFFF), (1, 0, 0, 1, 0xDEAD)]
        operations += [(1, 0, 1, 0, next(word) & 0xFFFF) for _ in range(held)]
        operations += [(1, clear, push, pop, next(word) & 0xFFFF)]
        operations += [(1, 0, 0, 1, 0xDEAD)] * 6
        operations += [(1, 0, 1, 0, next(word) & 0xFFFF), (1, 0, 0, 0, 0xDEAD)]
    judge(tmp_path, operations)


@pytest.mark.parametrize("push,pop", [(0.5, 0.5), (0.8, 0.4), (0.4, 0.8), (1, 1)])
def test_long_mixed_traffic(tmp_path, push, pop):
    """4,000 cycles from a fixed seed, mostly full, mostly empty, or both at once in every cycle. Bug: a count that drifts from the pointers."""
    rng = random.Random(77)
    operations = [RESET, RESET]
    for i in range(4000):
        operations.append((int(i % 997 != 996), int(rng.random() < 0.01), int(rng.random() < push), int(rng.random() < pop), rng.randrange(65536)))
    judge(tmp_path, operations)
