"""Fit changed vocals to the tone and level of the arrangement.

Only the generated vocal is filtered. The band and previous vocal provide
level and frequency references. They never enter the new singing signal.
"""

import numpy as np
from scipy import ndimage, signal
import soundfile as sf

import word_edits
import word_prosody
import word_review
from word_voice import RATE, envelope, rms, smoothstep


def _db(level, reference):
    return 20 * np.log10((level + 1e-5) / (reference + 1e-5))


def _power_db(level, reference):
    return 10 * np.log10((level + 1e-14) / (reference + 1e-14))


def _stereo(x):
    return np.stack((x.mean(1), (x[:, 0] - x[:, 1]) * 0.5), axis=-1)


def _neighborhoods(power, freq):
    """Measure sustained overtones in bands that widen with frequency."""
    fstep = freq[1]
    widths = np.array([21.0, 48.0, 104.0, 270.0]) * 0.78
    centers = np.array([0.0, 1250.0, 3400.0, 9200.0])
    level = ndimage.gaussian_filter1d(power, 7.7, axis=-1, mode="nearest")
    out = np.zeros_like(level)
    for i, width in enumerate(widths):
        mix = np.interp(freq, centers, np.eye(len(centers))[i]).astype("f")
        hit = np.flatnonzero(mix > 0)
        margin = round(4 * width / fstep)
        r = slice(max(0, hit[0] - margin), min(len(freq), hit[-1] + margin + 1))
        out[:, r] += (
            ndimage.gaussian_filter1d(level[:, r], width / fstep, axis=1)
            * mix[None, r, None]
        )
    return out


def _local(vocal, original, band, deep):
    # A 10 ms hop resolves short consonants. Longer windows resolve a
    # singer's partials separately from a nearby, sustained instrument.
    n = int(0.086 * RATE) // 2 * 2
    params = dict(fs=RATE, nperseg=n, noverlap=n - 441, nfft=4096)
    rows = np.column_stack([_stereo(v) for v in (vocal, original, band)])
    freq, _, spectra = signal.stft(rows.T, **params)
    fresh, prior, bed = np.split(_neighborhoods(np.abs(spectra) ** 2, freq), 3)
    total = (fresh + prior).sum(1, keepdims=True)
    total = np.maximum(total, 0.015 * total.max())
    floor = total * 1.1e-6
    ref = 0.65 * prior + 0.35 * ndimage.gaussian_filter1d(prior, 17, axis=-1)
    ambient = ndimage.uniform_filter1d(bed, 27, axis=1)
    tonal = smoothstep(_power_db(bed + floor, ambient + floor), -0.35, 3.8)
    heard = smoothstep(_power_db(bed, total), -63, -46)
    relative = _power_db(fresh + bed * 0.53 + floor, ref + bed * 0.53 + floor)
    dominant = smoothstep(_power_db(fresh + floor, bed + floor), -6, 9)
    present = smoothstep(_power_db(fresh, total), -61, -43)
    # A big rise over a previously quiet partial can disappear in the
    # level ratio when a narrow instrument note is playing underneath.
    # Leave space for that note in both the center and the stereo sides.
    new_peak = smoothstep(_power_db(fresh + floor, ref + floor), 4, 14)
    close = smoothstep(_power_db(fresh + floor, bed + floor), -15, -1)
    near = smoothstep(_power_db(bed + floor, fresh + floor), -17, -5)
    collision = np.minimum(close, near) * new_peak * tonal * present * heard
    relative = np.maximum(relative, 8.68 * collision)
    tilt = np.interp(
        freq,
        [0, 100, 170, 280, 620, 1300, 2200, 3800, 7600, 11500, 17500],
        [0, 0.38, 0.85, 0.82, 0.77, 0.91, 1.12, 1.08, 1.02, 0.92, 0.35],
    )
    strength = 0.53 + 0.24 * dominant + 0.11 * present + 0.12 * tonal * heard
    # The wider vocal layer can mask instruments while the center
    # still sounds clear. Give the lead less attenuation than the sides.
    ratio = np.array([0.78 * 0.82, 1.07] if deep else [0.50, 0.93])[:, None, None]
    curve = np.maximum(0.35, tilt)[None, :, None] * strength
    cut = np.clip(np.clip(relative - 0.65, 0, 17) * ratio * curve, 0, 12 if deep else 9)
    bright = np.sum(fresh[:, freq > 4450], axis=1) / np.maximum(1e-12, fresh.sum(1))
    cut *= 1 - 0.45 * smoothstep(bright, 0.06, 0.36)[:, None, :]
    # Bring back weak components of the NEW voice only where the
    # previous singer had a stable note and the band gives it space.
    support = (
        np.clip(-relative - 0.85, 0, 7.0)
        * present
        * smoothstep(_power_db(ref + floor, bed + floor), -0.5, 8)
    )
    cut -= support * (0.44 if deep else 0.21)
    cut = ndimage.gaussian_filter(cut, (0, 1.32, 1.65))
    delta = signal.istft(spectra[:2] * (10 ** (-cut / 20) - 1), **params)[1].T[
        : len(vocal)
    ]
    return np.column_stack((delta.sum(1), delta[:, 0] - delta[:, 1]))


