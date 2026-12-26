"""Model-free regression checks for local line and word synthesis."""

import sys
import json
from pathlib import Path
import tempfile
from unittest.mock import patch
import numpy as np
import soundfile as sf
import torch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_context as wc
import word_edits as we
import word_singer
from word_voice import RATE, compress, rms
from singing import FPS


def fails(func, *args, **kwargs):
    try:
        func(*args, **kwargs)
    except ValueError:
        return
    raise AssertionError(f"{func.__name__} should have rejected that input")


def wave(n, freq=215):
    a = 0.08 * np.sin(2 * np.pi * freq * np.arange(n) / RATE)
    return np.column_stack((a, a * 0.45)).astype("f")


def check_guides():
    phrase = dict(start=0.0, units=[["let", 43], ["snow", 43], ["fall", 43]])
    p = dict(first=1, last=2, start=43 / FPS, end=86 / FPS, new="rain")
    lo, hi, before, after, head, tail = wc.selection(phrase, p, 1.52)
    assert (lo, hi, before, after, head, tail) == (
        0.0,
        1.52,
        "let snow fall",
        "let rain fall",
        False,
        False,
    )
    p2 = dict(p, start=0.0, first=0, last=2, pronounce="may it")
    assert wc.selection(phrase, p2, 5.0)[3:] == ("may it fall", True, False)
    p3 = dict(p, start=86 / FPS, end=129 / FPS, first=2, last=3, new="pass")
    assert wc.selection(phrase, p3, 5.0)[3:] == ("let snow pass", False, True)
    phones = ["r", "ey", "n"]
    assert wc.choices(p, phones) == ["word", "phrase"]
    assert wc.choices(dict(p, end=p["start"] + 1), ["m", "ey", "ih", "t"]) == [
        "phrase",
        "word",
    ]
    assert wc.choices(dict(p, guide="phrase"), phones) == ["phrase"]
    assert wc.choices(dict(p, guide="octaves"), phones) == ["octaves"]
    assert wc.choices(dict(p, guide="notes"), phones) == []
    assert wc.choices(dict(p, end=14), phones) == []
    return phrase, p, phones


def check_register():
    lower = wc.lower_melody(np.repeat([57.0, 72.0, 57.0], 32))
    assert len(lower) == 96 and np.allclose(lower[[15, 47, 80]], [57, 60, 57])
    assert wc.lower_melody(np.repeat([57.0, 59.0, 63.0], 32)) is None
    assert (
        wc.lower_melody(np.r_[np.full(30, 57), np.full(4, 69), np.full(31, 57)]) is None
    )
    assert wc.lower_melody(np.repeat([54.0, 85.0], 32)) is None
    assert wc.lower_melody(np.array([57.0, np.nan] * 45)) is None
    assert wc.lower_melody(np.repeat([58.0, 69.0], 8)) is None

    class Tone:
        def pitch(self, x):
            wave = x[round(0.25 * RATE) : -round(0.25 * RATE)]
            hz = np.argmax(abs(np.fft.rfft(wave, n=RATE)))
            return None, np.full(50 + round(len(wave) * 100 / RATE), hz)

    n = round(0.33 * RATE)
    target = wave(n, 330)
    for hz in (185, 494):
        test = wave(n, hz)
        p = {}
        fixed = wc.match_register(Tone(), target, test, p)
        assert fixed.shape == test.shape and fixed.dtype == np.float32
        assert p["register_check"]["after"] < 0.6
        assert p["register_check"]["before"] > 6.0
        assert p["register_check"]["frames"] == 33
    clear = wave(n, 337)
    assert wc.match_register(Tone(), target, clear, {}) is clear
    silent = np.zeros_like(target)
    assert wc.match_register(Tone(), silent, test, {}) is test
    wide = target.copy()
    wide[:, 1] = -wide[:, 1]
    assert wc.match_register(Tone(), wide, test, {}) is test
    with patch("word_pitch.shifted", side_effect=ValueError("No filter")):
        assert wc.match_register(Tone(), target, test, {}) is test

    def attempt(ref, raw, corrected=None):
        results = [
            np.asarray(row, dtype="f")
            for row in (ref, raw, corrected)
            if row is not None
        ]
        with (
            patch.object(wc, "_notes", side_effect=results),
            patch("word_pitch.shifted", return_value=test.copy()) as shift,
        ):
            p = {}
            assert wc.match_register(Tone(), target, test, p) is test
            assert not p and shift.call_count == int(corrected is not None)

    # Keep expressive contours and noisy/partial tracking. A filter that
    # loses most voiced frames cannot appear to improve the median error.
    ref = [68] * 30
    raw = [58] * 30
    attempt(ref, [58, 65] * 15)
    attempt(ref, [58, np.nan] * 15)
    attempt(ref, [58, 58, 67.5] * 10)
    attempt(ref, raw, [68] * 5 + [np.nan] * 25)
    attempt(ref, raw, [68, 68, 55] * 10)
    attempt(ref, raw, [65] * 30)


