"""Carry a singer's timing through a lyric replacement.

The reference supplies relative energy and pitch observations. All samples
that are moved, layered or accented here come from the newly sung word.
"""

from scipy import signal, ndimage
import numpy as np

from word_voice import RATE, envelope, rms, smoothstep

HOP = 220
BODY = signal.butter(4, (110, 3900), btype="bandpass", fs=RATE, output="sos")
BRIGHT = signal.butter(4, 3950, btype="high", fs=RATE, output="sos")
TRIM = signal.butter(4, 3650, btype="high", fs=RATE, output="sos")


def body(x):
    """Stereo vowel energy at approximately 5 ms intervals."""
    filtered = signal.sosfiltfilt(BODY, x, axis=0)
    return envelope(filtered, 0.023)[::HOP]


def beats(level):
    """Times of nine equally spaced fractions of the sung energy, in ms."""
    power = np.cumsum(np.maximum(0, level) ** 1.4)
    return np.interp(
        np.arange(0.1, 0.99, 0.1),
        power / max(1e-12, power[-1]),
        np.arange(len(level)) * 1000 * HOP / RATE,
    )


def difference(a, b):
    err = beats(b) - beats(a)
    return dict(
        timing_ms=round(float(abs(err).mean()), 2),
        opening_ms=round(float(err[0]), 2),
        center_ms=round(float(err[4]), 2),
        release_ms=round(float(err[-1]), 2),
    )


def measure(ref, word):
    if (
        not 0.12 * RATE <= len(ref) == len(word) <= 12 * RATE
        or min(rms(ref), rms(word)) < 1e-5
    ):
        return None
    return difference(body(ref), body(word))


def brightness(x):
    return envelope(signal.sosfiltfilt(BRIGHT, x, axis=0), 0.011) / np.maximum(
        0.002, envelope(x, 0.016)
    )


def accent(ref, word, *, depth=0.97, limit=3.6, protection=0.44):
    """Gently redistribute vocal energy towards the original syllable accents.

    The linked stereo gain is neutral at both boundaries. Only use relative
    levels, so a separated voice's recording gain cannot enter the new mix.
    Never lift silence or force a vowel into a stop or fricative.
    """
    if (
        not 0.14 * RATE <= len(ref) == len(word) <= 7.5 * RATE
        or min(rms(ref), rms(word)) < 1e-5
    ):
        return word, None
    a, b = body(ref), body(word)
    if min(a.max(), b.max()) < 0.0002:
        return word, None
    prior = difference(a, b)
    if prior["timing_ms"] < 6.0:
        return word, None
    a = a / max(1e-7, rms(a))
    b = b / max(1e-7, rms(b))
    # Reference articulation is allowed to be completely different.
    # Follow larger accents, with less pressure on new consonant sounds.
    rel = 20 * np.log10((a + 0.13) / (b + 0.13))
    edge = smoothstep(brightness(word)[::HOP], 0.10, 0.36)
    weight = (1 - protection * edge) * smoothstep(b, 0.035, 0.23)
    timing = np.arange(len(word)) / RATE
    window = smoothstep(
        np.minimum(timing, timing[-1] - timing), 0, min(0.044, timing[-1] * 0.13)
    )

    def gain(x):
        limited = ndimage.gaussian_filter1d(np.clip(x, -limit, limit) * weight, 2.7)
        return 10 ** (
            np.interp(np.arange(len(word)) / HOP, np.arange(len(limited)), limited)
            * window
            / 20
        )

    g = gain(rel * depth)
    # Approximately equal loudness, without changing gain outside the word.
    adjust = 20 * np.log10(rms(word) / max(1e-6, rms(word * g[:, None])))
    g = gain(rel * depth + np.clip(adjust, -1.2, 1.2))
    trial = (word * g[:, None]).astype(word.dtype)
    current = difference(a, body(trial))
    if (
        current["timing_ms"] > prior["timing_ms"] - 0.8
        or max(
            abs(current[k]) - abs(prior[k])
            for k in ("opening_ms", "center_ms", "release_ms")
        )
        > 12
    ):
        return word, None
    return trial, dict(
        before_ms=prior["timing_ms"],
        after_ms=current["timing_ms"],
        range_db=[
            round(float(t), 2) for t in (20 * np.log10(g.min()), 20 * np.log10(g.max()))
        ],
    )