def _width(voice, original, band, deep):
    """Track the original stereo field without changing the center vocal."""
    n = round(0.072 * RATE) // 2 * 2
    settings = dict(fs=RATE, nperseg=n, noverlap=n - 441, nfft=4096)
    rows = np.column_stack([_stereo(v) for v in (voice, original, band)])
    freq, _, spectra = signal.stft(rows.T, **settings)
    mid, side, prior_mid, prior_side, bed_mid, bed_side = spectra

    def power(x):
        return ndimage.gaussian_filter(np.abs(x) ** 2, (0, 3.8, 4.2))

    center, fresh, previous, prior, instruments, music = power(spectra)
    present, expected = power(np.stack((side + bed_side, prior_side + bed_side)))
    peak = max(float((prior + previous).sum(0).max()), 1e-10)
    active = smoothstep(_power_db(fresh, peak), -60, -40)
    reference = smoothstep(_power_db(prior, peak), -60, -40)
    relative = _power_db(expected, present)
    spread = _power_db(fresh + music, center + instruments)
    spread -= _power_db(prior + music, previous + instruments)
    bright = ((fresh + center)[freq > 4450]).sum(0) / np.maximum(
        (fresh + center).sum(0), 1e-9
    )
    body = 1 - 0.90 * smoothstep(np.sqrt(bright), 0.13, 0.39)
    emphasis = np.interp(
        freq,
        [0, 100, 250, 450, 780, 1400, 2400, 3700, 6000, 10000],
        [0, 0.32, 0.72, 0.93, 1.0, 1.0, 0.84, 0.64, 0.42, 0.18],
    )
    # Keep the attack of a nearby instrument audible in a wide harmony.
    transient = ndimage.gaussian_filter(
        np.abs(bed_mid) ** 2 + np.abs(bed_side) ** 2, (5.0, 0.65)
    )
    sustained = ndimage.gaussian_filter(transient, (1.15, 7))
    attack = smoothstep(_power_db(transient, sustained), 2.3, 6.6)
    attack *= smoothstep(_power_db(transient, peak), -51, -34)
    attack = ndimage.gaussian_filter(attack, (2.4, 1.79))
    crossing = _power_db(fresh, music)
    attack *= active * smoothstep(crossing, -7, 1)
    lift = np.clip(relative - 0.90, 0, 9.0) * np.sqrt(reference * active)
    trim = np.clip(-relative - 0.45, 0, 9.0) * np.sqrt(smoothstep(crossing, -9, 6))
    change = 0.82 * lift - 0.93 * trim - 0.08 * np.clip(spread, -6, 6) * active
    db = emphasis[:, None] * body * change - 1.4 * attack
    db = ndimage.gaussian_filter(np.clip(db, -9.0, 9.0), (1.5, 1.15))
    delta = signal.istft(side * (10 ** (db * 0.05) - 1), **settings)[1][: len(voice)]
    return np.column_stack((delta, -delta)).astype("f")


