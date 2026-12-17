"""Reinforce the harmony of an octave duet where the new singer drifts.

Use the already generated backing voices as a pitched carrier. Only the
pitch tracker and measurements use the isolated recording. Sibilance and
breaths should come from the new words. Recheck the finished pronunciation.
"""

import numpy as np
from scipy import ndimage, signal
import soundfile as sf
import word_context
import word_edits
import word_flow
import word_melody
import word_prosody
import word_review
import word_tone
from word_voice import RATE, envelope, rms, smoothstep


def carrier(old, word):
    """Impose the new vowel envelope on existing, stereo harmonic partials."""
    n = min(round(0.061 * RATE), len(word))
    hop = n // 10
    settings = dict(fs=RATE, nperseg=n, noverlap=n - hop, nfft=4096)
    f, t, x = signal.stft(np.vstack((old.T, word.T)), **settings)
    prior, guide = x[:2], x[2:]

    def power(z):
        return np.mean(abs(z) ** 2, axis=0)

    def level(p):
        return np.sqrt(np.maximum(1e-12, p.sum(0)))

    def voiced(p):
        scale = level(p)
        weight = smoothstep(scale / max(1e-6, rms(scale)), 0.22, 0.67)
        tone = p[(f > 120) & (f < 3350)].sum(0)
        breath = p[f > 4430].sum(0)
        air = smoothstep(np.sqrt(breath / (tone + breath + 1e-10)), 0.13, 0.37)
        return weight, air

    def shape(p):
        normal = p / (1e-9 + p.sum(0, keepdims=True))
        return ndimage.gaussian_filter(
            normal, (150 * 4096 / RATE, 31 * RATE / hop / 1000)
        )

    a, b = power(prior), power(guide)
    ratio = (shape(b) + 1.6e-6) / (shape(a) + 1.6e-6)
    # Follow the vowels more than the fundamental or the noisy top octave.
    tilt = (
        np.interp(
            f,
            [0, 100, 245, 600, 1000, 1800, 4100, 6100, 10000],
            [0.38, 0.50, 0.70, 0.99, 1.0, 1.0, 1.0, 0.75, 0.4],
        )
        * 0.83
    )
    db = np.clip(10 * np.log10(ratio), -25, 25)
    partials = prior * 10 ** (tilt[None, :, None] * db / 20)
    partials *= np.minimum(4, level(b) / np.maximum(1.0e-6, level(power(partials))))[
        None, None
    ]
    original, breath = voiced(a)
    sung, air = voiced(b)
    active = original * sung * (1 - 0.82 * air) * (1 - 0.86 * breath)
    intro = min(0.056, t[-1] * 0.135)
    outro = min(0.046, t[-1] * 0.12)
    gate = smoothstep(t, 0.018, intro + 0.018) * smoothstep(
        t, t[-1] - 0.014, t[-1] - outro - 0.014
    )
    color = np.interp(
        f,
        [0, 180, 360, 760, 1260, 1880, 2640, 3600, 5500, 8900],
        [0.57, 0.82, 1.0, 1.0, 0.94, 0.83, 0.72, 0.56, 0.27, 0.12],
    )
    blend = 0.90 * (active * gate)[None, :] * color[:, None]
    result = partials * blend + guide * (1.0 - blend)
    result *= np.clip(level(b) / np.maximum(1e-8, level(power(result))), 0.8, 1.5)
    y = signal.istft(result, **settings)[1].T[: len(word)]
    t = np.arange(len(y)) / RATE
    cross = smoothstep(np.minimum(t, t[-1] - t), 0, min(0.027, t[-1] * 0.14))
    return (word + (y - word) * cross[:, None]).astype("f")


def strength(target, current, n):
    """Treat sustained pitch errors only. Ignore unreliable pitch frames."""
    delta = np.abs(word_prosody.pitch_delta(current, target))
    if np.count_nonzero(delta > 0.85) < 5:
        return None
    active = smoothstep(np.nan_to_num(delta, nan=0.0), 0.51, 1.43)
    mask = ndimage.gaussian_filter1d(ndimage.minimum_filter1d(active, 3), 1.45)
    if mask.max() < 0.25:
        return None
    return (
        np.interp(
            np.arange(n), np.linspace(0, n, len(mask), endpoint=False), mask
        ).astype("f")
        * 0.88
    )


def reinforce(old, word, weights, borrowed=False):
    guided = carrier(old, word)
    delta = guided - word
    if borrowed:
        # A guide from another chorus may pronounce the same word a little
        # earlier or later. Keep its upper vowels and consonants together.
        sos = signal.butter(4, 755, btype="lowpass", fs=RATE, output="sos")
        delta = signal.sosfiltfilt(sos, delta, axis=0).astype(word.dtype)
    trial = word + weights[:, None] * delta
    adjust = np.clip(
        (envelope(word, 0.017) + 0.001) / (envelope(trial, 0.017) + 0.001), 0.74, 1.44
    )
    return trial * (1 + 0.78 * weights[:, None] * (adjust[:, None] - 1))


