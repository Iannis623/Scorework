"""Magnitude-only stereo resynthesis and level matching, in bounded blocks.

Each stem starts with phase from the virtual performer and deterministic noise
in empty bins. Targets from the isolated tracks and the original mix are
magnitudes only. No reference waveform is added to the rendered audio.
"""

from concurrent.futures import ThreadPoolExecutor
import numpy as np
from scipy import fft, ndimage, signal
import reconstruct as rc

RATE = 44100
# Window lengths and the number of phase-recovery iterations. Longer windows
# resolve bass fundamentals, shorter windows capture transients.
SETTINGS = {
    "drums": (1536, 48),
    "guitar": (2048, 48),
    "bass": (4096, 48),
    "vocals": (2048, 56),
    "piano": (4096, 20),
    "other": (4096, 24),
}


def rms(x, size=441):
    samples = x[: len(x) // size * size].reshape(len(x) // size, -1)
    return np.sqrt(np.mean(np.square(samples), axis=1))


def proj_input(x, n):
    z, w = rc.analyze(x, n)
    return abs(z), w


def mid_side(x):
    return 0.5 * (x[:, 0] + x[:, 1]), 0.5 * (x[:, 0] - x[:, 1])


def project_stereo(target, initial, window, cycles, rng):
    # Work with power at three time scales; keep the two channels linked
    # by alternating left/right with mid/side projections.
    size = len(target)
    hop = window // 2
    pad = ((2 * window, 2 * window + (-size) % hop), (0, 0))
    src = np.pad(target, pad)
    y = np.pad(initial, pad)
    m, s = mid_side(src)
    if max(abs(m).max(), abs(s).max()) < 1e-6:
        return np.zeros_like(initial)
    mid, side = mid_side(y)
    for part in (mid, side):
        part += rng.standard_normal(len(part), dtype="float32") * max(
            0.0001, 0.01 * part.std()
        )
    bank = {}
    for n in (window // 4, window, window * 2):
        bank[n] = [proj_input(u, n) for u in (m, s)]
    lr = [proj_input(u, window) for u in src.T]
    prev = None
    for i in range(cycles):
        am, as_ = bank[window]
        m1, s1 = rc.project(mid, *am), rc.project(side, *as_)
        small = i % 3 != 1
        n = window // 4 if small else window * 2
        a, b = bank[n]
        mi = 0.49 * m1 + 0.51 * rc.project(m1, *a)
        si = 0.49 * s1 + 0.51 * rc.project(s1, *b)
        if i % 2 == 1:
            l = rc.project(mi + si, *lr[0])
            r = rc.project(mi - si, *lr[1])
            mi, si = 0.38 * mi + 0.31 * (l + r), 0.38 * si + 0.31 * (l - r)
        if prev is None:
            mid, side = mi, si
        else:
            mid, side = mi + 0.83 * (mi - prev[0]), si + 0.83 * (si - prev[1])
        prev = mi, si
    return np.c_[mi + si, mi - si][window * 2 : window * 2 + size]


# At each scale, preserve the individual tone targets while distributing the
# magnitude error of the sum according to the energy of each instrument.
def frame(x, n):
    return np.lib.stride_tricks.sliding_window_view(x, n, axis=-1)[..., :: n // 4, :]


def step(x, goal, ref, n, tight, weight):
    hop = n // 4
    w = np.hanning(n + 1)[:-1].astype("f")
    total = x.shape[1]
    pad = (n, n + (-total) % hop)
    xp = np.pad(x, ((0, 0), pad))
    f = frame(xp, n)
    g = frame(np.pad(goal, ((0, 0), pad)), n)
    rf = frame(np.pad(ref, pad), n)
    out = np.zeros_like(xp)
    batch = (131072 // n) * 4
    for start in range(0, f.shape[1], batch):
        sl = slice(start, start + batch)
        spectra = fft.rfft(f[:, sl] * w)
        magnitudes = np.abs(fft.rfft(g[:, sl] * w))
        tgt = np.abs(fft.rfft(rf[sl] * w))
        # Adjust individual spectra first. All phases belong to the current render.
        spectra *= (1 - tight) + tight * (
            magnitudes / np.maximum(np.abs(spectra), 1e-8)
        )
        total_spec = spectra.sum(0)
        power = magnitudes**1.5
        power /= np.maximum(power.sum(0), 1e-8)
        error = total_spec * (tgt / np.maximum(abs(total_spec), 1e-8) - 1)
        spectra += power * (weight * error)
        wave = fft.irfft(spectra) * w
        for i in range(4):
            chunk = wave[:, i::4].reshape(len(x), -1)
            offset = (start + i) * hop
            out[:, offset : offset + chunk.shape[1]] += chunk
    return out[:, n : n + total] * (2 / 3)


def link(parts, targets, ref, iters=24):
    x = np.stack(list(parts.values()), axis=-1).transpose(1, 2, 0).copy()
    stems = np.stack([targets[k] for k in parts], axis=-1).transpose(1, 2, 0).copy()

    def midside(data):
        return ((data[0] + data[1]) * 0.5, (data[0] - data[1]) * 0.5)

    origin = ref.T.copy()
    src_ms = midside(stems)
    mix_ms = midside(origin)
    prev = None
    with ThreadPoolExecutor(2) as pool:
        for i in range(iters):
            n = (3072, 1536, 6144, 768, 3072, 1536, 6144, 512)[i % 8]
            ms = i % 8 in (0, 2, 5, 7)
            current = midside(x) if ms else x
            target = src_ms if ms else stems
            mix = mix_ms if ms else origin

            def channel(k):
                return step(current[k], target[k], mix[k], n, 0.71, 0.942)

            a, b = list(pool.map(channel, [0, 1]))
            trial = (a + b, a - b) if ms else (a, b)
            x = (
                trial
                if prev is None
                else tuple(j + 0.68 * (j - l) for j, l in zip(trial, prev))
            )
            prev = trial

    return {k: np.column_stack([a, b]) for k, a, b in zip(parts, prev[0], prev[1])}


N = 3072
H = N // 4
W = np.hanning(N + 1)[:-1].astype("f")
F = fft.rfftfreq(N, 1 / RATE)


def frames(x):
    return np.lib.stride_tricks.sliding_window_view(
        np.pad(x, (N, N + (-len(x)) % H)), N
    )[::H]


def powers(x):
    f = frames(x)
    out = np.empty((len(f), N // 2 + 1), "f")
    for a in range(0, len(f), 200):
        out[a : a + 200] = abs(fft.rfft(f[a : a + 200] * W)) ** 2
    return out


def smooth(p, blur=1):
    # Widen smoothing in proportion to frequency and shorten it for transients.
    out = np.empty_like(p)
    lo = 0
    for hi, s, b in [
        (180, 1.05, 1.35),
        (500, 1.6, 1.05),
        (1200, 3, 0.85),
        (3200, 6, 0.76),
        (6500, 13, 0.67),
        (12000, 23, 0.57),
        (16000, 31, 0.46),
        (23000, 12, 0.54),
    ]:
        a = np.searchsorted(F, lo)
        z = np.searchsorted(F, hi)
        r = max(0, int(np.floor(a - 4.5 * s * blur)))
        t = min(p.shape[1], int(np.ceil(z + 4.5 * s * blur)))
        out[:, a:z] = ndimage.gaussian_filter(
            p[:, r:t], (b * blur, s * blur), mode="nearest"
        )[:, a - r : z - r]
        lo = hi
    return out


def profile(x, y, blur=1, amount=0.89):
    ref = smooth(powers(x), blur)
    dry = smooth(powers(y), blur)
    # Low energies (especially the side channel in breaks) stay stable.
    floor = np.maximum(3e-7, 1.0e-4 * ref.mean(axis=0))
    db = np.log((ref + floor) / (dry + floor)) * 0.5
    db = np.clip(db, -0.78, 0.78)
    db = ndimage.gaussian_filter(db, (0.51, 1.12))
    gain = np.exp(amount * db)
    # Only attenuate ultra-high reconstruction noise where the source rolls
    # off. Broadband recordings should keep their original treble extension.
    high = F >= 16000
    guide = ref[:, high]
    noise = dry[:, high]
    gain[:, high] *= np.sqrt(np.minimum(1, (guide + 1e-8) / (noise + 1e-8)))
    return gain


def shape(x, p):
    f = frames(x)
    out = np.zeros((len(f) - 1) * H + N, "f")
    for a in range(0, len(f), 256):
        block = f[a : a + 256]
        shaped = fft.irfft(fft.rfft(block * W) * p[a : a + len(block)]) * W
        for i in range(4):
            chunk = shaped[i::4].reshape(-1)
            start = (a + i) * H
            out[start : start + len(chunk)] += chunk
    return out[N : N + len(x)] * (2 / 3)


def correct(x, prof):
    m, s = mid_side(x)
    l = shape(m, prof[0])
    r = shape(s, prof[1])
    return np.column_stack((l + r, l - r))


def stereo_profile(ref, raw, blur=1, amount=0.89):
    return [profile(a, b, blur, amount) for a, b in zip(mid_side(ref), mid_side(raw))]


def envelope(x, ms):
    hop = 147
    reg = rms(x, hop) ** 2
    return np.sqrt(ndimage.gaussian_filter1d(reg, ms * 0.3) + 0.0001)


def fine_gain(src, x, ms=9, strength=0.65):
    g = np.clip(envelope(src, ms) / envelope(x, ms), 0.67, 1.5) ** strength
    return np.interp(np.arange(len(x)), np.arange(len(g)) * 147 + 73, g).astype("f")[
        :, None
    ]


def smooth_levels(x):
    y = rms(x) ** 2
    return np.sqrt(ndimage.gaussian_filter1d(y, 2.4) + 0.00003)


def mastergain(x, ref, level):
    # Apply linked dynamics correction and preserve natural starts and stops.
    g = np.clip(smooth_levels(ref) / smooth_levels(x), 0.76, 1.31) ** 0.82
    gain = np.interp(np.arange(len(x)), 441 * np.arange(len(g)) + 220, g).astype("f")
    gain *= level
    # Calculate worst intersample peaks, then control gain in both channels together.
    bound = np.zeros(len(x), "f")
    for ch in range(x.shape[1]):
        z = signal.resample_poly(x[:, ch] * gain, 4, 1, window=("kaiser", 9.0))
        bound = np.maximum(bound, abs(z.reshape(-1, 4)).max(axis=1))
    # Symmetric lookahead and smooth shoulder. No samples get clipped.
    hold = ndimage.maximum_filter1d(bound, 661)
    limit = np.minimum(1, 0.855 / np.maximum(hold, 0.00001))
    fast = ndimage.uniform_filter1d(ndimage.uniform_filter1d(limit, 289), 289)
    gain *= np.minimum(fast, ndimage.uniform_filter1d(limit, 1817) * 1.025)
    return gain


def split_backing(vocals, back, lead):
    """Split only the synthesized stereo vocal, steered by Scorework's two guides."""

    # Do not let a missed word in the automatic score erase or mute a vocal.
    def energy(x):
        return ndimage.gaussian_filter(powers(x), (0.88, 1.1))

    guide = energy(back[:, 0]) + energy(back[:, 1])
    lead_power = energy(lead.mean(1))
    side_power = energy((vocals[:, 0] - vocals[:, 1]) * 0.5)
    common = energy(vocals.mean(1))
    space = side_power / (common + side_power + 1.0e-6)
    active = guide / (guide + 1e-3)
    weight = guide / (guide + lead_power + 0.26 * common + 1.0e-5)
    centre = ndimage.gaussian_filter(
        (0.16 * active * space + 0.55 * weight), (0.64, 0.93)
    )
    width = ndimage.gaussian_filter((0.45 * active + 0.4 * weight), (0.64, 0.93))
    bg = correct(vocals, (centre, width))
    return vocals - bg, bg


def finish(parts, targets, reference, level, guide=None):
    """Apply identical linear EQ and linked dynamics to the individual outputs."""
    linked = link(parts, targets, reference)
    raw = sum(linked.values())
    profile = stereo_profile(reference, raw, 0.96, 0.78)
    mix = correct(raw, profile)
    trim = fine_gain(reference, mix, 7, 0.68)
    gain = trim * mastergain(mix * trim, reference, level)[:, None]
    for name in linked:
        linked[name] = correct(linked[name], profile) * gain
    if guide is not None:
        linked["vocals"], linked["backing"] = split_backing(linked["vocals"], *guide)
    if not all(np.isfinite(v).all() for v in linked.values()):
        raise ValueError("Invalid samples while balancing the reconstructed tracks.")
    return linked