def _correction(voice, original, band, deep, operation=_local):
    """Bound memory on long lines. Overlap the slower spectral estimates."""
    length = len(voice)
    chunk = 3 * RATE
    padding = round(0.67 * RATE)
    overlap = round(0.20 * RATE)
    if length <= chunk + padding:
        return operation(voice, original, band, deep)
    out = np.empty_like(voice)
    i = 0
    while i < length:
        j = min(i + chunk, length)
        left = max(0, i - padding)
        span = slice(left, min(length, j + padding))
        d = operation(voice[span], original[span], band[span], deep)[
            i - left : j - left
        ]
        if i:
            mix = smoothstep(np.arange(overlap), 0, overlap - 1)[:, None]
            d[:overlap] = out[i : i + overlap] * (1 - mix) + d[:overlap] * mix
        out[i:j] = d
        if j == length:
            break
        i = j - overlap
    return out


def _vowels(voice, original, band, deep):
    """Match sustained vowel colour across registers without moving pitch.

    Broad log-frequency bands separate excess resonance from small pitch
    movements. The existing word supplies reference powers only. A highly
    transient consonant or a weak reference should not drive this filter.
    """
    n = round(RATE * 0.060) // 2 * 2
    params = dict(fs=RATE, nperseg=n, noverlap=n - 441, nfft=4096)
    f, _, x = signal.stft(np.column_stack((voice, original)).T, **params)
    power = np.array([np.mean(abs(z) ** 2, axis=0) for z in np.split(x, 2)])
    power = ndimage.gaussian_filter1d(power, 11, axis=-1, mode="nearest")
    bands = np.array([75, 160, 265, 430, 700, 1100, 1700, 2550, 3850, 5800, 8600])
    weights = np.array(
        [np.interp(f, bands, row, left=0, right=0) for row in np.eye(len(bands))],
        dtype="f",
    )
    total = power[:, (f > 90) & (f < 4200)].sum(axis=1, keepdims=True)
    floor = total.max(axis=(-2, -1), keepdims=True) * 0.001
    ratio = (weights @ power) / (total + floor + 1e-10)
    db = _power_db(ratio[0] + 0.0015, ratio[1] + 0.0015)
    excess = np.maximum(0, db - 2)
    weak = np.maximum(0, -db - 3)
    response = np.clip(excess * 0.60 - weak * 0.32, -2.4, 6.0)
    body = np.interp(
        bands,
        [75, 220, 490, 930, 2000, 3100, 5800],
        [0, 0.32, 0.84, 1, 1, 0.78, 0.32],
    )
    active = np.minimum(1, np.min(total / (floor * 30 + 1e-9), axis=0))
    hiss = power[0, f >= 4100].sum(axis=0) / (power[0].sum(axis=0) + 1e-9)
    active *= 1 - smoothstep(hiss, 0.11, 0.44) * 0.85
    strength = smoothstep(np.max(np.abs(db[2:9]), axis=0), 4, 10)
    cut = response * body[:, None] * active * strength
    filt = weights.T @ ndimage.gaussian_filter1d(cut, 4, axis=1)
    # Replace lost power across the remaining harmonics, without a
    # per-frame compressor pulling the unvoiced syllables forward.
    after = (power[0] * 10 ** (-filt * 0.10)).sum(axis=0)
    lift = np.clip(_power_db(power[0].sum(axis=0), after), -1.6, 2.4)
    filt -= lift * 0.87
    delta = signal.istft(x[:2] * (10 ** (-filt[None] * 0.05) - 1), **params)[1].T
    return delta[: len(voice)].astype("f")


