"""Follow the louder lead when a pitch tracker slips onto a harmony.

All inputs are private 44.1 kHz mono samples and local semitones on the
same 10 ms grid. Leave silence, noisy onsets, stable notes, octaves,
expressive bends and uncertain cases alone.
"""

from scipy import signal, ndimage
import numpy as np
from word_voice import RATE, envelope, smoothstep


def dominant(wave, target):
    """Support multi-part vocals only where two strong harmonics agree."""
    if not 0.25 * RATE <= len(wave) <= 4 * RATE or not len(target):
        return target
    result = target.copy()
    # Restrict the extra FFT pass to abrupt or conflicting parts.
    voiced = target[np.isfinite(target)]
    if not len(voiced) or np.ptp(voiced) < 3.2:
        return target
    # Target is centred on the isolated line, sampled every 10 ms.
    size = round(0.080 * RATE)
    hop = round(0.01 * RATE)
    X = np.lib.stride_tricks.sliding_window_view(np.pad(wave, size // 2), size)[::hop]
    n = min(len(X), len(target))
    fft = 8192
    P = abs(np.fft.rfft(X[:n] * np.hanning(size), fft, axis=1))
    spacing = RATE / fft
    candidates = []
    floor = 0.10 * np.sqrt(np.mean(np.max(P[:, 15:460], axis=1) ** 2))
    for k, row in enumerate(P):
        if not np.isfinite(target[k]):
            continue
        peaks = signal.find_peaks(row, distance=7)[0]
        if len(peaks) < 2:
            continue
        peaks = peaks[(peaks > 15) & (peaks < 440)]
        if len(peaks) < 2:
            continue
        strongest = max(floor, row[peaks].max())
        peaks = peaks[row[peaks] > 0.065 * strongest]
        if len(peaks) < 2:
            continue
        y = np.log(row + 1.0e-9)
        l, c, r = y[peaks - 1], y[peaks], y[peaks + 1]
        hz = spacing * (
            peaks + np.clip(0.5 * (r - l) / np.maximum(1e-8, 2 * c - l - r), -0.5, 0.5)
        )
        amps = row[peaks] / strongest
        notes = 69 + 12 * np.log2(hz / 440)
        pitch = target[k]
        power = np.max(np.where(abs(notes - pitch) < 0.92, amps, 0))
        harmonics = np.max(np.where(abs(notes - pitch - 12) < 0.73, amps, 0))
        if max(power, harmonics) > 0.56:
            continue
        options = []
        for i, key in enumerate(notes):
            d = abs(pitch - key)
            if not (2.1 <= d <= 10.5 and 140 <= hz[i] <= 820 and amps[i] > 0.20):
                continue
            harmonic = np.flatnonzero(abs(notes - key - 12) < 0.50)
            if len(harmonic) == 0:
                continue
            j = harmonic[np.argmax(amps[harmonic])]
            if min(amps[i], amps[j]) < 0.17 or max(amps[i], amps[j]) < 0.88:
                continue
            strength = amps[i] + amps[j]
            if strength < 1.6 * (power + harmonics):
                continue
            q = (amps[i] * key + amps[j] * (notes[j] - 12)) / strength
            options.append((strength, q))
        if options:
            candidates.append((k, max(options)[1]))
    # A stable harmonic pair must outlast a consonant or isolated ornament.
    if len(candidates) < 8:
        return result
    times, keys = np.array(candidates).T
    groups = np.flatnonzero((np.diff(times) > 4) | (abs(np.diff(keys)) > 1.3)) + 1
    for series in np.split(np.arange(len(times)), groups):
        if len(series) < 8:
            continue
        a, b = int(times[series[0]]), int(times[series[-1]]) + 1
        if len(series) < 0.55 * (b - a):
            continue
        if np.ptp(keys[series]) > 3:
            continue
        # Do not switch to a different voice if the pitch tracker
        # has followed a consistent melody throughout this word.
        before = target[max(0, a - 40) : a]
        after = target[b : b + 40]
        other = np.r_[before, after]
        near = other[np.isfinite(other)]
        if not len(near) or not np.isfinite(target[a:b]).any():
            continue
        self_dist = np.nanmedian(np.abs(near - np.nanmedian(target[a:b])))
        lead_dist = np.nanmedian(np.abs(near - np.median(keys[series])))
        if self_dist < 3.2 or lead_dist > self_dist * 0.79:
            continue
        # Fill very short outliers up to the nearest quiet consonant.
        lo, hi = a, b
        while lo > max(0, a - 4) and abs(target[lo - 1] - target[a]) < 1.8:
            lo -= 1
        while hi < min(n, b + 4) and abs(target[hi] - target[b - 1]) < 1.8:
            hi += 1
        result[lo:hi] = np.interp(np.arange(lo, hi), times[series], keys[series])
    return result


def accuracy(target, current):
    """Compare only shared voiced frames and reject sparse pitch evidence."""
    if target is None or len(target) != len(current):
        return None
    valid = np.isfinite(target) & np.isfinite(current)
    if valid.sum() < max(8, 0.39 * len(target), 0.56 * np.isfinite(target).sum()):
        return None
    d = abs(target[valid] - current[valid])
    return dict(
        median=round(float(np.median(d)), 3),
        within=int(np.sum(d < 1.0)),
        frames=len(d),
        # Small vibrato is normal. Bound outliers from octave errors.
        excess=round(float(np.mean(np.clip(d - 0.62, 0, 4))), 3),
    )


def groups(errors):
    """Regions of jointly voiced frames, split only at distinct breaks."""
    indices = np.flatnonzero(np.isfinite(errors))
    if not len(indices):
        return []
    parts = np.split(indices, np.flatnonzero(np.diff(indices) > 4) + 1)
    return [p for p in parts if len(p) >= 10]


def align_syllables(target, fresh, sung, measure, patch):
    """Repair one displaced syllable without transposing the entire word.

    Require agreement before and after the shift. Protect a syllable
    whose pitch is already correct. Work on both channels together.
    """
    from word_pitch import shifted

    d = target - fresh
    seq = groups(d)
    if not 2 <= len(seq) <= 6 or not any(np.median(np.abs(d[p])) < 1.25 for p in seq):
        return sung
    result = sung.copy()
    corrections = []
    points = np.arange(len(result)) / RATE
    for i, joint in enumerate(seq):
        error = d[joint]
        delta = float(np.median(error))
        if (
            not 1.55 <= abs(delta) <= 10
            or np.median(abs(error - delta)) > 0.98
            or np.mean(np.sign(delta) * error > 1) < 0.78
        ):
            continue
        a = (joint[0] + seq[i - 1][-1]) * 0.005 if i else 0
        b = (joint[-1] + seq[i + 1][0]) * 0.005 if i + 1 < len(seq) else points[-1]
        if b - a < 0.105:
            continue
        mix = smoothstep(points, a, a + 0.020) * smoothstep(points, b, b - 0.020)
        try:
            wave = shifted(sung, round(delta))
        except ValueError:
            return sung
        if wave.shape != sung.shape or not np.isfinite(wave).all():
            return sung
        levels = envelope(sung, 0.011) / np.maximum(1e-5, envelope(wave, 0.011))
        wave *= np.clip(levels, 0.46, 2.1)[:, None]
        result += (wave - sung) * mix[:, None]
        corrections.append((delta, joint))
    if not corrections:
        return sung
    after = measure(result.mean(1))
    report = []
    for delta, region in corrections:
        j = region[np.isfinite(after[region])]
        if len(j) < max(7, len(region) * 0.70):
            return sung
        err = float(np.median(abs(after[j] - target[j])))
        if err > min(1.05, 0.48 * abs(delta)):
            return sung
        report.append(
            dict(
                shift=round(delta),
                before=round(float(np.median(abs(d[j]))), 2),
                after=round(err, 2),
                frames=len(j),
            )
        )
    patch["syllable_checks"] = report
    return result


def retune_voiced(x, raw, desired):
    """Align the guide's stable vowels to the local pitch contour.

    Both pitch arrays use semitones sampled every 10 ms. Reuse individual
    waveform periods at the target pulse times. Responses with little pitch
    evidence pass through unchanged.
    """
    if len(raw) != len(desired) or not len(x) or x.ndim != 2:
        return x
    n = len(x)
    t = np.arange(n) / RATE
    shared = np.flatnonzero(np.isfinite(raw) & np.isfinite(desired))
    if len(shared) < 7:
        return x

    # Hold the last reliable frequency through breath and fricatives.
    def hz(m):
        key = ndimage.median_filter(m[shared], size=3, mode="nearest")
        return 440 * 2 ** ((np.interp(t, shared * 0.01, key) - 69) / 12)

    f = hz(raw)
    g = hz(desired)
    delta = ndimage.gaussian_filter1d(np.log(g[::44] / f[::44]), 10)
    r = np.exp(np.interp(np.arange(n), np.arange(len(delta)) * 44, delta))
    g = f * r
    phi = np.cumsum(f) / RATE
    new = np.cumsum(g) / RATE
    m = x.mean(1)
    # Demodulate the first harmonic to refine instantaneous phase.
    z = m * np.exp(-2j * np.pi * phi)
    width = int(RATE * 0.005)
    filt = np.hanning(width * 2 + 1)
    filt /= filt.sum()
    z = signal.fftconvolve(z, filt, mode="same")
    quality = abs(z) / np.maximum(envelope(m, 0.009), 1.0e-6)
    correction = np.unwrap(np.angle(z)) / (np.pi * 2)
    drift = np.gradient(correction)
    prob = smoothstep(quality, 0.008, 0.12)
    rate = np.maximum(
        80.0, np.minimum(900.0, f + np.clip(drift * RATE * prob, -0.10 * f, 0.10 * f))
    )
    phi = np.cumsum(rate) / RATE
    # Put the boundaries of the source and output pitch periods at
    # the same strong pulse. Use one phase convention for both ears.
    ds = abs(m) + 4 * abs(np.diff(m, prepend=m[0]))
    pos = int(np.argmax(ds * ndimage.gaussian_filter1d(abs(m), 40)))
    phi = phi - phi[pos] + 0.5
    new = new - new[pos] + 0.5
    index = np.arange(n, dtype=float)
    stereo = x.astype("d")
    out = np.zeros_like(x, dtype="d")
    weights = np.zeros(n)
    centers = np.interp(np.arange(np.ceil(new[0]), np.floor(new[-1]) + 1), new, index)
    centers = centers[(centers > 0) & (centers < n - 1)]
    found = np.interp(np.round(np.interp(centers, index, phi)), phi, index)
    for i, c in zip(found, centers):
        q = round(c)
        # Move the formants by only part of the interval. Use overlapping
        # periods, never accelerate the whole syllable or its fricatives.
        ratio = r[q] ** 0.27
        radius = RATE / max(f[q] * ratio, g[q] * 0.79)
        radius = max(radius, 0.99 * RATE / g[q])
        u = np.arange(
            max(0, int(np.ceil(c - radius))), min(n, 1 + int(np.floor(c + radius)))
        )
        p = i + (u - c) * ratio
        h = 0.5 + 0.5 * np.cos((u - c) * (np.pi / radius))
        for ch in range(x.shape[1]):
            out[u, ch] += h * np.interp(p, index, stereo[:, ch])
        weights[u] += h
    out /= np.maximum(1.0e-6, weights[:, None])
    scale = envelope(x, 0.01) / np.maximum(1.0e-5, envelope(out, 0.01))
    out *= np.clip(scale, 0.52, 3.8)[:, None]
    # Cross back to the original guide through consonants and breaths.
    notes = np.zeros(len(raw))
    notes[shared] = 1.0
    mask = np.interp(t, np.arange(len(raw)) * 0.01, notes)
    env = smoothstep(ndimage.gaussian_filter1d(mask[::44], 5), 0.04, 0.93)
    env = np.interp(index, np.arange(len(env)) * 44, env)
    env *= smoothstep(t, 0, 0.009) * smoothstep(t, t[-1], t[-1] - 0.009)
    return (x + env[:, None] * (out - x)).astype("f")
