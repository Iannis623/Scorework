"""Re-pitch a generated lead locally while keeping the band's sample clock."""

import subprocess
import numpy as np
from scipy import signal
import soundfile as sf

from singing import RATE
from word_voice import envelope, smoothstep, rms
import word_review
import word_edits
import word_flow


def shifted(audio, semis, *, instrument=False):
    """Shift a stereo performance and align its attacks to the input.

    Rubber Band's real-time path has variable latency. Include context and
    estimate an offset from the energy contours, never from pitch cycles.
    No files are sent to the filter or written to disk.
    """
    if not semis:
        return audio
    if type(semis) is not int or abs(semis) > 24:
        if instrument:
            raise ValueError("This instrument shift exceeds two octaves.")
        raise ValueError(
            "Keep the singer's pitch within two octaves of the written note."
        )
    pad = round(0.25 * RATE)
    x = np.ascontiguousarray(np.pad(audio, ((pad, pad), (0, 0))), dtype="<f4")
    effect = f"rubberband=pitch={2.0 ** (semis / 12.0):.12g}:formant=preserved:channels=together:transients=mixed:detector=soft:pitchq=consistency"
    if instrument:
        effect = effect.replace("formant=preserved", "formant=shifted").replace(
            "detector=soft", "detector=compound"
        )
    fmt = ["-f", "f32le", "-ar", str(RATE), "-ac", "2"]
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        *fmt,
        "-protocol_whitelist",
        "pipe",
        "-i",
        "pipe:0",
        "-af",
        effect,
        *fmt,
        "pipe:1",
    ]
    try:
        job = subprocess.run(cmd, input=x.tobytes(), capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(
            "Could not run the local pitch filter. Check the FFmpeg installation."
        ) from exc
    if job.returncode:
        if instrument:
            raise ValueError(
                "Changing instrument pitches needs local FFmpeg with Rubber Band support."
            )
        raise ValueError(
            "Changing sung pitches requires local FFmpeg with Rubber Band support."
        )
    y = np.frombuffer(job.stdout, dtype="<f4").reshape(-1, 2)
    if len(y) < len(audio) + pad or not np.isfinite(y).all():
        raise ValueError("The pitch filter returned an incomplete vocal.")
    step = 44

    def shape(wave):
        env = envelope(wave, 0.007)[::step]
        return np.diff(np.log(env + max(1.0e-6, np.max(env) * 0.06)))

    a = shape(x)
    b = shape(y)
    corr = signal.correlate(b, a, mode="full")
    lag = signal.correlation_lags(len(b), len(a))
    corr /= max(1.0e-9, np.linalg.norm(a) * np.linalg.norm(b))
    valid = abs(lag) <= 110
    peak = int(np.argmax(np.where(valid, corr - 0.015 * (lag / 110) ** 2, -2.0)))
    offset = lag[peak] * step if corr[peak] > 0.24 else 0
    start = int(np.clip(pad + offset, 0, len(y) - len(audio)))
    return y[start : start + len(audio)].copy()


def bend(lead, left, right, steps):
    """Apply the requested semitone offsets to the local vowel contour."""
    seg = lead[left:right]
    if rms(seg) < 0.00015:
        raise ValueError("No generated singing at this note. Check its word timing.")
    n = len(seg)
    fade = max(1, min(round(0.021 * RATE), n // 5))
    spans = [round(t * n) for t, _ in steps] + [n]
    if min(np.diff(spans)) < 2:
        raise ValueError(
            "These pitch changes are too close. Use fewer notes on the word."
        )
    t = np.arange(n)
    # Share a crossfade across a boundary between successive sung notes.
    steps_mask = [smoothstep(t, 0, fade)]
    for i, edge in enumerate(spans[1:-1], 1):
        reach = max(
            1, min(fade, (edge - spans[i - 1]) // 3, (spans[i + 1] - edge) // 3)
        )
        steps_mask.append(smoothstep(t, edge - reach, edge + reach))
    steps_mask.append(smoothstep(t, n - 1 - fade, n - 1))
    w = {}
    for i, (_, delta) in enumerate(steps):
        if delta:
            w[delta] = w.get(delta, 0.0) + np.maximum(
                0.0, steps_mask[i] - steps_mask[i + 1]
            )
    target = envelope(seg, 0.029)
    # Leave noisy, unvoiced consonants at their original frequency.
    high = signal.sosfilt(
        signal.butter(3, 4600, fs=RATE, btype="high", output="sos"), seg, axis=0
    )
    air = smoothstep(
        envelope(high, 0.008) / (envelope(seg, 0.008) + 1.0e-5), 0.45, 0.82
    )
    out = seg.copy()
    mask = np.zeros(n)
    for delta, weights in w.items():
        y = shifted(lead, delta)[left:right]
        gain = (target + 0.0015) / (envelope(y, 0.029) + 0.0015)
        y *= np.clip(gain, 0.43, 3.8)[:, None]
        mix = weights * (1.0 - 0.97 * air)
        out += (y - seg) * mix[:, None]
        mask += mix
    scale = (target + 0.0002) / (envelope(out, 0.017) + 0.0002)
    out *= 1.0 + np.clip(scale - 1.0, -0.24, 0.33)[:, None] * mask[:, None] * 0.62
    final = lead.copy()
    final[left:right] = out
    return final, np.pad(mask, (left, len(lead) - right))


def apply(paths, gain, cut, limit, prior=None, checker=None):
    """Keep the original or newly sung words and shift only the lead part."""
    a, b = [round(t * RATE) for t in word_edits.audible_span(cut)]
    start = max(0, a - round(1.38 * RATE))
    stop = min(sf.info(paths[0]).frames, b + round(1.24 * RATE))
    left, right = a - start, b - start
    tracks = [
        sf.read(path, start=start, stop=stop, dtype="float32", always_2d=True)[0]
        for path in paths
    ]
    master = tracks[0].copy()
    if prior is not None:
        lo, hi, signals = prior
        for channel, wave in zip(tracks, signals):
            channel[lo - start : hi - start] = wave
    else:
        lo, hi = a, b
        cut["style"] = "sheet pitch"
    mix, old = tracks[:2]
    band = mix - old * gain
    lead, mask = bend(old, left, right, cut["pitch_steps"])
    local = limit(band, lead, old, gain, mask)
    local[mask == 0] = old[mask == 0]
    # A new pitch can leave a hole where the original lead reinforced a
    # harmony. Support the lead only and require a closer level in the mix.
    before = word_review.error_db(mix, mix + (local - old) * gain, left, right)
    if before.get("mean_absolute_db", 0.0) > 0.14:
        candidate = word_flow.support(old, local, mask, band / gain)
        candidate = limit(band, candidate, old, gain, mask)
        candidate[mask == 0] = old[mask == 0]
        after = word_review.error_db(mix, mix + (candidate - old) * gain, left, right)
        if (
            after
            and after["mean_absolute_db"] < before["mean_absolute_db"]
            and after["low_db"] >= before["low_db"]
            and after["high_db"] <= max(0.75, before["high_db"] + 0.2)
        ):
            local = candidate
            cut["pitch_supported"] = True
    levels = word_review.error_db(mix, mix + (local - old) * gain, left, right)
    if word_flow.needs_ride(levels):
        candidate = word_flow.ride(old, local, mask, band / gain)
        candidate = limit(band, candidate, old, gain, mask)
        candidate[mask == 0] = old[mask == 0]
        after = word_review.error_db(mix, mix + (candidate - old) * gain, left, right)
        if word_flow.smoother(levels, after):
            local = candidate
            cut["pitch_supported"] = True
    tracks[0] = mix + (local - old) * gain
    tracks[1] = local
    selected = slice(lo - start, hi - start)
    audio = [t[selected] for t in tracks]
    if any(not np.isfinite(x).all() or abs(x).max() >= 1.0 for x in audio):
        raise ValueError("No headroom for this note. Use a smaller pitch change.")
    cut["flow"] = word_review.error_db(master, tracks[0], lo - start, hi - start)
    for key in ("voice_fit", "direct_fit", "recognized", "checks", "melody_check"):
        if key in cut:
            cut["before_pitch_" + key] = cut.pop(key)
    if checker is not None and not cut.get("pitch_only"):
        cut["recognized"] = checker.audit(
            sum(tracks[1:]), tracks[0], left, right, cut["new"]
        )
    return lo, hi, audio