def _match_body(voice, original, band, a, b):
    length = b - a
    if length < 0.22 * RATE:
        return None
    d = _correction(voice, original, band, False, _vowels)
    n = np.arange(length)
    fade = smoothstep(n, 0, min(0.055 * RATE, length * 0.24)) * smoothstep(
        n, length - 1, length - 1 - min(0.095 * RATE, length * 0.24)
    )
    out = d[a:b] * fade[:, None]
    # A small envelope mismatch is normal when the vowel changes. Skip
    # small corrections rather than colouring every new consonant.
    if not np.isfinite(out).all() or rms(out) < max(1e-6, 0.05 * rms(voice[a:b])):
        return None
    return out.astype("f")


def _harmonies(voice, previous, band, a, b):
    # A centered singer has no separate stereo harmony to fit. In that case
    # leave the original width alone, including completely mono material.
    old = (previous[:, 0] - previous[:, 1]) * 0.5
    side = (voice[:, 0] - voice[:, 1]) * 0.5
    level = rms(previous[a:b].mean(1))
    strength = float(smoothstep(_db(rms(old[a:b]), level), -11.5, -4.0))
    if strength < 0.02 or rms(side[a:b]) < 0.0002:
        return None
    change = _correction(voice, previous, band, False, _width)[:, 0]
    time = (np.arange(len(voice)) - a) / RATE
    dur = (b - a) / RATE
    weight = smoothstep(time, 0, min(0.119, 0.27 * dur)) * smoothstep(
        time, dur - 0.001, dur - min(0.16, 0.33 * dur)
    )
    trial = side + change * weight
    # Constrain slow changes in side energy, particularly under a held vowel.
    floor = max(1e-8, rms(previous[a:b]) ** 2 * 0.001)
    base = envelope(side, 0.058) ** 2 + floor
    moved = _power_db(envelope(trial, 0.058) ** 2 + floor, base)
    desired = _power_db(envelope(old, 0.080) ** 2 + floor, base)
    lift = np.clip(np.clip(desired, -0.98, 1.44) - moved, -3, 3)
    correction = (trial * 10 ** (lift * 0.035 * weight) - side) * strength
    correction[: a + 1] = 0
    correction[b - 1 :] = 0
    if not np.isfinite(correction).all():
        return None
    return correction.astype("f")


def _room(voice, old, a, b, stop):
    """Carry short reflections across a syllable join without repeating it."""
    sec = (np.arange(len(voice)) - a) / RATE
    dur = (b - a) / RATE
    entry = smoothstep(sec, 0.0, min(0.105, dur * 0.24))
    last = min(dur + 0.164, (stop - a - 1) / RATE)
    leave = smoothstep(sec, last, last - min(0.157, dur * 0.29))
    release = smoothstep(sec, dur - min(0.175, 0.4 * dur), dur - 0.028)
    filt = signal.butter(2, (205, 3100), fs=RATE, btype="bandpass", output="sos")
    body = signal.sosfiltfilt(filt, voice, axis=0)
    wet = np.zeros_like(body)
    for lag, gain in (
        (0.021, 0.39),
        (0.038, -0.32),
        (0.051, 0.28),
        (0.070, 0.40),
        (0.085, -0.37),
        (0.116, -0.34),
        (0.142, 0.33),
        (0.192, 0.31),
    ):
        for ch in range(2):
            delay = (
                lag + 0.0043 * ch + 0.0012 * np.sin(2.8 * sec + 67 * lag + 0.71 * ch)
            )
            src = (ch + int(lag * 100)) % 2
            wet[:, ch] += gain * np.interp(sec - delay, sec, body[:, src], left=0.0)
    target = envelope(old, 0.045)
    current = envelope(voice, 0.018)
    hole = np.sqrt(np.clip((target * 0.91) ** 2 - current**2, 0, None))
    amount = np.clip(
        (0.23 * target + 0.62 * hole * release) / (envelope(wet, 0.028) + 0.001),
        0,
        0.76,
    )
    field = (entry * leave)[:, None] * (wet * amount[:, None] - body * 0.078)
    return 0.64 * (field - field.mean(1)[:, None])


