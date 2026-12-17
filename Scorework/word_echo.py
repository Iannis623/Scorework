"""Re-sing an exposed word once and let the measured delay answer it."""

import numpy as np
from scipy import ndimage, signal
from singing import FPS, RATE
from word_voice import envelope, rms, room_tail, smoothstep, word_crop


def estimate(samples):
    """Estimate a distinct positive delay, in samples, shared by both channels.

    An isolated repeating spectral peak or a rhythmic backing track alone is
    weak evidence. Whiten both channels separately, then require a common
    peak well above other lags. A short pitched sound is not enough.
    """
    if len(samples) < RATE * 1.24 or rms(samples) < 0.0003:
        return 0
    z = signal.sosfilt(
        signal.butter(3, [850, 11700], fs=RATE, btype="bandpass", output="sos"),
        samples,
        axis=0,
    )
    z *= np.hanning(len(z))[:, None] ** 0.42
    size = 1 << (2 * len(z) - 1).bit_length()
    power = abs(np.fft.rfft(z.T, n=size, axis=1)) ** 2
    smooth = ndimage.uniform_filter1d(power, round(size * 147 / RATE), axis=1)
    correlation = np.fft.irfft(power / np.maximum(smooth, 1e-6) ** 0.82, axis=1)[
        :, : round(RATE * 0.88)
    ]
    correlation /= np.maximum(1e-10, correlation[:, :1])
    common = np.min(correlation, axis=0)
    common[: round(0.173 * RATE)] = 0
    peaks = signal.find_peaks(common, distance=RATE * 0.023)[0]
    if len(peaks) < 2:
        return 0
    a, b = sorted(peaks, key=lambda i: -common[i])[:2]
    if common[a] < 0.042 or common[a] < 1.46 * common[b]:
        return 0
    return int(a)


def bounds(file, start, end, room, *, vowel=False):
    """Include a distinct sung repeat missed by the transcript at a line end.

    Text alignment often ends at the direct consonant. Only expand inside
    available space after the line, with a matching delayed waveform, a
    softer response, and no new vocal attack. Leave the last part to the
    room tail. Never infer the delay from the written tempo alone.
    """
    from word_timing import extract

    if not (room > 0.62 and 0.34 < end - start < 1.15):
        return None
    origin = max(0.0, start - 1.38)
    sample = extract(file, origin, end + 1.24)
    lag = estimate(sample)
    if not (
        0.32 * RATE <= lag <= 0.84 * RATE
        and 0.80 * lag < (end - start) * RATE < 1.42 * lag
    ):
        return None
    i = round((start - origin) * RATE)
    mid = sample.mean(1)
    high = signal.sosfilt(
        signal.butter(4, 4700, fs=RATE, btype="high", output="sos"), mid
    )
    treble = envelope(high, 0.009)
    energy = envelope(mid, 0.011)
    if vowel and i >= round(0.15 * RATE):
        # A nasal before a vowel reduces treble just before the new attack.
        near = slice(i - round(0.14 * RATE), i + round(0.05 * RATE))
        at = int(np.argmin(treble[near])) + near.start
        if (
            treble[at] < 0.69 * np.median(treble[near])
            and energy[at] > 0.32 * np.quantile(energy[near], 0.85)
            and np.max(treble[at : at + round(0.09 * RATE)]) > 2.2 * treble[at]
        ):
            i = at + round(0.009 * RATE)
    if i + 2 * lag > len(mid):
        return None
    left = sample[i : i + lag]
    reply = sample[i + lag : i + 2 * lag]
    scale = rms(reply) / max(1e-6, rms(left))
    corr = np.sum(left * reply) / max(
        1e-9, np.linalg.norm(left) * np.linalg.norm(reply)
    )
    if not (0.045 < scale < 0.62 and corr > 0.17):
        return None
    loud = energy[i : i + lag]
    quiet = energy[i + lag : i + 2 * lag]
    if loud.max() < 0.002 or quiet.max() > 0.72 * loud.max():
        return None
    # The consonant sometimes lasts longer than the vowel. Use both.
    active = np.zeros(lag, dtype=bool)
    for band in (energy, treble):
        level = max(0.00015, 0.06 * np.quantile(band[i : i + lag], 0.85))
        active |= band[i + lag : i + 2 * lag] > level
    if not active.any():
        return None
    last = lag + int(np.flatnonzero(active)[-1])
    span = int(np.clip(last - min(0.14 * RATE, 0.28 * lag), 1.43 * lag, 1.90 * lag))
    new_start = origin + i / RATE
    new_end = min(new_start + span / RATE, end + room - 0.37)
    if new_end < end + 0.03 or (new_end - new_start) * RATE < 1.3 * lag:
        return None
    return round(new_start, 5), round(new_end, 5)


