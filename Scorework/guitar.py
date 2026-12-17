"""Refine guitar attacks, liftoffs, bends and re-picking from the isolated part."""

import numpy as np
from scipy import signal, ndimage
from tinysoundfont import Synth

RATE = 44100


def refine(x, notes, env):
    if not notes:
        return [], []
    # A fresh pick adds upper-band energy even when the previous note rings.
    pick = signal.sosfilt(signal.butter(2, 1800, fs=RATE, btype="high", output="sos"), x)
    high = np.sqrt(np.mean(pick[: 441 * len(env)].reshape(-1, 441) ** 2, axis=1))
    high = ndimage.gaussian_filter1d(high, 0.8)
    level = ndimage.gaussian_filter1d(env, 1.3)
    ref = max(0.0001, np.percentile(level, 99))
    pulse = np.maximum(high - ndimage.minimum_filter1d(high, 9), 0) / max(
        0.0001, np.percentile(high, 99)
    )
    attacks = signal.find_peaks(pulse, prominence=0.045, distance=6)[0]
    grouped = {}
    for a, b, p, v in notes:
        i = round(a * 100)
        near = attacks[(attacks >= i - 5) & (attacks <= i + 4)]
        t = int(near[np.argmin(abs(near - i))]) if len(near) else i
        if t >= len(env):
            continue
        region = level[max(0, t - 1) : min(len(env), round(100 * b) + 1)]
        if len(region) < 3:
            continue
        strength = float(region.max() / ref)
        if strength < 0.055:
            continue
        # Avoid turning quiet separator residue into a loud sustained chord.
        v = int(np.clip(v * (0.38 + 0.75 * min(1, strength) ** 0.52), 18, 117))
        previous = grouped.setdefault(p, [])
        start = max(0, (t - 1) / 100) if len(near) else a
        if previous and start - previous[-1][1] < 0.045:
            last = previous[-1]
            if (
                (p >= 58 and (not len(near) or pulse[t] < 0.195) and start - last[0] < 1.35)
                or ((not len(near) or pulse[t] < 0.065) and start - last[0] < 1.1)
                or start - last[0] < 0.07
            ):
                last[1] = max(last[1], b)
                last[3] = max(last[3], v)
                continue
            last[1] = min(last[1], start - 0.014)
        previous.append([start, b, p, v])
    items = sorted(n for group in grouped.values() for n in group if n[1] - n[0] > 0.05)
    result = []
    styles = []
    # Estimate small pitch movements from the local fundamental and second partial.
    y = np.pad(signal.resample_poly(x, 1, 4), 512)
    chord = []
    for a, b, p, v in items:
        chord = [n for n in chord if a - n[0] < 0.027]
        if any(p - q[2] in (12, 19, 24) and v < q[3] * 0.83 for q in chord):
            continue
        if len(chord) >= 4:
            continue
        i = int(a * 100)
        j = min(len(level), max(i + 1, int(b * 100)))
        if j <= i:
            continue
        r = level[i:j]
        falls = np.where(r < 0.21 * r.max())[0]
        if len(falls[falls >= 7]):
            j = i + int(falls[falls >= 7][0])
            b = min(b, j * 0.01)
        a += 0.006 * len(chord)
        hit = float(pulse[i : i + 5].max())
        damped = p < 60 and b - a < 0.235 and (hit > 0.10 or r[-1] < r.max() * 0.65)
        if damped:
            b = a + max(0.065, (b - a) * 0.79)
        elif p < 60:
            b -= 0.014
        if b - a < 0.05:
            continue
        bends = []
        if p >= 59 and b - a > 0.14 and v > 39:
            times = np.arange(a + 0.022, b, 0.03)
            centers = np.rint(times * 11025).astype(int)
            centers = np.clip(centers, 0, len(y) - 1025)
            frames = y[centers[:, None] + np.arange(1024)]
            f = 440 * 2 ** ((p - 69) / 12)
            spec = np.abs(np.fft.rfft(frames * np.hanning(1024), 4096))
            idx = np.arange(-12, 13)
            bins = np.rint(4096 * f / 11025 * 2 ** (idx / 120)).astype(int)
            energy = spec[:, bins] + 0.42 * spec[:, np.minimum(2048, bins * 2)]
            curve = idx[np.argmax(energy * (1 - 0.002 * idx**2), axis=1)] / 10
            curve = ndimage.gaussian_filter1d(curve, 1.0)
            curve[energy.max(axis=1) < 0.18 * spec.max(axis=1)] = 0
            if np.ptp(curve) > 0.12 or np.max(abs(curve)) > 0.2:
                bends = [
                    [round(float(t), 4), round(float(np.clip(vv, -0.78, 0.78)), 3)]
                    for t, vv in zip(times, curve)
                ]
        velocity = int(np.clip(v * (0.94 + min(0.24, hit * 0.65)), 16, 123))
        item = [round(a, 4), round(b, 4), p, velocity]
        chord.append(item)
        result.append(item)
        styles.append(dict(kind="muted" if damped else "lead" if p >= 59 else "rhythm", bend=bends))
    balance_chords(x, result, styles)
    return result, styles