def shape(voice, original, band, onset, end, stop, mode):
    """Return a change to the stereo vocal, exactly zero at both edges."""
    if mode not in word_edits.BALANCES or not 0 <= onset < end <= stop <= len(voice):
        raise ValueError("Check the mix balance and the word boundaries.")
    dur = (end - onset) / RATE
    region = slice(onset, end)
    if (
        mode == "raw"
        or dur < 0.11
        or min(rms(x[region]) for x in (voice, original, band)) < 0.0002
    ):
        return None, {}
    deep = mode == "music"
    time = (np.arange(len(voice)) - onset) / RATE
    last = min((stop - onset - 1) / RATE, dur + 0.165)
    attack = min(0.147, dur * 0.25)
    release = min(0.275, dur * 0.39)
    fade = smoothstep(time, 0, attack) * smoothstep(time, last, last - release)
    wet = voice + fade[:, None] * _correction(voice, original, band, deep)
    wet += _room(wet, original, onset, end, stop)
    # Keep the singer's energy through the vowel. Limit the *relative*
    # change against the nearby performance so a drum hit cannot pump it.
    actual = envelope(wet, 0.053)
    before = envelope(voice, 0.053)
    prior = envelope(original, 0.081)
    rel = 20 * np.log10((actual + 1e-4) / (before + 1e-4))
    loud = 20 * np.log10((before + 1e-4) / (prior + 1e-4))
    if deep:
        target = np.clip(1.25 + 0.45 * loud, 0.25, 2.1)
        low = signal.sosfiltfilt(
            signal.butter(2, 1750, btype="lowpass", fs=RATE, output="sos"), wet, axis=0
        )
        move = np.clip((-target - rel) * 0.89, -1.25, 4.2)
        wet += low * (10 ** (move * fade / 20) - 1)[:, None]
    else:
        target = np.clip(0.55 + 0.55 * loud, 0, 1.25)
        move = np.clip((-target - rel) * 0.92, -1.2, 3.8)
        wet *= 10 ** ((move * fade)[:, None] / 20)
    delta = wet.astype("f") - voice
    delta[: onset + 1] = 0
    delta[stop - 1 :] = 0
    if not np.isfinite(delta).all():
        return None, {}
    return delta, dict(attack_ms=round(attack * 1000), release_ms=round(release * 1000))


def _safe_fraction(tracks, corrections):
    """Keep the original peak margin, including between sample instants."""
    weight = 1.0
    for raw, delta in zip(tracks, corrections):
        if not np.any(delta):
            continue
        x = signal.resample_poly(raw, 4, 1, axis=0)
        d = signal.resample_poly(delta, 4, 1, axis=0)
        ceiling = min(0.998, max(0.94, float(np.max(abs(x)))))
        if np.max(abs(x + weight * d)) > ceiling:
            hit = (abs(x + weight * d) > ceiling) & (abs(d) > 1e-8)
            if np.any(hit):
                limit = (np.sign(d[hit]) * ceiling - x[hit]) / d[hit]
                weight = min(weight, max(0.0, float(limit.min()) * 0.995))
    return weight


