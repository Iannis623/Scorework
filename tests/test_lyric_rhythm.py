"""Beat preservation, pronunciation and fast vocal-line regressions."""

import copy
import json
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base / ("app" if (base / "app").is_dir() else "Scorework")))
import engine
import align_words
import band_analysis
import lyric_edit
import lyric_rhythm as rhythm
import lyrics
import singing
import vocal_cues
import word_phones
import word_studio


def collapsed_words():
    words = [
        dict(start=1.0, end=1.06, word="We", confidence=0.85),
        dict(start=1.0, end=1.06, word="can"),
        dict(start=1.0, end=2.15, word="sing"),
        dict(start=3.0, end=3.55, word="now"),
        dict(start=4.0, end=4.12, word="so"),
        dict(start=4.04, end=4.3, word="fast"),
        dict(start=5.0, end=5.06, word="so"),
        dict(start=5.0, end=5.08, word="fast"),
    ]
    before = copy.deepcopy(words)
    out = rhythm.separate_onsets(words)
    assert words == before and out[3] == words[3] and out[0]["confidence"] == 0.85
    assert [w["word"] for w in out] == [w["word"] for w in words]
    assert all(0 < a["start"] < a["end"] <= b["start"] for a, b in zip(out, out[1:]))
    assert [w["start"] for w in out] == [1, 1.06, 1.12, 3, 4, 4.04, 5, 5.04]
    assert out[2]["end"] == 2.15 and out[-1]["end"] == 5.08
    assert rhythm.separate_onsets(out) == out
    assert rhythm.separate_onsets([]) == []


def edits():
    units = [["Fly", 28], ["with", 50], ["us", 20], ["home", 108]]
    q = dict(start=1.0, units=units, pitches=[63, 64], times=[0, 3], dynamics=[1, 1])
    before = copy.deepcopy(q)
    edited = lyric_edit.changed_lines(
        "[00:01.00]Fly with us home", "[00:01.00]Fly with all of us home", [q], {}
    )[0]
    assert q == before and sum(n for _, n in edited["units"]) == 206
    assert edited["units"][0] == units[0] and edited["units"][-2:] == units[-2:]
    assert all(n >= 7 for _, n in edited["units"])
    # A longer replacement should not regenerate the start, the sustained
    # ending or anything outside the original line.
    x = np.full((44100 * 5, 2), 0.1, "f")
    saved = x.copy()
    ranges = lyric_edit.replace(
        x, x * 0.8, x * 0.2, edited, np.ones(512 * 260, "f") * 0.1, q
    )
    assert 44100 < ranges[0][0] < ranges[-1][1] <= 44100 + 78 * 512 + 256
    assert np.array_equal(x[:ranges[0][0]], saved[:ranges[0][0]])
    assert np.array_equal(x[ranges[-1][1]:], saved[ranges[-1][1]:])
    assert np.any(x != saved)
    # A fast change has one continuous crossfade. A later, separate
    # change must leave the middle word alone.
    old = [["You", 22], ["let", 7], ["me", 8], ["sing", 41], ["now", 12]]
    revised = [["You", 22], ["hear", 7], ["us", 8], ["sing", 41], ["here", 12]]
    pos = np.arange(90 * 512) / 44100
    mask = lyric_edit.edit_mask(pos, revised, old)
    assert np.all(mask[23 * 512:32 * 512] == 1)
    assert not mask[:12 * 512].any() and not mask[38 * 512:66 * 512].any()
    assert mask[-1] == 1 and not lyric_edit.edit_mask(pos, old, old).any()
    # A word studio cut with the same word count retains its uneven beat.
    cut = dict(first=0, last=2, start=1.0, end=1 + 78 / singing.FPS, new="One two")
    with patch.object(word_studio, "melody", return_value=([0, 3], [62, 63])):
        result = word_studio.make_phrase(None, None, q, cut, {})
    assert result["units"] == [["one", 28], ["two", 50]]
    # Matched lyric inserts get a share based on syllables, without moving
    # the next shared onset or copying the previous recognition confidence.
    old = [dict(word="Look", start=0, end=1.2, confidence=0.9),
           dict(word="home", start=1.2, end=2.4, confidence=1.0)]
    new = lyrics._retitle(old, "Look wonderfully far home")
    assert new[-1]["start"] == 1.2 and new[-1]["end"] == 2.4
    assert new[1]["from_reference"] and "confidence" not in new[1]
    assert new[1]["end"] - new[1]["start"] > new[2]["end"] - new[2]["start"]