def consider(
    ref, word, mix, before, gain, *, depth=0.97, protection=0.44, limiter=None
):
    """Keep energy improvements only when the instrumental bed stays steady."""
    import word_review

    change, info = accent(ref, word, depth=depth, protection=protection)
    if not info:
        return word, None
    levels = word_review.error_db(before, mix, 0, len(mix))
    if not levels:
        return word, None
    active = smoothstep(
        np.minimum(np.arange(len(word)), np.arange(len(word))[::-1]), 0, 0.024 * RATE
    )
    for strength in (1.0, 0.6, 0.33):
        x = change if strength == 1.0 else word + strength * (change - word)
        if limiter is not None:
            x = limiter(mix - gain * word, x, word, gain, active)
        after = mix + gain * (x - word)
        if abs(x).max() >= 0.975 or abs(after).max() > max(
            0.91, abs(mix).max() + 0.00001
        ):
            continue
        metric = word_review.error_db(before, after, 0, len(mix))
        if (
            metric["mean_absolute_db"] <= levels["mean_absolute_db"] + 0.065
            and metric["low_db"] >= min(-0.62, levels["low_db"] - 0.26)
            and metric["high_db"] <= max(0.62, levels["high_db"] + 0.26)
        ):
            updated = measure(ref, x)
            if updated and updated["timing_ms"] < info["before_ms"] - 0.65:
                info.update(strength=strength, after_ms=updated["timing_ms"])
                return x, info
    return word, None


def keep(prior, revised):
    """Protect intelligibility, pitch and vocal color before accepting a fit."""
    for mode, ok in prior.get("recognized", {}).items():
        if ok and not revised.get("recognized", {}).get(mode):
            return False
    for key in ("voice_fit", "direct_fit"):
        if prior.get(key) is not None:
            threshold = max(min(0.90, prior[key]), prior[key] - 0.012)
            if revised.get(key) is None or revised[key] < threshold:
                return False
    old = prior.get("melody_check")
    if old:
        new = revised.get("melody_check")
        if (
            not new
            or new["frames"] < 0.87 * old["frames"]
            or new["excess"] > old["excess"] + 0.14
        ):
            return False
        if new["within"] + 2 < 0.94 * old["within"]:
            return False
    old = prior.get("flow")
    if old:
        new = revised.get("flow")
        if (
            not new
            or new["mean_absolute_db"] > old["mean_absolute_db"] + 0.065
            or new["low_db"] < min(-0.7, old["low_db"] - 0.3)
        ):
            return False
    return True