def _soften_attack(voice, start, end):
    """Reduce a pitched overlap just before the first short burst of air.

    Only the center changes. Preserve the ambience at the sides and leave
    the release of the consonant in place. The caller checks the whole mix
    before accepting this alternate attack.
    """
    word = voice[start:end]
    if len(word) < RATE * 0.215:
        return None
    n = round(min(0.24 * RATE, 0.48 * len(word)))
    mid = word[:n].mean(1)

    def band(lo, hi):
        coeff = signal.butter(3, (lo, hi), btype="bandpass", fs=RATE, output="sos")
        return signal.sosfiltfilt(coeff, mid)

    air = envelope(band(4100, 13000), 0.005)
    level = rms(word)
    hits = signal.find_peaks(
        air, height=0.044 * level, distance=round(0.02 * RATE), prominence=0.022 * level
    )[0]
    hits = hits[(hits > 0.020 * RATE) & (hits < min(n - 0.026 * RATE, 0.15 * RATE))]
    if not len(hits):
        return None
    pos = hits[0]
    t = np.arange(n) / RATE
    rel = t - pos / RATE
    closure = smoothstep(rel, -0.057, -0.039) * smoothstep(rel, 0.001, -0.021)
    presence = smoothstep(rel, -0.040, -0.016) * smoothstep(rel, 0.041, 0.005)
    correction = -0.36 * closure * smoothstep(t, 0, 0.022) * band(175, 1410)
    correction -= 0.12 * presence * band(1300, 3850)
    correction += (
        0.02
        * smoothstep(rel, -0.027, -0.015)
        * smoothstep(rel, 0.030, 0.001)
        * band(4500, 8500)
    )
    strength = 0.75 * min(1.0, air[pos] / max(1e-6, 0.15 * level))
    correction *= (
        strength * smoothstep(t, 0, 0.018) * smoothstep(t, t[-1], t[-1] - 0.018)
    )
    out = voice.copy()
    out[start : start + n] += correction[:, None]
    return out