def plan(file, phrase, start, end, room):
    """Try this only in the open space following a single sung word."""
    duration = end - start
    if not (0.48 <= duration <= 1.85 and len(phrase["units"]) == 1 and room >= 0.26):
        return None
    from word_timing import extract

    context = extract(file, max(0, start - 1.38), end + 1.24)
    delay = estimate(context)
    if not (
        0.32 * RATE <= delay <= 0.84 * RATE
        and 1.23 * delay < duration * RATE < 2.08 * delay
    ):
        return None
    cut = extract(file, start, end)
    env = envelope(cut, 0.024)
    # A sustained note or an entrance in the latter half needs the full
    # singer. Do not cut its length in half to manufacture a repeat.
    if rms(env[delay:]) > 0.64 * rms(env[:delay]) or np.argmax(env) >= delay:
        return None
    word, n = phrase["units"][0]
    count = int(round(0.92 * delay * FPS / RATE))
    if not 16 <= count < n:
        return None
    dt = np.arange(0, count / FPS + 0.02, 0.01)
    pitches = np.interp(dt * np.sqrt(n / count), phrase["times"], phrase["pitches"])
    q = dict(
        start=phrase["start"],
        units=[[word, count]],
        times=dt.tolist(),
        pitches=pitches.tolist(),
        dynamics=np.ones_like(dt).tolist(),
    )
    return q, delay


def imprint(ref, first, lag, stop):
    """Fit the delay's tone from the voice without taking a sample from it."""
    count = min(lag, stop - first - lag, len(ref) - first - lag)
    if count < RATE * 0.13:
        return None
    data = ref[max(0, first - 4096) : first + lag + count]
    edges = [84, 300, 550, 850, 1220, 1700, 2200, 3200, 4350, 6200, 8400, 10900, 13600]
    # Keep low-energy bands from dominating the estimate. A repeat
    # should soften as it moves further into the room.
    levels = []
    band = []
    for lo, hi in zip(edges, edges[1:]):
        x = signal.sosfilt(
            signal.butter(2, [lo, hi], fs=RATE, btype="bandpass", output="sos"),
            data,
            axis=0,
        )
        dry = x[-lag - count : -lag]
        after = x[-count:]
        a = np.sum(dry**2) + 1.0e-10
        b = np.sum(after**2) + 1.0e-10
        rate = np.sqrt(b / a)
        corr = np.sum(dry * after) / a
        share = np.clip(0.53 * rate + 0.47 * corr, 0.0, 0.72)
        levels.append(share)
        band.append(a)
    levels = np.array(levels)
    weights = np.clip(np.array(band) / max(1.0e-8, 0.015 * max(band)), 0, 1)
    result = levels * weights + (1 - weights) * np.median(levels)
    curve = ndimage.gaussian_filter1d(result, 0.58)
    freq = np.r_[0, np.sqrt(np.array(edges[1:]) * edges[:-1]), RATE / 2]
    # A symmetric FIR and centered convolution preserve the measured
    # delay in samples. Filter only the newly sung word and its lead-in.
    taps = signal.firwin2(
        321, freq, np.r_[0.17 * curve[0], curve, 0.02 * curve[-1]], fs=RATE
    )
    return taps


def render(
    old,
    wave,
    phones,
    left,
    right,
    extra,
    delay,
    span,
    style="plain",
    reference=None,
    fitted=False,
):
    """Build the echo from new words and already-heard room ambience only."""
    from word_texture import ensemble

    seconds = (right - left + extra) / RATE
    count = min(span * 512, right - left)
    dry = wave if fitted else word_crop(wave, count, phones, attack=0.65)
    if rms(dry) < 0.00001 or rms(old[left : left + count]) < 0.0002:
        raise ValueError("No direct voice to echo.")
    if fitted:
        from word_context import balance

        if dry.shape != (count, 2):
            raise ValueError("Check the direct vocal and the measured delay.")
        sung = balance(dry, old[left : left + count])
    else:
        sung = ensemble(old[left : left + count], dry, phones, style)
    short = np.arange(count) / RATE
    turn = short[-1]
    sung *= smoothstep(short, turn - 0.003, turn - min(0.069, turn * 0.15))[:, None]
    direct = np.zeros_like(old)
    direct[:left] = (
        old[:left] * smoothstep((np.arange(left) - left) / RATE, 0, -0.013)[:, None]
    )
    direct[left : left + count] = sung
    t = (np.arange(len(old)) - left) / RATE
    room = room_tail(direct)
    delayed = signal.sosfilt(
        signal.butter(2, [155, 9300], fs=RATE, btype="bandpass", output="sos"),
        direct,
        axis=0,
    )
    taps = (
        imprint(reference, left, delay, right + extra)
        if reference is not None
        else None
    )
    room_gain = 1.0
    if taps is not None:
        measured = signal.fftconvolve(direct, taps[:, None], mode="same", axes=0)
        # Keep some early reflections, with less high end than the lead.
        dark = signal.sosfilt(
            signal.butter(1, 2700, fs=RATE, btype="lowpass", output="sos"), room, axis=0
        )
        room = 0.60 * dark + (1.0 - 0.60) * room
        room_gain = 0.73
        measured_weight = 0.91
        delayed = (
            1.0 - measured_weight
        ) * 0.31 * delayed + measured_weight * 1.22 * measured
    else:
        delayed = 0.31 * delayed
    voice = direct.copy()
    voice += (
        room
        * (0.09 + 0.51 * room_gain * smoothstep(t, turn - 0.089, turn + 0.024))[:, None]
    )
    voice[delay:] += delayed[:-delay]
    stop = seconds - 1 / RATE
    mask = smoothstep(t, 0, 0.012) * smoothstep(
        t, stop, stop - min(0.119, 0.44 * extra / RATE)
    )
    mask[right + extra :] = 0
    return (old + (voice - old) * mask[:, None]).astype("f"), mask.astype("f")
