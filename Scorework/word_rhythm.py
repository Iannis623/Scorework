"""Small, reversible changes to the sung rhythm on a fixed band timeline."""

import numpy as np
from scipy import signal
import soundfile as sf

from singing import RATE
import word_review
import word_flow
from word_voice import smoothstep


def warp(tracks, x, y):
    """Align the same grains for both channels of every vocal stem.

    x/y are the original/new word boundaries relative to the local block.
    A short search on the combined singer keeps adjacent vowel cycles in
    phase. Positions always refer back to the requested warp, never to the
    previous grain, so timing errors cannot accumulate across the song.
    """
    n = len(tracks[0])
    if tuple(x) == tuple(y):
        return tracks
    if not all(0 <= a < b <= n for a, b in (x, y)):
        raise ValueError("Check the timing limits for the selected word.")
    data = np.column_stack(tracks).astype("f", copy=False)
    reference = data.mean(1)
    # One period down to about 65 Hz at the original sample rate.
    hop = min(round(0.016 * RATE), n // 6)
    if hop < 32:
        raise ValueError("The vocal is too short to change its phrasing.")
    drift = round(hop * 0.53)
    # Reference the overlap to both stereo channels for wide, soft doubles.
    power = np.r_[0.0, np.cumsum(reference.astype("d") ** 2)]
    out = data.copy()
    angle = np.arange(hop) * (np.pi / hop)
    blend = (0.5 - 0.5 * np.cos(angle)).astype("f")[:, None]
    centers = np.arange(2 * hop, n - hop + 1, hop)
    target = np.interp(centers, (0, *y, n), (0, *x, n)) - hop
    last = 0
    for at, src in zip(centers - hop, target):
        # The first and last hops cross back to the unmodified vocal.
        src = int(np.clip(round(src), 0, n - 2 * hop))
        a = max(src - drift, 0)
        b = min(src + drift + 1, n - 2 * hop + 1)
        if (
            b <= a
            or (x[0] and at + hop <= x[0] and x[0] == y[0])
            or (at >= x[1] and x[1] == y[1])
        ):
            offset = at
        else:
            tail = reference[last + hop : last + 2 * hop]
            energy = power[last + 2 * hop] - power[last + hop]
            if energy < 1.0e-10:
                offset = src
            else:
                prod = signal.correlate(
                    reference[a : b + hop - 1], tail, mode="valid", method="fft"
                )
                norm = (energy + power[a + hop : b + hop] - power[a:b]) * 0.5
                cost = 0.095 * ((np.arange(a, b) - src) / drift) ** 2
                offset = a + int(np.argmax(prod / np.maximum(norm, 1.0e-10) - cost))
        u = slice(at, at + hop)
        out[u] += (data[offset : offset + hop] - out[u]) * blend
        out[at + hop : at + 2 * hop] = data[offset + hop : offset + 2 * hop]
        last = offset
    # Anchor the outer transitions even when the block isn't a multiple
    # of the grain size. Do not mix the original word back into a new one.
    if len(centers):
        u = slice(centers[-1], centers[-1] + hop)
        out[u] += (data[u] - out[u]) * blend
    return list(np.split(out, len(tracks), axis=1))


def metadata(cut, plan):
    _, _, a, b, u, v = plan
    cut["sung_span"] = [u / RATE, v / RATE]
    cut["applied_ms"] = [
        round(1000 * frames / RATE) for frames in (u - a, v - u - (b - a))
    ]


def placed(tracks, start, plan):
    """Rephrase the generated vocal stems on the exact new word clock."""
    lo, hi, a, b, u, v = plan
    section = slice(lo - start, hi - start)
    parts = warp([t[section] for t in tracks], (a - lo, b - lo), (u - lo, v - lo))
    for track, part in zip(tracks, parts):
        track[section] = part


def finish(master, parts, old, gain, cut, limit, plan):
    """Smooth changes in level at the original time, exclusively on voices."""
    lo, hi, a, b, u, v = plan
    metadata(cut, plan)
    raw = sum(parts)
    band = master - gain * old
    mask = np.ones(hi - lo, dtype="f")
    if a > lo:
        mask *= smoothstep(np.arange(hi - lo), 0, min(a - lo, round(0.024 * RATE)))
    if hi > b:
        mask *= smoothstep(
            np.arange(hi - lo)[::-1], 0, min(hi - b, round(0.024 * RATE))
        )
    limited = limit(band, raw, old, gain, mask)

    def flow(audio):
        return word_review.error_db(master, master + gain * (audio - old), 0, hi - lo)

    levels = flow(limited)
    for _ in range(2):
        if not word_flow.needs_ride(levels):
            break
        trial = word_flow.ride(old, limited, mask, band / gain)
        trial = limit(band, trial, old, gain, mask)
        trial_levels = flow(trial)
        if not word_flow.smoother(levels, trial_levels):
            break
        limited, levels = trial, trial_levels
        cut["rhythm_balanced"] = True
    limited[mask == 0] = old[mask == 0]
    # Keep both singer faders proportional where gain moved. Send the
    # nonlinear, sub-sample peak correction to the centre lead only.
    if len(parts) > 1:
        scale = np.sum(raw * limited, axis=1) / np.maximum(
            1.0e-10, np.sum(raw * raw, axis=1)
        )
        scale = np.where(
            np.sum(raw * raw, axis=1) < 1.0e-10, 1.0, np.clip(scale, 0.0, 2.5)
        )
        parts[1] *= scale[:, None]
        parts[0] = limited - parts[1]
    else:
        parts[0] = limited
    return [master + (sum(parts) - old) * gain, *parts]


def apply(paths, gain, cut, limit, plan, prior=None, checker=None):
    """Reshape only the singer around a word, retaining every instrument."""
    frames = sf.info(paths[0]).frames
    lo, hi, a, b, u, v = plan
    if prior and not lo <= prior[0] < prior[1] <= hi:
        raise ValueError("This word needs more room for its release.")
    start = max(0, min(lo, u - round(1.30 * RATE)))
    stop = min(frames, max(hi, v + round(1.18 * RATE)))
    block = slice(lo - start, hi - start)
    tracks = [
        sf.read(p, start=start, stop=stop, dtype="float32", always_2d=True)[0]
        for p in paths
    ]
    master = tracks[0].copy()
    old = sum(t[block] for t in tracks[1:])
    if prior is not None:
        m, n, sounds = prior
        for track, sound in zip(tracks[1:], sounds[1:]):
            track[m - start : n - start] = sound
    else:
        cut["style"] = "sheet rhythm"
    placed(tracks[1:], start, plan)
    parts = [t[block] for t in tracks[1:]]
    audio = finish(master[block], parts, old, gain, cut, limit, plan)
    for track, part in zip(tracks, audio):
        track[block] = part
    if any(not np.isfinite(t).all() or abs(t).max() >= 1.0 for t in audio):
        raise ValueError("Insufficient headroom. Try a smaller phrasing adjustment.")
    cut["flow"] = word_review.error_db(master, tracks[0], lo - start, hi - start)
    for key in ("voice_fit", "direct_fit", "recognized", "checks", "melody_check"):
        if key in cut:
            cut["before_rhythm_" + key] = cut.pop(key)
    if checker is not None and not cut.get("pitch_only"):
        cut["recognized"] = checker.audit(
            sum(tracks[1:]), tracks[0], u - start, v - start, cut["new"]
        )
    return lo, hi, audio
