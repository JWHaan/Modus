"""The MIL-STD-1553B checker and controller, on waveforms made without them.

The last part plays each scenario in plain Python: the controller of the scenario, an ideal terminal from the waveform
generator, the judge, and a small model of the RX words of test/surprise/mil1553.md against the reads of the host.
"""
import json
from pathlib import Path

import pytest
import yaml

from oracle.check import ConfigError
from oracle.judge import judge
from oracle.mil1553_device import Mil1553Controller
from oracle.tests import mil1553_wave as w
from oracle.trace import PinTrace

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = sorted((ROOT / "test/scenarios").glob("w13_mil1553_*.yaml"))
PINS = {"rxp": w.RXP, "rxn": w.RXN, "txp": w.TXP, "txn": w.TXN}

# one exchange of each kind: receive two words, then transmit two
RECEIVE = w.message(0x2822, 0x1234, 0xBEEF)
TRANSMIT = w.message(0x2C22)
STATUS = w.message(0x2800)
DATA = w.message(0x2800, 0x1111, 0xFFFF)
AT, LATER = 200, 8000
REPLIES = [[0x2800], [0x2800, 0x1111, 0xFFFF]]
T = 360


def scene(first=None, second=None, t1=T, t2=T, rx=None, shift=0):
    """`first` and `second` take the place of the two answers. An empty list is silence."""
    first, second = STATUS if first is None else first, DATA if second is None else second
    rx = [(AT, RECEIVE), (LATER, TRANSMIT)] if rx is None else rx
    tx = []
    if first:
        tx.append((w.answer_at(RECEIVE, AT, t1, first) + shift, first))
    if second:
        tx.append((w.answer_at(TRANSMIT, LATER, t2, second), second))
    return w.levels(rx, tx)


def findings(wave, replies=REPLIES, **check):
    given = {"id": "c", "protocol": "mil1553", "pins": PINS, "config": {"clock_hz": 60_000_000},
             "expect": {"replies": replies}, **check}
    return judge({"name": "t", "checks": [given]}, PinTrace.from_levels(wave))


def codes(wave, replies=REPLIES, **check):
    return [f["code"] for f in findings(wave, replies, **check)]


def changed(sent, place, by):
    """The transmission with stretch `place` longer by `by` cycles."""
    out = [list(s) for s in sent]
    out[place][1] += by
    return out


def test_the_example_of_the_sheet():
    assert w.word(0x2822, True) == "+++---" + "".join("+-" if b == "1" else "-+" for b in "0010100000100010" "1")
    for value, parity in ((0x1234, "-+"), (0xBEEF, "-+"), (0x2800, "+-"), (0x2C22, "-+")):
        assert w.word(value, False)[-2:] == parity
    assert w.middle(RECEIVE, 0) == 3570
    assert w.answer_at(RECEIVE, 0, 360, STATUS) == 3840


def test_clean():
    assert codes(scene()) == []
    assert codes(scene(), settle_cycles=100) == []


@pytest.mark.parametrize("response", [240, 720])
def test_the_ends_of_the_response_time(response):
    assert codes(scene(t1=response, t2=response)) == []


@pytest.mark.parametrize("response", [239, 721])
def test_one_cycle_outside_the_response_time(response):
    assert codes(scene(t1=response)) == ["MIL1553_RESPONSE_TIME"]
    assert codes(scene(t2=response)) == ["MIL1553_RESPONSE_TIME"]


@pytest.mark.parametrize("place", [0, 1, 2, 10, -2])
def test_each_length_has_one_cycle_of_room_and_not_two(place):
    """Stretches 0 and 1 are the halves of the sync; the others are one or two half bits."""
    for by in (-1, 1):
        assert codes(scene(second=changed(DATA, place, by))) == [], by
    for by in (-2, 2):
        assert codes(scene(second=changed(DATA, place, by))) == ["MIL1553_BIT_TIMING"], by


@pytest.mark.parametrize("by", [-1, 1])
def test_the_bit_rate(by):
    """Two lengths off in the same direction: each is legal, together they are two cycles off."""
    assert codes(scene(first=changed(changed(STATUS, 1, by), 2, by))) == ["MIL1553_BIT_RATE"]