def syllable_gap(sung, reference, melody, profile):
    """Locate a clear closure between two vowels and compare it to the beat.

    Only infer a beat when both words have two syllables and a clear energy
    change or pitch step is present. A continuous melisma is left alone.
    """
    old, new = profile.get("original"), profile.get("replacement")
    if (
        not old
        or not new
        or old["syllables"] != 2
        or new["syllables"] != 2
        or old["accent"] != new["accent"]
        or old.get("approximate")
        or len(sung) != len(reference)
        or not 0.50 * RATE <= len(sung) <= 2.5 * RATE
    ):
        return None
    h = body(sung)
    if h.max() <= 1.0e-4:
        return None
    h /= h.max()
    t = np.arange(len(h)) * HOP / RATE
    duration = len(sung) / RATE
    dips = signal.find_peaks(-h, prominence=0.24)[0]
    dips = dips[
        (h[dips] < 0.50) & (t[dips] > 0.19 * duration) & (t[dips] < 0.80 * duration)
    ]
    if len(dips) != 1:
        return None
    actual = float(t[dips[0]])
    grid = np.arange(0.23 * duration, 0.78 * duration, 0.005)
    prediction = 0.55 if old["accent"] == 1 else 0.445
    window = (grid / duration - prediction) / 0.165
    prior = np.exp(-0.5 * window**2)
    master = body(reference)
    if master.max() <= 1.0e-4:
        return None
    master /= master.max()

    def at(v):
        return np.interp(v, t, master)

    width = min(0.108, duration * 0.118)
    gap = np.minimum(at(grid - width), at(grid + width)) - at(grid)
    gap = np.clip(gap * 2.7, 0, 1)
    jump = np.zeros_like(grid)
    if melody is not None and len(melody) > 10 and np.isfinite(melody).all():
        pitch = np.asarray(melody)

        def pitch_at(direction):
            return np.median(
                [
                    np.interp(
                        grid + direction * offset,
                        np.linspace(0, duration, len(pitch)),
                        pitch,
                    )
                    for offset in (0.4 * width, 0.8 * width, width, 1.3 * width)
                ],
                axis=0,
            )

        diff = abs(pitch_at(1) - pitch_at(-1))
        jump = np.clip((diff - 0.45) / 2.75, 0, 1)
    score = prior * (gap + 0.88 * jump)
    peak = int(score.argmax())
    if score[peak] < 0.36:
        return None
    # The consonant usually leads the second sung note slightly.
    expected = grid[peak] - min(0.032, duration * 0.04) * jump[peak]
    shift = actual - expected
    return dict(
        observed_ms=round(actual * 1000),
        target_ms=round(float(expected) * 1000),
        offset_ms=round(float(shift) * 1000),
        early_or_late=bool(abs(shift) > max(0.086, 0.125 * duration)),
    )


