"""Turns the words of programs/recorder.asm back into the level changes of a pin.

    python tools/recorder/decode.py < WORDS

WORDS are the data words of one pin as the host read them, 4 hexadecimal digits each: 22 to 138 for uio[2], 139 to 255 for uio[3]. The program
prints the cycle in which the recording began, then one line for each change: EARLIEST LATEST LEVEL. It ends with 1 and a message if the
words cannot come from the recorder. Zeros at the end count as memory that was not used, so a last change in the cycle where T is 0 is
left out. It cannot notice changes that were too close together: see the head of programs/recorder.asm.

changes(words) gives (start, list). Each change is (earliest, latest, level): the pin has had `level` since a cycle from
`earliest` to `latest`. Both are the same when the recorder saw the exact cycle. Cycles count from the T of the first word.
The first entry has the latest cycle `start` + 16 if it is the level at the beginning and not a change.
"""
import sys

STEP, LIMIT = 16, 65024


def changes(words: list[int]) -> tuple[int, list[tuple[int, int, int]]]:
    if not words:
        raise ValueError("there are no words")
    for number, word in enumerate(words):
        if not 0 <= word < 65536:
            raise ValueError(f"word {number}: {word} has more than 16 bits")
    start, now, found = words[0], words[0], []
    known, first = None, now + 1  # the level at `now`, and the earliest cycle in which a change could still be unseen
    for number, word in enumerate(words[1:]):
        want = 1 - number % 2  # the program searches for 1, 0, 1, 0, ...
        gap = (word - now) % 65536
        if gap < STEP or gap > STEP + LIMIT:
            raise ValueError(f"word {number + 1}: {gap} cycles after the word before cannot come from the recorder")
        look, now = now + STEP, now + gap
        level = want if gap == STEP else 1 - want  # what the pin was at the first look
        if known is None:
            found.append((start, look, level))  # the level at the beginning, not a change
        elif level != known:
            found.append((first, look, level))
        known, first = level, now + 1
        if gap == STEP + LIMIT:
            first = now  # no match: the level in cycle `now` itself was not looked at
        elif gap > STEP:
            found.append((now, now, want))
            known = want
    return start, found


def main() -> int:
    try:
        words = [int(word, 16) for word in sys.stdin.read().split()]
        while words and words[-1] == 0:
            words.pop()  # the host cleared the memory, and the program has not come this far
        start, found = changes(words)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    print(start)
    for change in found:
        print(*change)
    return 0


if __name__ == "__main__":
    sys.exit(main())
