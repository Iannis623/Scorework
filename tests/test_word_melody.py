"""Model-free vocal expression, competing harmonies and syllable tests."""

from pathlib import Path
import sys
import numpy as np
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_context as wc
import word_melody as tune
import word_review
from word_voice import RATE, rms


def check_auto_word():
    missed = dict(
        new="rain", start=1.0, end=1.62, voice_fit=0.923,
        recognized=dict(mix=False, vocal=True, alone=False),
        flow=dict(mean_absolute_db=0.19, low_db=-0.44),
        delivery=dict(timing_ms=23.0),
        melody_check=dict(median=0.38, excess=0.07),
    )
    good = dict(missed, voice_fit=0.924, recognized=dict(mix=True, vocal=False, alone=True))
    assert word_review.retry_word(missed)
    assert word_review.clearer_word(missed, good)
    for fields in (
        dict(start=1.45), dict(new="soft rain"), dict(voice_fit=None),
        dict(guide="word"), dict(voicing="front"), dict(reference=3),
        dict(take=2), dict(pitch_steps=2), dict(pronounce="rayn"),
        dict(sample_info={"mode": "voice"}), dict(sung_span=[1.0, 1.65]),
        dict(recognized={"mix": True}), dict(recognized={}),
    ):
        assert not word_review.retry_word(dict(missed, **fields))
    for fields in (
        dict(voice_fit=0.899), dict(voice_fit=None), dict(voice_fit=0.901),
        dict(recognized={"alone": True}), dict(recognized={"mix": True}),
        dict(melody_check=None), dict(melody_check=dict(median=1.3, excess=0.71)),
        dict(flow=dict(mean_absolute_db=0.45, low_db=-0.8)),
        dict(flow=dict(mean_absolute_db=0.24, low_db=-2.7)),
        dict(delivery={"timing_ms": 34}), dict(syllable_gap={"early_or_late": True}),
    ):
        assert not word_review.clearer_word(missed, dict(good, **fields))
    solo = dict(good, recognized=dict(mix=False, vocal=True, alone=True))
    assert word_review.clearer_word(missed, solo)
    assert not word_review.clearer_word(missed, dict(solo, voice_fit=0.914))
    assert not word_review.retry_word(solo)


def check_harmony():
    # The second syllable is quieter on the low harmony, but the
    # fundamental and its overtone both support a continuing lead.
    x = np.arange(RATE) / RATE
    down = 330
    top = 510

    def note(f):
        return np.sin(2 * np.pi * x * f)

    carrier = 0.5 * note(top) + 0.35 * note(2 * top) + 0.06 * note(down)
    mid = np.where(x < 0.5, 0.4 * note(440) + 0.25 * note(880), carrier)
    num = lambda f: 69 + 12 * np.log2(f / 440)
    f = np.r_[np.full(45, 69.0), np.full(10, np.nan), np.full(45, num(down))]
    wave = mid.astype("f")
    corrected = tune.dominant(wave, f)
    assert np.allclose(corrected[:45], 69)
    assert np.isnan(corrected[45:55]).all()
    assert np.allclose(corrected[56:-3], num(top), atol=0.2)
    assert np.allclose(f[55:], num(down))
    for label, signal in [
        (
            "already correct",
            np.where(
                x < 0.5, 0.55 * note(440), 0.7 * note(down) + 0.25 * note(down * 2)
            ),
        ),
        (
            "weak second harmonic",
            np.where(x < 0.5, 0.55 * note(440), 0.5 * note(top) + 0.07 * note(down)),
        ),
        ("silence", np.zeros(RATE)),
        (
            "octave",
            np.where(
                x < 0.5, 0.55 * note(440), 0.5 * note(2 * down) + 0.25 * note(4 * down)
            ),
        ),
    ]:
        assert np.allclose(tune.dominant(signal, f), f, equal_nan=True), label
    same = np.full(100, num(down))
    assert np.array_equal(tune.dominant(wave, same), same)
    assert np.isnan(tune.dominant(wave, np.full(100, np.nan))).all()
    short = f.copy()
    short[:90] = 69.0
    short[96:] = 69.0
    assert np.allclose(tune.dominant(wave, short), short, equal_nan=True)