def events(notes, styles):
    # Independent pitch wheels prevent one bent string from bending an entire chord.
    channels = [2, 8, 10, 11, 12, 13, 14, 15]
    free = dict.fromkeys(channels, 0.0)
    patches = {"muted": 28, "rhythm": 29, "lead": 30}
    for (a, b, p, v), style in sorted(zip(notes, styles), key=lambda q: q[0]):
        ch = min(channels, key=free.get)
        if free[ch] > a:
            continue
        free[ch] = b
        yield a, 1, ch, patches[style["kind"]], 0
        yield a, 2, ch, 8192, 0
        yield a, 3, ch, p, v
        for t, val in style["bend"]:
            if a < t < b:
                yield t, 2, ch, round(8192 + 4096 * val), 0
        yield b, 0, ch, p, 0


def perform(notes, styles, frames, bank):
    y = np.zeros((frames, 2), "float32")
    synth = Synth(samplerate=RATE, gain=-8)
    synth.sfload(str(bank))
    last = 0
    for t, op, ch, value, velocity in sorted(events(notes, styles)) + [(frames / RATE, 4, 0, 0, 0)]:
        end = min(frames, round(t * RATE))
        while last < end:
            stop = min(end, last + RATE)
            y[last:stop] = np.frombuffer(synth.generate(stop - last), dtype="float32").reshape(
                -1, 2
            )
            last = stop
        if op == 0:
            synth.noteoff(ch, value)
        if op == 1:
            synth.program_change(ch, value)
        if op == 2:
            synth.pitchbend(ch, value)
        if op == 3:
            synth.noteon(ch, value, velocity)
    # Roll off brittle upper partials and compensate for hard picking.
    y = signal.sosfilt(
        signal.butter(3, 5700, btype="lowpass", fs=RATE, output="sos").astype("float32"), y, axis=0
    )
    return y


def balance_chords(x, notes, styles, amount=1.0):
    """Use local harmonic strength to voice chords and damp weak overtones."""
    if len(x) < 4410:
        return
    # Compare note classes over five octaves to avoid mistaking an octave
    # harmonic for a louder second string. Calibrate only accepted notes.
    n = len(x) // 4410
    data = x[: n * 4410].reshape(n, 4410)
    window = np.hanning(4410)
    bins = np.rint(440 * 2 ** ((np.arange(40, 100) - 69) / 12) * 16384 / 44100).astype(int)
    chunks = []
    for i in range(0, n, 96):
        spec = abs(np.fft.rfft(data[i : i + 96] * window, 16384))
        chunks.append(np.sum(spec[:, bins].reshape(-1, 5, 12) ** 2, axis=1))
    energy = np.vstack(chunks)
    following = {}
    for note, style in reversed(list(zip(notes, styles))):
        a, b, p, v = note
        # Continue a ringing string only while its harmonic stays strong.
        stop = min(b + 0.28, following.get(p, len(x) / RATE) - 0.018)
        following[p] = a
        j = int(b * 10)
        if style["kind"] != "muted":
            while (
                j < len(energy)
                and j * 0.10 < stop
                and energy[j, (p - 40) % 12] > 0.52 * energy[j].max()
                and energy[j].max() > 50
            ):
                j += 1
                b = max(b, min(stop, j * 0.10))
            note[1] = round(b, 4)
        local = energy[int(a * 10) : max(int(a * 10) + 1, round(b * 10))]
        if not len(local):
            continue
        rel = local[:, (p - 40) % 12] / (local.max(axis=1) + 1e-10)
        share = np.percentile(rel, 50)
        # Keep the inner voices. A bare fifth may carry little fundamental energy.
        factor = 0.40 + 0.74 * share**0.52
        note[3] = int(np.clip(round(v * (1 + amount * (factor - 1))), 14, 123))
