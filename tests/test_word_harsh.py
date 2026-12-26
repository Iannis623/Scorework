"""Automatic delivery in the shared lyric edit and preview worker."""

from pathlib import Path
import sys
import tempfile

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Scorework"))
from test_vocal_activity import calls
import singing
import word_edits
import word_harsh
import word_mix
import word_timing

RATE = singing.RATE


def edits(path):
    phrases = [
        dict(start=0., units=[["we", 30], ["sing", 240]]),
        dict(start=3.10, units=[["now", 230]]),
        dict(start=6.43, units=[["now", 30]]),
        dict(start=7.32, units=[["now", 143]]),
    ]
    before = "[00:00.00]We sing\n[00:03.10]Now\n[00:06.43]Now\n[00:07.32]Now\n"
    planned = word_edits.plans(before, before.replace("Now", "Rise!"), phrases)
    evidence = {}
    cuts = word_timing.timings(path, phrases, planned, suggestions=evidence)
    scream, grunt, sung = cuts
    assert [word_edits.delivery(p) for p in cuts] == ["scream", "grunt", ""]
    assert evidence == {
        i: (c["detected_delivery"], (c["start"], c["end"]))
        for i, c in enumerate(cuts[:2])
    }
    assert abs(scream["start"] - 1) < .05 and abs(scream["end"] - 5) < .05
    assert abs(grunt["start"] - 6.36) < .05 and abs(grunt["end"] - 6.76) < .05
    assert planned[0]["start"] == 3.1 and "detected_delivery" not in planned[0]
    assert word_edits.delivery_label(scream) == "Auto · Sustained scream"
    assert not word_edits.delivery(dict(grunt, voicing="plain"))
    assert not word_edits.delivery(dict(grunt, guide="phrase"))
    assert not word_edits.delivery(dict(grunt, sample={"mode": "voice"}))
    assert word_edits.delivery(dict(grunt, sample={"mode": "guide"})) == "grunt"
    assert word_edits.delivery(dict(sung, voicing="scream")) == "scream"
    assert not word_edits.delivery(dict(grunt, pitch_only=True))
    # The first cue ran late. Editing the word before it must stop at
    # the actual onset, with or without a simultaneous change to the call.
    previous = dict(phrase=0, first=1, last=2, start=.35, end=3.10, old="sing", new="stay")
    only, = word_timing.timings(path, phrases, [previous])
    pair, same = word_timing.timings(path, phrases, [previous, planned[0]])
    assert only["end"] == pair["end"] == only["next_call"] == same["start"]
    locked = dict(previous, start=.52, end=.97, reviewed=True)
    held, = word_timing.timings(path, phrases, [locked])
    assert held["start"] == .52 and held["end"] == .97
    reviewed = dict(scream, start=1.2, reviewed=True)
    trimmed, = word_timing.timings(path, phrases, [reviewed])
    assert trimmed == reviewed
    moved = dict(reviewed, start=7.4, end=8.5)
    suggestions = {}
    changed, = word_timing.timings(path, phrases, [moved], suggestions=suggestions)
    assert changed["start"] == 7.4 and not word_edits.delivery(changed)
    assert suggestions == {0: evidence[0]}  # undoing the trim can restore Auto
    swapped, = word_timing.timings(path, phrases, [dict(planned[0], timing="swap")])
    assert swapped["start"] == 3.1 and not word_edits.delivery(swapped)
    return cuts[:2]


def check_guide():
    class Singer:
        def sing(self, q):
            units = q["units"]
            frames = sum(n for _, n in units)
            assert min(n for _, n in units) >= 1
            assert .7 < frames / singing.FPS < 1.
            assert len(q["pitches"]) == len(q["times"]) == len(q["dynamics"])
            t = np.arange((frames + 30) * singing.HOP) / RATE
            return (.15 * np.sin(2 * np.pi * 132 * t)).astype("f")

    q = dict(units=[["a", 1], ["word", 330]])
    out = word_harsh.guide(Singer(), q, ["ah", "w", "er", "d"])
    assert .7 < len(out) / RATE < 1. and np.isfinite(out).all()
    assert q == dict(units=[["a", 1], ["word", 330]])