def test_the_limits_of_the_bit_rate():
    """One part in a thousand is 3 cycles in three words, besides the 1 cycle of a single crossing."""
    fits, too_much = [list(s) for s in DATA], [list(s) for s in DATA]
    for k, place in enumerate((-40, -30, -20, -10)):
        fits[place][1] += 1
    assert codes(scene(second=fits)) == []
    for place in (-40, -30, -20, -10, -5):
        too_much[place][1] += 1
    assert codes(scene(second=too_much)) == ["MIL1553_BIT_RATE"]


def test_the_shortest_gap():
    end_of_reply = w.middle(STATUS, w.answer_at(RECEIVE, AT, T, STATUS))
    for gap, want in ((240, []), (239, ["MIL1553_GAP"])):
        start = end_of_reply + gap - TRANSMIT[0][1]
        wave = w.levels([(AT, RECEIVE), (start, TRANSMIT)],
                        [(w.answer_at(RECEIVE, AT, T, STATUS), STATUS), (w.answer_at(TRANSMIT, start, T, DATA), DATA)])
        assert codes(wave) == want, gap


def reply(*words):
    return w.stretches(*words)


ST, D1, D2 = w.word(0x2800, True), w.word(0x1111, False), w.word(0xFFFF, False)


def flat(text, bit):
    """The same word with both halves of `bit` at the level of the first."""
    at = 6 + 2 * bit
    return text[:at + 1] + text[at] + text[at + 2:]


@pytest.mark.parametrize("wave, code", [
    (scene(first=reply(w.word(0x2800, True, flip=True))), "MIL1553_PARITY"),
    (scene(second=reply(ST, D1, w.word(0xFFFF, False, flip=True))), "MIL1553_PARITY"),
    (scene(first=w.message(0x2C00)), "MIL1553_STATUS"),
    (scene(first=w.message(0x3000)), "MIL1553_STATUS"),
    (scene(second=w.message(0x2800, 0x1110, 0xFFFF)), "MIL1553_DATA"),
    (scene(second=w.message(0x2800, 0x8888, 0xFFFF)), "MIL1553_DATA"),  # bits in the wrong order
    (scene(first=reply(w.word(0x2800, False))), "MIL1553_SYNC"),
    (scene(second=reply(ST, w.word(0x1111, True), D2)), "MIL1553_SYNC"),
    (scene(second=reply(ST, flat(D1, 7), D2)), "MIL1553_MANCHESTER"),
    (scene(first=reply(flat(ST, 16))), "MIL1553_MANCHESTER"),
    (scene(second=reply(ST, D1)), "MIL1553_WORD_COUNT"),
    (scene(second=reply(ST, D1, D2, D2)), "MIL1553_WORD_COUNT"),
    (scene(first=w.message(0x2800, 0)), "MIL1553_WORD_COUNT"),
    (scene(second=reply(ST, D1, D2[:-2])), "MIL1553_WORD_LENGTH"),
    (scene(first=[]), "MIL1553_NO_REPLY"),
    (scene(second=[]), "MIL1553_NO_REPLY"),
    (scene(t1=121), "MIL1553_RESPONSE_TIME"),
    (scene(t1=-500), "MIL1553_COLLISION"),
])
def test_wrong_answers(wave, code):
    assert codes(wave)[0] == code
    assert len(codes(wave)) == 1


@pytest.mark.parametrize("quiet", [1, 1200])
def test_a_gap_inside_an_answer(quiet):
    begin = w.answer_at(TRANSMIT, LATER, T, DATA)
    first, rest = reply(ST), reply(D1, D2)
    wave = w.levels([(AT, RECEIVE), (LATER, TRANSMIT)],
                    [(w.answer_at(RECEIVE, AT, T, STATUS), STATUS), (begin, first), (begin + w.WORD + quiet, rest)])
    assert codes(wave) == ["MIL1553_WORD_GAP"]


def test_a_gap_inside_a_word():
    broken = scene()
    at = w.answer_at(TRANSMIT, LATER, T, DATA) + 1500
    broken[w.TXP][at] = broken[w.TXN][at] = 0
    assert codes(broken) == ["MIL1553_WORD_GAP"]


