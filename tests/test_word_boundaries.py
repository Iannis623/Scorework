"""Short-word measurements and soft nasal boundaries."""

from pathlib import Path
import sys
import numpy as np
from scipy import ndimage

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_timing
import word_tone
from word_voice import RATE


def test_short_and_nasal():
    for size in range(5920, 32768, 87):
        assert all(5520 <= q <= size for q in word_tone.crop_lengths(size))
    t = np.arange(RATE) / RATE
    i = round(0.005 * RATE)

    def curve(x):
        return np.sqrt(np.maximum(0, ndimage.uniform_filter1d(x**2, 970)))[::i]

    def detect(x):
        full = curve(x)
        return word_timing.nasal_onset(x, t[::i], 0.5, curve, full, max(full))

    low = np.sin(2 * np.pi * 220 * t)
    mid = np.sin(2 * np.pi * 905 * t)
    hump = np.exp(-(((t - 0.49) / 0.054) ** 2))
    assert detect(low + mid) is None
    assert detect(low * (0.25 + 0.41 * hump) + mid) is None
    assert detect((low + mid) * (1.0 - hump)) is None
    assert 0.414 <= detect(low * (0.2 + 0.89 * hump) + mid * (1 - 0.78 * hump)) < 0.48


if __name__ == "__main__":
    test_short_and_nasal()
    print("Short words and nasal boundaries passed")