def check_edges(phones):
    n = 21832
    stereo = wave(n)
    for count in (700, 2040, n // 2, n, 2 * n):
        trial = compress(stereo, count)
        assert trial.shape == (count, 2) and np.isfinite(trial).all()
        assert np.allclose(trial[:, 1], trial[:, 0] * 0.45, atol=0.000001)
        if count > 5000:
            hz = np.argmax(np.abs(np.fft.rfft(trial.mean(1)))) * RATE / count
            assert abs(hz - 215) < 6
    silent = np.zeros_like(stereo)
    fails(wc.trim, silent, 0, n, head=True, tail=True)
    clip = np.pad(stereo, ((1200, 850), (0, 0)))
    for head, tail in [(True, True), (True, False), (False, True), (False, False)]:
        got = wc.trim(clip, 1200, n, head=head, tail=tail)
        assert got.shape == stereo.shape and np.isfinite(got).all()
    guide = wave(n, 340)
    old = wave(n + 2 * RATE)
    a = RATE
    b = a + n
    # Switching from the line singer to the note singer for a retake must
    # not touch another sample of the performance, even on the room tail.
    for room in (round(0.304 * RATE), 8000):
        x = np.pad(guide.mean(1), (15 * 512, 15 * 512))
        _, note_mask = wc.word_texture.render(old, x, None, phones, a, b, room, "front")
        _, line_mask = wc.arrange(old, guide, phones, a, b, room, "front")
        assert np.array_equal(note_mask > 0, line_mask > 0)
        assert np.flatnonzero(note_mask)[-1] == b + room - 2
    for style in ["plain", "front", "texture", "harmony", "shout"]:
        for room in [0, round(RATE * 0.28)]:
            out, mask = wc.arrange(old, guide, phones, a, b, room, style)
            assert np.array_equal(old[:a], out[:a]) and np.array_equal(
                old[b + room :], out[b + room :]
            )
            assert np.isfinite(out).all() and rms(out[a:b] - old[a:b]) > 0.0001
            assert mask.min() == 0 and mask.max() == 1
            assert np.allclose(out[mask == 0], old[mask == 0], atol=1e-8)
    fails(wc.arrange, old, guide[:-1], phones, a, b, 0, "texture")
    fails(wc.arrange, old, silent, phones, a, b, 0, "plain")


class FakeSinger:
    def __init__(self):
        self.calls = []

    def sing(
        self, reference, audio, before, after, seed, steps, guide=None, ensemble=None
    ):
        self.ensemble = ensemble
        self.calls.append([before, after, seed, steps, len(audio), len(reference)])
        self.guide = guide
        return wave(len(audio), 200 + seed % 53)


def check_cache(temp, phrase, p, phones):
    sf.write(temp / "source.wav", wave(2 * RATE), RATE, subtype="FLOAT")
    obj = wc.Guides(temp, temp / "source.wav", temp / "cache", {})
    obj.net = FakeSinger()
    vals = obj.net.calls
    line = obj.render(phrase, p, phones, "phrase")
    assert len(vals) == 1 and vals[0][1] == "let rain fall"
    assert (
        np.array_equal(obj.render(phrase, p, phones, "phrase"), line) and len(vals) == 1
    )
    assert line.shape == (round(p["end"] * RATE) - round(p["start"] * RATE), 2)
    assert not list(obj.cache.glob("*.wav"))
    entry = next(obj.cache.glob("*.npy"))
    entry.write_bytes(b"partial")
    assert (
        np.array_equal(obj.render(phrase, p, phones, "phrase"), line) and len(vals) == 2
    )
    word = obj.render(phrase, p, phones, "word")
    assert word.shape == line.shape and len(vals) == 3 and vals[-1][1] == "rain"
    obj.render(phrase, dict(p, take=2), phones, "phrase")
    assert vals[-1][2] != vals[0][2]
    obj.render(phrase, dict(p, pronounce="ray n"), phones, "word")
    assert len(vals) == 5 and vals[-1][1] == "ray n"
    obj.render(phrase, p, phones, "phrase", dict(start=0.12, units=[["warm", 56]]))
    assert len(vals) == 6 and vals[-1][0] == "warm"
    sf.write(temp / "source.wav", wave(2 * RATE, 170), RATE, subtype="FLOAT")
    obj.render(phrase, p, phones, "phrase")
    assert len(vals) == 7
    p2 = dict(p, end=p["start"] + 0.19, new="may it")
    quick = obj.render(phrase, p2, ["m", "ey", "ih", "t"], "word")
    assert len(quick) == round(p2["end"] * RATE) - round(p2["start"] * RATE)

    class Pitch:
        def pitch(self, x):
            return None, np.full(len(x) // 441, 440.0)

    for start in [0.0, 0.72, 1.8]:
        notes = wc.pitch_curve(Pitch(), obj.source, start, start + 0.2)
        assert len(notes) == 20 and np.allclose(notes, 69)
    fails(obj.render, phrase, p, phones, "contour")
    previous = len(vals)
    obj.render(phrase, p, phones, "contour", curve=notes)
    obj.render(phrase, p, phones, "contour", curve=notes)
    assert len(vals) == previous + 1
    assert obj.net.guide[0] == 0.1 and np.allclose(obj.net.guide[-1], 69)
    obj.render(phrase, p, phones, "contour", curve=notes + 1.5)
    assert len(vals) == previous + 2
    fails(obj.render, phrase, p, phones, "ensemble")
    bed = wave(len(word))
    fails(obj.render, phrase, p, phones, "ensemble", None, previous=bed[:-1])
    fails(obj.render, phrase, p, phones, "ensemble", None, previous=bed * 0)
    count = len(vals)
    for i in [1, 1, 0.75]:
        y = obj.render(phrase, p, phones, "ensemble", previous=bed * i)
        assert y.shape == bed.shape and obj.net.ensemble[3] == 9
    assert len(vals) == count + 2
    raw = obj.net.ensemble[0]
    assert raw.ndim == 2 and raw.shape[1] == 2 and raw.shape[0] > len(y)
    assert np.max(abs(raw[:4000])) == 0
    fails(obj.render, phrase, p, phones, "octaves", None, previous=bed)
    count = len(vals)
    duet = obj.render(phrase, p, phones, "octaves", previous=bed, curve=notes)
    assert duet.shape == bed.shape and np.isfinite(duet).all()
    assert len(vals) == count  # Both parts were already synthesized
    duet2 = obj.render(phrase, p, phones, "octaves", previous=bed, curve=notes - 12)
    assert len(vals) == count + 1 and duet2.shape == bed.shape
    borrowed = wave(len(bed) - 350, 139)
    repeat = obj.render(
        phrase, p, phones, "octaves", previous=bed, curve=notes, other_lead=borrowed
    )
    assert repeat.shape == bed.shape and not np.array_equal(repeat, duet)
    assert len(vals) == count + 1
    for bad in [borrowed[:5000], borrowed[:, 0], np.zeros_like(bed), bed * np.nan]:
        fails(
            obj.render,
            phrase,
            p,
            phones,
            "octaves",
            previous=bed,
            curve=notes,
            other_lead=bad,
        )
    source = dict(p, old="snow", phrase=0)
    nearby = dict(
        source, phrase=1, old="Snow,", start=p["start"] + 0.25, end=p["end"] + 0.25
    )
    shifted = dict(nearby, phrase=2, start=p["start"] + 0.5, end=p["end"] + 0.5)
    q = dict(units=[["rain", 43]], times=[0, 0.5], pitches=[62.0, 62.0])
    with (
        patch("word_studio.make_phrase", return_value=q) as make,
        patch("word_studio.octave_layer", return_value=True) as wide,
        patch("word_context.lower_melody", return_value=notes),
        patch.object(obj, "render", return_value=borrowed) as sing,
    ):

        def find(*ps):
            return wc.other_lower_part(obj, Pitch(), [phrase] * 3, ps, 0, q, phones, {})

        assert find(source) is None
        for change in (
            dict(phrase=0),
            dict(new="hail"),
            dict(old="drift"),
            dict(guide="word"),
            dict(take=2),
            dict(pitch_steps=2),
            dict(rhythm_ms=[0, 30]),
            dict(reference=3),
            dict(diction="it"),
            dict(pronounce="ray n"),
            dict(end=nearby["end"] + 0.06),
        ):
            assert find(source, dict(nearby, **change)) is None
        assert not make.called
        j, voice = find(source, shifted, nearby)
        assert j == 2 and voice is borrowed and sing.call_count == 1
        wide.return_value = False
        assert find(source, nearby) is None
        wide.return_value = True
        make.return_value = dict(q, pitches=[64.0, 64.0])
        assert find(source, nearby) is None and sing.call_count == 1
    assert not list(obj.cache.glob("*.wav"))
    src = torch.full((1, 300, 128), -10.0)
    src[:, :, 49] = 2
    prior = word_singer.pitch_hint(src, (0.2, 0.6, np.linspace(64, 67, 10)), 2, 1)
    assert torch.equal(prior[:, :220], src[:, :220])
    assert torch.equal(prior[:, 280:], src[:, 280:])
    assert torch.all(src.argmax(-1) == 49)
    assert prior[0, 220].argmax() == 64 and prior[0, 279].argmax() == 67
    assert 0.1 < prior[0, 245, 49].sigmoid() < 0.22
    assert torch.isfinite(prior).all()
    fails(word_singer.pitch_hint, src, (0.7, 1.5, notes), 2, 1)
    fails(obj.render, phrase, dict(p, end=13.0), phones, "word")
    # The final note guide should be able to take over without keeping
    # a second multi-gigabyte model alive. Audio caches remain usable.
    prior = obj.render(phrase, p, phones, "word")
    obj.release()
    obj.release()
    assert obj.net is None
    assert np.array_equal(prior, obj.render(phrase, p, phones, "word"))
    assert obj.net is None
    assert not we.has_phrase_voice(temp)


def check_context_infill():
    class Tokens:
        phone2id = {"<SEP>": 8, "_": 9}

        def encode(self, text):
            return [1 if c == "a" else 2 for c in text]

    encoder = Tokens()
    x = word_singer.place_tokens(encoder, "ab", ["aa", "ba", "bb"], 12, 70, 26, 48)
    assert x.shape == (1, 70) and x[0, :3].tolist() == [1, 2, 8]
    assert x[0, 12:15].tolist() == [1, 1, 9]
    assert x[0, 26:29].tolist() == [2, 1, 9]
    assert x[0, 48:51].tolist() == [2, 2, 8]
    fails(word_singer.place_tokens, encoder, "long", ["", "a", ""], 3, 12, 6, 9)
    fails(word_singer.place_tokens, encoder, "a", ["", "abc", ""], 4, 10, 8, 9)
    mask = word_singer.window_mask(70, 12, 26, 48, torch.float32)
    assert mask.shape == (1, 70, 1) and torch.count_nonzero(mask[:, :20]) == 0
    assert torch.all(mask[:, 26:48] == 1) and torch.count_nonzero(mask[:, 52:]) == 0
    fails(word_singer.window_mask, 70, 20, 19, 48, torch.float32)
    q = dict(start=1.0, units=[["one", 25], ["two", 40], ["three", 32]])
    p = dict(first=1, last=2, start=1.285, end=1.743, new="blue")
    a, b, pieces = wc.neighbors(q, p, 4.0)
    assert a < 1.285 < 1.743 < b and pieces == ("one", "blue", "three")
    assert wc.neighbors(q, dict(p, pronounce="blew"), 4.0)[2][1] == "blew"


def check_words(temp):
    path = temp / "utils/f5_tts/g2p/g2p"
    path.mkdir(parents=True)
    symbols = ["_", "s", "iː", "ŋ", "ɪ", "ts", "t", "ɛ", "n", "z", "æ", "d"]
    (path / "vocab.json").write_text(
        json.dumps({"vocab": {s: i for i, s in enumerate(symbols)}})
    )
    en = word_singer.English(
        temp,
        {
            "seen": ["s", "iy", "n"],
            "sits": ["s", "ih", "t", "s"],
            "sing": ["s", "ih", "ng"],
        },
    )
    assert en.encode("Seen, sits!") == [2, 3, 9, 1, 2, 5, 6]
    assert en.encode("singing") == [2, 5, 4, 5, 4]
    assert en.encode("Seeeen!") == en.encode("seen")


if __name__ == "__main__":
    phrase, p, phones = check_guides()
    check_register()
    check_context_infill()
    check_edges(phones)
    with tempfile.TemporaryDirectory() as name:
        check_cache(Path(name), phrase, p, phones)
        check_words(Path(name))
    print(
        "Line context, single words, pitch, stereo, private cache and guardrails passed"
    )