def improves(patch, after):
    previous = patch["melody_check"]
    new = after.get("melody_check")
    return bool(
        new
        and new["within"] >= previous["within"] + 3
        and new["excess"] <= previous["excess"] - 0.07
        and after.get("delivery")
        and after["delivery"]["timing_ms"] <= patch["delivery"]["timing_ms"] + 2.5
        and word_prosody.keep(patch, after)
    )


def octave_vowels(target, observed, word, steady):
    """Find a sung vowel one octave below the dominant isolated voice."""
    if len(target) != len(observed) or len(word) < 0.37 * RATE:
        return None
    match = np.abs(target - observed - 12) < 1.09
    if match.sum() < max(8, 0.10 * len(target)):
        return None
    if steady:
        keep = ndimage.minimum_filter1d(match, 4)
    else:
        keep = ndimage.uniform_filter1d(match.astype("f"), 15) > 0.45
    if not keep.any():
        return None
    body = ndimage.gaussian_filter1d(
        ndimage.maximum_filter1d(keep.astype("f"), 9 if steady else 3), 3.0
    )
    weight = np.interp(
        np.arange(len(word)), np.linspace(0, len(word), len(body), endpoint=False), body
    )
    # Keep the new attack and sibilants together. Both channels receive
    # the same filter. Never mix the singer's old words back into the cut.
    air = smoothstep(word_prosody.brightness(word), 0.15, 0.42)
    return weight * (1 - 0.92 * air)


def raise_harmony(word, melody, weights):
    """Bring out even harmonics already present in the new singing.

    The even partials of a low voice form a harmonic series exactly one
    octave up. Keep their original phase, vibrato and articulation.
    """
    valid = np.isfinite(melody)
    if valid.sum() < 8:
        return word
    n = 2 * round(0.033 * RATE)
    settings = dict(fs=RATE, nperseg=n, noverlap=n - 220, nfft=4096)
    f, t, z = signal.stft(word.T, **settings)
    hz = np.interp(
        t, np.flatnonzero(valid) * 0.01, 440 * 2 ** ((melody[valid] - 69) / 12)
    )
    order = np.rint(f[:, None] / hz)
    distance = np.abs(f[:, None] - order * hz)
    width = np.maximum(18, 0.018 * f[:, None])
    strength = np.exp(-0.5 * (distance / width) ** 2)
    strength *= np.clip((1.0 - f[:, None] / 6000) * 1.3, 0, 1)
    even = np.where(order % 2 == 0, 1, -1)
    change = signal.istft(z * even * strength, **settings)[1][:, : len(word)].T
    result = word + change * weights[:, None]
    ratio = (envelope(word, 0.016) + 0.0001) / (envelope(result, 0.016) + 0.0001)
    return (result * np.clip(ratio, 0.32, 2.4)[:, None]).astype("f")


def closer_octave(previous, new):
    old = previous["melody_check"]
    result = new.get("melody_check")
    return bool(
        result
        and result.get("register_within", 0)
        >= old["register_within"] + max(4, 0.1 * old["frames"])
        and result["within"] >= old["within"] - 1
        and result["median"] <= max(0.4, old["median"] + 0.05)
        and result["excess"] <= old["excess"] + 0.085
        and new.get("delivery")
        and new["delivery"]["timing_ms"] <= previous["delivery"]["timing_ms"] + 3.5
        and word_prosody.keep(previous, new)
    )


def refine(
    paths, source, patch, audio, gain, net, reader, passes, tracker, melody, limit
):
    prior = patch.get("melody_check") or {}
    if (
        patch.get("guide_used") != "octaves"
        or not prior.get("octaves")
        or not patch.get("delivery")
        or not reader
        or not melody
        or patch.get("pitch_steps")
        or any(word_edits.rhythm(patch))
        or word_edits.voicing(patch) != "auto"
        or not all(patch.get("recognized", {}).get(key) for key in ("mix", "vocal"))
    ):
        return audio
    args = gain, net, reader, passes, tracker, melody, limit
    if prior["excess"] >= 0.24:
        audio = _fit(paths, source, patch, audio, *args)
    prior = patch["melody_check"]
    if prior.get("register_within", prior["within"]) + 7 < prior["within"]:
        for manner in ("held", "variable"):
            result = _fit(paths, source, patch, audio, *args, octave=manner)
            if result is not audio:
                return result
    return audio