def test_silence_and_unwanted_answers():
    assert codes(scene(first=[]), [None, REPLIES[1]]) == []
    assert codes(scene(), [None, REPLIES[1]]) == ["MIL1553_UNWANTED"]
    second = w.levels([(AT, RECEIVE)], [(w.answer_at(RECEIVE, AT, T, STATUS), STATUS), (6000, STATUS)])
    assert codes(second, [[0x2800]]) == ["MIL1553_UNWANTED"]
    early = w.levels([(4000, RECEIVE)], [(100, STATUS), (w.answer_at(RECEIVE, 4000, T, STATUS), STATUS)])
    assert codes(early, [[0x2800]]) == ["MIL1553_UNWANTED"]
    assert codes(w.levels([], []), []) == []
    assert codes(w.levels([], [(100, STATUS)]), []) == ["MIL1553_UNWANTED"]


def test_messages_of_the_controller():
    assert codes(scene(), REPLIES[:1]) == ["MIL1553_EXTRA_MESSAGE"]
    assert codes(scene(), [*REPLIES, None]) == ["MIL1553_MISSING_MESSAGE"]
    noisy = scene()
    noisy[w.RXP][6000:6030] = [1] * 30
    assert codes(noisy) == []
    noisy[w.RXP][6000:6031] = [1] * 31
    assert codes(noisy) != []


def test_levels_of_the_lines():
    both = scene()
    at = w.answer_at(RECEIVE, AT, T, STATUS)
    both[w.TXP][at:at + 90] = both[w.TXN][at:at + 90] = [1] * 90
    assert codes(both) == ["MIL1553_BOTH_HIGH"]
    for pin in (w.TXP, w.TXN, w.RXP, w.RXN):
        high = scene()
        high[pin][:100] = [1] * 100
        assert codes(high) == ["MIL1553_IDLE_LEVEL"], pin
    reset_levels = scene()  # uo pins rest at 1 until the program claims them
    reset_levels[w.TXP][:100] = reset_levels[w.TXN][:100] = [1] * 100
    assert codes(reset_levels, settle_cycles=150) == []
    assert codes(reset_levels, settle_cycles=50) == ["PIN_NOT_SETTLED"]
    unknown = scene()
    unknown[w.TXP][5000] = "x"
    assert codes(unknown) == ["PIN_UNDEFINED"]


@pytest.mark.parametrize("cut, replies", [(100, REPLIES), (-40, [REPLIES[0]])])
def test_a_trace_that_ends_early(cut, replies):
    wave = scene() if cut > 0 else w.levels([(AT, RECEIVE)], [(w.answer_at(RECEIVE, AT, T, STATUS), STATUS)], tail=0)
    end = LATER + w.WORD + 100 if cut > 0 else cut
    assert codes({k: v[:end] for k, v in wave.items()}, replies) == ["MIL1553_TRUNCATED"]


def test_the_report_names_cycle_and_reason():
    found, = findings(scene(t1=239))
    assert found["cycle"] == w.middle(RECEIVE, AT) + 239
    assert "response time" in found["message"] and found["actual"] == "239 cycles"


@pytest.mark.parametrize("replies", [None, [[]], [[0x10000]], [5]])
def test_what_cannot_be_judged(replies):
    with pytest.raises(ConfigError):
        codes(scene(), replies)


# The findings of the review

def test_a_trace_that_ends_before_an_answer_to_the_last_message_could_come():
    wave = w.levels([(AT, RECEIVE)], [], tail=1000)
    end = AT + w.length(RECEIVE)
    for after, want in ((1, ["MIL1553_TRUNCATED"]), (839, ["MIL1553_TRUNCATED"]), (841, [])):
        assert codes({k: v[:end + after] for k, v in wave.items()}, [None]) == want, after