def check_syllables():
    n = round(0.69 * RATE)
    t = np.arange(n) / RATE
    loud = 0.10 * np.sin(550 * 2 * np.pi * t)
    stereo = np.stack((loud, loud), axis=1).astype("f")
    expected = np.r_[np.full(29, 70.0), np.full(10, np.nan), np.full(30, 73.0)]
    fresh = expected.copy()
    fresh[:29] += 4
    drift = tune.accuracy(expected, fresh)
    assert drift["frames"] == 59 and drift["within"] == 30
    assert drift["excess"] > 1.5
    assert tune.accuracy(expected, expected)["excess"] == 0
    assert tune.accuracy(expected, np.full_like(expected, np.nan)) is None
    assert tune.accuracy(expected, fresh[:-1]) is None
    assert word_review.rank({"voice_fit": 0.92}) > word_review.rank(
        {"voice_fit": 0.94, "melody_check": drift}
    )
    bump = 0.11 * np.sin(433 * 2 * np.pi * t)
    other = np.stack((bump, bump), axis=1).astype("f")
    with patch("word_pitch.shifted", return_value=other) as shift:
        p = {}
        adjusted = tune.align_syllables(expected, fresh, stereo, lambda _: expected, p)
        assert shift.called and shift.call_args.args[1] == -4
        assert p["syllable_checks"][0]["after"] == 0
        assert rms(stereo[: n // 3] - adjusted[: n // 3]) > 0.03
        assert np.array_equal(stereo[n // 2 :], adjusted[n // 2 :])
    # Stable second notes are anchors. Never repair a vocal with missing
    # pitch evidence or with a filter that loses the pitched segment.
    with patch("word_pitch.shifted", return_value=other):
        for measure in (lambda _: fresh, lambda _: np.full_like(fresh, np.nan)):
            p = {}
            assert (
                tune.align_syllables(expected, fresh, stereo, measure, p) is stereo
                and p == {}
            )
        clean = expected.copy()
        clean[1:8] += 4
        assert (
            tune.align_syllables(expected, clean, stereo, lambda _: expected, {})
            is stereo
        )
    with patch("word_pitch.shifted", side_effect=ValueError):
        assert (
            tune.align_syllables(expected, fresh, stereo, lambda _: expected, {})
            is stereo
        )


def check_shout():
    n = round(0.62 * RATE)
    rng = np.random.default_rng(42)
    src = rng.normal(0, 0.044, (n, 2)).astype("f")
    take = rng.normal(0, 0.058, (n, 2)).astype("f")
    t = np.arange(n) / RATE
    tone = np.stack((np.sin(t * 2 * np.pi * 305),) * 2, axis=1).astype("f") * 0.1
    assert wc.has_grit(src, take)
    assert not wc.has_grit(src, tone)
    assert not wc.has_grit(tone, take)
    assert not wc.has_grit(src, np.zeros_like(take))
    assert not wc.has_grit(src[:4500], take[:4500])
    assert wc.measure_melody(None, src) is None
    assert wc.measure_melody(None, np.zeros_like(src)) is None
    before = take.copy()
    wet = wc.body(src, take, ["f", "ah", "r"], "shout")
    assert np.isfinite(wet).all() and wet.shape == take.shape
    assert 0.7 < rms(wet) / rms(src) < 1.4 and np.array_equal(take, before)
    good = dict(
        voice_fit=0.92, recognized=dict(mix=True), flow=dict(mean_absolute_db=0.11)
    )
    assert word_review.rank(good) > word_review.rank(
        dict(good, recognized={}, projected=True)
    )
    assert word_review.rank(dict(good, projected=True)) > word_review.rank(good)


def check_voiced_cycles():
    # Keep noise in the unvoiced middle, transpose the vowels by a major
    # sixth and keep the stereo image and length intact.
    n = round(0.6 * RATE)
    t = np.arange(n) / RATE
    phase = 2 * np.pi * 232 * t
    m = (
        0.08 * np.sin(phase)
        + 0.055 * np.sin(2 * phase + 0.3)
        + 0.011 * np.sin(3 * phase + 0.1)
    )
    middle = (t >= 0.21) & (t < 0.36)
    m[middle] = np.random.default_rng(16).normal(0.0, 0.004, middle.sum())
    x = np.stack((m, 0.6 * m), axis=1).astype("f")
    hz = 232.0 * 2 ** (9 / 12)
    track = np.full(60, 69 + 12 * np.log2(232 / 440))
    track[21:36] = np.nan
    y = tune.retune_voiced(x, track, track + 9.0)
    assert np.isfinite(y).all() and y.shape == x.shape
    assert np.max(abs(y[:, 1] - 0.6 * y[:, 0])) < 2e-6
    assert np.array_equal(
        x[int(0.25 * RATE) : int(0.32 * RATE)], y[int(0.25 * RATE) : int(0.32 * RATE)]
    )
    for a, b in [(0.02, 0.18), (0.4, 0.55)]:
        v = y[round(a * RATE) : round(b * RATE), 0]
        peak = np.argmax(abs(np.fft.rfft(v * np.hanning(len(v)), RATE * 3))) / 3
        assert abs(peak - hz) < 1.9, peak
    assert tune.retune_voiced(x, np.full_like(track, np.nan), track) is x


if __name__ == "__main__":
    check_auto_word()
    check_harmony()
    check_syllables()
    check_voiced_cycles()
    check_shout()
    print("Harmonic lead, individual syllables, clear shouts and fallbacks passed")
