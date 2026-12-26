"""Re-voice a dry guide with the overtone balance of a surrounding performance."""

import numpy as np
from scipy import signal, ndimage
from word_voice import (
    RATE,
    envelope,
    rms,
    smoothstep,
    reflections,
    consonants,
    roughness,
    noise_burst,
)


def close_cluster(mono, phones):
    # A stop before a fricative needs a definite opening after the closure.
    if not any(
        (p in ("k", "t", "d") and q in ("s", "z", "sh", "zh", "th"))
        for p, q in zip(phones, phones[1:])
    ):
        return mono
    n = len(mono)
    t = np.arange(n) / RATE
    hi = signal.sosfilt(
        signal.butter(4, 4700, fs=RATE, btype="highpass", output="sos"), mono
    )
    br = envelope(hi, 0.010)
    marked = (t > 0.19 * t[-1]) & (t < 0.84 * t[-1])
    k = np.argmax(br * marked)
    if br[k] < rms(mono) * 0.08:
        return mono
    edge = t[k]
    while k > 0 and br[k] > 0.52 * np.max(br * marked) and t[k] > edge - 0.086:
        k -= 1
    at = t[k]
    dt = min(0.061, t[-1] * 0.086)
    close = smoothstep(t, at - 1.42 * dt, at - 0.86 * dt) * smoothstep(
        t, at + 0.08 * dt, at - 0.12 * dt
    )
    puff = noise_burst(
        t, at + np.array([-0.11, -0.03, 0.04, 0.22]) * dt, (1150, 4800), 0.42, 19
    )
    return (mono * (1 - 0.80 * close) + rms(mono) * puff).astype("f")


def match(source, guide, phones, *, color, spread, side, depth, echo, air):
    # Process the harmonics and the sibilants differently. Keep high, unvoiced
    # bursts distinct in the lead track, especially the new word's beginning.
    target = source.mean(1)
    sides = source[:, 0] - target
    width = min(1.0, rms(sides) / max(1e-4, rms(target)))
    mono = close_cluster(attack(guide, phones), phones)
    mono *= rms(target) / max(1e-5, rms(mono))
    n = min(2432, len(guide))
    hop = n // 8
    params = dict(fs=RATE, nperseg=n, noverlap=n - hop)
    f, t, spec = signal.stft(np.vstack((target, sides, mono)).astype("f"), **params)
    prev = spec[:2]
    dry = spec[2]
    # Use the guide's unvoiced highlights as the only source of new frication.
    pos = np.interp(
        f,
        [0, 160, 450, 700, 1100, 1700, 2900, 3900, 6000, 8800],
        [0.28, 0.72, 1, 1, 0.91, 0.52, 0.33, 0.31, 0.16, 0],
    )[:, None]
    mag = np.abs(spec) ** 2
    old = mag[0] + mag[1]
    voice = mag[2]
    level = np.sqrt(voice.sum(0)) + 1.0e-7
    ratio = np.sqrt(voice[f > 4600].sum(0)) / level
    vol = smoothstep(level / np.sqrt(np.mean(level**2) + 1e-8), 0.13, 0.77)
    protect = smoothstep(ratio, 0.19, 0.61)
    mix = vol * (1.0 - protect)
    rise = smoothstep(t, 0.027, min(0.119, t[-1] * 0.4)) * smoothstep(
        t, t[-1], t[-1] - min(0.063, t[-1] * 0.24)
    )
    blend = mix * rise

    # Relative strength of each overtone. Boost the new take at frequencies
    # already strong in the ensemble, without introducing the old consonants.
    def blur(z, freq, dur):
        return ndimage.gaussian_filter(z, (freq * n / RATE, dur * RATE / hop))

    def shape(z, span):
        u = blur(z, span, 0.039)
        return u / (u.sum(axis=0) + 1e-9)

    a = shape(old, 77)
    b = shape(voice, 77)
    floor = 0.00017
    delta = np.clip(10 * np.log10((a + floor) / (b + floor)), -13.0, 13.0)
    wide = np.clip(
        10 * np.log10((shape(voice, 183) + floor) / (shape(old, 183) + floor)),
        -17.0,
        17.0,
    )
    # Guide EQ and a harmonized layer. The latter is excitation from the old
    # generated voices with its spectral envelope mapped to the new vowels.
    forward = dry * np.exp((np.log(10) / 20) * pos * color * delta * blend[None])
    spread_curve = np.interp(
        f,
        [0, 320, 620, 1390, 2750, 4600, 6400, 8500],
        [0.17, 0.25, 0.26, 0.81, 1.0, 1.0, 0.6, 0.02],
    )[:, None]
    filter_gain = np.exp((np.log(10) / 20) * spread_curve * wide * depth)
    cutoff = np.interp(
        f,
        [0, 500, 1080, 1800, 2750, 5200, 7400, 9700],
        [0.82, 1.0, 1.0, 0.93, 0.79, 0.52, 0.29, 0],
    )[:, None]
    choir = prev * filter_gain * cutoff

    def normalize(z, low=0.26, high=2.14):
        gain = np.sqrt(
            (ndimage.gaussian_filter1d(voice.sum(0), 4) + 1e-9)
            / (ndimage.gaussian_filter1d(np.sum(abs(z) ** 2, axis=-2), 4) + 1e-9)
        )
        return z * np.clip(gain[..., None, :], low, high)

    forward = normalize(forward)
    choir = normalize(choir)
    forward *= 1.0 - (1.0 - air) * protect
    ch = 1.0 - 0.33 * blend
    front = forward * ch
    body = choir[0] * spread * blend
    wide = choir[1] * side * width * (0.03 + 0.97 * blend)
    middle, ambience, reflection = signal.istft(
        np.stack((front + body, wide, forward)), **params
    )[1][:, : len(target)]
    # Add decorrelated, newly sung doubles even between sustained syllables.
    room = reflections(reflection, width * echo) - reflection[:, None]
    layer = room[:, 0] - room.mean(1)
    middle += room.mean(1) * 0.5
    ambience += layer

    def level_out(z, ref, scale):
        amp = rms(ref) / max(1e-6, rms(z))
        return z * min(scale, amp)

    left = level_out(middle, target, 3.0)
    right = level_out(ambience, sides, 3.8)
    return np.column_stack((left + right, left - right)).astype("f")


