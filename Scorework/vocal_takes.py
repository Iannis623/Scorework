"""Check short generated lead lines against their lyrics without prompting ASR."""

import hashlib
import json
from pathlib import Path
import tempfile

# These singers can retrieve the exact chosen waveform from their phrase
# cache. A new performance has its own arrangement, including the take choice.
SINGERS = frozenset(("studio", "clear", "chiaki", "rvc_full", "rvc_lite", "rvc_rich"))


def enabled(request):
    return (
        request.get("mode") == "Generate"
        and request.get("compare_takes")
        and request.get("lyrics", True)
        and not request.get("full_stereo")
        and request.get("singer") in SINGERS
    )


def batches(phrases):
    """Keep the reader's temporary audio under two minutes, including breaths."""
    from singing import FPS

    pending = []
    seconds = 0.0
    for index, phrase in enumerate(phrases):
        if phrase.get("role") in ("response", "harmony") or phrase.get("response"):
            continue
        units = phrase["units"]
        duration = sum(n for _, n in units) / FPS
        if not (0.45 <= duration <= 10 and 1 <= len(units) <= 36):
            continue
        if len(pending) >= 24 or seconds + duration + 0.6 > 119:
            yield pending
            pending = []
            seconds = 0.0
        pending.append((index, phrase, duration))
        seconds += duration + 0.6
    if pending:
        yield pending


def consistent(original, other):
    """Keep the level and the run of strong syllables, even on a better reading."""
    import numpy as np

    if original.shape != other.shape or other.ndim != 1 or not np.isfinite(other).all():
        return False
    # Compare 80 ms envelopes. Guard against missing words and long dropouts.
    block = 3528
    size = len(other) // block * block
    if not size:
        return False
    levels = np.stack((original[:size], other[:size])).reshape(2, -1, block)
    a, b = np.sqrt(np.mean(np.square(levels), axis=2))
    left, right = np.linalg.norm(a), np.linalg.norm(b)
    if left < 1e-5 or not 0.63 * left <= right <= 1.58 * left:
        return False
    missing = (a > 0.15 * a.max()) & (b < 0.08 * a)
    return bool(a @ b >= 0.82 * left * right and not (missing[1:] & missing[:-1]).any())


def read(clips, app, backend, notify):
    """Read each line separately. Pass only the sound and its time span."""
    import numpy as np
    import soundfile as sf
    from singing import RATE
    import word_listen

    windows = []
    with tempfile.TemporaryDirectory(prefix="scorework-takes-") as temp:
        path = Path(temp) / "vocals.flac"
        with sf.SoundFile(path, "w", RATE, 1, subtype="PCM_24") as stream:
            pos = 0
            for wave in clips:
                stream.write(wave / max(1.0, float(np.max(np.abs(wave)))))
                windows.append((pos / RATE, (pos + len(wave)) / RATE))
                # Put the next line on a 10 ms boundary. Resampling to
                # 16 kHz must give the same input even when a cached line
                # drops out of this batch. The pad is outside both windows.
                gap = 441 + (-len(wave)) % 441
                stream.write(np.zeros(gap, dtype="f"))
                pos += len(wave) + gap
        rows = word_listen.check(path, app, notify, backend, windows=windows)
    if len(rows) != len(windows) or any(
        not isinstance(row, dict) or not isinstance(row.get("text"), str)
        or (row.get("start"), row.get("end")) != window
        for row, window in zip(rows, windows)
    ):
        raise ValueError("The lyric reader returned incomplete lines.")
    return [row["text"] for row in rows]


def errors(phrase, heard):
    import lyric_rhythm
    import word_edits

    text = " ".join(lyric_rhythm.spoken(w) for w, _ in phrase["units"])
    return word_edits.comparison(text, lyric_rhythm.spoken(heard))["wer"]


def previous_scores(previous):
    """The last performance can save listening time on an unchanged line."""
    if not previous:
        return {}
    path = previous / "Performance.json"
    try:
        if not path.is_symlink() and path.stat().st_size <= 12_000_000:
            report = json.loads(path.read_text(encoding="utf-8"))
            scores = report["vocal_takes"]["scores"]
            if isinstance(scores, dict):
                return scores
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        pass
    return {}


def reader_id(app, backend):
    import word_listen

    receipt = Path(app) / "models/performance" / word_listen.MODEL / "installed.json"
    try:
        model = receipt.stat()
    except OSError:
        return None
    return ("take-v2", word_listen.VERSION, backend, model.st_size, model.st_mtime_ns,
            word_listen.reader_stamp(app, backend))


def compare(phrases, singer, app, backend, notify, warnings, *, previous=None):
    """Only make another take for unclear lines. Never revise the score or lyrics."""
    stats = dict(checked=0, compared=0, alternate=0, review_ranges=[])
    reader = reader_id(app, backend)
    saved = previous_scores(previous) if reader else {}

    def measure(clips):
        # An edit changes the expected words, sound or both. Never reuse
        # a reading on the basis of a timestamp or a filename alone.
        loss, keys = {}, {}
        if reader:
            for i, (q, wave) in clips.items():
                context = json.dumps([reader, q["start"], q["units"]])
                digest = hashlib.sha256(context.encode())
                digest.update(wave.tobytes())
                key = keys[i] = digest.hexdigest()
                old = saved.get(key)
                if type(old) in (float, int) and 0 <= old <= 100:
                    loss[i] = old
                    stats["reused"] = stats.get("reused", 0) + 1
        missing = [i for i in clips if i not in loss]
        if missing:
            heard = read((clips[i][1] for i in missing), app, backend, notify)
            for i, text in zip(missing, heard):
                loss[i] = errors(clips[i][0], text)
        if keys:
            stats.setdefault("scores", {}).update({keys[i]: value for i, value in loss.items()})
        return loss

    try:
        for batch in batches(phrases):
            first = {}
            for i, phrase, _ in batch:
                notify(f"Singing the lead   ·   {i + 1} of {len(phrases)}")
                first[i] = (phrase, singer.sing(phrase))
            loss = measure(first)
            stats["checked"] += len(batch)
            retry = {}
            for i, phrase, _ in batch:
                if loss[i] == 0:
                    continue
                notify(f"Trying clearer pronunciation   ·   {i + 1} of {len(phrases)}")
                take = dict(phrase, vocal_take=2)
                wave = singer.sing(take)
                if consistent(first[i][1], wave):
                    retry[i] = (take, wave)
            if retry:
                for i, score in measure(retry).items():
                    stats["compared"] += 1
                    if score < loss[i] and score <= 0.5:
                        phrases[i] = retry[i][0]
                        stats["alternate"] += 1
                        loss[i] = score
            for i, phrase, length in batch:
                if loss[i] >= 0.4:
                    start = phrase["start"]
                    stats["review_ranges"].append([start, round(start + length, 3)])
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        warnings.append("Kept the first takes for unchecked vocal lines. " + str(exc))
    return stats
