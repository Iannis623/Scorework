"""Re-articulate a held scream or short call over the generated band.

The separated recording supplies timing and spectral measurements. The
carrier is the already generated stereo voice. A short new pronunciation
supplies the mouth shape, syllable transitions, attack and release. No
part of the isolated recording is spliced into the edit.
"""

import numpy as np
from scipy import ndimage, signal

import vocal_activity
from singing import FPS, HOP, RATE, VOWELS
from word_prosody import BODY
from word_voice import compress, envelope, noise_burst, reflections, rms, smoothstep, word_crop


def guide(singer, phrase, phones):
    """Rehearse the word at a stable speech pitch, even for an unpitched roar."""
    # Rehearsing a five-second note makes the singer invent vibrato or
    # lose the consonants. Fit the new vowels to the performance afterwards.
    syllables = max(1, sum(p in VOWELS for p in phones))
    lengths = np.array([n for _, n in phrase["units"]])
    frames = max(len(lengths), round(FPS * (.60 + .25 * (syllables - 1))))
    # Reserve one frame for each unit before distributing the rest.
    edges = np.rint(np.cumsum(np.r_[0, lengths]) * (frames - len(lengths)) / lengths.sum())
    units = [[w, 1 + int(d)] for (w, _), d in zip(phrase["units"], np.diff(edges))]
    clock = np.arange(0, frames / FPS + .02, .01)
    # C3 is a reference for the articulation only. The changing pitch,
    # texture and timing of the finished vowel come from the carrier.
    q = dict(phrase, units=units, times=clock.tolist(), pitches=[48] * len(clock),
             dynamics=np.ones_like(clock).tolist())
    return word_crop(singer.sing(q), frames * HOP, phones)