def emphasis(guide, phones, onset=1, release=0.8):
    d = guide.copy()
    t = np.arange(len(d)) / RATE
    strength = rms(d)
    v = envelope(d, 0.009)
    hits = np.flatnonzero(v > 0.61 * strength)
    pos = hits[0] / RATE if len(hits) else 0.045
    f, _, z = signal.stft(guide, RATE, nperseg=1536, noverlap=1336)
    # Voiced stops need a low, voiced onset followed by a soft release.
    if phones[0] in ("b", "g", "d"):
        mark = min(0.17, max(0.015, pos - 0.021))
        u = f[(f >= 85) & (f <= 440)]
        pitch = u[np.argmax((abs(z[(f >= 85) & (f <= 440), :34]) ** 2).sum(1))]
        vib = 0.68 * np.sin(2 * np.pi * pitch * t - 0.77) + 0.31 * np.sin(
            4 * np.pi * pitch * t + 0.11
        )
        d += (
            onset
            * strength
            * vib
            * smoothstep(t, 0.0, 0.012)
            * smoothstep(t, mark + 0.021, mark)
        )
        r = (1210, 4300) if phones[0] == "d" else (360, 3100)
        d += (
            onset
            * strength
            * noise_burst(
                t, mark + np.array([-0.006, -0.002, 0.004, 0.015]), r, 0.28, 32
            )
        )
        if phones[0] == "d":
            d += (
                onset
                * strength
                * noise_burst(
                    t,
                    mark + np.array([-0.005, -0.002, 0.001, 0.012]),
                    (160, 1150),
                    0.55,
                    43,
                )
            )
    if phones[-1] in ("th", "f"):
        # Fricatives are diffuse, unpitched, and much less bright than S.
        span = min(0.134, t[-1] * 0.221)
        off = t[-1] - span
        d *= 1.0 - 0.7 * smoothstep(t, off, off + 0.48 * span)
        air = off + span * np.array([0.0, 0.20, 0.69, 1.0])
        d += (
            release
            * strength
            * (
                noise_burst(t, air, (1600, 11600), 0.11, 35)
                + noise_burst(t, air, (410, 3350), 0.14, 36)
            )
        )
    return d


