"""Transfer the expression of a reconstructed vocal to newly sung words.

Both inputs are synthesized audio. The first is the previous stereo performance.
The second is a dry mono guide for the new text. The guide provides consonants
and syllable shape. A vocal-tract filter transfers those vowels to the local
carrier, retaining detuning, harmony, roughness and stereo placement.
"""

import numpy as np
from scipy import ndimage, signal
from singing import RATE, VOWELS


def rms(x):
    return float(np.mean(x.astype("d") ** 2) ** 0.5) if x.size else 0.0


def envelope(x, blur=0.025):
    # Evaluate power at 1 ms, then interpolate for sample-accurate fades.
    n = len(x)
    u = x[:, None] if x.ndim == 1 else x
    power = np.mean(
        np.pad(u, ((0, -n % 44), (0, 0))).reshape(-1, 44 * u.shape[1]) ** 2, axis=1
    )
    smooth = ndimage.gaussian_filter1d(power, RATE * blur / 44)
    return np.sqrt(
        np.maximum(
            0, np.interp((np.arange(n) - 21.5) / 44, np.arange(len(power)), smooth)
        )
    )


def smoothstep(t, start, end):
    return 0.5 - 0.5 * np.cos(np.clip((t - start) / (end - start), 0, 1) * np.pi)


def reflections(mono, width):
    t = np.arange(len(mono)) / RATE
    out = np.column_stack([mono, mono])
    for c in range(2):
        for i, (lag, amount) in enumerate(
            (
                (0.021, 0.48),
                (0.037, -0.35),
                (0.057, 0.32),
                (0.086, -0.27),
                (0.144, 0.17),
                (0.211, 0.13),
            )
        ):
            delay = (
                lag
                + 0.0081 * c
                + 0.0015 * np.sin(t * (5.2 + 0.63 * i + 1.1 * c) + i * 2.7 + c * 1.6)
            )
            out[:, c] += width * amount * np.interp(t - delay, t, mono, left=0)
    return out


def carrier(src, dry, formant=0.78):
    # Remove the old vowel envelope. Avoid transferring individual harmonics
    # or unvoiced bursts to the pitched carrier.
    n = min(2048, len(src))
    hop = n // 8
    kw = dict(fs=RATE, nperseg=n, noverlap=n - hop)
    freq, clock, z = signal.stft(np.vstack((src.T, dry)).astype("f"), **kw)

    def spectrum(q):
        power = np.mean(abs(q) ** 2, axis=0)
        smooth = ndimage.gaussian_filter(power, (155 * n / RATE, 0.032 * RATE / hop))
        return 10 * np.log10(1.0e-10 + smooth)

    v = spectrum(z[2:]) - spectrum(z[:2])
    v -= np.mean(v[(freq >= 160) & (freq < 3800)], axis=0)
    weight = np.interp(
        freq,
        [0, 160, 265, 730, 2340, 4400, 6400, 10400],
        [0.18, 0.27, 0.54, 1, 1, 0.95, 0.66, 0.29],
    )
    change = weight[:, None] * formant * np.clip(v, -17.0, 17.0)
    wet = signal.istft(z[:2] * np.exp((np.log(10) / 20) * change), **kw)[1].T[
        : len(src)
    ]
    match = envelope(src, 0.045) / (envelope(wet, 0.045) + 1e-6)
    return wet * np.clip(match, 0.27, 2.4)[:, None]


