"""Preserve the band, room level and stereo width across a vocal change."""

import numpy as np
from scipy import ndimage, signal
from singing import RATE
from word_voice import envelope, smoothstep


def channels(x):
    return np.column_stack(((x[:, 0] + x[:, 1]) * 0.5, (x[:, 0] - x[:, 1]) * 0.5))


def stereo(x):
    return np.column_stack((x[:, 0] + x[:, 1], x[:, 0] - x[:, 1]))


def blur(samples, seconds):
    # Work in 1 ms blocks so all channels get the same, slowly varying gain.
    n = len(samples)
    power = np.pad(samples, (0, -n % 44)).reshape(-1, 44).mean(1)
    power = ndimage.gaussian_filter1d(power, seconds * RATE / 44)
    return np.interp((np.arange(n) - 21.5) / 44, np.arange(len(power)), power)


def smooth_level(old, voice, band, seconds):
    # Solve local power of (unchanged instruments + g * new singing) for g.
    # This includes the cross term when instruments and harmonies correlate.
    x = blur(voice * voice, seconds)
    s = blur(old * old + 2 * old * band, seconds)
    c = blur(voice * band, seconds)
    if x.max() < 1e-10:
        return np.ones_like(x)
    floor = 1.0e-7 + 0.007 * x.max()
    stable = (np.sqrt(np.maximum(0, c * c + x * s)) - c) / np.maximum(x, 1e-10)
    fraction = x / (x + floor)
    return np.where(s > 0, 1 + (stable - 1) * fraction, 1.0)


def fill(old, new, mask, band, amount=1.0):
    """Match energy in the centre and sides without fading any other stem.

    Treat quiet syllables and plosive closures as natural pauses. Preserve
    diffuse stereo energy across those pauses using reflections of the NEW
    word, never a delayed copy of the old text.
    """
    base = channels(old)
    wet = channels(new)
    backing = channels(band)
    length = len(wet)
    t = np.arange(length) / RATE
    # Decorrelate short reflections for wide harmonies. This prevents a
    # collapsed stereo field when a mono guide replaces a backing choir.
    depth = envelope(base[:, 1], 0.040)
    current = envelope(wet[:, 1], 0.040)
    # The preceding room sound continues through a stop closure. It is
    # already part of the performance. Filter its treble to keep the attack clear.
    dry = wet[:, 0].copy()
    f = int(np.argmax(mask > 0.001))
    high = signal.sosfilt(
        signal.butter(2, 4500, fs=RATE, btype="highpass", output="sos"), dry
    )
    dry[:f] -= 0.8 * high[:f]
    send = np.zeros_like(dry)
    for lag, gain in (
        (0.0245, 0.46),
        (0.041, -0.42),
        (0.078, 0.39),
        (0.132, -0.46),
        (0.169, 0.48),
        (0.208, 0.43),
        (0.257, -0.35),
        (0.311, 0.34),
    ):
        delay = lag + 0.0015 * np.sin(t * (3.52 + lag * 8.0) + 4.82 * lag)
        send += gain * np.interp(t - delay, t, dry, left=0.0)
    missing = np.sqrt(np.clip(depth * depth - current * current, 0, None))
    tone = np.clip(missing / (envelope(send, 0.044) + 0.001), 0, 1.3)
    wet[:, 1] += send * (mask * tone * 0.96)
    # Carry only a low-level reflection of the preceding attack into the
    # centre. Its purpose is to keep the room alive, not fill a plosive.
    enter = mask * smoothstep(t, f / RATE + 0.123, f / RATE + 0.033)
    late = np.zeros_like(dry)
    for lag, gain in ((0.091, 0.39), (0.129, 0.33), (0.157, -0.29), (0.218, -0.26)):
        p = round(lag * RATE)
        late[p:] += gain * dry[:-p]
    wet[:, 0] += late * enter * 0.32
    for i, channel in enumerate(wet.T):
        gain = smooth_level(
            base[:, i], channel, backing[:, i], 0.035 if i == 0 else 0.034
        )
        lo, hi = (0.71, 2.25) if i == 0 else (0.66, 2.6)
        ratio = np.clip(gain, lo, hi)
        current = blur(ratio, 0.013)
        edge = mask**0.5
        wet[:, i] *= 1 + amount * edge * (current - 1)
    return (old + (stereo(wet) - old) * (mask > 0)[:, None]).astype("f")