def yell(source, y, phones, blend=0.15, amount=0.72, voice=0.14, dist=0.31, stft=1280):
    # Whisper vocoder. Convert a melodic dry voice to a rasp, using the
    # spectral slopes in a guide and the excitation of a shouted voice.
    n = min(stft, len(y))
    hop = n // 8
    params = dict(fs=RATE, nperseg=n, noverlap=n - hop)
    f, t, q = signal.stft(np.vstack((source.T, y)).astype("f"), **params)
    p = abs(q) ** 2
    rough = p[0] + p[1]
    guide = p[-1]

    def smooth(x, spread):
        return ndimage.gaussian_filter(x, (spread * n / RATE, 0.013 * RATE / hop))

    def power(a):
        return a / (a.sum(0) + 1e-10)

    first = smooth(rough, 110)
    second = smooth(guide, 148)
    # Preserve breath noise and frication on the guide, voiced vowel shape.
    hiss = np.sqrt(power(guide)[f > 4700].sum(0))
    energy = np.sqrt(guide.sum(0))
    u = smoothstep(hiss, 0.195, 0.63)
    support = smoothstep(energy / np.mean(energy), 0.11, 0.6)
    weight = np.interp(
        f,
        [0, 160, 400, 960, 2500, 5300, 8200, 12500],
        [0.21, 0.55, 0.88, 1.0, 1.0, 0.86, 0.51, 0.28],
    )[:, None]
    delta = np.clip(
        10 * np.log10((power(second) + 1e-5) / (power(first) + 1e-5)), -24, 24
    )
    equalizer = np.exp((np.log(10) / 20) * weight * amount * delta)
    # Mix in a little colored excitation from the guide, for screaming parts
    # where the original vowels can be especially difficult to remove.
    rng = np.random.default_rng(59)
    noise = signal.stft(rng.standard_normal((2, len(y))).astype("f"), **params)[2]
    vel = np.sqrt(first / (smooth((abs(noise) ** 2).mean(0), 100) + 1e-7))
    fuzz = noise * vel
    emit = (q[:2] * (1 - blend) + fuzz * blend) * equalizer

    def normalize(z):
        gain = np.sqrt(
            (ndimage.gaussian_filter1d(rough, 2, axis=1).sum(0) + 1e-9)
            / (ndimage.gaussian_filter1d(np.sum(abs(z) ** 2, axis=-2), 2) + 1e-9)
        )
        return z * np.clip(gain[..., None, :], 0.09, 3.8)

    h = normalize(emit)
    d = normalize(q[-1])
    t0 = t[-1]
    fricative = phones[-1] in ("th", "f", "s", "sh", "v", "z")
    outlet = (
        smoothstep(t, t0 - min(0.029, 0.05 * t0), t0 - min(0.128, 0.23 * t0))
        if fricative
        else 1.0
    )
    ratio = smoothstep(t, 0.035, min(0.103, 0.4 * t0)) * (1 - u) * support * outlet
    h = h * ratio
    # Match the pitched guide level locally to the surrounding singer.
    d = d * (voice + (1 - voice) * (1 - ratio))
    out = signal.istft(h + d, **params)[1].T[: len(y)]
    s = rms(source)
    out *= s / max(1e-6, rms(out))
    out += dist * (s * 1.35 * np.tanh(out * 1.6 / s) - out)
    return out.astype("f")


