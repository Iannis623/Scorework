"""Use quarter-second dynamic markings to keep instrumental solos in the foreground."""

import numpy as np
from scipy import ndimage

BLOCK = 11025


def dynamics(x):
    # Store only rounded dynamic levels, never source samples.
    n = len(x) // BLOCK
    if not n:
        return []
    rms = np.sqrt((x[: n * BLOCK].reshape(n, -1) ** 2).mean(axis=1))
    return np.round(20 * np.log10(np.maximum(0.0001, rms))).astype(int).tolist()


def level(y, markings, name):
    if not markings or name in ("vocals", "backing", "piano"):
        return y
    target = 10 ** (np.array(markings) / 20.0)
    current = 10 ** (np.array(dynamics(y)) / 20.0)
    # Use broad gain changes. Preserve the virtual instrument's transients.
    smooth = lambda a: np.sqrt(ndimage.gaussian_filter1d(a**2, 1.8))
    ratio = (smooth(target) + 0.001) / (smooth(current) + 0.001)
    factor = {"guitar": 0.82, "other": 1.12, "bass": 1.08, "drums": 1.08}[name]
    amount = {"guitar": 0.78, "other": 0.68, "bass": 0.64, "drums": 0.45}[name]
    gain = np.clip((ratio * factor) ** amount, 0.17, 2.25 if name == "guitar" else 1.25)
    gain = ndimage.gaussian_filter1d(gain, 0.9)
    t = (np.arange(len(gain)) + 0.5) * BLOCK
    for a in range(0, len(y), 262144):
        section = y[a : a + 262144]
        section *= np.interp(a + np.arange(len(section)), t, gain)[:, None]
    return np.clip(y, -0.98, 0.98)


def backing_space(y, phrases):
    """Keep chord doubles behind the lead and lift independent responses."""
    if not phrases:
        return y
    gain = np.full(1 + len(y) // 441, 0.58, dtype="float32")
    for q in phrases:
        if q.get("role") == "response":
            i = max(0, round(q["start"] * 100) - 5)
            j = round((q["start"] + q["times"][-1]) * 100) + 8
            gain[i:j] = 1.06
    gain = ndimage.gaussian_filter1d(gain, 6)
    for i in range(0, len(y), 262144):
        section = y[i : i + 262144]
        section *= np.interp(np.arange(i, i + len(section)) / 441, np.arange(len(gain)), gain)[
            :, None
        ]
    return np.clip(y, -0.98, 0.98)