def attacks():
    empty = np.empty((0, len(align_words.LABELS)))
    env = np.zeros(420)
    env[:45] = 0.5
    env[150:195] = 0.55
    env[205:395] = 0.6
    words = "Hear those bells".split()
    priors = [dict(word=w, start=t) for w, t in zip(words, [0, 1.5, 2.05])]
    prior = np.array([0, 1.5, 2.05])
    assert vocal_cues.matching_line(priors, words, 0, 4, False)
    assert not vocal_cues.matching_line(priors, words, 0, 4, True)
    assert not vocal_cues.matching_line(priors, ["Sing", *words[1:]], 0, 4, False)
    cuts = vocal_cues.prepare([(0, "Hear those bells", False)], env, empty, {}, priors)
    assert cuts[-1]["end"] > 3.8
    assert np.max(abs(np.array([w["start"] for w in cuts]) - prior)) < 0.18
    # Broken/duplicate timestamps must not reverse the allocation, even
    # without any usable letter frames.
    times = align_words.locate(words, np.ones(3), empty, 0, 1, env, np.array([0, 0, 0]))
    assert times[0] == 0 and times[-1] == 1 and np.all(np.diff(times) > 0)
    rapid = np.array([0., .09, .19, .29, .41])
    times = align_words.locate(["Do", "it", "in", "a", "day"], np.ones(5), empty,
                               0, 2.8, env, rapid)
    assert times[-1] == 2.8 and max(abs(times[:-1] - rapid)) < .12
    assert min(np.diff(times)) >= .09
    for w in cuts:
        w["start"] = 0.1
    with patch.object(band_analysis, "vocal_pitch", return_value=np.full(420, 66.0)):
        phrases, notes = band_analysis.vocal_score(np.ones(441 * 420), [], cuts, {})
    assert len(phrases) == 1 and len(notes) == 3
    assert [w for w, _ in phrases[0]["units"]] == words
    assert all(n >= 7 for _, n in phrases[0]["units"])
    assert all(a < b for a, b, _, _ in notes)


def reviewed_timing(folder):
    # Keep an original pickup, a quiet gap and a sustained note across a
    # correction. The background part can start at the very same time.
    clock = [.243, .47, 1.72, 1.98, 3.48]
    original = [dict(word=w, start=clock[i], end=clock[i + 1], line=0)
                for i, w in enumerate("Fly with us home".split())]
    original.append(dict(word="Echo", start=.243, end=.73, backing=True, line=1))
    original.append(dict(word="Again", start=4, end=4.8, line=2))
    source = folder / "Words.json"
    source.write_text(json.dumps(original))
    saved = vocal_cues.saved_timing(folder)
    assert len(saved) == 3
    emissions = Mock(return_value=np.empty((0, len(align_words.LABELS))))
    env = np.ones(600)

    def prepare(cues):
        return vocal_cues.prepare(cues, env, emissions, {}, saved=saved)

    same = [(.24, "Fly near us home!", False), (.24, "Echo", True), (4, "Again", False)]
    result = prepare(same)
    assert [w["start"] for w in result[:4]] == clock[:-1]
    assert result[1]["word"] == "near" and result[4]["end"] == .73
    changed = prepare([(.24, "Fly with all of us home", False), same[-1]])
    assert [w["start"] for w in changed] == [.243, .47, .887, 1.303, 1.72, 1.98, 4]
    emissions.assert_not_called()
    # Two retimed lines require only one analysis pass. A merge should
    # never compress the words of both lines into the first phrase.
    moved = prepare([(.65, "Fly with us home", False), (4.1, "Again", False)])
    assert moved[0]["start"] == .65 and moved[-1]["start"] == 4.1
    emissions.assert_called_once()
    merged = prepare([(.24, "Fly with us home again", False)])
    assert merged[-1]["end"] > 4 and emissions.call_count == 2
    assert source.read_text() == json.dumps(original)
    source.write_text("invalid")
    assert not vocal_cues.saved_timing(folder)
    source.write_text(json.dumps([dict(original[0], end=float("nan"))]))
    assert not vocal_cues.saved_timing(folder)