def fit_syllable(sung, reference, melody, profile, gap):
    """Try a small timing correction on the generated guide, never on the band.

    Shift the closure as a unit, stretching the two vowels on either side.
    The observed dip and the pitch step are estimates, so keep the movement
    small and listen again before accepting a new take.
    """
    if not gap or not gap.get("early_or_late") or sung.shape != reference.shape:
        return None
    from word_recording import warp

    duration = len(sung) / RATE
    observed = gap["observed_ms"] / 1000
    target = gap["target_ms"] / 1000
    guard = min(0.08, duration * 0.08)
    edge = 0.95 * guard
    room = min(observed, duration - observed) - guard - edge
    maximum = min(0.106, room * 0.30)
    if maximum < 0.020:
        return None
    move = np.clip((target - observed) * 0.25, -maximum, maximum)
    center = observed + move
    t = np.linspace(0, duration, 200)
    delta = np.interp(
        t, [0, guard, center - edge, center + edge, duration - guard, duration],
        [0, 0, -move, -move, 0, 0],
    )
    trial = warp(sung, len(sung), delta / duration)
    # Cross back into the exact attack and release. A grain's correlation
    # search can shift even the tail where the requested displacement is 0.
    span = min(len(sung) // 2, round(guard * RATE))
    weight = smoothstep(np.arange(span), span // 3, span - 1)[:, None]
    trial[:span] = sung[:span] + weight * (trial[:span] - sung[:span])
    trial[-span:] = sung[-span:] + weight[::-1] * (trial[-span:] - sung[-span:])
    new = syllable_gap(trial, reference, melody, profile)
    if not new or abs(new["offset_ms"]) > abs(gap["offset_ms"]) - 15:
        return None
    return trial, dict(new, previous_ms=gap["offset_ms"])


def clear_take(cut):
    """Only stop looking for another guide after a strong, measured result."""
    heard = cut.get("recognized", {})
    pitch = cut.get("melody_check") or {}
    return bool(
        all(heard.get(k) for k in ("vocal", "mix", "alone"))
        and (cut.get("voice_fit") or 0) >= 0.9
        and pitch.get("median", 99) <= 0.75
        and cut.get("flow", {}).get("mean_absolute_db", 99) <= 0.7
    )


def keep_syllable(prior, revised):
    """Validate the finished word after harmonies, level and tone matching."""
    if not clear_take(revised) or not keep(prior, revised):
        return False
    old = prior.get("syllable_gap") or {}
    new = revised.get("syllable_gap") or {}
    if abs(new.get("offset_ms", 9999)) > abs(old.get("offset_ms", 0)) - 15:
        return False
    before = prior.get("delivery") or {}
    after = revised.get("delivery") or {}
    if after.get("timing_ms", 9999) > before.get("timing_ms", 0) + 2.0:
        return False
    # A pitch-class match alone can still move a duet to the wrong octave.
    a, b = prior.get("melody_check") or {}, revised["melody_check"]
    return (b.get("register_within", 0) + 2 >= 0.9 * a.get("register_within", 0)
            and b["median"] <= a.get("median", 0) + 0.12)


def register_delta(observed, target):
    """Signed semitone errors without treating octave changes as matches."""
    obs = np.asarray(observed, dtype=float)
    if not len(target) or not len(obs):
        return np.full(len(obs), np.nan)
    y = np.interp(
        np.arange(len(obs)), np.linspace(0, len(obs) - 1, len(target)), target
    )
    return obs - y


def pitch_delta(observed, target):
    """Signed errors within an octave for an independently detected octave duet."""
    diff = register_delta(observed, target)
    return diff - 12 * np.rint(diff / 12)


def pitch_bias(notes, curve):
    """Find a consistent guide error. Reject slides, short sounds and noise."""
    err = pitch_delta(notes, curve)
    x = err[np.isfinite(err)]
    if len(x) < max(18, 0.30 * len(err)):
        return None
    grid = np.arange(-6.0, 6.0, 0.1)
    delta = grid[:, None] - x[None, :]
    delta -= 12 * np.rint(delta / 12)
    support = np.exp(-0.5 * (delta / 0.52) ** 2).mean(1)
    center = grid[support.argmax()]
    d = x - center
    d -= 12 * np.rint(d / 12)
    close = d[abs(d) < 1.02]
    if len(close) < max(16, 0.53 * len(x)):
        return None
    typical = float(center + np.median(close))
    if not 1.65 <= abs(typical) <= 5.7 or np.mean(abs(x) < 1.0) > 0.19:
        return None
    return int(round(typical))


def pitch_result(notes, curve):
    diff = register_delta(notes, curve)
    obs = diff - 12 * np.rint(diff / 12)
    x = abs(obs[np.isfinite(obs)])
    if len(x) < max(15, 0.27 * len(obs)):
        return None
    return dict(
        frames=len(x),
        median=round(float(np.median(x)), 3),
        within=int((x < 1).sum()),
        register_within=int((abs(diff) < 1).sum()),
        octaves=True,
        excess=round(float(np.mean(np.clip(x - 0.62, 0, 4))), 3),
    )


def confirms(before, after):
    """Require the retake to land closer, with enough audible vowel left."""
    return bool(
        before
        and after
        and after["frames"] >= 0.55 * before["frames"]
        and after["within"] >= max(12, 0.32 * before["frames"], 0.62 * after["frames"])
        and after["median"] <= min(1.0, before["median"] * 0.53)
    )


def duet(reference, initial, corrected, harmony, balance, amount=0.25):
    """Let the new lead articulate the consonants and double sustained vowels."""
    x = balance(corrected, reference)
    h = balance(harmony, reference)
    u = balance(initial, reference)
    t = np.arange(len(x)) / RATE
    original_air = brightness(u)
    air = smoothstep(np.maximum(brightness(x), original_air), 0.12, 0.34)
    attack = smoothstep(t, min(0.145, t[-1] * 0.19), 0.035)
    keep = np.maximum(0.9 * attack, 0.68 * smoothstep(original_air, 0.12, 0.39))
    x = x * (1 - keep[:, None]) + u * keep[:, None]
    h = h - signal.sosfiltfilt(TRIM, h, axis=0) * 0.62
    # Keep a bright opening from becoming two separate consonants.
    share = (
        amount
        * (1.0 - 0.94 * np.maximum(air, attack))
        * smoothstep(envelope(x, 0.016), 0.02, 0.08)
    )
    return balance(x + share[:, None] * h, reference)