def roughness(mid):
    # Dense unpitched voice or a screamed/saturated line has no distinct
    # low harmonics. Avoid mistaking high treble on an 's' for a growl.
    n = min(2560, len(mid))
    f, _, z = signal.stft(mid, RATE, nperseg=n, noverlap=n - n // 8)
    p = abs(z) ** 2
    level = p.sum(axis=0)
    active = level > level.max() * 0.11
    if not active.any():
        return 0.0
    q = p[(f > 100) & (f < 1200)][:, active] + 1e-10
    flat = np.median(np.exp(np.log(q).mean(0)) / q.mean(0))
    return float(smoothstep(flat, 0.115, 0.26))


def noise_burst(t, edges, frequencies, weight, seed):
    start, high, decay, end = edges
    now = smoothstep(t, start, high) * smoothstep(t, end, decay)
    spec = signal.butter(4, frequencies, btype="bandpass", fs=RATE, output="sos")
    noise = signal.sosfilt(spec, np.random.default_rng(seed).standard_normal(len(t)))
    return weight * now * noise / max(1e-6, rms(noise))


def articulate(
    source,
    guide,
    phones,
    body=1.1,
    presence=0.84,
    formant=0.79,
    boost=1.18,
    cohesion=0.5,
):
    src = source.astype("f")
    mid = src.mean(axis=1)
    strength = max(0.00001, rms(src))
    width = min(1.0, rms(src[:, 0] - mid) / max(0.0001, rms(mid)))
    mono = guide.astype("f")
    if len(guide) != len(src):
        mono = signal.resample(mono, len(src))
    if rms(mono) < 0.00001:
        raise ValueError("The singer did not produce an audible word.")
    mono = consonants(mono, phones)
    mono *= strength / rms(mono)
    rough = roughness(mid)
    length = len(src) / RATE
    t = np.arange(len(src)) / RATE
    sibilance = signal.sosfilt(
        signal.butter(4, 4500, fs=RATE, btype="highpass", output="sos"), mono
    )
    energy = envelope(mono, 0.016)
    hiss = envelope(sibilance, 0.012)
    noise = smoothstep(hiss / (energy + 0.001 * strength), 0.18, 0.56)
    tone = smoothstep(energy / strength, 0.12, 0.66) * (1 - noise)
    hold = smoothstep(t, 0.037, min(0.143, 0.24 * length)) * smoothstep(
        t, length - 0.030, length - min(0.137, 0.25 * length)
    )
    lead = mono.copy()
    gain = (0.21 * strength + envelope(src, 0.066)) / (
        0.21 * strength + envelope(mono, 0.066)
    )
    lead *= np.clip(gain, 0.60, 1.95) ** 0.5
    choir = carrier(src, mono, formant + 0.23 * rough)
    amount = hold * tone * body * (1 + rough * 0.52)
    amount += 0.11 * hold * (1 - tone)
    if rough:
        # Keep the singer's ragged rather than periodic excitation
        # on unpitched vocals, replace the vowel with the guide's envelope.
        distort = np.tanh(lead / strength * 1.52) * strength * 1.37
        lead = lead + (distort - lead) * rough
    accent = 1 - (hold * tone)
    if phones[-1] in ("th", "f", "s", "sh", "v", "z"):
        release = smoothstep(
            t, length - min(0.13, 0.25 * length), length - min(0.038, 0.066 * length)
        )
        amount *= 1 - 0.88 * release
    direct = lead * (presence * (1 - 0.47 * rough) + (1.22 * boost - presence) * accent)
    room = reflections(direct, width * 1.64)
    y = room + choir * amount[:, None]
    # Keep sustained harmonies and their width stable even when the guide
    # is quite narrow. Use the filtered side signal only on voiced sounds.
    side = choir - choir.mean(1)[:, None]
    y += side * (cohesion * 0.36 * width * hold * (0.42 + 0.58 * tone))[:, None]
    y *= strength / max(1e-6, rms(y))
    return y.astype("f")


def shorten(x, count, preferred):
    """Shorten a stable vowel with a pitch-synchronous overlap."""
    if count < 4:
        return x
    n = min(round(0.033 * RATE), len(x) // 8)
    pos = int(
        np.clip(round(len(x) * preferred) - count // 2, n, len(x) - 2 * n - count)
    )
    if n < 6 or pos + count + 2 * n > len(x):
        return x[: len(x) - count]
    lo = max(0, count - round(0.0074 * RATE))
    hi = min(len(x) - pos - n, count + round(0.0074 * RATE))
    frame = x[pos : pos + n]
    space = x[pos + lo : pos + hi + n]
    if len(space) < len(frame):
        return x[: len(x) - count]
    cc = signal.correlate(space, frame, mode="valid")
    ss = np.r_[0, np.cumsum(space.astype("d") ** 2)]
    cc /= np.sqrt(np.clip(ss[n:] - ss[:-n], 1e-8, None) * np.sum(frame**2) + 1e-10)
    step = lo + int(
        np.argmax(cc - 0.09 * ((np.arange(len(cc)) + lo - count) / 330) ** 2)
    )
    y = np.r_[x[:pos], x[pos + step :]]
    fade = smoothstep(np.arange(n), 0, n - 1)
    y[pos : pos + n] = x[pos : pos + n] * (1 - fade) + fade * y[pos : pos + n]
    return y


def compress(x, n):
    """Fit a short guide to a note. Both ears follow the same grain offsets."""
    size = len(x)
    n = int(n)
    if n == size:
        return x.copy()
    if size < 1024 or n < 1024:
        return signal.resample(x, n)
    step = min(round(0.017 * RATE), n // 5)
    width = min(step * 2, n // 2)
    if width > size:
        return signal.resample(x, n)
    jitter = min(step // 2, round(0.006 * RATE))
    y = np.zeros((n, *x.shape[1:]), dtype="f")
    mono = x.mean(axis=1) if x.ndim > 1 else x
    y[:width] = x[:width]
    prev = 0
    count = int(np.ceil((n - width) / step))
    for j in range(1, count + 1):
        off = round((n - width) * j / count)
        overlap = prev + width - off
        ref = y[off : off + overlap]
        target = round((size - width) * j / count)
        lo = max(0, target - jitter)
        hi = min(size - width, target + jitter)
        audio = mono[lo : hi + overlap]
        probe = ref.mean(axis=1) if x.ndim > 1 else ref
        corr = signal.correlate(audio, probe, mode="valid")
        power = np.r_[0, np.cumsum(audio.astype("d") ** 2)]
        norm = power[overlap:] - power[:-overlap] + np.dot(probe, probe)
        score = 2 * corr / np.maximum(1.0e-8, norm)
        choice = score - 0.106 * ((np.arange(lo, hi + 1) - target) / jitter) ** 2
        src = lo + int(np.argmax(choice))
        weight = smoothstep(np.arange(overlap), 0, overlap - 1)
        if x.ndim > 1:
            weight = weight[:, None]
        y[off : off + overlap] += (x[src : src + overlap] - ref) * weight
        y[off + overlap : off + width] = x[src + overlap : src + width]
        prev = off
    return y


def final_stop(wave, end, count, phones):
    """Keep a stop burst that landed just after the dry note's end.

    Measure only the generated guide. The splice in the song stays fixed.
    Shorten the vowel only when the release has audible high frequencies.
    """
    if not phones or phones[-1] not in ("p", "t", "k", "b", "d", "g", "ch", "jh"):
        return 0
    limit = min(round(.093 * RATE), round(.135 * count))
    tail = wave[end:end + limit]
    if len(tail) < 100:
        return 0
    # Use a little pre-roll to avoid treating the filter transient as a stop.
    pre = wave[max(0, end - 1024):end + len(tail)]
    high = signal.sosfilt(signal.butter(2, 2200, fs=RATE, btype="high", output="sos"), pre)
    active = np.flatnonzero(envelope(high[-len(tail):], .004) > max(1e-5, .041 * rms(wave)))
    if not len(active):
        return 0
    return min(len(tail), int(active[-1]) + round(.017 * RATE))


def fit_fast_word(wave, length, count, phones=None):
    """Preserve the plosive before beat one and the vowel after the last stop."""
    padding = 15 * 512
    pre = min(round(0.087 * RATE), round(0.152 * length))
    lead = max(0, padding - pre)
    release = final_stop(wave, padding + length, length, phones)
    dry = wave[lead : padding + length + max(460, release)]
    if len(dry) < count or rms(dry) < 1.0e-6:
        raise ValueError("The short word was silent. Try a wider cut.")
    return compress(dry, count)


def delayed_release(wave, count, phones, padding=15 * 512):
    """Detect a final consonant sung into the dry guide's post-roll."""
    if (
        not phones
        or phones[-1] not in {"th", "dh", "f", "s", "sh", "v", "z", "zh", "ch", "jh"}
        or sum(ph in VOWELS for ph in phones) != 1
        or not 0.32 * RATE <= count <= 2.4 * RATE
    ):
        return False
    end = padding + count
    tail = wave[
        end + min(round(0.12 * count), round(0.091 * RATE)) : end + round(0.205 * RATE)
    ]
    return bool(len(tail) and rms(tail) > max(1.0e-5, 0.04 * rms(wave)))


def release_crop(wave, count, padding=15 * 512):
    """Keep the entire stop and release by shortening a sustained vowel.

    Only the dry synthesized guide is extended. Do not read into the next
    word of the performance or enlarge the region replaced in the mix.
    """
    level = rms(wave)
    if not len(wave) or level < 1e-6:
        return np.zeros(count, dtype="f")
    active = np.flatnonzero(envelope(wave, 0.009) > 0.06 * level)
    if not len(active):
        return np.zeros(count, dtype="f")
    start = max(
        0,
        padding - round(0.125 * RATE),
        min(padding - round(0.028 * RATE), int(active[0]) - 375),
    )
    end = padding + count
    stop = min(
        len(wave), end + round(0.205 * RATE), max(end + 1000, int(active[-1]) + 260)
    )
    sample = wave[start:stop]
    fitted = shorten(sample, len(sample) - count, 0.43)
    return np.pad(fitted[:count], (0, max(0, count - len(fitted))))


def word_crop(wave, count, phones, padding=15 * 512, attack=1.0):
    # In a dry solo consonants can precede the nominal note by 40-100 ms.
    stop = phones[0] in ("p", "t", "k", "b", "d", "g")
    sibilant = phones[-1] in ("th", "f", "s", "sh", "v", "z")
    prerelease = min(
        int(0.134 * count), round(RATE * (0.088 if stop else 0.061) * attack)
    )
    sustain = (min(int(0.12 * count), round(0.091 * RATE)) if sibilant
               else final_stop(wave, padding + count, count, phones))
    pre = min(prerelease, padding)
    length = count + pre + sustain
    x = wave[padding - pre : padding - pre + length].copy()
    x = np.pad(x, (0, max(0, length - len(x))))
    vowels = sum(v in VOWELS for v in phones)
    if vowels > 1:
        x = shorten(x, int(pre * 0.43), 0.32)
        x = shorten(x, len(x) - count, 0.78)
    else:
        x = shorten(x, len(x) - count, 0.53)
    return np.pad(x[:count], (0, max(0, count - len(x))))


def consonants(guide, phones):
    t = np.arange(len(guide)) / RATE
    last = len(guide) / RATE
    v = guide.copy()
    strength = rms(v)
    # Detect the dry take's own vowel entrance.
    voiced = envelope(v, 0.009)
    hit = np.flatnonzero(voiced > 0.58 * strength)
    onset = min(0.17, hit[0] / RATE) if len(hit) else 0.045
    start = max(0.0, onset - 0.029)
    if phones[0] in ("p", "t", "k", "b", "d", "g"):
        lead = phones[0]
        plosive = 0.46 if lead in ("p", "t", "k") else 0.24
        edge = start + np.array([0.000, 0.0045, 0.009, 0.027])
        pop = (230, 1550) if lead in ("p", "b") else (1300, 5200)
        v += strength * noise_burst(t, edge, pop, plosive, 17)
        if lead in ("p", "t", "k"):
            air = start + np.array([0.006, 0.013, 0.028, 0.052])
            v += strength * noise_burst(t, air, (1250, 6050), 0.202, 33)
    if phones[-1] in ("th", "f", "s", "sh", "v", "z"):
        span = min(0.136, 0.22 * last)
        off = last - span
        voiced_end = phones[-1] in ("v", "z")
        v *= 1 - (0.24 if voiced_end else 0.60) * smoothstep(t, off, off + 0.53 * span)
        freq = (2650, 11100) if phones[-1] in ("th", "f", "v") else (4400, 12600)
        air = off + np.array([0.0, 0.20, 0.69, 1.0]) * span
        v += strength * noise_burst(
            t, air, freq, 0.235 if not voiced_end else 0.084, 34
        )
    # Affricates and stop + fricative clusters. Place the closure before
    # a real peak of frication rather than at a fixed syllable boundary.
    for i, (p, q) in enumerate(zip(phones, phones[1:])):
        if p not in ("k", "t", "d") or q not in ("s", "z", "sh", "zh", "th"):
            continue
        treble = signal.sosfilt(
            signal.butter(5, 5200, fs=RATE, btype="highpass", output="sos"), v
        )
        energy = envelope(treble, 0.014)
        spot = t[np.argmax(energy * (t > 0.20 * last) * (t < 0.84 * last))]
        if spot <= 0:
            continue
        span = min(0.091, 0.133 * last)
        air = spot + np.array([-0.62, -0.43, 0.34, 0.82]) * span
        v *= 1 - 0.62 * smoothstep(
            t, spot - span * 1.12, spot - 0.77 * span
        ) * smoothstep(t, spot - 0.43 * span, spot - 0.58 * span)
        v += strength * noise_burst(t, air, (5000, 12600), 0.246, 19)
    return v


def room_tail(x):
    room = np.zeros_like(x)
    taps = (
        (0.048, 0.23),
        (0.071, -0.18),
        (0.099, 0.15),
        (0.121, 0.13),
        (0.153, -0.18),
        (0.177, 0.19),
        (0.201, 0.165),
        (0.263, 0.145),
        (0.324, -0.11),
    )
    for ch in range(2):
        for j, (d, g) in enumerate(taps):
            delay = round((d + 0.0097 * ch) * RATE)
            room[delay:, ch] += x[:-delay, (ch + j) % 2] * g
    return room


def splice(old, guide, phones, a, b, extra=0, early=0.35, **options):
    """Replace the stereo word, with early reflections and an optional tail.

    Return the new vocal sum and the crossfade envelope. The caller uses the
    envelope to retain exactly the same lead/backing split outside the cut.
    """
    s = old[a:b]
    dry = articulate(s, guide, phones, **options)
    n = len(dry)
    t = np.arange(len(old)) / RATE
    start = a / RATE
    end = b / RATE
    onset = min(0.028, n / RATE * 0.115)
    left = smoothstep(t, start, start + onset)
    tail = max(0, min(extra / RATE, (len(old) - b) / RATE, 0.34))
    if tail >= 0.11:
        mask = left * smoothstep(t, end + tail, end + tail * 0.53)
        # All three guide types return to the existing track on the last
        # sample of the release. A retake must not extend the saved interval.
        mask[b + round(tail * RATE) - 1 :] = 0
    else:
        mask = left * smoothstep(t, end, end - onset)
    # Keep the room heard on the preceding vowel behind the new attack.
    sound = np.zeros_like(old)
    sound[a:b] = dry
    pre = old * (1 - smoothstep(t, start - 0.017, start))[:, None]
    ambience = room_tail(pre) * smoothstep(t, start + 0.185, start + 0.055)[:, None]
    mid = s.mean(1)
    width = min(1.0, rms(s[:, 0] - mid) / max(0.0001, rms(mid)))
    amount = 0.55 + 0.6 * width
    sound += ambience * amount * early
    if tail >= 0.11:
        release = end - min(0.043, n / RATE * 0.08)
        active = smoothstep(t, start + 0.022, start + 0.090) * smoothstep(
            t, release, release - 0.025
        )
        echo = room_tail(sound * active[:, None])
        tap = smoothstep(t, release - 0.080, release - 0.007)
        sound += (amount * echo - sound) * tap[:, None]
    return (old + (sound - old) * mask[:, None]).astype("f"), mask.astype("f")