def projection(old, y):
    """Match the projection of two rough voices while preserving new consonants.

    A dry shout often has much less energy at 1–3 kHz than the surrounding
    performance. Keep the yells present alongside distorted instruments by
    following the broad vowel balance. Avoid following individual pitches
    or re-imprinting the previous syllables on the new attack.
    """

    def blur(x, width):
        return ndimage.gaussian_filter1d(x, width, axis=-1, mode="nearest")

    amount, strength, hi = 1.25, 8.0, 0.70
    size = min(len(old), 2016)
    hop = size // 8
    params = dict(fs=RATE, nperseg=size, noverlap=size - hop)
    f, t, q = signal.stft(np.vstack((old.T, y.T)).astype("f"), **params)
    p = np.array([np.sum(abs(x) ** 2, axis=0) for x in [q[:2], q[2:]]])
    # Wide, gradually overlapping bands. Do not copy syllable or pitch modulation.
    edges = [0, 280, 745, 1580, 3300, 6100, 15100]
    centers = np.array([185, 495, 1085, 2250, 4430, 9000])

    def channels(p):
        return np.stack(
            [p[:, (f >= a) & (f < b)].sum(1) for a, b in zip(edges, edges[1:])], axis=1
        )

    energy = channels(p)
    total = energy.sum(1)
    high = smoothstep(np.sum(energy[:, 4:], 1) / (total + 1e-8), 0.19, 0.67)
    soft = smoothstep(
        total / np.maximum(np.mean(total, axis=1, keepdims=True), 1e-6), 0.02, 0.29
    )
    active = soft * (1 - high)

    def diff(a):
        level = a / (np.sum(a, axis=1, keepdims=True) + 1e-8)
        return 10 * np.log10((level[0] + 0.002) / (level[1] + 0.002))

    mean = diff(np.mean(energy * (active[:, None, :] + 0.03), axis=-1))
    path = diff(blur(energy * (0.1 + active[:, None, :]), 0.062 * RATE / hop))
    color = mean[:, None] + 0.48 * (path - mean[:, None])
    # A spectral envelope for the sung vowels. Ease off during replacement fricatives.
    exposure = 1 - 0.60 * (1 - blur(active[1], 0.008 * RATE / hop))
    attention = np.array([0.56, 0.91, 1.0, 0.9, 0.78, 0.56])[:, None]
    change = attention * exposure * color
    # Limit overly bright sibilants across a word, independently of vowel gain.
    treble = np.sum(energy[:, 4:], 1)
    ratio = 10 * np.log10(
        (treble[0].mean() / (total[0].mean() + 1e-10) + 0.0001)
        / (treble[1].mean() / (total[1].mean() + 1e-10) + 0.0001)
    )
    db = amount * np.clip(change, -strength, strength)
    if ratio < -2:
        db[4:] += (
            np.array([0.52, 1.0])[:, None]
            * (1.0 - exposure * 0.68)
            * max(-6.0, ratio + 1)
            * hi
        )
    weights = np.array(
        [np.interp(f, centers, np.eye(len(centers))[i]) for i in range(len(centers))]
    ).T
    factor = 10 ** ((weights @ db) / 20.0)
    pitch = signal.istft(q[2:] * factor.astype("f")[None], **params)[1].T[: len(y)]
    g = envelope(y, 0.027) / np.maximum(1e-7, envelope(pitch, 0.027))
    k = np.arange(len(y)) / RATE
    guard = smoothstep(k, 0, 0.011) * smoothstep(k, k[-1], k[-1] - 0.011)
    out = y + (pitch * np.clip(g, 0.56, 1.9)[:, None] - y) * guard[:, None]
    return out.astype("f")


def recover_presence(y, old):
    """Restore the upper range when a pitched vowel displaces a bright shout.

    Use five broad spectral bands. Smooth over syllables so the old vowel
    pattern stays out of the new word, and leave stop consonants alone.
    """
    highpass = signal.butter(2, 1200, fs=RATE, btype="high", output="sos")

    def presence(samples):
        high = signal.sosfilt(highpass, samples, axis=0)
        return rms(high) / max(1.0e-7, rms(samples))

    if rms(y) < 1.0e-6 or presence(old) < 1.50 * presence(y):
        return y
    scale, variation, limit = 0.75, 0.35, 12.0
    n = min(len(y), 2016)
    hop = n // 8
    params = dict(fs=RATE, nperseg=n, noverlap=n - hop)
    f, t, q = signal.stft(np.vstack((y.T, old.T)).astype("f"), **params)
    s = np.stack([(abs(x) ** 2).mean(0) for x in (q[:2], q[2:])])
    power = s.sum(1)
    high = s[:, f > 4750].sum(1) / np.maximum(1e-8, power)
    active = (power > (0.12 * np.mean(power, axis=1))[:, None]) & (high < 0.38)
    win = np.maximum(0.02, active.astype("d"))
    edges = [25, 280, 800, 2300, 6000, 13950.0]
    energy = np.stack(
        [s[:, (f >= a) & (f < b)].sum(1) for a, b in zip(edges, edges[1:])], axis=1
    )
    central = np.sqrt(np.array(edges)[1:] * np.array(edges)[:-1])
    central[0] = edges[1] * 0.6

    def gain(level):
        x = level / np.maximum(np.sum(level, axis=1, keepdims=True), 1.0e-9)
        return 10 * np.log10((x[1] + 0.00013) / (x[0] + 0.00013))

    static = gain((energy * win[:, None, :]).sum(2))
    local = gain(ndimage.gaussian_filter1d(energy, 0.061 * RATE / hop, axis=2))
    db = (1 - variation) * static[:, None] + variation * local
    db = np.clip(db, -limit, limit)
    matrix = np.stack([np.interp(f, central, w) for w in np.eye(len(central))])
    sec = np.minimum(0.045, 0.15 * t[-1])
    phase = smoothstep(t, 0, sec) * smoothstep(t, t[-1], t[-1] - sec)
    let_go = smoothstep(high[0], 0.075, 0.56)
    vocal = smoothstep(power[0] / max(1.0e-10, power[0].mean()), 0.04, 0.64)
    strength = phase * (1.0 - 0.83 * let_go) * (0.23 + 0.77 * vocal) * scale
    z = q[:2] * np.exp((np.log(10) / 20) * (matrix.T @ db) * strength[None])
    norm = np.sum((np.abs(z) ** 2).mean(0), axis=0)

    def amplitude(v):
        return ndimage.gaussian_filter1d(v, 0.025 * RATE / hop)

    level = np.sqrt((amplitude(power[0]) + 1.0e-8) / (amplitude(norm) + 1.0e-8))
    z *= np.clip(level, 0.33, 3)
    out = signal.istft(z, **params)[1].T[: len(y)]
    # Preserve the volume of consonants. Add saturating harmonics on the vowels.
    env = np.interp(np.arange(len(out)) / RATE, t, strength * 0.46)
    norm = np.mean(np.sqrt(power[0])) * 1.38 + 0.00001
    out += env[:, None] * (norm * np.tanh(2.1 * out / norm) - out)
    return out.astype("f")