def pronunciation():
    lex = {"four": ["f", "ao", "r"], "two": ["t", "uw"], "look": ["l", "uh", "k"],
           "go": ["g", "ow"], "glow": ["g", "l", "ow"], "beat": ["b", "iy", "t"]}
    assert rhythm.spoken("42!") == "forty two!"
    assert rhythm.spoken("04") == "zero four"
    assert singing.phones("4", lex) == lex["four"]
    assert singing.phones("looked", lex) == [*lex["look"], "t"]
    assert singing.phones("goooo!", lex) == lex["go"]
    assert singing.phones("glowbeat", lex) == lex["glow"] + lex["beat"]
    # Keep CMU stress in the reference and replacement singers, even
    # when the spelling requires number expansion or a sustained vowel.
    singer = object.__new__(word_studio.WordSinger)
    singer.dictionary = {
        "four": ["F", "AO1", "R"], "go": ["G", "OW1"], "look": ["L", "UH1", "K"]
    }
    cue = dict(units=[["4", 15], ["goooo!", 38], ["looked", 26]])
    for singer.prompt in (None, cue):
        phonemes, lengths = zip(*singer.units(cue))
        assert phonemes == ("en_F-AO1-R", "en_G-OW1", "en_L-UH1-K-T")
        assert abs(sum(lengths) * singing.FPS - 79) < 1e-6
    with patch.object(word_phones, "predict", return_value=("Z", "AH0", "R", "IY1")):
        assert singing.phones("Zuree", lex) == ["z", "ax", "r", "iy"]
        assert word_phones.english("Zuree", singer.dictionary) == ["Z", "AH0", "R", "IY1"]
    cues = vocal_cues.prepare([(0.1, "4 2", False)], np.ones(130), np.empty((0, 29)), lex)
    assert [w["word"] for w in cues] == ["4", "2"]
    lex["example"] = ["eh", "g", "z", "ax", "m", "p", "l", "s"]
    parts = list(singing.sung_units({"units": [["example", 13]]}, lex))
    assert sum(n for _, n in parts) == 13 and all(n >= len(p) for p, n in parts)


def budgets():
    rng = random.Random(43)
    for _ in range(400):
        units = [[rng.choice("abc"), rng.randint(1, 80)] for _ in range(rng.randint(1, 9))]
        words = [rng.choice("abcd") for _ in range(rng.randint(1, 9))]
        sizes = [rng.randint(1, 4) for w in words]
        n = rng.randint(7 * len(words), 440)
        lengths = rhythm.word_frames(units, words, sizes, n)
        assert len(lengths) == len(words) and sum(lengths) == n and min(lengths) >= 1
    assert rhythm.fit_onsets([0, 0, 60, 60], [7, 7, 7]) == [0, 7, 53, 60]
    try:
        rhythm.fit_onsets([0, 0, 1], [1, 1])
    except ValueError:
        pass
    else:
        raise AssertionError("An impossible note was silently dropped")


if __name__ == "__main__":
    collapsed_words()
    edits()
    attacks()
    with TemporaryDirectory() as name:
        reviewed_timing(Path(name))
    pronunciation()
    budgets()
    print("Sung rhythms, pronunciation, aligned insertions and untouched backing passed")
