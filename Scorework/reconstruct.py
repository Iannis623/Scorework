"""Resynthesize a stem using its time-varying spectrum and a generated phase seed."""

import numpy as np
from scipy import fft
import soundfile as sf

RATE = 44100
WIDTH = {"drums": 1024, "bass": 4096, "other": 4096, "guitar": 2048, "piano": 4096}


def analyze(x, n):
    hop = n // 4
    w = np.hanning(n + 1)[:-1].astype("f")
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::hop]
    return fft.rfft(frames * w, axis=1), w


def project(x, target, w):
    n = len(w)
    hop = n // 4
    phase = fft.rfft(np.lib.stride_tricks.sliding_window_view(x, n)[::hop] * w, axis=1)
    phase *= target / np.maximum(np.abs(phase), 1e-10)
    frames = fft.irfft(phase, axis=1) * w
    out = np.zeros_like(x)
    for i in range(4):
        col = frames[i::4].reshape(-1)
        out[i * hop : i * hop + len(col)] += col
    out *= 2 / 3
    return out


def rebuild(source, seed, n, rng, cycles=8):
    if np.max(np.abs(source)) < 1e-6:
        return np.zeros_like(seed)
    hop = n // 4
    length = len(seed)
    pad = (n, n + (-length) % hop)
    src = np.pad(source, pad)
    y = np.pad(seed, pad)
    # The original phase is discarded. All projections start from the virtual
    # instrument (or neural singer), with independent noise to seed missing bins.
    y += rng.standard_normal(y.shape, dtype=np.float32) * max(
        1e-6, 0.012 * float(y.std())
    )
    z, w = analyze(src, n)
    mag = np.abs(z)
    del z
    a, u = analyze(src, n // 4)
    detail = np.abs(a)
    del a
    prev = None
    for i in range(cycles):
        wave = project(y, mag, w)
        if i % 2 == 1 or i == 0:
            short = project(wave, detail, u)
            wave = 0.47 * wave + 0.53 * short
        y = wave if prev is None else wave + 0.78 * (wave - prev)
        prev = wave
    return wave[n : n + length]


def synth(src, seed, kind):
    if seed.shape != src.shape or seed.ndim != 2 or seed.shape[1] != 2:
        raise ValueError("Expected synchronized stereo stems")
    n = WIDTH[kind]
    out = np.zeros_like(seed)
    rng = np.random.default_rng(8731)
    block = 44100 * 9
    fade = 8192
    for a in range(0, len(src), block):
        start = max(0, a - fade)
        stop = min(a + block + fade, len(src))
        ref = src[start:stop]
        dry = seed[start:stop]
        channels = []
        for sign in [1, -1]:
            x = 0.5 * (ref[:, 0] + sign * ref[:, 1])
            y = 0.5 * (dry[:, 0] + sign * dry[:, 1])
            channels.append(rebuild(x, y, n, rng))
        m, s = channels
        pair = np.column_stack([m + s, m - s])
        if start:
            count = min(2 * fade, len(pair))
            alpha = np.linspace(0, np.pi / 2, count, dtype="f")[:, None]
            pair[:count] = out[start : start + count] * np.cos(alpha) + pair[
                :count
            ] * np.sin(alpha)
        out[start:stop] = pair
    if not np.isfinite(out).all():
        raise ValueError("Non-finite samples during resynthesis")
    return out * min(1.0, 0.965 / max(0.001, float(np.max(abs(out)))))


def band(folder, src, out, score, assets, guide, tell):
    import band_render as r, balance

    for i, kind in enumerate(WIDTH):
        name = r.LABELS[kind] + ".flac"
        tell(45 + 9 * i, "Reconstructing " + r.LABELS[kind])
        audio = synth(
            sf.read(folder / (kind + ".flac"), dtype="float32")[0],
            sf.read(src / name, dtype="float32")[0],
            kind,
        )
        sf.write(out / name, audio, RATE, subtype="PCM_24")
        del audio
    if (src / "Backing.flac").is_file() or score.get("backing") or score.get("choir"):
        tell(90, "Singing the backing parts with CHiAKi")

        def sing(kind):
            x = r.singing(
                score.get(kind, []), score["frames"], assets, lambda j, n: None, guide
            )
            return r.finish(x, "backing", score["levels"]["backing"])

        y = balance.level(
            sing("backing"), score.get("dynamics", {}).get("backing"), "backing"
        )
        y = balance.backing_space(y, score.get("backing", []))
        if score.get("choir"):
            y += 0.81 * sing("choir")
            np.clip(y, -0.98, 0.98, out=y)
        sf.write(out / "Backing.flac", y, RATE, subtype="PCM_24")