def attack(guide, phones):
    """Preserve voiced plosives and softer fricatives."""
    if phones[0] in ("b", "g", "d") or phones[-1] in ("th", "f"):
        out = emphasis(guide, phones)
        if phones[0] in ("b", "g", "d") and phones[-1] not in ("th", "f"):
            return consonants(out, [""] + phones[1:]) if len(phones) > 1 else out
        if phones[0] not in ("b", "g", "d") and len(phones) > 1:
            return consonants(out, phones[:-1] + [""])
        return out
    return consonants(guide, phones)


def harmony(source, guide, phones):
    """Give the supporting voices the new vowels, retaining the stereo pitch spread.

    Carry an extra layer of low harmonics through held vowels. Its envelope
    follows the new singer. The consonants and initial attack come from the
    lead. Retain the old amount of room even in a stop between syllables.
    """
    lead = ensemble(source, guide, phones, "front")
    if len(guide) < 0.26 * RATE:
        # A sustained doubling layer would mask most of a very short word.
        return lead
    center = source.mean(1)
    sides = source[:, 0] - center
    width = min(1.0, rms(sides) / max(1e-5, rms(center)))
    dry = close_cluster(attack(guide, phones), phones)
    dry = dry * (rms(center) / max(1e-6, rms(dry)))
    room = reflections(dry, 0.91)
    n, hop = 2432, 256
    params = dict(fs=RATE, nperseg=n, noverlap=n - hop)
    f, t, z = signal.stft(
        np.vstack((center, sides, dry, room[:, 0] - room.mean(1))).astype("f"), **params
    )
    power = abs(z) ** 2
    old, new = power[0] + power[1], power[2]

    def spectrum(x, width, time):
        y = ndimage.gaussian_filter(x, (width * n / RATE, time * RATE / hop))
        return 10 * np.log10(2.3e-6 + y / (y.sum(0) + 1e-12))

    def pitched(x):
        level = np.sqrt(x.sum(0))
        noise = np.sqrt(x[f >= 4700].sum(0)) / np.maximum(1e-6, level)
        return smoothstep(level / max(rms(level), 0.0001), 0.115, 0.55) * (
            1.0 - smoothstep(noise, 0.14, 0.53)
        )

    def curve(hz, gains):
        return np.interp(f, hz, gains)[:, None]

    def smooth(x, seconds):
        return ndimage.gaussian_filter1d(x, seconds * RATE / hop)

    def norm(x, target):
        power = smooth(np.sum(abs(x) ** 2, axis=0), 0.014)
        ratio = np.sqrt((smooth(target, 0.014) + 1e-9) / (power + 1e-9))
        return x * np.clip(ratio, 0.18, 5.0)

    # Spread the new vowel envelope over the previous pitch peaks. Keep the
    # low-order harmonics audible without copying the old high-frequency detail.
    a = pitched(old)
    rise = smoothstep(t, 0.018, min(0.112, t[-1] * 0.23))
    voiced = a * pitched(new) * rise * smoothstep(t, t[-1], t[-1] - 0.065)
    hold = smooth(ndimage.maximum_filter1d(voiced, int(0.135 * RATE / hop) | 1), 0.023)
    sustain = a * np.maximum(0, hold - voiced) * 0.93
    e_old, e_new = [smooth(p.sum(0), 0.020) for p in (old, new)]
    level = 0.35 * e_new + 0.65 * e_old
    amount = curve(
        [0, 200, 480, 810, 1270, 1600, 2300, 4200, 6150, 8400],
        [0.05, 0.08, 0.23, 0.50, 0.92, 1, 1, 0.92, 0.56, 0.05],
    )
    change = np.clip(spectrum(new, 185, 0.052) - spectrum(old, 185, 0.052), -19, 19)
    tone = 10 ** (0.05 * change * amount * 0.85)
    low = curve(
        [0, 150, 360, 600, 860, 1130, 1620, 2100, 3600, 5200, 7400, 12000],
        [0.45, 0.82, 1, 1, 0.95, 0.77, 0.48, 0.26, 0.23, 0.16, 0.03, 0.01],
    )
    support = norm(z[0] * tone * low, level)
    spread = norm(z[1] * tone * np.maximum(0.04, low**0.55), level)
    contrast = np.clip(spectrum(old, 68, 0.055) - spectrum(new, 68, 0.055), -17, 17)
    depth = curve(
        [0, 180, 360, 790, 1190, 1600, 2700, 4300, 6100, 9100],
        [0.65, 0.88, 1, 0.88, 0.79, 0.53, 0.26, 0.22, 0.38, 0],
    )
    bright = curve(
        [0, 150, 500, 800, 1950, 2800, 4700, 8700],
        [0.18, 0.18, 0.28, 0.46, 0.87, 0.94, 1, 0.96],
    )
    direct = norm(z[2] * 10 ** (0.05 * contrast * depth * 0.85 * voiced), e_new)
    direct = norm(direct * (1 - voiced * (1 - bright)), e_new)
    body = direct * (1 - 0.62 * voiced) + support * (
        voiced + (0.24 + 0.08 * width) * sustain
    )
    room = width * (spread * (voiced + sustain) * 1.12 + norm(z[3], e_new) * 0.27)
    m, s = signal.istft(np.stack((body, room)), **params)[1][:, : len(center)]
    m *= min(3.0, rms(center) / max(1.0e-6, rms(m)))
    s *= min(3.0, rms(sides) / max(1.0e-6, rms(s)))

    # Let the lead articulate first. During stable vowels the doubled layer
    # fills the middle, while the sides keep the slight differences in tuning.
    clock = np.arange(len(guide)) / RATE
    opening = min(0.168, clock[-1] * 0.32)
    attack_gate = smoothstep(t, opening * 0.72, opening * 1.14)
    gate = smooth(voiced * attack_gate, 0.018)
    part = np.interp(clock, t, gate)
    y = lead.mean(1)
    x = lead[:, 0] - y
    bass = signal.butter(4, 820, fs=RATE, btype="low", output="sos")
    direct = y + part * (0.54 * (m - y) + 0.20 * signal.sosfiltfilt(bass, m - y))
    level = max(1e-5, rms(direct))
    direct += part * 0.18 * (np.tanh(direct * (2.7 / level)) * level - direct * 0.67)
    side = x + 0.88 * smoothstep(clock, opening * 0.4, opening) * (s - x)

    def follow(v, target):
        gain = envelope(target, 0.034) / np.maximum(1e-6, envelope(v, 0.034))
        return v * (1.0 + (np.clip(gain, 0.43, 2.4) - 1.0) * part * 0.76)

    mid = follow(direct, y)
    air = follow(side, sides)
    return np.column_stack((mid + air, mid - air)).astype("f")


