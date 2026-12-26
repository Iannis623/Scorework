"""Non-destructive controls for one changed word.

The monitor and the render use the same components. Their coefficients
can change on the playback clock without re-singing or filtering the band.
"""

import io

import numpy as np
from scipy import ndimage, signal
import soundfile as sf

import word_edits
from word_voice import RATE, smoothstep


def coefficients(knobs):
    q = word_edits.fine({"vocal_controls": knobs})
    level = 10 ** (q.get("level", 0) / 200)
    center = level * np.array(
        [1.0, 10 ** (q.get("body", 0) / 200), 10 ** (q.get("brightness", 0) / 200)],
        dtype="f",
    )
    tone = np.concatenate([center, center * (1 + q.get("width", 0) / 100)]) - 1
    air = center[2] * (10 ** (q.get("consonants", 0) / 200) - 1)
    return np.append(tone, np.float32(air))


def consonants(voice):
    """Find airy and percussive sounds in the center of the vocal.

    Compare short treble bursts against the local voice, including quiet
    consonants on a loud vowel. Use one mask for the sum of lead and backing
    so a solo preview and the separate rendered tracks have the same sound.
    """
    x = voice.mean(1, dtype="d")

    def level(y, seconds):
        size = min(len(y), max(1, round(seconds * RATE)))
        return np.sqrt(np.maximum(0, ndimage.uniform_filter1d(y * y, size)))

    high = x - ndimage.gaussian_filter1d(x, 0.133 * RATE / 2800)
    short = level(high, 0.009)
    loud = level(x, 0.012)
    floor = max(1e-8, float(loud.max()) * 0.008)
    ratio = short / np.maximum(loud, floor)
    burst = short / np.maximum(level(high, 0.071), floor)
    hiss = smoothstep(ratio, 0.30, 0.62)
    stop = smoothstep(ratio, 0.12, 0.36) * smoothstep(burst, 1.15, 2.0)
    strength = np.maximum(hiss, stop) * smoothstep(short, 0.5 * floor, 2 * floor)
    for _ in range(2):
        strength = ndimage.uniform_filter1d(strength, round(0.006 * RATE))
    return np.clip(strength, 0.0, 1.0).astype("f")


def layers(x, mask=None):
    """Three broad bands in the center and sides plus the consonant layer."""
    n = len(x)
    if n < 3 or x.shape != (n, 2):
        raise ValueError("Choose a longer stereo vocal region.")
    t = np.arange(n)
    gate = smoothstep(t, 0, min(0.046 * RATE, n * 0.18)) * smoothstep(
        t, n - 1, n - 1 - min(0.078 * RATE, n * 0.23)
    )

    # Gaussian low passes are symmetric. The residual bands add back to
    # the source without phase rotation, even at their crossover points.
    def low(hz):
        return ndimage.gaussian_filter1d(x, 0.133 * RATE / hz, axis=0)

    bottom, middle = low(410), low(1900)
    parts = np.array([bottom, middle - bottom, x - middle], dtype="f")
    parts *= gate.astype("f")[None, :, None]
    mid = np.repeat(parts.mean(2, keepdims=True), 2, axis=2)
    if mask is None:
        mask = consonants(x)
    return np.concatenate((mid, parts - mid, mid[2:3] * mask[None, :, None]))


def combine(tracks, weights):
    return np.einsum("i,ijk->jk", weights, tracks, optimize=False)


def apply(cut, gain, audio):
    """Apply a manual delta once, after all automatic vocal processing."""
    import word_balance

    values = word_edits.fine(cut)
    if not values or cut.get("pitch_only"):
        return audio
    lo, hi, tracks = audio
    a, b = (round(t * RATE) - lo for t in word_edits.audible_span(cut))
    a, b = max(0, a), min(hi - lo, b)
    if b - a < 3:
        raise ValueError("Check the length of the edited word.")
    weights = coefficients(values)
    mask = consonants(sum(t[a:b] for t in tracks[1:]))
    changes = []
    for track in tracks[1:]:
        delta = np.zeros_like(track)
        delta[a:b] = combine(layers(track[a:b], mask), weights)
        changes.append(delta)
    change = sum(changes)
    deltas = [gain * change, *changes]
    amount = word_balance._safe_fraction(tracks, deltas)
    result = [(x + d * amount).astype("f") for x, d in zip(tracks, deltas)]
    if not all(np.isfinite(x).all() and np.max(np.abs(x)) < 1 for x in result):
        raise ValueError("Lower the vocal level for this word and try again.")
    # Quality checks from the automatic mix must not describe a new manual one.
    cut["control_fit"] = {"amount": round(float(amount), 4)}
    for k in (
        "voice_fit",
        "recognized",
        "direct_fit",
        "delivery",
        "flow",
        "line_check",
    ):
        if k in cut:
            cut.setdefault("dry_" + k, cut.pop(k))
    return lo, hi, result


class Monitor:
    """Precompute the short vocal layers once. Reuse the regular clip mixer."""

    def __init__(self, clips, limits, gain):
        if len(clips) != 2 or not 0 < gain < 128:
            raise ValueError("Cannot load this voice.")
        self.gain = float(gain)
        pair = [sf.read(x, dtype="float32", always_2d=True)[0] for x in clips]
        raw, voice = pair
        a, b = limits
        if not (0 <= a < b <= len(raw) and 3 <= b - a <= 8.1 * RATE):
            raise ValueError("Select one word or short phrase up to eight seconds.")
        parts = layers(voice[a:b])
        self.files = []
        temp = np.zeros_like(raw)
        for data in pair + list(parts):
            sample = data
            if len(data) != len(raw):
                temp[a:b] = data
                sample = temp
            buf = io.BytesIO()
            sf.write(buf, sample, RATE, format="WAV", subtype="FLOAT")
            buf.seek(0)
            self.files.append(buf)
        # Oversample once so fast slider moves never need a fresh filter.
        self.base = signal.resample_poly(raw[a:b], 4, 1, axis=0).astype("f")
        self.ceiling = min(0.998, max(0.94, float(abs(self.base).max())))
        self.layers = signal.resample_poly(parts, 4, 1, axis=1).astype("f")
        self.voice = signal.resample_poly(voice[a:b], 4, 1, axis=0).astype("f")

    def trims(self, values, solo=False, bypass=False):
        weights = coefficients(values)
        fraction = 1.0
        if np.any(weights):
            change = combine(self.layers, weights) * self.gain
            if abs(self.base + change).max() > self.ceiling:
                hit = (abs(self.base + change) > self.ceiling) & (abs(change) > 1e-8)
                if hit.any():
                    cap = (
                        np.sign(change[hit]) * self.ceiling - self.base[hit]
                    ) / change[hit]
                    fraction = min(1.0, max(0.0, float(cap.min()) * 0.995))
        if bypass:
            weights[:] = 0
        weights *= fraction
        if solo:
            level = min(
                1.0,
                0.97
                / max(
                    0.001, float(abs(self.voice + combine(self.layers, weights)).max())
                ),
            )
            return [0.0, level, *(level * weights).tolist()], fraction
        return [1.0, 0.0, *(self.gain * weights).tolist()], fraction
