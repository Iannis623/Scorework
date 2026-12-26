"""Reduce separated audio to symbolic notes, beat hits and a vocal score."""

import logging
import numpy as np
from scipy import signal, ndimage
import soundfile as sf


def read(path):
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    if sr != 44100:
        raise ValueError("Expected 44.1 kHz Scorework stems")
    return x.mean(axis=1)


def envelope(x):
    return np.sqrt(np.mean(x[: len(x) // 441 * 441].reshape(-1, 441) ** 2, axis=1) + 1e-12)


def detector():
    import onnxruntime as rt

    rt.disable_telemetry_events()
    logging.disable(logging.WARNING)
    from basic_pitch.inference import Model, ICASSP_2022_MODEL_PATH, predict

    cfg = rt.SessionOptions()
    cfg.intra_op_num_threads = 2
    model = Model.__new__(Model)
    model.model_type = Model.MODEL_TYPES.ONNX
    model.model = rt.InferenceSession(
        str(ICASSP_2022_MODEL_PATH), cfg, providers=["CPUExecutionProvider"]
    )

    def predict_notes(path):
        _, _, events = predict(
            str(path), model, onset_threshold=0.36, frame_threshold=0.19, minimum_note_length=72
        )
        return sorted(
            (round(float(a), 4), round(float(b), 4), int(p), round(float(v), 3))
            for a, b, p, v, *_ in events
        )

    return predict_notes


def guide(notes, n, lo, hi):
    mat = np.zeros((n, hi - lo + 1), np.float32)
    for a, b, p, v in notes:
        if lo <= p <= hi:
            r = mat[int(100 * a) : int(100 * b) + 1, p - lo]
            np.maximum(r, v, out=r)
    return mat


def vocal_pitch(x, notes, env):
    """Estimate fundamental with autocorrelation, resolving octaves by note support."""
    low, high = 40, 86
    support = guide(notes, len(env), low, high)
    down = signal.resample_poly(x, 1, 4)
    down = np.pad(down, 512)
    freq = 440 * 2 ** ((np.arange(low, high + 1) - 69) / 12)
    lags = 11025 / freq
    kernel = np.hanning(768)
    conf = np.zeros_like(support)
    for i in range(0, len(env), 512):
        fr = down[
            np.round(np.arange(i, min(len(env), i + 512)) * 110.25).astype(int)[:, None]
            + np.arange(768)
            - 384
            + 512
        ]
        spectrum = np.abs(np.fft.rfft(fr * kernel, n=2048))
        ac = np.fft.irfft(spectrum**2)
        ac /= np.maximum(ac[:, :1], 1e-6)
        bins = lags.astype(int)
        fit = ac[:, bins] * (1 - lags % 1) + ac[:, bins + 1] * (lags % 1)
        power = spectrum[:, np.round(freq / 11025 * 2048).astype(int)]
        salience = power / (1e-6 + spectrum.max(axis=1, keepdims=True))
        conf[i : i + len(fr)] = fit + 0.28 * salience
    conf += 0.9 * support
    conf[env < max(0.0003, np.percentile(env, 99) * 0.05)] = 0
    conf = ndimage.gaussian_filter1d(conf, 2, axis=0)
    # Smooth note path still permits leaps; suppress single-frame octave errors.
    delta = np.abs(np.subtract.outer(np.arange(conf.shape[1]), np.arange(conf.shape[1])))
    cost = np.minimum(delta * 0.23 + 0.35 * (delta > 0), 1.85)
    scores = np.zeros(conf.shape[1])
    links = np.zeros_like(conf, dtype="int16")
    for i, row in enumerate(conf):
        trial = scores[:, None] - cost
        links[i] = np.argmax(trial, axis=0)
        scores = np.max(trial, axis=0) + row
    path = np.empty(len(env), int)
    k = int(scores.argmax())
    for i in range(len(env) - 1, -1, -1):
        path[i] = k
        k = links[i, k]
    center = conf[np.arange(len(env)), path]
    left = conf[np.arange(len(env)), np.maximum(0, path - 1)]
    right = conf[np.arange(len(env)), np.minimum(conf.shape[1] - 1, path + 1)]
    shift = np.clip(
        0.5 * (right - left) / np.maximum(0.001, 2 * center - left - right), -0.45, 0.45
    )
    pitch = path + low + shift
    good = np.flatnonzero(center > 0.62)
    if not len(good):
        return None
    # Reject isolated upper partials, especially on unvoiced consonants.
    base = ndimage.median_filter(pitch, 57)
    central = np.median(pitch[good])
    good = good[(abs(pitch[good] - base[good]) < 6) & (abs(pitch[good] - central) < 10)]
    if not len(good):
        return None
    curve = np.interp(np.arange(len(env)), good, pitch[good])
    return ndimage.gaussian_filter1d(ndimage.median_filter(curve, 5), 1.2)


def vocal_score(x, notes, words, lexicon):
    import lyric_rhythm
    from singing import FPS

    if not words:
        return [], []
    env = envelope(x)
    pitch = vocal_pitch(x, notes, env)
    if pitch is None:
        return [], []
    groups = {}
    for w in words:
        groups.setdefault(w["line"], []).append(w)
    phrases = []
    midi = []
    for group in groups.values():
        start = group[0]["start"]
        end = group[-1]["end"]
        starts = np.rint(
            np.array([w["start"] - start for w in group] + [end - start]) * np.float64(FPS)
        ).astype(int)
        # Consecutive attacks can land on the same synthesis frame. Borrow
        # space from adjacent words instead of dropping the whole phrase.
        floor = max(1, min(7, int(starts[-1]) // len(group)))
        starts = lyric_rhythm.fit_onsets(starts.tolist(), [floor] * len(group))
        units = [[w["word"], int(d)] for w, d in zip(group, np.diff(starts))]
        t = np.arange(0, end - start + 0.02, 0.035)
        p = np.interp((t + start) * 100, np.arange(len(pitch)), pitch)
        # Keep the singer within a practical tessitura, preserving pitch classes.
        if np.median(p) < 53:
            p += 12
        if np.median(p) > 76:
            p -= 12
        p = np.clip(p, 45, 82)
        # Fold isolated octave jumps without moving the whole phrase.
        base = ndimage.median_filter(p, 15)
        p -= 12 * np.rint((p - base) / 12) * (np.abs(p - base) > 8)
        center = np.median(p)
        p -= 12 * np.rint((p - center) / 12) * (np.abs(p - center) > 8)
        p = ndimage.median_filter(p, 3)
        # Isolated spikes near the release are typically a partial of the fading voice.
        track = ndimage.median_filter(p, 9, mode="nearest")
        p = np.where(np.abs(track - p) > 3.2, track, p)
        if len(p) > 10 and abs(p[-1] - np.median(p[-9:-3])) > 4:
            p[-4:] = np.median(p[-9:-4])
        p = 0.76 * p + 0.24 * np.rint(p)
        # Preserve the contour of held notes but avoid sustaining a reverb tail.
        level = np.interp((t + start) * 100, np.arange(len(env)), env)
        dyn = ndimage.gaussian_filter1d(level, 1.8)
        dyn = np.clip((dyn / max(0.001, np.percentile(dyn, 80))) ** 0.4, 0.48, 1.12)
        phrases.append(
            dict(
                start=round(start, 3),
                units=units,
                dynamics=dyn.round(2).tolist(),
                response=group[0].get("backing", False),
                times=t.round(3).tolist(),
                pitches=p.round(2).tolist(),
            )
        )
        for w, a, b in zip(group, starts, starts[1:]):
            cloud = np.rint(p[(t >= a / FPS) & (t < b / FPS)]).astype(int)
            if not len(cloud):
                continue
            cloud = ndimage.median_filter(cloud, 3)
            cuts = np.r_[0, 1 + np.flatnonzero(np.diff(cloud)), len(cloud)]
            j = 0
            for k in cuts[1:]:
                if k < len(cloud) and (k - j < 3 or len(cloud) - k < 3):
                    continue
                midi.append(
                    [
                        round(start + a / FPS + j * 0.035, 4),
                        round(start + min(b / FPS, a / FPS + k * 0.035), 4),
                        int(np.median(cloud[j:k])),
                        82,
                    ]
                )
                j = k
    return phrases, midi


def drums(x):
    """Classify multiband transients on the drum stem, retaining the played groove."""
    win = np.hanning(2048).astype("float32")
    bounds = np.array([32, 125, 260, 650, 2500, 6000, 15000])
    bins = np.rint(bounds / 44100 * 2048).astype(int)
    chunks = []
    for i in range(0, len(x) - 2048, 441 * 256):
        pos = np.arange(i, min(len(x) - 2048, i + 441 * 256), 441)
        sp = np.abs(np.fft.rfft(x[pos[:, None] + np.arange(2048)] * win))
        chunks.append(
            np.stack([np.linalg.norm(sp[:, a:b], axis=1) for a, b in zip(bins, bins[1:])], axis=1)
        )
    e = np.vstack(chunks)
    scale = np.percentile(e, 99.8, axis=0)
    if max(scale) < 0.02:
        return []
    level = e / np.maximum(scale, 0.04)
    diff = np.maximum(0, level - np.roll(level, 3, axis=0))

    def attacks(a, th, dist):
        return signal.find_peaks(a, height=th, prominence=th * 0.65, distance=dist)[0]

    result = []

    def hit(t, p, v):
        a = round((t + 1) / 100, 4)
        result.append([a, a + 0.09, p, int(np.clip(v, 28, 125))])

    kick = attacks(diff[:, 0], 0.21, 10)
    for t in kick:
        hit(t, 36, 55 + 73 * level[t, 0])
    snare = attacks(
        0.23 * diff[:, 1] + 0.28 * diff[:, 2] + 0.3 * diff[:, 3] + 0.19 * diff[:, 4], 0.24, 10
    )
    for t in snare:
        if level[t, 1] > 0.6 and level[t, 4] < 0.22:
            hit(t, 45, 65 + 43 * level[t, 1])
        elif (
            level[t, 3] > 0.23
            and level[t, 4] > 0.13
            and (not np.any(abs(kick - t) <= 4) or level[t, 2] > 0.73)
        ):
            hit(t, 38, 53 + 76 * max(level[t, 2], level[t, 3]))
    for t in attacks(diff[:, 5] * 0.72 + diff[:, 4] * 0.28, 0.115, 7):
        tail = level[t + 5 : t + 19, 5]
        if len(tail) and np.mean(tail) > 0.36 and level[t, 5] > 0.7:
            hit(t, 49, 82)
        elif not np.any(abs(snare - t) < 5):
            hit(t, 46 if len(tail) and np.mean(tail) > 0.2 else 42, 34 + 63 * level[t, 5])
    return sorted(result)


def polyphony(name, env, notes):
    """Filter quiet bleed, join fragmented notes and respect local dynamics."""
    limits = {"piano": (30, 99, 0.38, 5), "guitar": (38, 95, 0.37, 4), "other": (42, 95, 0.325, 4)}
    low, high, threshold, nmax = limits[name]
    peak = max(0.0015, np.percentile(env, 99.5))
    picked = {}
    for a, b, p, v in notes:
        if not low <= p <= high or v < threshold:
            continue
        region = env[int(a * 100) : int(b * 100) + 1]
        if not len(region):
            continue
        rms = float(np.percentile(region, 75))
        if rms < max(0.00115, peak * 0.049):
            continue
        strength = min(1, rms / peak) ** 0.45
        vel = int(np.clip(22 + 95 * strength * min(1, (v - 0.17) * 1.76), 22, 118))
        items = picked.setdefault(p, [])
        if (
            items
            and a - items[-1][1] < 0.04
            and (
                a - items[-1][0] < 0.16 or v < 0.48 or (name == "other" and a - items[-1][0] < 0.68)
            )
        ):
            items[-1][1] = max(items[-1][1], b)
            items[-1][3] = max(items[-1][3], vel)
        else:
            items.append([a, b, p, vel])
    out = []
    live = []
    for item in sorted(sum(picked.values(), [])):
        a, b, p, v = item
        live = [k for k in live if k[1] > a]
        if any(abs(k[2] - p) == 1 and k[3] > v + 10 for k in live):
            continue
        if len(live) >= nmax:
            quiet = min(live, key=lambda k: k[3])
            if quiet[3] >= v:
                continue
            quiet[1] = a
            live.remove(quiet)
        live.append(item)
        out.append(item)
    return [n for n in out if n[1] - n[0] >= 0.065]


def bassline(x, env, notes):
    """Track a single low fundamental instead of playing its higher harmonics."""
    mat = guide(notes, len(env), 25, 52)
    y = signal.resample_poly(x, 1, 16)
    y = np.pad(y, 256)
    bins = np.rint(440 * 2 ** ((np.arange(25, 53) - 69) / 12) * 4096 / (44100 / 16)).astype(int)
    for i in range(0, len(env), 512):
        fr = y[
            np.rint(np.arange(i, min(i + 512, len(env))) * 441 / 16).astype(int)[:, None]
            + np.arange(400)
            + 56
        ]
        s = abs(np.fft.rfft(fr * np.hanning(400), 4096))
        s = s / (s.max(axis=1, keepdims=True) + 1e-5)
        mat[i : i + len(fr)] += 0.62 * s[:, bins] + 0.2 * s[:, 2 * bins] + 0.12 * s[:, 3 * bins]
    # The upper partials of a bass guitar can be stronger than the root.
    mat[:, 12:] *= 0.67
    mat[:, 18:] *= 0.78
    mat[:, :16] += 0.28 * mat[:, 12:]
    mat = ndimage.gaussian_filter1d(mat, 5, axis=0)
    prior = np.zeros(mat.shape[1])
    path = np.empty_like(mat, dtype=np.int16)
    for i, frame in enumerate(mat):
        best = prior.argmax()
        path[i] = np.where(prior >= prior[best] - 2.9, np.arange(len(prior)), best)
        prior = prior[path[i]] - 2.9 * (path[i] != np.arange(len(prior))) + frame
    p = np.zeros(len(mat), int)
    best = int(prior.argmax())
    for i in reversed(range(len(p))):
        p[i] = best + 25
        best = int(path[i, best])
    level = ndimage.gaussian_filter1d(env, 2)
    ref = max(0.0001, np.percentile(level, 99))
    p[level < max(0.002, ref * 0.051)] = 0
    onsets = signal.find_peaks(
        level - ndimage.minimum_filter1d(level, 10), distance=12, prominence=0.18 * ref
    )[0]
    cuts = [0, *list(np.flatnonzero(np.diff(p)) + 1), len(env)]
    out = []
    for l, r in zip(cuts, cuts[1:]):
        if not p[l] or r - l < 7:
            continue
        attacks = [l]
        for t in onsets[(onsets > l + 12) & (onsets < r - 9)]:
            if t - attacks[-1] >= 15:
                attacks.append(int(t) - 2)
        for a, b in zip(attacks, attacks[1:] + [r]):
            vel = int(np.clip(42 + 64 * (level[a:b].max() / ref) ** 0.6, 38, 120))
            out.append([a / 100, b / 100, int(p[l]), vel])
    return out


def analyse(folder, words, assets, progress, predict=None):
    from singing import dictionary
    from harmonies import backing_score, wide_vowels, melody

    backing = []
    choir = []
    articulations = []

    predict = predict or detector()
    score = {}
    import balance

    markings = {}
    strengths = {}
    phrases = []
    for i, name in enumerate(("bass", "drums", "guitar", "piano", "other", "vocals")):
        progress(i, name)
        src = folder / (name + ".flac")
        x = read(src)
        if len(x) < 4410:
            raise ValueError("Choose a clip longer than 0.1 seconds.")
        env = envelope(x)
        markings[name] = balance.dynamics(x)
        strengths[name] = round(float(np.percentile(env, 99.5)), 5)
        if name == "bass":
            events = bassline(x, env, predict(src))
        elif name == "drums":
            events = drums(x)
        elif name == "vocals":
            raw = predict(src) if words else []
            # An instrumental or audio-only rebuild has no words to pronounce.
            phones = dictionary(assets / "cmudict.dict") if words else {}
            phrases, events = vocal_score(x, raw, words, phones)
            phrases, backing, events, guide_notes = backing_score(phrases, raw, score, events)
            choir = wide_vowels(phrases, src)
            if backing or choir:
                score["backing"] = sorted(guide_notes + [n for q in choir for n in melody(q)])
                strengths["backing"] = strengths["vocals"]
        else:
            events = polyphony(name, env, predict(src))
        if name == "guitar":
            import guitar

            events, articulations = guitar.refine(x, events, env)
        score[name] = events
    return dict(
        notes=score,
        levels=strengths,
        dynamics=markings,
        phrases=phrases,
        backing=backing,
        choir=choir,
        articulations=articulations,
        frames=len(x),
    )


def reinforce_lead(notes, path):
    """Use a timed Song lead to resolve repeated keyboard attacks only where the stem agrees."""
    import mido

    starts = {}
    lead = []
    time = 0.0
    for e in mido.MidiFile(path):
        time += e.time
        if e.type not in ("note_on", "note_off") or e.channel != 3:
            continue
        if e.type == "note_on" and e.velocity:
            starts[e.note] = time
        elif e.note in starts:
            a = starts.pop(e.note)
            b = min(a + 2.5, time)
            supported = [
                v
                for x, y, p, v in notes
                if e.note == p
                and x < min(a + 0.19, b)
                and y > a - 0.04
                and (x >= a - 0.16 or y >= a + 0.045)
            ]
            if b - a > 0.06 and supported and max(supported) >= 44:
                lead.append(
                    [round(a, 4), round(b, 4), e.note, min(118, round(77 + 0.36 * max(supported)))]
                )
    out = []
    for a, b, p, v in notes:
        nearby = [n for n in lead if n[0] < b + 0.025 and n[1] > a - 0.025]
        if any(n[2] == p for n in nearby):
            continue
        if nearby:
            v = max(20, round(0.68 * v))
        out.append([a, b, p, v])
    return sorted(out + lead), len(lead)