class Passage:
    """Read the unchanged stereo reference once for all monitor options."""

    def __init__(self, paths, gain, cut, audio):
        self.cut = cut
        self.paths = paths
        self.audio = audio
        self.gain = gain
        lo, hi, tracks = audio
        self.start = max(0, lo - round(0.30 * RATE))
        span = slice(lo - self.start, hi - self.start)
        base = [
            sf.read(
                path,
                start=self.start,
                stop=hi + round(0.30 * RATE),
                dtype="float32",
                always_2d=True,
            )[0]
            for path in paths
        ]
        self.original = sum(base[1:])
        self.master = base[0]
        self.voice = self.original.copy()
        self.voice[span] = sum(tracks[1:])
        self.band = self.master / gain - self.original
        self.span = span
        a, b = word_edits.audible_span(cut)
        self.onset = max(span.start, round(a * RATE) - self.start)
        self.end = min(span.stop, round(b * RATE) - self.start)

    def make(self, mode, *, attack=None, amount=None, vowels=None, center_mix=None):
        lo, hi, tracks = self.audio
        a, b = self.onset, self.end
        delta, report = shape(
            self.voice, self.original, self.band, a, b, self.span.stop, mode
        )
        if delta is None:
            return self.audio, {}
        if mode == "smooth":
            guard = self.cut.get("mix_guard", {})
            if attack is None:
                attack = guard.get("attack", False)
            if amount is None:
                amount = guard.get("amount", 1.0)
            # The harsh renderer has already matched the singer's changing
            # level and the band. Full smoothing softens the new consonants.
            if self.cut.get("delivery_used"):
                amount *= .38
            if not amount:
                return self.audio, {}
            if attack:
                wet = _soften_attack(self.voice + delta, a, b)
                if wet is None:
                    return self.audio, {}
                delta = wet - self.voice
                report["soft_attack"] = True
            width = _harmonies(self.voice + delta, self.original, self.band, a, b)
            if width is not None:
                delta[:, 0] += width
                delta[:, 1] -= width
                report["stereo"] = True
            if vowels is None:
                vowels = guard.get("vowels", True)
            body = (
                _match_body(self.voice + delta, self.original, self.band, a, b)
                if vowels
                else None
            )
            if body is not None:
                delta[a:b] += body
                report["vowels"] = True
            if amount != 1.0:
                delta *= amount
                report["amount"] = amount
            if center_mix is None:
                center_mix = guard.get("center_mix", 1.0)
            if center_mix != 1.0:
                # The lead carries most of the singer's identity. Ease its
                # EQ independently of the width and stereo harmony changes.
                delta -= (1.0 - center_mix) * delta.mean(1, keepdims=True)
                report["center_mix"] = center_mix
        part = delta[self.span]
        # Keep the lead and harmonies independently usable in the mixer.
        # Send most of the side correction to the supporting voice.
        changes = [part * self.gain]
        if len(tracks) == 2:
            changes.append(part)
        else:
            voice = sum(tracks[1:])
            share = np.clip(rms(tracks[2]) / max(1e-5, rms(voice)), 0, 0.6)
            center = part.mean(1)[:, None]
            harmony = center * share * 0.52 + (part - center) * (share * 0.62 + 0.25)
            changes.extend((part - harmony, harmony))
        weight = _safe_fraction(tracks, changes)
        block = self.master.copy()
        block[self.span] = tracks[0]
        prior = word_review.error_db(self.master, block, a, self.span.stop)
        if not prior:
            return self.audio, {}
        # Avoid creating a level hole in a sparse or quiet arrangement.
        deep = mode == "music"
        floor = min(-1.95 if deep else -1.30, prior["low_db"] - 0.35)
        maximum = max(0.90 if deep else 0.56, prior["mean_absolute_db"] + 0.16)
        while weight >= 0.10:
            block[self.span] = tracks[0] + changes[0] * weight
            levels = word_review.error_db(self.master, block, a, self.span.stop)
            if levels["low_db"] >= floor and levels["mean_absolute_db"] <= maximum:
                break
            weight *= 0.72
        else:
            return self.audio, {}
        parts = [(x + d * weight).astype("f") for x, d in zip(tracks, changes)]
        if any(not np.isfinite(x).all() or abs(x).max() >= 1.0 for x in parts):
            return self.audio, {}
        dry = self.voice[a:b]
        wet = dry + weight * delta[a:b]
        report.update(
            weight=round(weight, 3),
            change_db=round(float(_db(rms(wet), rms(dry))), 2),
            flow=levels,
        )
        return (lo, hi, parts), report

    def _tone_check(self, model, a, b):
        """Compare the actual adjusted stems against the isolated singer."""
        before = self.cut.get("voice_fit")
        if (
            model is None or before is None or self.cut.get("sung_span")
            or not 0.37 * RATE <= b - a <= 4 * RATE
        ):
            return None
        ref = sf.read(
            self.paths[0].parent.parent / "vocals.flac",
            start=a, stop=b, dtype="float32", always_2d=True,
        )[0]
        if len(ref) != b - a:
            return None
        lo, hi, _ = self.audio
        left, right = max(a, lo), min(b, hi)
        if left >= right or a < self.start or b > self.start + len(self.voice):
            return None
        # Keep a close match close. For a weaker starting voice, limit
        # further loss without asking the mix to invent a new singer.
        floor = before - 0.016
        if before >= 0.90:
            floor = max(floor, min(0.901, before))

        def check(tracks):
            # The automatic crossfade often leaves a sample untouched at
            # each edge. Include it, as in the final saved performance.
            wet = self.voice[a - self.start : b - self.start].copy()
            wet[left - a : right - a] = sum(t[left - lo : right - lo] for t in tracks[1:])
            score = word_review.speaker(model, ref, wet)
            return score, score is not None and score >= floor

        return check

    def protect_words(self, reader, model=None, *, passes=None):
        """Check words and singer after smoothing, while models are loaded.

        Save only the decision in the dry preview. Reopening or switching a
        clip must never call the singer or the reader again.
        """
        cut = self.cut
        cut.pop("mix_guard", None)
        cut.pop("smooth_heard", None)
        cut.pop("smooth_fit", None)
        was_clear = (cut.get("recognized") or {}).get("mix")
        a, b = (round(t * RATE) for t in word_edits.audible_span(cut))
        if b - a > 8 * RATE:
            return
        check = self._tone_check(model, a, b)
        if reader is None and check is None:
            return
        lo, hi, _ = self.audio
        start = max(0, a - round(1.30 * RATE))
        stop = b + round(1.18 * RATE)
        reference = sf.read(
            self.paths[0], start=start, stop=stop, dtype="float32", always_2d=True
        )[0]
        left, right = max(start, lo), min(hi, start + len(reference))
        if right <= left:
            return
        used_vowels = False
        for attempt in (
            {},
            {"attack": True},
            {"amount": 0.62},
            {"amount": 0.62, "vowels": False},
        ):
            # Keep the gentler spectral mix if changing the resonances
            # also changed a recognizable vowel. Avoid a duplicate check.
            if "vowels" in attempt and not used_vowels:
                break
            trial = attempt
            score = None
            for center_mix in (1.0, 0.62, 0.36, 0.18, 0.08):
                if center_mix < 1:
                    trial = dict(attempt, center_mix=center_mix)
                adjusted, report = self.make("smooth", **trial)
                if not report or check is None:
                    break
                score, matched = check(adjusted[2])
                if matched:
                    break
            else:
                # A very short or delicate word may need the untouched take.
                # It already passed the same pre-mix check.
                cut["mix_guard"] = {"amount": 0.0}
                return
            if attempt == {"amount": 0.62}:
                used_vowels = report.get("vowels", False)
            if not report:
                if not attempt:
                    return
                continue
            if reader is None:
                cut["smooth_fit"] = score
                if trial:
                    cut["mix_guard"] = trial
                return
            mix = reference.copy()
            mix[left - start : right - start] = adjusted[2][0][left - lo : right - lo]
            # Match the audition WAV's PCM16 conversion.
            pcm = np.clip(np.floor(mix * 32768), -32768, 32767).astype("f") / 32768
            heard = (
                passes.mix_check(reader, pcm, cut["new"]) if passes is not None
                else word_review.found(reader.decode(pcm), cut["new"])
            )
            if heard or not was_clear:
                cut["smooth_heard"] = heard
                if score is not None:
                    cut["smooth_fit"] = score
                if trial:
                    cut["mix_guard"] = trial
                return
        cut["mix_guard"] = {"amount": 0.0}


