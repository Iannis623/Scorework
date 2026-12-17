"""Verify that octave reinforcement protects diction, timing and the band."""

import sys
from pathlib import Path
import numpy as np

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_overtones as wt
from word_voice import RATE


def test_sustained():
    voice = np.full(100, 58.0)
    assert wt.strength(voice, voice + 12.0, RATE) is None
    assert wt.strength(voice, voice * np.nan, RATE) is None
    trial = voice.copy()
    trial[::6] += 3
    assert wt.strength(voice, trial, RATE) is None
    trial[30:57] = voice[30:57] - 2.8
    trial[62:73] = np.nan
    weights = wt.strength(voice, trial, RATE)
    assert weights.shape == (RATE,) and 0 <= weights.min() < 0.001
    assert 0.7 < weights[round(0.42 * RATE)] <= 0.9
    assert np.max(weights[round(0.70 * RATE) :]) < 0.001


def test_reinforce():
    t = np.arange(RATE) / RATE

    def signal(f, bright):
        x = np.sin(2 * np.pi * f * t) + 0.45 * np.sin(2 * np.pi * bright * t)
        return (np.column_stack((x, np.roll(x, 6))) * 0.15).astype("f")

    original = signal(260, 2310)
    sung = signal(293, 2960)
    weights = np.full(len(t), 0.86, dtype="f")
    weights[:8000] = 0
    whole = wt.reinforce(original, sung, weights)
    low = wt.reinforce(original, sung, weights, True)
    assert np.allclose(wt.carrier(original, sung)[-1], sung[-1])
    for z in (whole, low):
        assert z.shape == sung.shape and np.isfinite(z).all()
        assert np.array_equal(z[:8000], sung[:8000])
        assert np.linalg.norm(z[9000:] - sung[9000:]) > 0.01
        assert not np.array_equal(z[:, 0], z[:, 1])

    # A borrowed guide must retain the new singer's bright partials.
    def partial(z, index):
        return abs(np.fft.rfft(z[:, 0])[index])

    assert partial(low, 2310) < 0.05 * partial(whole, 2310)
    assert partial(low, 260) > 0.35 * partial(whole, 260)
    muted = np.zeros_like(sung)
    assert np.array_equal(wt.reinforce(muted, muted, weights), muted)


def test_held_octave():
    t = np.arange(RATE) / RATE
    x = 0.1 * (np.sin(2 * np.pi * 220 * t) + 0.64 * np.sin(2 * np.pi * 440 * t))
    voice = np.column_stack([x, 0.72 * x]).astype("f")
    melody = np.full(100, 57.0)
    assert wt.octave_vowels(melody, melody, voice, True) is None
    weight = wt.octave_vowels(melody + 12.0, melody, voice, True)
    assert len(weight) == len(voice) and weight[20000] > 0.8
    raised = wt.raise_harmony(voice, melody, 0.8 * weight)
    assert raised.shape == voice.shape and np.isfinite(raised).all()
    assert np.max(abs(raised[:, 1] - 0.72 * raised[:, 0])) < 0.0002
    partials = np.abs(np.fft.rfft(raised[:, 0]))
    assert partials[440] > partials[220]
    before = dict(
        melody_check=dict(
            within=54, register_within=20, frames=60, median=0.14, excess=0.2
        ),
        recognized=dict(mix=True, vocal=True, alone=True),
        delivery=dict(timing_ms=19.0),
        voice_fit=0.926,
    )
    after = dict(before, melody_check=dict(before["melody_check"], register_within=31))
    assert wt.closer_octave(before, after)
    assert not wt.closer_octave(before, dict(after, delivery=dict(timing_ms=23.0)))
    assert not wt.closer_octave(
        before, dict(after, recognized=dict(mix=True, vocal=True, alone=False))
    )
    assert not wt.closer_octave(before, dict(after, voice_fit=0.895))
    assert not wt.closer_octave(before, before)


def test_requirements():
    old = dict(
        melody_check=dict(within=36, frames=50, excess=0.87),
        recognized=dict(mix=True, vocal=True, alone=True),
        delivery=dict(timing_ms=19.0),
        flow=dict(low_db=-0.26, mean_absolute_db=0.14),
        voice_fit=0.93,
    )
    new = dict(old, melody_check=dict(within=43, frames=52, excess=0.35))
    assert wt.improves(old, new)
    assert not wt.improves(old, old)
    for change in (
        dict(melody_check=dict(within=37, frames=51, excess=0.23)),
        dict(melody_check=dict(within=40, frames=51, excess=0.84)),
        dict(voice_fit=0.91),
        dict(delivery=dict(timing_ms=22.0)),
        dict(flow=dict(low_db=-1.24, mean_absolute_db=0.18)),
        dict(recognized=dict(mix=True, vocal=False, alone=True)),
    ):
        assert not wt.improves(old, dict(new, **change))


if __name__ == "__main__":
    test_sustained()
    test_reinforce()
    test_requirements()
    test_held_octave()
    print("Octave reinforcement, borrowed vowels and acceptance checks passed")
