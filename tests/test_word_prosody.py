"""Timing and intelligibility rules for short vocal edits without any model files."""

from pathlib import Path
import tempfile
import sys
import numpy as np
import soundfile as sf

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_prosody as wp
import word_review
import word_mix
from word_voice import RATE


def test_cycles():
    t = np.linspace(0, 1, 100)
    target = 61 + 0.45 * np.sin(2 * np.pi * 5 * t)
    trial = target + 5.1 + 12 * (t > 0.65)
    assert wp.pitch_bias(trial, target) == 5
    assert wp.pitch_bias(trial[:9], target[:9]) is None
    assert wp.pitch_bias(target, target) is None
    assert wp.pitch_bias(target + np.linspace(0, 7, len(t)), target) is None
    assert wp.pitch_bias(np.full_like(t, np.nan), target) is None
    old = wp.pitch_result(trial, target)
    close = wp.pitch_result(target + 0.22, target)
    assert wp.confirms(old, close)
    assert not wp.confirms(close, old)
    assert not wp.confirms(old, dict(close, frames=18, within=18))
    assert wp.pitch_result(t[:6], t[:6]) is None
    harmony = target.copy()
    harmony[0] = np.nan
    harmony[33:] -= 12
    report = wp.pitch_result(harmony, target)
    assert report["within"] == report["frames"] == 99
    assert report["register_within"] == 32


def test_delivery():
    t = np.arange(RATE) / RATE
    voice = (np.sin(t * 2 * np.pi * 262)[:, None] * np.array([[0.058, 0.050]])).astype(
        "f"
    )
    profile = dict(
        original=dict(syllables=2, accent=1), replacement=dict(syllables=2, accent=1)
    )

    def gap(t0):
        return voice * (1 - np.exp(-(((t - t0) / 0.048) ** 2)))[:, None]

    early = wp.syllable_gap(gap(0.305), gap(0.554), None, profile)
    assert early["early_or_late"] and early["offset_ms"] < -140
    for pos in (0.305, 0.755):
        x, y = gap(pos), gap(0.554)
        original = x.copy()
        measured = wp.syllable_gap(x, y, None, profile)
        trial, new = wp.fit_syllable(x, y, None, profile, measured)
        assert trial.shape == x.shape and np.array_equal(x, original)
        assert np.allclose(trial[:640], x[:640]) and np.allclose(trial[-640:], x[-640:])
        assert new["previous_ms"] == measured["offset_ms"]
        assert 15 <= abs(measured["offset_ms"]) - abs(new["offset_ms"]) <= 115
        assert np.isfinite(trial).all()
    assert wp.fit_syllable(voice, voice, None, profile, None) is None
    assert not wp.syllable_gap(gap(0.546), gap(0.554), None, profile)["early_or_late"]
    assert wp.syllable_gap(voice, voice, None, profile) is None
    assert (
        wp.syllable_gap(
            gap(0.305), gap(0.554), None, dict(profile, original=dict(syllables=1))
        )
        is None
    )
    assert wp.measure(voice, voice)["timing_ms"] == 0
    assert wp.measure(voice, voice[:100]) is None
    assert wp.measure(voice, voice * 0) is None
    reference = (voice * (0.52 + 0.48 * t[:, None])).astype("f")
    word = (voice * (1.0 - 0.48 * t[:, None])).astype("f")
    bed = (np.sin(t * 2 * np.pi * 89.5)[:, None] * np.array([[0.19, 0.175]])).astype(
        "f"
    )
    gain = 0.81
    mix = bed + word * gain
    initial = bed + reference * gain
    flow = word_review.error_db(initial, mix, 0, len(mix))
    patch = dict(
        new="melody",
        start=0.0,
        end=1.0,
        delivery=wp.measure(reference, word),
        flow=flow,
    )
    a, b = 1, len(mix) - 1
    tracks = [x[a:b] for x in [mix, word * 0.76, word * 0.24]]
    with tempfile.TemporaryDirectory() as name:
        paths = [Path(name) / (part + ".wav") for part in ["Mix", "Lead", "Harmony"]]
        for path, samples in zip(paths, [initial, reference * 0.77, reference * 0.23]):
            sf.write(path, samples, RATE, subtype="FLOAT")
        result = word_mix.refine_delivery(
            paths, patch, (a, b, tracks), reference, gain, None, None, None, None
        )
        assert "accent_fit" in patch and result[:2] == (a, b)
        after, lead, harmony = result[2]
        assert len(after) == len(mix) - 2
        assert patch["delivery"]["timing_ms"] < wp.measure(reference, word)["timing_ms"]
        np.testing.assert_allclose(after - gain * (lead + harmony), bed[a:b], atol=2e-7)
        np.testing.assert_allclose(lead * 0.24, harmony * 0.76, atol=2e-7)
        assert np.array_equal(tracks[0], mix[a:b])


def test_keep():
    old = dict(
        recognized=dict(mix=True, alone=False, vocal=True),
        flow=dict(mean_absolute_db=0.21, low_db=-0.42),
        voice_fit=0.911,
        melody_check=dict(within=23, frames=31, excess=0.315),
    )
    assert wp.keep(old, dict(old, voice_fit=0.906))
    for bad in [
        dict(voice_fit=0.895),
        dict(recognized=dict(vocal=True, alone=True)),
        dict(flow=dict(mean_absolute_db=0.33, low_db=-0.54)),
        dict(melody_check=dict(within=17, frames=31, excess=0.314)),
        dict(voice_fit=None),
    ]:
        assert not wp.keep(old, dict(old, **bad))

    reliable = dict(old, recognized=dict(mix=True, alone=True, vocal=True),
                    melody_check=dict(old["melody_check"], median=0.25, register_within=20),
                    delivery=dict(timing_ms=31), syllable_gap=dict(offset_ms=163))
    closer = dict(reliable, syllable_gap=dict(offset_ms=108), delivery=dict(timing_ms=29))
    assert wp.clear_take(reliable) and wp.keep_syllable(reliable, closer)
    for bad in (
        dict(melody_check=dict(reliable["melody_check"], register_within=10)),
        dict(melody_check=dict(reliable["melody_check"], median=0.51)),
        dict(voice_fit=0.891),
        dict(recognized=dict(mix=True, vocal=True, alone=False)),
        dict(syllable_gap=dict(offset_ms=170)),
        dict(delivery=dict(timing_ms=39)),
        dict(flow=dict(mean_absolute_db=0.51, low_db=-0.42)),
    ):
        assert not wp.keep_syllable(reliable, dict(closer, **bad))


if __name__ == "__main__":
    test_cycles()
    test_delivery()
    test_keep()
    print("Vowel timing, pitch and recognition guards passed")