def moved(sent, first_half, by):
    """The transmission with every crossing from half bit `first_half` on `by` cycles later."""
    out, total = [list(s) for s in sent], 0
    for stretch in out:
        total += (stretch[1] + w.HALF // 2) // w.HALF
        if total >= first_half:
            stretch[1] += by
            return out


@pytest.mark.parametrize("by, want", [((0, 1), []), ((1, 1), ["MIL1553_WORD_LENGTH"]), ((-1, -1), ["MIL1553_WORD_LENGTH"])])
def test_a_word_is_1199_to_1201_cycles_from_sync_to_sync(by, want):
    """Each crossing is inside the drift rule; only the length of the second word, sync to sync, tells."""
    sent = w.message(0x2800, 0x1111, 0x2222, 0x3333)
    # the mid-sync crossings of words 1 and 2 are at half bits 43 and 83
    before, after = by
    sent = moved(sent, 43, -before)
    sent = moved(sent, 47, before)
    sent = moved(sent, 83, after)
    wave = w.levels([(AT, TRANSMIT)], [(w.answer_at(TRANSMIT, AT, T, sent), sent)])
    assert codes(wave, [[0x2800, 0x1111, 0x2222, 0x3333]]) == want


def test_the_words_of_the_controller():
    sent = [[0x2822, 0x1234, 0xBEEF], [0x2C22]]
    assert findings_of(scene(), sent) == []
    for wrong in ([[0x2822, 0x1234, 0xBEEE], [0x2C22]], [[0x2822, 0x1234], [0x2C22]], [[0x2822, 0x1234, 0xBEEF], [0x2C21]]):
        assert findings_of(scene(), wrong) == ["MIL1553_CONTROLLER"], wrong
    # a data sync where a command belongs
    wave = w.levels([(AT, w.stretches(w.word(0x2C22, False)))], [])
    assert findings_of(wave, [[0x2C22]], [None]) == ["MIL1553_CONTROLLER"]


def findings_of(wave, sent, replies=REPLIES):
    check = {"id": "c", "protocol": "mil1553", "pins": PINS, "config": {"clock_hz": 60_000_000},
             "expect": {"replies": replies, "sent": sent}}
    return [f["code"] for f in judge({"name": "t", "checks": [check]}, PinTrace.from_levels(wave))]


@pytest.mark.parametrize("quiet", [100, 150, 200])
def test_a_gap_inside_a_message_of_the_controller(quiet):
    first, rest = w.stretches(w.word(0x2822, True), w.word(0x1001, False)), w.stretches(w.word(0x0202, False))
    later = AT + 2 * w.WORD + quiet
    wave = w.levels([(AT, first), (later, rest)], [])
    assert findings_of(wave, [[0x2822, 0x1001, None, 0x0202]], [None]) == []
    assert findings_of(wave, [[0x2822, 0x1001, 0x0202]], [None]) == ["MIL1553_CONTROLLER"]
    assert codes(wave, [None]) == ["MIL1553_EXTRA_MESSAGE"]
    answered = w.levels([(AT, first), (later, rest)], [(later + w.WORD + 200, STATUS)])
    assert findings_of(answered, [[0x2822, 0x1001, None, 0x0202]], [None]) == ["MIL1553_UNWANTED"]
    # a command sync does not continue a message
    command = w.levels([(AT, first), (later, TRANSMIT)], [])
    assert findings_of(command, [[0x2822, 0x1001, None, 0x0202]], [None]) != []


@pytest.mark.parametrize("sent", [[[0x2822]], [[None, 1], [2]], [[1, None], [2]], [[1, None, None, 2], [3]], [[], [1]]])
def test_what_sent_cannot_be(sent):
    with pytest.raises(ConfigError):
        findings_of(scene(), sent)


def flat_parity(value):
    return w.stretches(flat(w.word(value, True), 16))


def test_the_gap_counts_from_the_nominal_middle_of_a_parity_bit_without_transition():
    bad = flat_parity(0x2822)
    for gap, want in ((240, []), (239, ["MIL1553_GAP"])):
        start = AT + w.MID_PARITY + gap - w.MID_SYNC
        wave = w.levels([(AT, bad), (start, TRANSMIT)], [(w.answer_at(TRANSMIT, start, T, DATA), DATA)])
        assert codes(wave, [None, REPLIES[1]]) == want, gap


@pytest.mark.parametrize("ppm", [-1000, 0, 1000])
def test_the_controller_counts_from_the_nominal_middle_too(ppm):
    messages = [{"command": 0x2822, "bad_manchester": [[0, 16]], "silent": True}, {"command": 0x2C22}]
    rxp, rxn, device = play({"messages": messages, "delay_cycles": 200, "rate_ppm": ppm}, 6000)
    assert device.starts[1] + w.MID_SYNC == 200 + w.MID_PARITY + 240
    wave = {"rst_n": [0] * 3 + [1] * 5997, w.RXP: rxp, w.RXN: rxn, w.TXP: [0] * 6000, w.TXN: [0] * 6000}
    assert codes(wave, [None, None]) == []


def test_the_controller_makes_a_gap_inside_a_message():
    message = {"command": 0x2822, "data": [0x1001, 0x0202], "gaps": [[2, 150]]}
    first, rest = w.stretches(w.word(0x2822, True), w.word(0x1001, False)), w.stretches(w.word(0x0202, False))
    assert play({"messages": [message], "delay_cycles": 200}, 7000)[:2] == expected(7000, (200, first), (2750, rest))
    for gaps in ([[0, 100]], [[3, 100]], [[1, 0]]):
        with pytest.raises(ConfigError):
            Mil1553Controller({"messages": [{**message, "gaps": gaps}]})


def test_offsets_leave_room_for_the_rate():
    """With 9 cycles between the offsets and a rate that is off, a length was off by 10."""
    for ppm in (-1000, 1000):
        with pytest.raises(ConfigError):
            Mil1553Controller({"messages": [], "offsets": [-5, 4], "rate_ppm": ppm})
        Mil1553Controller({"messages": [], "offsets": [-4, 4], "rate_ppm": ppm})
    Mil1553Controller({"messages": [], "offsets": [-5, 4]})


def test_every_length_of_the_scenarios_is_within_9_cycles():
    for path in SCENARIOS:
        config = next(p for p in yaml.safe_load(path.read_text())["peers"] if p["kind"] == "mil1553_controller")["config"]
        plain = [{k: v for k, v in m.items() if k not in ("gaps", "glitches", "at")} for m in config["messages"]]
        for message in plain:
            rxp, rxn, _ = play({**config, "messages": [message], "delay_cycles": 100}, 7000)
            line = [p - n for p, n in zip(rxp, rxn)]
            edges = [n for n in range(1, 7000) if line[n] != line[n - 1]]
            assert all(abs((b - a + 15) % 30 - 15) <= 9 for a, b in zip(edges, edges[1:])), path.stem


def test_the_glitches_keep_their_distance():
    """At least 150 cycles after the message before, and over at least 60 cycles before the next one. One glitch of
    1 cycle is followed by its message 61 cycles later."""
    shortest = []
    for path in SCENARIOS:
        scenario = yaml.safe_load(path.read_text())
        config = next(p for p in scenario["peers"] if p["kind"] == "mil1553_controller")["config"]
        _, device = terminal(scenario, 360)
        for k, (message, start) in enumerate(zip(config["messages"], device.starts)):
            for ahead, length, _ in message.get("glitches", []):
                assert ahead - length >= 60, path.stem
                shortest += [(ahead, length)]
                if k:  # words of 1,200 cycles; the answer of the terminal comes on top and is shorter than the room here
                    end = device.starts[k - 1] + w.WORD * (1 + len(config["messages"][k - 1].get("data", []))) - 30
                    assert start - ahead >= end + 150, path.stem
    assert (61, 1) in shortest


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_each_scenario_names_the_words_of_its_controller(path):
    scenario = yaml.safe_load(path.read_text())
    config = next(p for p in scenario["peers"] if p["kind"] == "mil1553_controller")["config"]
    sent = scenario["checks"][0]["expect"]["sent"]
    assert [[v for v in m if v is not None] for m in sent] \
        == [[m["command"], *m.get("data", [])] for m in config["messages"]]
    if sent:  # a device that sends one word wrong is noticed
        wave, _ = terminal(scenario, 360)
        check = json.loads(json.dumps(scenario["checks"][0]))
        check["expect"]["sent"][0][-1] ^= 0x0100
        found = judge({"name": "t", "checks": [{**check, "settle_cycles": None}]}, PinTrace.from_levels(wave))
        assert [f["code"] for f in found] == ["MIL1553_CONTROLLER"]


# The controller

def play(config, cycles, tx=()):
    """Levels of the four lines. `tx` is what the terminal sends: (start cycle, stretches)."""
    device = Mil1553Controller(config)
    sent = w.levels([], list(tx), tail=cycles)
    rx = {"rxp": [0], "rxn": [0]}
    for n in range(cycles):
        for role, level in device.step({"txp": sent[w.TXP][n], "txn": sent[w.TXN][n]}).items():
            rx[role].append(level)
    return rx["rxp"][:cycles], rx["rxn"][:cycles], device


def expected(cycles, *sent):
    wave = w.levels(list(sent), [], tail=cycles)
    return wave[w.RXP][:cycles], wave[w.RXN][:cycles]


def test_the_controller_sends_the_words_of_the_sheet():
    message = {"command": 0x2822, "data": [0x1234, 0xBEEF]}
    assert play({"messages": [message], "delay_cycles": 200}, 6000)[:2] == expected(6000, (200, RECEIVE))


def test_the_gaps_of_the_controller():
    messages = [{"command": 0x2822, "data": [0x1234, 0xBEEF]}, {"command": 0x2C22}]
    config = {"messages": messages, "delay_cycles": 200}
    reply_at = w.answer_at(RECEIVE, 200, 500, STATUS)
    after_answer = w.middle(STATUS, reply_at) + 240 - 90
    assert play(config, 9000, [(reply_at, STATUS)])[2].starts == [200, after_answer]
    assert play(config, 9000)[2].starts == [200, w.middle(RECEIVE, 200) + 840 - 90]  # no answer: it waits 14 us
    messages[0]["silent"] = True
    assert play(config, 9000)[2].starts == [200, w.middle(RECEIVE, 200) + 240 - 90]
    messages[1]["at"] = 7000
    assert play(config, 9000)[2].starts == [200, 7000]


@pytest.mark.parametrize("ppm, offsets", [(1000, [0, -4, 4, -2, 3]), (-1000, [0, 4, -4, 3, -2])])
def test_the_extremes_of_the_controller(ppm, offsets):
    config = {"messages": [{"command": 0x2822, "data": [0x1234, 0xBEEF]}], "delay_cycles": 200, "rate_ppm": ppm,
              "offsets": offsets}
    rxp, rxn, _ = play(config, 6000)
    line = [p - n for p, n in zip(rxp, rxn)]
    got = [n for n in range(1, 6000) if line[n] != line[n - 1]]
    ideal = expected(6000, (200, RECEIVE))
    plain = [p - n for p, n in zip(*ideal)]
    want = [n for n in range(1, 6000) if plain[n] != plain[n - 1]]
    assert len(got) == len(want)
    off = [g - (200 + (n - 200) * (1 + ppm / 1e6)) for g, n in zip(got, want)]
    assert max(off) <= 5.5 and min(off) >= -5.5 and max(off) - min(off) >= 8
    assert max(abs((b - a) - (d - c)) for a, b, c, d in zip(got, got[1:], want, want[1:])) in (8, 9)


@pytest.mark.parametrize("fault, words", [
    ({"bad_parity": [1]}, [w.word(0x2821, True), w.word(0x00FF, False, flip=True)]),
    ({"bad_manchester": [[1, 3]]}, [w.word(0x2821, True), flat(w.word(0x00FF, False), 3)]),
    ({"bad_sync": [0]}, ["++----" + w.word(0x2821, True)[6:], w.word(0x00FF, False)]),
    ({"bad_sync": [1]}, [w.word(0x2821, True), "--++++" + w.word(0x00FF, False)[6:]]),
])
def test_the_faults_of_the_controller(fault, words):
    config = {"messages": [{"command": 0x2821, "data": [0x00FF], **fault}], "delay_cycles": 100}
    assert play(config, 4000)[:2] == expected(4000, (100, w.stretches(*words)))


def test_the_glitches_of_the_controller():
    config = {"messages": [{"command": 0x2821, "glitches": [[300, 30, "p"], [100, 2, "n"]]}], "delay_cycles": 1000}
    rxp, rxn, _ = play(config, 4000)
    want_p, want_n = expected(4000, (1000, w.message(0x2821)))
    want_p[700:730], want_n[900:902] = [1] * 30, [1] * 2
    assert (rxp, rxn) == (want_p, want_n)


def test_a_controller_that_says_nothing():
    rxp, rxn, _ = play({"messages": []}, 500)
    assert set(rxp) == set(rxn) == {0}


@pytest.mark.parametrize("config", [
    {}, {"messages": [{}]}, {"messages": [{"command": 0x10000}]}, {"messages": [{"command": 1, "word": 2}]},
    {"messages": [], "rate_ppm": 1001}, {"messages": [], "offsets": [6]}, {"messages": [], "offsets": [-5, 5]},
    {"messages": [{"command": 1, "glitches": [[100, 31, "p"]]}]}, {"messages": [{"command": 1, "bad_parity": [1]}]}])
def test_what_the_controller_refuses(config):
    with pytest.raises(ConfigError):
        Mil1553Controller(config)


# The scenarios

def terminal(scenario, response):
    """The trace of an ideal terminal against the controller of `scenario`. It is told the answers, but not the times."""
    peer = next(p for p in scenario["peers"] if p["kind"] == "mil1553_controller")
    device = Mil1553Controller(peer["config"])
    replies = list(scenario["checks"][0]["expect"]["replies"])
    n_cycles = scenario["max_cycles"]
    wave = {pin: [0] * n_cycles for pin in PINS.values()}
    rx, quiet, crossing, before = (0, 0), 0, 0, (0, 0)
    busy, started = 0, 0
    parts = [1 + len(m.get("gaps", [])) for m in peer["config"]["messages"]]  # bursts of each message
    for n in range(n_cycles):
        wave[w.RXP][n], wave[w.RXN][n] = rx
        out = device.step({"txp": wave[w.TXP][n], "txn": wave[w.TXN][n]})
        if rx != (0, 0):
            started = started if busy else n
            busy, quiet = busy + 1, 0
            if before not in ((0, 0), rx):
                crossing = n
        else:
            quiet += 1
            if quiet == 60 and busy > 60:  # a burst has ended; a glitch is shorter
                parts[0] -= 1
            if quiet == 60 and busy > 60 and not parts[0]:  # and with it a message
                parts.pop(0)
                words = replies.pop(0)
                if words is not None:
                    reply = w.message(*words)
                    at = crossing + response - reply[0][1]
                    for level, cycles in reply:
                        wave[w.TXP if level == "+" else w.TXN][at:at + cycles] = [1] * cycles
                        at += cycles
            if quiet >= 60:
                busy = 0
        before, rx = rx, (out["rxp"], out["rxn"])
    assert replies == [], "the controller did not send all its messages in max_cycles"
    wave["rst_n"] = [0] * 3 + [1] * (n_cycles - 3)
    return wave, device


def test_there_are_15_scenarios():
    assert len(SCENARIOS) == 15


@pytest.mark.parametrize("response", [240, 360, 720])
@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_an_ideal_terminal_passes_the_bus_check(path, response):
    scenario = yaml.safe_load(path.read_text())
    assert scenario["max_cycles"] <= 250_000
    wave, _ = terminal(scenario, response)
    bus = scenario["checks"][0]
    assert bus["id"] == "bus"
    trace = PinTrace.from_levels(wave)
    assert judge({"name": "t", "checks": [{**bus, "settle_cycles": None}]}, trace) == []


@pytest.mark.parametrize("response", [200, 760])
@pytest.mark.parametrize("path", [p for p in SCENARIOS if "no_controller" not in p.stem], ids=lambda p: p.stem)
def test_a_late_or_early_terminal_fails_the_bus_check(path, response):
    scenario = yaml.safe_load(path.read_text())
    wave, _ = terminal(scenario, response)
    found = judge({"name": "t", "checks": [{**scenario["checks"][0], "settle_cycles": None}]}, PinTrace.from_levels(wave))
    assert [f["code"] for f in found] == ["MIL1553_RESPONSE_TIME"]


def test_a_terminal_that_answers_where_nobody_asked_fails_the_silent_scenario():
    scenario = yaml.safe_load((ROOT / "test/scenarios/w13_mil1553_no_controller.yaml").read_text())
    wave, _ = terminal(scenario, 360)
    wave[w.TXP][60000:60090] = [1] * 90
    found = judge({"name": "t", "checks": [{**scenario["checks"][0], "settle_cycles": None}]}, PinTrace.from_levels(wave))
    assert [f["code"] for f in found] == ["MIL1553_UNWANTED"]


def test_the_contract_and_the_scenarios_name_the_same_pins():
    for path in SCENARIOS:
        checks = yaml.safe_load(path.read_text())["checks"]
        assert json.dumps(checks[0]["pins"]) == json.dumps(PINS)