def _fit(wave, count, phones, grunt):
    """Preserve both ends. Stretch the nucleus, not a string of consonants."""
    dry = wave.mean(axis=1) if wave.ndim == 2 else wave
    if not len(dry) or not phones:
        raise ValueError("A vocal edit needs a word and a pronunciation.")
    level = envelope(dry, .0035 if grunt else .004)
    active = np.flatnonzero(level > .085 * level.max())
    if not len(active) or rms(dry) < 1e-6:
        raise ValueError("No sound in the pronunciation. Try another take.")
    voiced_stop = phones[0] in ("b", "g", "d")
    pre = round(RATE * ((.019 if grunt else .018) if voiced_stop else .009))
    dry = dry[max(0, active[0] - pre):active[-1] + round(.011 * RATE)].copy()
    span = min(round(len(dry) * .30), round(RATE * (.166 if grunt else .167)))
    multiple = sum(p in VOWELS for p in phones) > 1
    if count <= span * 2 + round(.065 * RATE) or (multiple and count <= len(dry)):
        dry = compress(dry, count)
    else:
        left, right = span, len(dry) - span
        if multiple:
            # Stretch a loud vowel near the end. Doubling a whole guide
            # could repeat a medial stop and sound like an additional word.
            env = envelope(dry, .029)
            last = np.flatnonzero(env > .55 * np.max(env))[-1]
            right = min(len(dry), max(left + 1, last))
            left = max(0, right - round(.135 * RATE))
        body = compress(dry[left:right], count - left - (len(dry) - right))
        dry = np.concatenate((dry[:left], body, dry[right:]))
    strength = rms(dry)
    if voiced_stop:
        # A trace of low voicing during closure distinguishes d/b/g from
        # their unvoiced counterparts when the following vowel is noisy.
        low = signal.sosfilt(signal.butter(4, 1100, fs=RATE, output="sos"), dry)
        voiced = np.flatnonzero(envelope(low, .005) > .40 * strength)
        if len(voiced):
            size = min(voiced[0] + round(.013 * RATE), count // 3)
            t = np.arange(size)
            gate = smoothstep(t, 0, size * .19) * smoothstep(t, size, size * .32)
            dry[:size] *= .8 if grunt else .86
            dry[:size] += (.36 if grunt else .48) * low[size:2 * size] * gate
    if phones[-1] in ("th", "f"):
        # Dental/labial frication is diffuse. Avoid a sharp sibilant peak.
        t = np.arange(count) / RATE
        span = min(t[-1] * .18, .103) if grunt else min(t[-1] * .19, .115)
        edge = t[-1] - span
        dry *= 1 - (.17 if grunt else .56) * smoothstep(t, edge - .3 * span, edge + .28 * span)
        intervals = edge + np.array([-.12, .23, .70, 1]) * span
        dry += strength * noise_burst(t, intervals, (1300, 7950), .10, 42)
    return dry


def _rough_fraction(stereo):
    """Measure how much of a generated vowel still has irregular excitation."""
    n = round(RATE / vocal_activity.RATE)
    count = len(stereo) // n
    if not count:
        return 0.
    frames = stereo[:count * n].reshape(count, n, -1)
    power = np.mean(frames ** 2, axis=(1, 2))
    active = frames[power > max(1e-10, .06 * power.max())]
    if not len(active):
        return 0.
    spectrum = np.fft.rfft(active * np.hanning(n)[None, :, None], axis=1)
    energy = np.sum(abs(spectrum) ** 2, axis=2)
    flags = vocal_activity.voice_colour(energy, np.fft.rfftfreq(n, 1 / RATE), n, RATE)
    return sum(bool(x & vocal_activity.ROUGH) for x in flags) / len(flags)


def _texture(src, reference, grunt):
    """Restore noise lost when the earlier singer turned a call into a note.

    Only the smoothed power and intensity are measured from the reference.
    All excitation, including the stereo phase, is synthesized locally.
    """
    threshold = .30 if grunt else .48
    available = _rough_fraction(src)
    if available >= threshold:
        return src
    rough = reference is not None and _rough_fraction(reference) >= threshold
    n = min(len(src), 2048)
    hop = n // 8
    options = dict(fs=RATE, nperseg=n, noverlap=n - hop)

    def colour(x, width, time):
        z = signal.stft(x.reshape(len(x), -1).T, **options)[2]
        power = np.mean(abs(z) ** 2, axis=0)
        return ndimage.gaussian_filter(power, (width * n / RATE, time * RATE / hop))

    if rough:
        shape = colour(reference, 26, .005)
    else:
        # A manual override on clean singing has no rough reference. Broaden
        # the generated harmonics and favour a low or open resonance.
        hz = np.fft.rfftfreq(n, 1 / RATE)
        tilt = [0, .05, .86, 1., .18, .07, .03] if grunt else [0, .04, .20, .58, 1., .65, .1]
        shape = colour(src, 160, .022)
        shape *= np.interp(hz, [0, 130, 350, 650, 1400, 2700, 6400], tilt)[:, None]
    shape /= np.maximum(shape.sum(axis=0), 1e-9)
    center, side = np.random.default_rng(59).standard_normal((2, len(src))).astype("f")
    noise = np.stack((center + .19 * side, center - .19 * side))
    z = signal.stft(noise, **options)[2]
    power = ndimage.gaussian_filter(np.mean(abs(z) ** 2, axis=0), (62 * n / RATE, .015 * RATE / hop))
    shaped = z * np.sqrt(shape / (power + 1e-7))
    fuzz = signal.istft(shaped, **options)[1].T[:len(src)]
    level = envelope(src, .017)
    fuzz *= (level / np.maximum(envelope(fuzz, .017), 1e-5))[:, None]
    if rough:
        pulses = envelope(reference, .0018) / (envelope(reference, .012) + 1e-6)
        fuzz *= np.clip(pulses, .4, 2.)[:, None] ** .6
    weight = (.93 if rough else .78) * smoothstep(available, threshold, .75 * threshold)
    return ((1 - weight) * src + weight * fuzz).astype("f")


def _vowels(stereo, dry, target, grunt):
    """Map broad resonances, leaving irregular cycles and stereo phase intact."""
    n = min(2048, len(dry))
    hop = n // 8
    options = dict(fs=RATE, nperseg=n, noverlap=n - hop)
    hz, clock, z = signal.stft(np.vstack((stereo.T, dry)).astype("f"), **options)

    def colour(q):
        power = np.mean(abs(q) ** 2, axis=0)
        smoothed = ndimage.gaussian_filter(power, (137 * n / RATE, .030 * RATE / hop))
        return 10 * np.log10(1e-8 + smoothed / np.maximum(smoothed.sum(axis=0), 1e-8))

    old, new = colour(z[:2]), colour(z[2:])
    # Open the first resonance a little. A short growl has less time to
    # establish the new vowel, so give the guide more influence on it.
    bins = np.interp(hz, [0, 770, 2000, RATE / 2], [0, 770 / 1.14, 2000, RATE / 2])
    grid = np.meshgrid(bins * n / RATE, np.arange(len(clock)), indexing="ij")
    new = ndimage.map_coordinates(new, grid, order=1, mode="nearest")
    amount = .63 if grunt else .46
    weight = np.interp(hz, [0, 110, 220, 440, 2800, 4700, 6700, 10500],
                       [.25, .4, .7, 1, 1, .95, .6, .35])
    db = (weight[:, None] * amount * np.clip(new - old, -20, 20)).astype("f")
    out = signal.istft(z[:2] * np.exp((np.log(10) / 20) * db), **options)[1].T[:len(dry)]
    front = signal.butter(2, [1560, 2510], fs=RATE, btype="bandpass", output="sos")
    if grunt:
        out += .35 * signal.sosfiltfilt(front, out, axis=0)
    else:
        out += .57 * signal.sosfilt(front, out, axis=0)
    out *= np.clip(target / (envelope(out, .014) + 1e-7), .12, 12)[:, None]
    return out


def _articulate(src, wave, phones, grunt):
    """Keep the noisy cycles on vowels and let the new consonants through."""
    dry = _fit(wave, len(src), phones, grunt)
    strength = rms(dry)
    t = np.arange(len(src)) / RATE
    dur = len(src) / RATE
    high = signal.sosfilt(signal.butter(4, 3250 if grunt else 2900, fs=RATE,
                                        btype="high", output="sos"), dry)
    energy = envelope(dry, .006)
    air = smoothstep(envelope(high, .006) / (.003 * strength + energy), .19, .64)
    level = rms(src)
    target = envelope(src, .014)
    carrier = _vowels(src, dry, target, grunt)
    # Put the new guide in front on plosives, fricatives and releases.
    # A held vowel is mostly irregular excitation, with no long clean note.
    if grunt:
        attack = smoothstep(t, min(dur * .18, .057), min(dur * .45, .155))
        end = smoothstep(t, dur - min(dur * .13, .104), dur - min(dur * .37, .455))
        opening = .055 + .945 * smoothstep(t, min(dur * .14, .043), min(dur * .33, .175))
        opening *= .6 + .4 * end
    else:
        attack = smoothstep(t, min(dur * .12, .036), min(dur * .38, .13))
        end = smoothstep(t, dur - min(dur * .07, .04), dur - min(dur * .24, .166))
        opening = .16 + .84 * smoothstep(t, min(dur * .08, .022), min(dur * .18, .067))
    lead = reflections(dry, .10) * (level / (strength + 1e-6))
    ride = (target + .15 * level) / (.15 * level + envelope(lead, .014))
    lead *= np.clip(ride, .4, 1.9)[:, None] ** .66
    voiced = (1 - air) * smoothstep(envelope(dry, .009) / strength, .07, .38)
    emphasis = 1 - voiced * attack * end
    presence = .27 + .65 * emphasis if grunt else .15 + .69 * emphasis
    presence += air * (1.2 - presence)
    body = 1 - (.46 if grunt else .35) * emphasis
    body += air * ((.16 if grunt else .21) - body)
    take = carrier * (body * opening)[:, None] + lead * presence[:, None]
    gain = (target + .055 * level) / (envelope(take, .014) + .055 * level)
    take *= np.clip(gain, .44, 2.4)[:, None] ** (.87 if grunt else .92)
    return take * (level / (1e-7 + rms(take)))


def _masked_opening(src, band):
    """How much clearer will a stop be a few milliseconds into a band break?"""
    if band is None or len(src) < .24 * RATE:
        return 0.
    consonants = signal.butter(3, [1150, 6000], fs=RATE, btype="bandpass", output="sos")

    def level(x):
        bright = signal.sosfilt(consonants, x[:round(.22 * RATE)], axis=0)
        power = .43 * envelope(x[:len(bright)], .015) + envelope(bright, .014)
        return 20 * np.log10(1e-4 + power)

    ratio = level(src) - level(band)
    first = ratio[:round(.05 * RATE)].mean()
    later = np.median(ratio[round(.115 * RATE):round(.17 * RATE)])
    return float(smoothstep(-first, 2, 12) * smoothstep(later - first, 3, 9))


def _project(take, band, src, grunt, masked):
    """Give obscured consonants room in the vocal EQ. Leave the band alone."""
    n = min(1792, len(take))
    options = dict(fs=RATE, nperseg=n, noverlap=n - n // 8)
    hz, t, z = signal.stft(np.vstack((take.T, band.T, src.T)).astype("f"), **options)

    def power(x):
        return ndimage.gaussian_filter(np.mean(abs(x) ** 2, axis=0), (5, 3.8))

    word, bed, prior = map(power, np.split(z, 3))
    relative = 10 * np.log10((word + 1e-10) / (bed + 1e-10))
    overlap = smoothstep(relative, -19, 0) * smoothstep(relative, 19, 3)
    loud = smoothstep(bed.sum(axis=0) / (prior.sum(axis=0) + 1e-8), .24, 2.4)
    dur = len(take) / RATE
    attack = smoothstep(t, min(.60 * dur, .25), min(.18 * dur, .08))
    release = smoothstep(t, dur - min(.33 * dur, .18), dur - min(.12 * dur, .063))
    detail = np.interp(hz, [0, 160, 450, 1250, 2200, 4000, 7400, 14000],
                       [0, .02, .15, .65, 1, 1, .48, 0])
    edges = attack + (.05 + .58 * release if grunt else .11 + .45 * release)
    db = (.3 + .7 * overlap * loud) * detail[:, None] * edges
    if masked:
        front = np.interp(hz, [0, 500, 1300, 6200, 14000], [.29, .34, .44, .28, 0])
        db += 1.3 * masked * attack * (.32 + .68 * loud) * front[:, None]
    db *= 2.4 + 2.0 * masked
    return signal.istft(z[:2] * np.exp((np.log(10) / 20) * db), **options)[1].T[:len(take)]


def _accent(take, reference, grunt):
    """Follow relative vowel energy without bringing in source audio or gain."""
    def shape(x):
        y = envelope(signal.sosfiltfilt(BODY, x, axis=0), .025 if grunt else .055)
        return y / max(y.mean(), 1e-7)

    correction = (shape(reference) + .15) / (shape(take) + .15)
    return take * np.clip(correction, .75, 1.34)[:, None] ** .74


def render(old, wave, phones, left, right, kind, *, reference=None, band=None):
    """Return a stereo vocal and an edit mask on exactly the original clock."""
    original = old[left:right]
    grunt = kind == "grunt"
    src = _texture(original, reference, grunt)
    masked = _masked_opening(src, band) if grunt else 0.
    # When a hit masks a voiced stop, lengthen the low closure before its
    # burst rather than moving the whole word or ducking the instruments.
    delay = 0
    if masked and phones and phones[0] in ("b", "g", "d") and sum(p in VOWELS for p in phones) == 1:
        delay = round(masked * min(.057 * RATE, .16 * len(src)))
    take = _articulate(src[delay:], wave, phones, grunt)
    if delay:
        size = delay + round(.007 * RATE)
        low = signal.sosfilt(signal.butter(3, 670, fs=RATE, output="sos"), src[:size], axis=0)
        lead = low + .07 * src[:size]
        ratio = envelope(src[:size], .013) / (1e-6 + envelope(lead, .013))
        lead *= .42 * np.minimum(4, ratio)[:, None]
        take = np.vstack((lead[:delay], take))
        take[:size] += (lead - take[:size]) * smoothstep(np.arange(size), size - 1, delay)[:, None]
    level = rms(original)
    if band is not None and rms(band) > 1e-6:
        take = _project(take, band, src, grunt, masked)
    if reference is not None and rms(reference) > 1e-6:
        take = _accent(take, reference, grunt)
    take *= level * (1 + .045 * masked) / max(1e-7, rms(take))
    mask = np.zeros(len(old), dtype="f")
    t = np.arange(len(src)) / RATE
    mask[left:right] = smoothstep(np.minimum(t, t[::-1]), 0, .006 if grunt else .007)
    voice = old.copy()
    voice[left:right] += (take - original) * mask[left:right, None]
    return voice, mask