def clear_lead(source, guide, band, phones):
    """Keep the new consonants and the gaps between them in the centre.

    A time-varying chorus can bring the old word back, particularly when
    replacing multiple syllables with one. Learn a broad vowel colour once,
    then match width with reflections of the new take. No samples from the
    old articulation or instruments enter this guide.
    """
    x = guide.copy() if guide.ndim == 1 else guide.mean(axis=1)
    strength = rms(x)
    if strength < 1e-5 or len(x) != len(source) or not phones:
        raise ValueError("The singer did not produce a clear guide for this word.")
    center = source.mean(1)
    sides = source[:, 0] - center
    mid = max(1e-5, rms(center))
    width = min(rms(sides) / mid, 1.)
    n = min(len(x), 1792)
    params = dict(fs=RATE, nperseg=n, noverlap=n - n // 8)
    freq, clock, spec = signal.stft(np.vstack((center, x)).astype("f"), **params)
    t = np.arange(len(x)) / RATE
    # Keep sharp transients and unvoiced releases out of the vowel EQ.
    power = np.abs(spec[1]) ** 2
    air = np.sqrt(power[freq > 3800].sum(0)) / (.006 * strength + np.sqrt(power.sum(0)))
    edge = np.interp(t, clock, smoothstep(air, .13, .53))
    hold = smoothstep(envelope(x, .012) / strength, .14, .56) * (1 - edge)
    hold *= smoothstep(t, min(.05, t[-1] * .18), min(.15, t[-1] * .47))
    hold *= smoothstep(t, t[-1] - min(.02, t[-1] * .1), t[-1] - min(.116, t[-1] * .36))

    def average(z):
        shape = ndimage.gaussian_filter1d((np.abs(z) ** 2).sum(1), 200 * n / RATE)
        return shape / (np.mean(shape) + 1e-10)

    delta = np.clip(10 * np.log10((average(spec[0]) + .008) / (average(spec[1]) + .008)), -7, 7)
    weight = np.interp(
        freq, [0, 100, 330, 880, 1450, 2100, 3850, 6700, 10500],
        [0, .54, 1, .6, .35, .47, .71, .96, 0],
    )
    shaped = signal.istft(spec[1] * np.exp((np.log(10) / 40) * (delta * weight)[:, None]),
                          **params)[1][:len(x)]
    x += (shaped * strength / max(1e-8, rms(shaped)) - x) * hold
    # Let the singer's own attack and release through a busy arrangement.
    # Limit support to quiet consonants. Never turn down the band.
    from singing import VOWELS

    if phones[0] not in VOWELS:
        edge = np.maximum(edge, smoothstep(t, min(.145, t[-1] * .45), min(.067, t[-1] * .24)))
    if phones[-1] not in VOWELS:
        edge = np.maximum(edge, smoothstep(t, t[-1] - min(.12, t[-1] * .33),
                                          t[-1] - min(.065, t[-1] * .18)))
    cover = envelope(band, .022) / (envelope(source, .026) + .4 * mid)
    quiet = smoothstep(envelope(x, .009) / strength, 1.04, .20)
    x *= 1 + .62 * edge * quiet * np.clip(cover, 0, 1)
    x *= mid / (rms(x) + 1e-7)
    direct = reflections(x, width * .15).mean(1)
    room = reflections(x, width * 1.35)
    side = room[:, 0] - room.mean(1)
    side *= min(3., rms(sides) / max(rms(side), 1e-6))
    return np.column_stack((direct + side, direct - side)).astype("f")


def articulation(voice, band, phones, mask):
    """Support a masked stop or fricative without raising the whole word.

    Follow the first vowel of this take. Only the centre voice changes,
    with a short taper at the splice. The accompaniment sets the amount
    of help and never enters the output.
    """
    stop = phones and phones[0] in ("b", "p", "d", "t", "k", "g", "ch", "jh")
    ending = phones and phones[-1] in ("th", "s", "sh", "f", "v", "z", "zh")
    if len(voice) < .16 * RATE or not (stop or ending):
        return voice
    x = voice.mean(1)
    strength = rms(x)
    if strength < 1e-5:
        return voice
    seconds = np.arange(len(x)) / RATE
    filt = signal.butter(4, 2400, fs=RATE, output="sos")
    level = envelope(signal.sosfiltfilt(filt, x), .008)
    coverage = envelope(band, .026) / strength
    amount = np.zeros_like(x)
    if stop:
        window = min(len(x) // 3, round(.154 * RATE))
        rise = np.flatnonzero(level[:window] > .48 * np.percentile(level, 86))
        if len(rise):
            start = rise[0] / RATE
            amount += 1.52 * smoothstep(seconds, .001, max(.006, start * .35)) * smoothstep(
                seconds, start + .042, start + .004
            )
    if ending:
        span = min(.138, seconds[-1] * .26)
        amount += .67 * smoothstep(seconds, seconds[-1] - span, seconds[-1] - span * .6)
    amount *= smoothstep(coverage, .23, 1.25) * smoothstep(envelope(x, .014) / strength, 2.1, .2)
    if not np.any(amount):
        return voice
    high = signal.butter(4, 2400, fs=RATE, btype="high", output="sos")
    y = x + amount * (x + .37 * signal.sosfiltfilt(high, x))
    y *= strength / max(1e-8, rms(y))
    return (voice + ((y - x) * mask)[:, None]).astype("f")


def ensemble(source, guide, phones, style):
    if style == "harmony":
        return harmony(source, guide, phones)
    if style == "texture":
        return match(
            source,
            guide,
            phones,
            color=0.83,
            spread=0.63,
            side=1.0,
            depth=0.85,
            echo=0.76,
            air=0.79,
        )
    if style == "front":
        return match(
            source,
            guide,
            phones,
            color=0.69,
            spread=0.31,
            side=0.45,
            depth=0.9,
            echo=1.16,
            air=1.05,
        )
    if style == "rasp":
        dry = close_cluster(attack(guide, phones), phones)
        return yell(source, dry, phones)
    if style == "shout":
        dry = close_cluster(attack(guide, phones), phones)
        projected = yell(
            source,
            dry,
            phones,
            voice=0.15,
            blend=0.06,
            amount=1.11,
            dist=0.53,
            stft=1568,
        )
        return recover_presence(projected, source)
    if style not in ("plain", "close"):
        raise ValueError("Unknown vocal arrangement.")
    # The direct voice stays distinct in the middle. Spread only the upper
    # harmonics and reflections through the width of the previous performance.
    from word_voice import carrier

    dry = guide.copy() if style == "plain" else attack(guide, phones)
    center = source.mean(1)
    sides = source[:, 0] - center
    width = min(1.0, rms(sides) / max(1e-4, rms(center)))
    dry *= rms(center) / max(1e-6, rms(dry))
    t = np.arange(len(dry)) / RATE
    front = reflections(dry, width * (0.25 if style == "plain" else 0.32))
    hold = smoothstep(t, 0.055, 0.134) * smoothstep(t, t[-1] - 0.011, t[-1] - 0.085)
    choir = carrier(source, dry, 0.85)
    voiced = smoothstep(envelope(dry, 0.014) / max(1e-6, rms(dry)), 0.20, 0.85)
    part = (0.14 if style == "plain" else 0.57) * hold * voiced
    front += choir * part[:, None]
    mid = front.mean(1)
    direct = mid[:, None] * (rms(center) / max(1e-6, rms(mid)))
    group = (
        (choir - choir.mean(1, keepdims=True))
        * hold[:, None]
        * (0.04 + 0.95 * voiced[:, None])
    )
    group += reflections(dry, width * 1.14) - dry[:, None]
    group -= group.mean(1, keepdims=True)
    group *= min(2.0, rms(sides) / max(1e-6, rms(group)))
    return (direct + group).astype("f")


def styles(source):
    """Choose contrasting voicings using only the sound of the current slot."""
    if len(source) < RATE * 0.22:
        return ["plain", "close"]
    if roughness(source.mean(1)) > 0.64:
        return ["shout", "rasp", "texture"]
    center = source.mean(1)
    if rms(source[:, 0] - center) > 0.58 * rms(center):
        return ["texture", "front", "plain"]
    return ["close", "plain", "front"]


def render(
    old,
    wave,
    double,
    phones,
    left,
    right,
    extra,
    style,
    *,
    rehearsal=0,
    full_release=False,
):
    from word_voice import word_crop, splice, fit_fast_word, release_crop

    length = right - left
    speed = {
        "texture": 0.84,
        "front": 0.84,
        "harmony": 0.84,
        "close": 0.83,
        "plain": 0.79,
        "shout": 0.80,
        "rasp": 0.96,
    }[style]

    def fitted(x):
        if rehearsal:
            return fit_fast_word(x, rehearsal * 512, length, phones)
        if full_release:
            return release_crop(x, length)
        return word_crop(x, length, phones, attack=speed)

    guide = fitted(wave)
    if rms(guide) < 0.00001:
        raise ValueError(
            "The singer did not produce an audible word. Try a longer cut."
        )
    if double is not None:
        upper = fitted(double)
        gain = {"texture": 0.28, "front": 0.26, "harmony": 0.26, "close": 0.24}.get(
            style, 0.23
        )
        guide += upper * (gain * rms(guide) / max(1.0e-5, rms(upper)))
    src = old[left:right]
    wet = ensemble(src, guide, phones, style)
    if rms(wet) < 0.00001:
        raise ValueError("The singer did not produce an audible word here.")
    if extra >= round(RATE * 0.11):
        # The release is the same spatial tail whichever lead is chosen.
        out, mask = splice(
            old,
            guide,
            phones,
            left,
            right,
            extra,
            early=0.1,
            body=1.0,
            presence=0.86,
            formant=0.85,
            cohesion=0.14,
            boost=1.12,
        )
    else:
        extra = 0
        out = old.copy()
        mask = np.zeros(len(old), dtype="f")
    t = np.arange(length) / RATE
    onset = (
        0.014
        if style in ("texture", "front", "harmony")
        else 0.011
        if style in ("shout", "rasp")
        else 0.012
    )
    enter = smoothstep(t, 0, min(onset, t[-1] * 0.19))
    if extra:
        fade = smoothstep(t, t[-1] - min(0.042, t[-1] * 0.24), t[-1] - 0.006)
        wet += (out[left:right] - wet) * fade[:, None]
    else:
        enter *= smoothstep(t, t[-1], t[-1] - min(0.016, t[-1] * 0.19))
    out[left:right] = src + enter[:, None] * (wet - src)
    mask[left:right] = enter
    return out, mask
