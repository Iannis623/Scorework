"""Descriptive comparisons for an original and its locally reconstructed take."""

from contextlib import ExitStack
import numpy as np
from scipy import fft
import soundfile as sf

RATE = 44100
BLOCK = RATE // 10
WINDOW = np.hanning(BLOCK).astype("f")
PITCH = np.rint(440 * 2 ** ((np.arange(28, 100) - 69) / 12) * 16384 / RATE).astype(int)


def block_features(x):
    """Spectral shape and pitch classes for non-overlapping 100 ms frames."""
    y = x.reshape(-1, BLOCK) * WINDOW
    power = abs(fft.rfft(y, n=16384)[:, PITCH]) ** 2
    chroma = power.reshape(-1, 6, 12).sum(axis=1)
    bands = np.linalg.norm(fft.rfft(y)[:, :2160].reshape(-1, 180, 12), axis=2)
    return bands, chroma


def cosine(a, b):
    return np.sum(a * b, axis=1) / np.maximum(
        1e-14, np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1)
    )


def width(sums, n):
    if not n:
        return None
    var = np.maximum(0, sums[2:] / n - (sums[:2] / n) ** 2)
    if var[0] < 1e-13:
        return None
    return round(float(np.sqrt(var[1] / var[0])), 5)


def compare(original, master):
    """Do not turn this source-guided comparison into an accuracy percentage."""
    midside = np.zeros((2, 4))
    rms = [[], []]
    pitch = []
    spectra = []
    frames = 0
    with ExitStack() as stack:
        inputs = [stack.enter_context(sf.SoundFile(p)) for p in (original, master)]
        if (
            len({(f.frames, f.channels, f.samplerate) for f in inputs}) != 1
            or inputs[0].channels != 2
            or inputs[0].samplerate != RATE
        ):
            raise ValueError("The comparison requires synchronized stereo tracks.")
        for _ in range(0, len(inputs[0]), 64 * BLOCK):
            data = []
            for j, f in enumerate(inputs):
                x = f.read(64 * BLOCK, dtype="float32")
                mid = x.mean(axis=1)
                side = 0.5 * (x[:, 0] - x[:, 1])
                midside[j] += [
                    mid.sum(dtype="d"),
                    side.sum(dtype="d"),
                    (mid**2).sum(dtype="d"),
                    (side**2).sum(dtype="d"),
                ]
                rms[j].append(
                    np.sqrt(
                        np.mean(
                            mid[: len(x) // 441 * 441].reshape(-1, 441) ** 2, axis=1
                        )
                    )
                )
                if len(x) >= BLOCK:
                    data.append(block_features(mid[: len(x) // BLOCK * BLOCK]))
            frames += len(x)
            if data:
                spectra.append(cosine(data[0][0], data[1][0]))
                pitch.append(cosine(data[0][1], data[1][1]))
    a, b = map(np.concatenate, rms)
    stats = dict(
        seconds=round(frames / RATE, 5),
        reference_width=width(midside[0], frames),
        output_width=width(midside[1], frames),
        level_correlation=None,
        spectral_cosine=None,
        pitch_class_cosine=None,
    )
    if len(a) > 1 and min(a.std(), b.std()) > 1e-7:
        stats["level_correlation"] = round(float(np.corrcoef(a, b)[0, 1]), 5)
    if pitch:
        levels = np.linalg.norm(
            a[: len(a) // 10 * 10].reshape(-1, 10), axis=1
        ) / np.sqrt(10)
        mask = levels > max(0.0003, np.percentile(levels, 99) * 0.1)
        if mask.any():
            stats["spectral_cosine"] = round(
                float(np.concatenate(spectra)[mask].mean()), 5
            )
            stats["pitch_class_cosine"] = round(
                float(np.concatenate(pitch)[mask].mean()), 5
            )
    return stats


def review(original, master, report, out):
    values = compare(original, master)
    report["mix_comparison"] = values

    def fmt(x, digits=5):
        return "Unavailable" if x is None else f"{x:.{digits}f}"

    secs = round(values["seconds"])
    recovery = report.get("cue_recovery", {})
    mp3 = report.get("mp3_peak_dbtp")
    lines = [
        "Scorework   /   Full stereo reconstruction",
        "",
        f"Length    {secs // 60}:{secs % 60:02}    ·    {report['frames']:,} stereo frames at 44.1 kHz",
        "Reference    " + report["balance_reference"],
        "Vocal guide    " + report.get("voice", "None"),
        f"Lyrics    {report.get('lyrics_source', 'Audio only')}",
        "",
        "Audio comparison",
        f"Spectral cosine                 {fmt(values['spectral_cosine'])}",
        f"Pitch-class cosine              {fmt(values['pitch_class_cosine'])}",
        f"Level correlation               {fmt(values['level_correlation'])}",
        f"Stereo width, reference         {fmt(values['reference_width'])}",
        f"Stereo width, reconstruction    {fmt(values['output_width'])}",
        "",
        "The recording supplies frequency magnitudes. Similarity on these measures",
        "is expected. They do not measure singer identity, lyric or note accuracy.",
        "Spectral and pitch comparisons average active 100 ms windows. Level",
        "correlation uses 10 ms RMS. Width is the side-to-mid standard deviation ratio.",
        "",
        "Output levels",
        f"FLAC    {fmt(report.get('integrated_lufs'), 1)} LUFS    {fmt(report['true_peak_dbtp'], 1)} dBTP",
    ]
    if mp3 is not None:
        lines.append(
            f"MP3     {fmt(report.get('mp3_lufs'), 1)} LUFS    {fmt(mp3, 1)} dBTP"
        )
    if recovery:
        lines += [
            "",
            "Automatic lyric review",
            f"Estimated words from repeats    {recovery.get('repeat_words', 0)}",
            f"Words from a second listen      {recovery.get('retry_words', 0)}",
            f"Words revised across repeats    {recovery.get('consensus_words', 0)}",
        ]
        if recovery.get("retimed_words"):
            lines.append(f"Words retimed from repeats     {recovery['retimed_words']}")

        def stamp(t):
            t = round(100 * t)
            return f"{t // 6000}:{(t % 6000) / 100:05.2f}"

        for key, label in (
            ("review_ranges", "Possible gap"),
            ("estimated_ranges", "Recovered words"),
            ("sustained_ranges", "Possible held note"),
        ):
            for a, b in recovery.get(key, []):
                lines.append(f"{stamp(a)} – {stamp(b)}    {label}")
        lines += [
            "",
            "Open Edit vocals to check these passages. Use Latest take to load this take’s text.",
        ]
    if report.get("warnings"):
        lines += ["", "Notes", *report["warnings"]]
    (out / "Stereo review.txt").write_text("\n".join(lines) + "\n")