def _fit(
    paths,
    source,
    patch,
    audio,
    gain,
    net,
    reader,
    passes,
    tracker,
    melody,
    limit,
    *,
    octave=None,
):
    prior = patch["melody_check"]
    a, b = [round(t * RATE) for t in word_edits.audible_span(patch)]
    lo, hi, tracks = audio
    if not (a <= lo <= a + 1 and b <= hi + 1 and 0.37 * RATE <= b - a <= 2.65 * RATE):
        return audio
    start = max(0, a - round(1.38 * RATE))
    end = min(sf.info(source).frames, b + round(1.24 * RATE))
    if hi > end:
        return audio
    block = slice(lo - start, hi - start)
    region = slice(a - start, b - start)
    left, right = region.start, region.stop

    def read(file):
        return sf.read(file, start=start, stop=end, dtype="float32", always_2d=True)[0]

    original = read(source)
    base = read(paths[0])
    voice = sum(read(p) for p in paths[1:])
    old = voice[region].copy()
    voice[block] = sum(tracks[1:])
    mix = base.copy()
    mix[block] = tracks[0]
    ref = original[region]
    word = voice[region].copy()
    band = mix[region] - gain * word

    def pitch(z):
        mid = z.mean(1)
        return word_melody.dominant(mid, word_context._notes(tracker, mid))

    target, observed = pitch(ref), pitch(word)
    weights = (
        octave_vowels(target, observed, word, octave == "held")
        if octave
        else strength(target, observed, len(word))
    )
    if weights is None:
        return audio
    edge = np.arange(len(word))
    mask = smoothstep(np.minimum(edge, edge[::-1]), 0, 0.022 * RATE).astype("f")

    def guarded(raw, adjusted):
        wet = raw + ((adjusted - raw) * mask[:, None]).astype("f")
        return limit(band, wet, raw, gain, mask)

    borrowed = any(
        patch.get(k) is not None for k in ("repeat_guide", "lower_reference_time")
    )
    if octave:
        fresh = guarded(word, raise_harmony(word, observed, weights))
    else:
        fresh = guarded(word, reinforce(old, word, weights, borrowed))
    voice[region] = fresh
    adjustment = {}
    if net is not None and patch.get("voice_fit") is not None:
        score = word_review.speaker(net, ref, fresh)
        threshold = (
            max(0.9, patch["voice_fit"] - 0.009) if borrowed or octave else 0.923
        )
        if score is not None and score < threshold:
            settings = dict(steps=15, limit=3.65, aim=0.932)

            def correct():
                return word_tone.match(net, original, voice, left, right, **settings)

            if passes:
                (matched, adjustment), _ = passes.equalize(
                    original, voice, left, right, settings, correct
                )
            else:
                matched, adjustment = correct()
            fresh = guarded(fresh, matched)
    if octave:
        # A partial level correction avoids flattening the accent.
        adjusted = word_flow.ride(old, fresh, mask, band / gain)
        fresh = guarded(fresh, fresh + 0.32 * (adjusted - fresh))
    # Keep both vocal faders usable and leave the residual band untouched.
    parts = [x.copy() for x in tracks]
    active = slice(0, min(hi, b) - lo)
    delta = (fresh - word)[lo - a : min(hi, b) - a]
    parts[0][active] += gain * delta
    if len(parts) == 3:
        center = delta.mean(1)[:, None]
        extra = 0.26 * center + 0.55 * (delta - center)
        parts[2][active] += extra
        parts[1][active] += delta - extra
    else:
        parts[1][active] += delta
    if any(not np.isfinite(x).all() or np.max(abs(x)) >= 1 for x in parts):
        return audio
    voice[block] = sum(parts[1:])
    mix[block] = parts[0]
    result = voice[region]
    revised = dict(
        patch,
        melody_check=melody(result),
        delivery=word_prosody.measure(ref, result),
        flow=word_review.error_db(base, mix, block.start, block.stop),
    )
    if patch.get("voice_fit") is not None:
        revised["voice_fit"] = word_review.speaker(net, ref, result)
    accept = closer_octave if octave else improves
    if not accept(patch, revised):
        return audio
    if passes:
        revised["recognized"], revised["reused_words"] = passes.listen(
            reader, voice, mix, left, right, patch["new"]
        )
    else:
        revised["recognized"] = reader.audit(voice, mix, left, right, patch["new"])
    if not accept(patch, revised):
        return audio
    if octave:
        revised["upper_fit"] = dict(before=prior, tone=adjustment, shape=octave)
    else:
        revised["harmony_fit"] = dict(before=prior, tone=adjustment, bass_only=borrowed)
    patch.update(revised)
    return lo, hi, parts
