"""Small recording-specific tone model for lead lyric replacements.

Fit smooth gains using pairs of original and newly sung phrases. Keep the
profile only if it reduces the mean absolute error on separate phrases.
"""

import numpy as np
from scipy import signal, ndimage
from singing import HOP, RATE
import soundfile as sf

BANDS = np.array(
    [
        120,
        250,
        375,
        500,
        700,
        950,
        1250,
        1600,
        2000,
        2600,
        3400,
        4450,
        5800,
        7500,
        9700,
        11600,
    ]
)
CENTERS = np.sqrt(BANDS[1:] * BANDS[:-1])


def tone(x):
    f, p = signal.welch(x, RATE, nperseg=4096, noverlap=2048)
    power = np.array([p[(f >= a) & (f < b)].sum() for a, b in zip(BANDS, BANDS[1:])])
    return 10 * np.log10(power / max(1e-8, power.sum()) + 1.0e-8)


def correct(x, gains):
    if not gains:
        return x
    kernel = signal.firwin2(
        769,
        np.r_[0, CENTERS, 16000, RATE / 2],
        10 ** (np.r_[0, gains, 0, 0] / 20),
        fs=RATE,
    )
    return signal.fftconvolve(x, kernel, mode="same").astype("float32")


def fit(phrases, source, singer, exclude):
    pairs = []
    for q in phrases:
        if q.get("response") or q["start"] in exclude or len(q["units"]) < 2:
            continue
        path = singer.key(q)
        if not path.is_file():
            continue
        raw, sr = sf.read(path, dtype="float32")
        length = sum(n for _, n in q["units"]) * HOP
        at = round(q["start"] * RATE)
        a = source[at : at + length].mean(1)
        b = raw[15 * HOP : 15 * HOP + length]
        if sr != RATE or min(len(a), len(b)) < RATE or min(a.std(), b.std()) < 0.015:
            continue
        pairs.append((tone(a), b))
    if len(pairs) < 8:
        return {}
    train = [a - tone(b) for i, (a, b) in enumerate(pairs) if i % 3]
    test = pairs[::3]
    # Regularize the treatment of narrow peaks and sibilance.
    delta = ndimage.gaussian_filter1d(np.median(train, axis=0), 0.66)
    gains = np.clip(0.86 * delta, -4, 4).astype(float).round(2).tolist()

    def error(curve):
        return float(
            np.mean([abs(a - tone(correct(b, curve))).mean() for a, b in test])
        )

    raw, adjusted = error([]), error(gains)
    return dict(
        training_phrases=len(train),
        validation_phrases=len(test),
        original_error_db=round(raw, 3),
        adjusted_error_db=round(adjusted, 3),
        gains=gains if adjusted < raw else [],
    )