def finish(cut, profile, report):
    """Identify checks that preceded the fader and keep the final flow visible."""
    cut["mix_balance"] = profile
    heard = cut.pop("smooth_heard", None)
    fit = cut.pop("smooth_fit", None)
    if not report:
        return
    cut["balance_fit"] = report
    cut["flow"] = report["flow"]
    for key in ("voice_fit", "recognized", "line_check", "direct_fit", "delivery"):
        if key in cut:
            cut["dry_" + key] = cut.pop(key)
    if profile == "smooth" and heard is not None:
        # Only the mix was tested. Don't claim a hit on either solo check.
        cut["recognized"] = {"mix": heard}
    if profile == "smooth" and fit is not None:
        cut["voice_fit"] = fit


def verify(paths, cut, audio, model, checker, *, passes=None):
    """Measure the final adjusted audio in saved renders."""
    a, b = (round(t * RATE) for t in word_edits.audible_span(cut))
    lo, hi, tracks = audio
    start = max(0, min(lo, a - round(1.30 * RATE)))
    stop = max(hi, b + round(1.18 * RATE))

    def read(path):
        return sf.read(path, start=start, stop=stop, dtype="float32", always_2d=True)[0]

    final = read(paths[0])
    voice = sum(read(p) for p in paths[1:])
    region = slice(lo - start, hi - start)
    final[region], voice[region] = tracks[0], sum(tracks[1:])
    if checker is not None:
        args = (voice, final, a - start, b - start, cut["new"])
        if passes is None:
            cut["recognized"] = checker.audit(*args)
        else:
            cut["recognized"], _ = passes.listen(checker, *args)
    if not cut.get("sung_span"):
        ref = read(paths[0].parent.parent / "vocals.flac")[a - start : b - start]
        wet = voice[a - start : b - start]
        cut["voice_fit"] = word_review.speaker(model, ref, wet)
        timing = word_prosody.measure(ref, wet)
        if timing:
            cut["delivery"] = timing