def balance_release(old, voice, mask, band, stop):
    """Give harmonies and room a natural release over a louder arrangement.

    A deliberate pause in the lead should stay a pause. Match the energy of
    the existing side voices, then let the room resume its previous level as
    the final syllable decays. Never increase the width of a mono singer.
    """
    base = channels(old)
    wet = channels(voice)
    bed = channels(band)
    release = smoothstep((np.arange(len(wet)) - stop) / RATE, 0, 0.045)
    for i, channel in enumerate(wet.T):
        gain = smooth_level(base[:, i], channel, bed[:, i], 0.031)
        target = np.clip(gain - 1.0, -0.28, 0.68)
        strength = 0.84 if i else 0.0
        amount = (strength + (1.0 - strength) * release) * np.sqrt(mask)
        wet[:, i] *= 1 + amount * blur(target, 0.014)

    # Work in the stereo energy domain, including the instantaneous effect
    # of the unaltered band. Small changes to the existing diffuse sound can
    # cover a stop closure without losing its distinctive direct attack.
    energy = blur(np.sum(wet**2, axis=1), 0.027)
    reference = blur(np.sum(base**2 + 2 * bed * base, axis=1), 0.027)
    actual = blur(np.sum(wet**2 + 2 * bed * wet, axis=1), 0.027)
    sides = blur(wet[:, 1] ** 2, 0.034)
    width = np.sqrt(np.clip(sides / (0.0001 + energy), 0, 1.0))
    blend = (1.0 - release) * smoothstep(width, 0.27, 0.54)
    anchor = np.maximum(0.00001, sides + 0.04 * energy)
    ratio = np.sqrt(np.maximum(0.1, 1 + (reference - actual) * 0.51 / anchor)) - 1
    slope = blur(np.clip(ratio, -0.1075, 0.25), 0.012)
    wet[:, 1] *= 1.0 + blend * mask * slope
    return np.where((mask > 0)[:, None], stereo(wet), old).astype("float32")


def weighted(x):
    """Reduce sub-bass masking of small level changes in the upper mids."""
    shelf = signal.butter(1, 1510, fs=RATE, btype="high", output="sos")
    cut = signal.butter(2, 56, fs=RATE, btype="high", output="sos")
    return signal.sosfilt(cut, x + 0.65 * signal.sosfilt(shelf, x, axis=0), axis=0)


def support(old, voice, mask, band):
    """Recover a missing release using only gain on the new vocal.

    Check the full mix as well as a mildly weighted version. Account for
    phase cancellation between voice and accompaniment. Very quiet vocal
    frames contribute little, keeping gaps and breath sounds natural.
    """
    x = np.stack([old, weighted(old)])
    y = np.stack([voice, weighted(voice)])
    parts = np.stack([band, weighted(band)])

    def smooth(data):
        power = np.sum(data, axis=2)
        return blur(0.6 * power[0] + 0.4 * power[1], 0.033)

    v = smooth(y**2)
    c = smooth(y * parts)
    goal = smooth(x * x + 2 * x * parts)
    mix = smooth((x + parts) ** 2)
    offset = np.maximum(0, goal - (v + 2 * c))
    share = np.clip(offset / np.maximum(v + mix * 0.011, 1e-8), 0.0, 1.0)
    factor = (np.sqrt(np.maximum(0, c * c + v * goal)) - c) / np.maximum(v, 1.0e-7)
    cap = np.clip(factor - 1.0, -0.16, 0.86)
    active = v / (v + v.max() * 0.0023 + 1.0e-9)
    live = ndimage.gaussian_filter1d(share[::44], 16)
    pressure = np.interp(np.arange(len(v)), np.arange(len(live)) * 44, live)
    power = np.minimum((1.0 + 0.99 * pressure) * 0.99, 1.3)
    boost = blur(cap * active * power, 0.011) * np.sqrt(mask)
    return (voice * (1.0 + boost[:, None])).astype("f")


def ride(old, voice, mask, band):
    """Correct a local swell or dip by moving only the edited vocal.

    Solve the short-term power of band + g * voice in both ears together.
    Use a single slowly varying gain so a change of syllable does not move
    the stereo image. A silent closure or breath should stay quiet.
    """

    def power(x):
        return blur(np.sum(x, axis=1), 0.038)

    v = power(voice * voice)
    c = power(voice * band)
    goal = power(old * (old + 2 * band))
    total = power((old + band) ** 2)
    root = np.sqrt(np.maximum(0.0, c * c + v * goal))
    gain = np.where(goal > 0, (root - c) / np.maximum(v, 1.0e-8), 1.0)
    active = v / np.maximum(v + 0.009 * total + 0.001 * v.max(), 1.0e-8)
    correction = blur(np.clip(gain - 1, -0.31, 0.58) * active, 0.011) * 1.12
    return (voice * (1.0 + mask * correction)[:, None]).astype("f")


def needs_ride(levels, *, echo=False):
    # A quiet repeat belongs to the phrasing. Lifting its decay makes
    # the reflected vowel compete with the attack of the next syllable.
    # Keep the existing stereo match unless the echo has a sizable dip
    # or swell. The peak limiter still applies in either case.
    if echo and levels and max(-levels["low_db"], levels["high_db"]) < 1.35:
        return False
    return bool(
        levels
        and levels["mean_absolute_db"] > 0.12
        and (levels["low_db"] < -0.68 or levels["high_db"] > 0.68)
    )


def smoother(levels, adjusted):
    """Keep the original if the adjustment masks a syllable or moves a peak."""
    return bool(
        levels
        and adjusted
        and adjusted["mean_absolute_db"] < 0.91 * levels["mean_absolute_db"]
        and adjusted["low_db"] >= min(-0.4, levels["low_db"])
        and adjusted["high_db"] <= max(0.68, levels["high_db"])
        and max(-adjusted["low_db"], adjusted["high_db"])
        < max(-levels["low_db"], levels["high_db"])
    )
