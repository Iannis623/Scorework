"""Small acoustic conflicts. No speech models, network or song lyrics."""

from pathlib import Path
import numpy as np
import copy
import sys
import tempfile
from unittest.mock import patch

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base / ("app" if (base / "app").exists() else "Scorework")))
import align_words, word_verify as v, word_listen, cue_recovery as cues


def acoustic(text):
    p = np.full((220, len(align_words.LABELS)), -16.0)
    p[:, 0] = 0
    for i, c in enumerate(text.upper()):
        t = 76 + 2 * i
        p[t, 0] = -13.0
        p[t, align_words.LABELS.index(c)] = 0
    return p


def line():
    return [
        dict(word=w, start=i * 0.5, end=(i + 1) * 0.5, confidence=0.64)
        for i, w in enumerate("Start the new Coat, before we sing it".split())
    ]


def second(word="boat"):
    return [dict(text=f"Start the new {word} before we sing it", start=0.0, end=4.02)]


def test():
    env = np.ones(450)
    probe = acoustic("boat")
    words = line()
    old = copy.deepcopy(words)
    out, count = v.repair(words, second(), probe, env)
    assert count == 1 and out[3]["word"] == "Boat,"
    assert out[3]["start"] == 1.5 and out[3]["end"] == 2
    assert words == old and "confidence" not in out[3]
    assert out[3]["recovered"] == "second_reader"
    assert out[:3] + out[4:] == words[:3] + words[4:]
    # A missing phrase, weak acoustic evidence and different line content
    # should never force a whole new verse into the performance.
    for ref, phon in [
        (second(), acoustic("coat")),
        (second(), None),
        (second(""), probe),
        ([dict(text="not this sentence at all", start=0, end=4)], probe),
    ]:
        assert v.repair(words, ref, phon, env) == (old, 0)
    for protect in ("backing", "reviewed", "line", "response"):
        changed = line()
        changed[3][protect] = True
        assert v.repair(changed, second(), probe, env) == (changed, 0)
    phrase = acoustic("two|boats")
    revised, n = v.repair(words, second("two boats"), phrase, env)
    assert n == 2 and [w["word"] for w in revised[3:5]] == ["Two", "boats,"]
    assert revised[3]["start"] == 1.5 and revised[4]["end"] == 2
    assert revised[3]["end"] == revised[4]["start"]
    assert revised[3]["end"] > 1.57 and revised[4]["start"] < 1.93
    # Run the actual recovery function and ensure the preference is honored.
    import refrains

    with (
        tempfile.TemporaryDirectory() as name,
        patch.object(cues, "features", return_value=(env, np.zeros((450, 60)))),
        patch.object(cues, "repeat", return_value=[]),
        patch.object(cues, "classify", return_value=([], [])),
        patch.object(refrains, "retime", return_value=(words, 0, 0)),
        patch.object(cues, "choruses", return_value=[]),
        patch.object(refrains, "reduce_errors", return_value=(words, 0)),
        patch.object(refrains, "squeezed", return_value=(words, 0)),
        patch.object(word_listen, "available", return_value=True),
        patch.object(word_listen, "check", return_value=second()) as read,
    ):
        parent = Path(name)
        path = parent / "vocals.flac"
        warnings = []

        def check(active):
            return cues.recover(
                words, path, parent, lambda *a: None, warnings, active, probe
            )

        same, stats = check(False)
        assert not read.called and same == old
        result, stats = check(True)
        assert not warnings and result == out
        assert stats["second_reader_words"] == 1 and stats["second_reader_ranges"] == [
            [1.5, 2.0]
        ]
        assert not stats.get("estimated_ranges")
        read.side_effect = ValueError("Not available")
        unchanged, stats = check(True)
        assert unchanged == old and len(warnings) == 1 and "optional" in warnings[0]


def choose_take():
    detector = v.TakeLetters(Path("unused"))
    old = dict(new="light!", start=0., end=.7, voice_fit=.96, recognized={"mix": False, "vocal": True},
               delivery={"timing_ms": 24.}, flow={"mean_absolute_db": .18})
    best = (1.2, old, "a")
    other = (1.15, dict(old, voice_fit=.93), "b")
    with patch.object(detector, "read", side_effect=["like", "light"]):
        assert detector.choose([best, other], best) is other
        assert other[1]["letter_choice"] and not other[1]["recognized"]["mix"]
    # Preserve the listener's choice, good melody, successful words and
    # timing. A forced spelling match alone never wins the comparison.
    with patch.object(detector, "read", side_effect=AssertionError):
        for changes in (dict(take=2), dict(guide="notes"), dict(voicing="plain"),
                        dict(pronounce="lite"), dict(recognized={"mix": True}),
                        dict(sample_info={"name": "me"}), dict(new="light blue")):
            leader = (1.2, dict(old, **changes), "a")
            assert detector.choose([leader, other], leader) is leader
        for changes in (dict(voice_fit=.88), dict(flow={"mean_absolute_db": .8}),
                        dict(delivery={"timing_ms": 98.}), dict(recognized={"vocal": False})):
            trial = (1.15, dict(old, **changes), "b")
            assert detector.choose([best, trial], best) is best
    with patch.object(detector, "read", return_value="light") as read:
        assert detector.choose([best, other], best) is best and read.call_count == 1
    with patch.object(detector, "read", side_effect=RuntimeError) as read:
        assert detector.choose([best, other], best) is best
        assert detector.choose([best, other], best) is best and read.call_count == 1


if __name__ == "__main__":
    choose_take()
    test()
    print(
        "Acoustic checks, short substitutions, protected words and optional reader behavior passed"
    )
