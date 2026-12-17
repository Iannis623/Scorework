"""Generate response lines and quiet supporting voices for repeated refrains."""

import numpy as np
from collections import Counter
import re
from scipy import ndimage


def melody(q):
    p = np.asarray(q["pitches"])
    t = np.asarray(q["times"])
    target = ndimage.median_filter(np.rint(p).astype(int), 5)
    cuts = np.r_[0, np.flatnonzero(np.diff(target)) + 1, len(t)]
    start = q["start"]
    for a, b in zip(cuts, cuts[1:]):
        if b - a >= 2:
            yield [
                round(float(start + t[a]), 4),
                round(float(start + t[b - 1] + 0.035), 4),
                int(target[a]),
                74,
            ]


def backing_score(phrases, raw, score, events):
    def signature(q):
        return tuple(re.sub("[^a-z]", "", w.lower()) for w, _ in q["units"])[-2:]

    counts = Counter(signature(q) for q in phrases)
    weights = np.zeros(12)
    chords = []
    for part in ("other", "bass", "guitar", "piano"):
        for a, b, p, v in score[part]:
            weights[p % 12] += v * (b - a)
            chords.append((a, b, p % 12, v))
    weights /= max(weights.max(), 1)
    lead = []
    back = []
    for q in phrases:
        if q["response"]:
            back.append(dict(q, role="response"))
            continue
        lead.append(q)
        start = q["start"]
        times = np.asarray(q["times"]) + start
        p = np.asarray(q["pitches"])
        support = np.zeros((len(times), 3))
        # Prefer observed upper thirds or fifths. Chord tones fill gaps
        # only in repeated lines or lines with a sustained second pitch.
        candidates = np.rint(p[:, None]).astype(int) + [3, 4, 7]
        for a, b, n, v in raw:
            if b < start or a > times[-1] or v < 0.26:
                continue
            hit = ((times >= a) & (times < b))[:, None] & (candidates == n)
            support[hit] = np.maximum(support[hit], v)
        refrain = counts[signature(q)] >= 3 and len(q["units"]) >= 2
        if not refrain and np.sum(support.max(axis=1) > 0.27) * 0.035 < 0.38:
            continue
        color = np.zeros_like(support)
        for a, b, n, v in chords:
            if b < start or a > times[-1]:
                continue
            active = (times >= a - 0.06) & (times <= b + 0.06)
            color += active[:, None] * (candidates % 12 == n) * v / 120
        fit = (
            3.0 * support
            + 0.56 * weights[candidates % 12]
            + 0.32 * np.minimum(color, 1.2)
            - [0, 0.01, 0.46]
        )
        interval = np.array([3, 4, 7])[ndimage.gaussian_filter1d(fit, 3, axis=0).argmax(axis=1)]
        interval = ndimage.median_filter(interval, 7)
        sung = ndimage.gaussian_filter1d(p + interval, 0.9)
        if np.median(sung) > 77:
            sung -= 12
        back.append(
            dict(q, role="harmony", start=round(start + 0.024, 3), pitches=sung.round(2).tolist())
        )

    def is_response(t):
        return any(
            q.get("response") and q["start"] <= t < q["start"] + q["times"][-1] for q in back
        )

    return (
        lead,
        back,
        [e for e in events if not is_response(e[0])],
        sorted([n for q in back for n in melody(q)]),
    )


def wide_vowels(lead, voice_path):
    """Add a low harmony to wide, sustained, isolated choir responses."""
    import soundfile as sf

    with sf.SoundFile(voice_path) as track:
        if track.channels != 2:
            return []
        result = []
        for q in lead:
            if len(q["units"]) != 1 or q["times"][-1] < 1.25:
                continue
            track.seek(round(q["start"] * track.samplerate))
            left, right = track.read(round(q["times"][-1] * track.samplerate), dtype="float32").T
            width = np.linalg.norm(left - right) / max(0.001, np.linalg.norm(left + right))
            if width < 0.41:
                continue
            p = np.array(q["pitches"])
            # Open fifth, with small timing separation from the lead.
            lower = ndimage.gaussian_filter1d(p, 2.0) - 7
            if np.median(lower) < 49:
                lower += 12
            result.append(
                dict(
                    q,
                    role="choir",
                    start=round(q["start"] + 0.033, 3),
                    pitches=lower.round(2).tolist(),
                )
            )
    return result
