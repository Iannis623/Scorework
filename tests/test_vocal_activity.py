"""A growl can be sustained in the absence of a stable fundamental."""

from pathlib import Path
import sys
import tempfile

import numpy as np
import soundfile as sf
from scipy import signal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Scorework"))
from vocal_activity import Activity, analyse


def calls(path, rate):
    """Two rough resonances and a clean held note, without lyric metadata."""
    t = np.arange(rate * 10) / rate
    rng = np.random.default_rng(329)

    def resonant(a, b):
        bands = signal.butter(4, [a, b], fs=rate, btype="bandpass", output="sos")
        x = signal.sosfilt(bands, rng.normal(size=len(t)))
        return x / x.std()

    bright = resonant(760, 1560) + .33 * resonant(1880, 2630)
    dark = resonant(315, 765) + .24 * resonant(900, 1560)
    voice = .115 * ((t >= 1) & (t < 5)) * bright
    voice += .108 * ((t >= 6.36) & (t < 6.76)) * dark
    voice += .18 * ((t >= 7.32) & (t < 9)) * np.sin(2 * np.pi * 220 * t)
    sf.write(path, np.column_stack([voice, -voice]), rate)
    return voice


def exercise(path):
    for rate in (8000, 11025, 16000, 22050, 44100, 48000):
        calls(path, rate)
        detected = Activity.decode(analyse(path).encode())
        assert detected.technique(detected.held(3.2, 4.7, 6.4, single=True)) == "scream"
        assert detected.technique(detected.sound(6.43, 7.3)) == "grunt"
        assert not detected.technique(detected.runs[-1])
        assert not detected.held(3.2, 4.7, 6.4, single=True, previous=2.2)
        assert not detected.held(3.2, 4.7, 4.4, single=True)
        assert not detected.held(3.2, 4.7, 6.4, single=False)
        assert not detected.technique((1.6, 2.0))  # excerpt of a continuing sound
        assert not detected.technique((-.2, .5))
        assert not detected.technique(None)
        t = np.arange(rate * 10) / rate
        noise = np.random.default_rng(42).normal(size=len(t))
        # A different syllable leads straight into a long unpitched sound.
        # A tail and a short shout in a gap must not prolong it.
        x = np.where(t < 1, .22 * np.sin(2 * np.pi * 245 * t), 0.)
        x += np.where((t >= 1) & (t < 6), .1 * noise, 0.)
        x += np.where((t >= 6) & (t < 7), .015 * noise, 0.)
        x += np.where((t >= 7.8) & (t < 8.15), .14 * noise, 0.)
        x += .0002 * noise
        # Anti-phase stereo would cancel if analysed as a mono mix.
        sf.write(path, np.column_stack([x, -x]), rate)
        a = analyse(path)
        assert Activity.decode(a.encode()) == a
        assert len(a.peaks) == 1000 and len(a.levels) == 250
        assert len(a.runs) == 1, a.runs
        assert not a.technique(a.runs[0]) and not a.technique(a.sound(7.84, 10))
        left, right = a.runs[0]
        assert abs(1 - left) <= .08 and abs(6 - right) <= .08, a.runs
        left, right = a.sound(7.84, 10)
        assert 7.75 <= left <= 7.88 and 8.1 <= right <= 8.2
        assert a.sound(7.84, 8.04)[1] <= 8.04
        assert a.sound(8.9, 10) is None and a.sound(12, 14) is None

    rate = 16000
    sf.write(path, np.zeros(rate * 3), rate)
    silence = analyse(path)
    assert not silence.runs and silence.sound(1, 3) is None
    t = np.arange(rate * 4) / rate
    tone = .3 * np.sin(2 * np.pi * 330 * t)
    # A clean stop between two held vowels remains a stop.
    tone[(t >= 1.6) & (t < 2.2)] = 0.
    sf.write(path, tone, rate)
    sung = analyse(path).runs
    assert len(sung) == 2 and sung[0][1] <= 1.64 and sung[1][0] >= 2.16, sung
    assert sung[0][0] == 0 and sung[1][1] == 4
    print("Sustained vocal, noise, pauses, stereo and short bursts passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp) / "vocals.flac")