def check_render(directory, path, voice, cuts):
    t = np.arange(len(voice)) / RATE
    band = .09 * np.column_stack([np.sin(2 * np.pi * f * t) for f in (127, 467)])
    prior = np.column_stack([voice, .83 * voice])
    gain = .72
    master = band + gain * prior
    paths = [directory / name for name in ("mix.wav", "lead.wav", "backing.wav")]
    for p, audio in zip(paths, [master, .8 * prior, .2 * prior]):
        sf.write(p, audio, RATE, subtype="FLOAT")
    # A small deterministic dry guide. No model downloads in this test.
    clock = np.arange(round(.61 * RATE)) / RATE
    dry = .1 * np.sin(2 * np.pi * 167 * clock)
    dry += .056 * np.sin(2 * np.pi * 503 * clock)
    dry += .059 * np.random.default_rng(4).normal(size=len(clock)) * (clock > .52)
    phones = ["r", "ay", "z"]
    for patch in cuts:
        kind = word_edits.delivery(patch)
        a, b = [round(RATE * patch[key]) for key in ("start", "end")]
        start, stop, tracks = word_mix.build_patch(
            paths, path, patch, 10., None, dry, phones, gain, style=kind,
        )
        assert a <= start < stop <= b and patch["delivery_used"] == kind
        assert stop - start >= .98 * (b - a)
        mix, lead, backing = tracks
        assert np.all(np.isfinite(mix)) and abs(mix).max() < 1.
        assert np.max(abs(mix - master[start:stop])) > .02
        np.testing.assert_allclose(mix - (lead + backing) * gain, band[start:stop], atol=2e-6)
        original = prior[a:b].copy()
        altered, mask = word_harsh.render(prior, dry, phones, a, b, kind)
        assert np.array_equal(altered[:a], prior[:a]) and np.array_equal(altered[b:], prior[b:])
        assert np.array_equal(prior[a:b], original)
        assert mask[a] == mask[b - 1] == 0
        other, _ = word_harsh.render(prior, .65 * dry + .06 * np.sin(3211 * clock),
                                     ["b", "iy", "t", "ah"], a, b, kind)
        assert np.std(other[a:b] - altered[a:b]) > .005
        # A loud hit before the breakdown masks the consonant. Match only
        # the source intensity, never copy a channel or use its polarity.
        bed = band[a:b].copy()
        bed[:round(.09 * RATE)] *= 8
        bed[round(.10 * RATE):] *= .01
        keep = bed.copy()
        if kind == "grunt":
            assert word_harsh._masked_opening(original, bed) > .5

        def apply(ref):
            return word_harsh.render(prior, dry, ["b", "ae", "th"], a, b, kind,
                                     reference=ref, band=bed)[0]

        result = apply(original)
        assert np.isfinite(result).all() and np.array_equal(bed, keep)
        np.testing.assert_allclose(result, apply(-original), atol=1e-7)
        assert np.array_equal(result[:a], prior[:a]) and np.array_equal(result[b:], prior[b:])
        with np.testing.assert_raises(ValueError):
            word_harsh.render(prior, np.zeros_like(dry), phones, a, b, kind)
        # Older note singers can flatten a scream into a clean pitched tone.
        # Already rough takes need no replacement excitation. The recovery
        # uses measurements only, including for opposite-phase input.
        grunt = kind == "grunt"
        assert word_harsh._texture(original, original, grunt) is original
        clean = np.column_stack([.12 * np.sin(2 * np.pi * 186 * t[a:b])] * 2)
        ref = np.column_stack([voice[a:b], -voice[a:b]])
        restored = word_harsh._texture(clean, ref, grunt)
        assert np.isfinite(restored).all()
        assert word_harsh._rough_fraction(clean) < .1
        assert word_harsh._rough_fraction(restored) > .5
        np.testing.assert_array_equal(restored, word_harsh._texture(clean, -ref, grunt))
        assert abs(np.corrcoef(restored[:, 0], ref[:, 0])[0, 1]) < .2


if __name__ == "__main__":
    check_guide()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        source = folder / "vocals.flac"
        data = calls(source, RATE)
        check_render(folder, source, data, edits(source))
    print("Automatic scream and grunt timing, user overrides, re-articulation and unchanged band passed")
