"""Cross-check low confidence English words with a second decode at a lower pitch."""

import re
from difflib import SequenceMatcher
from scipy import signal


def key(w):
    return re.sub("[^a-z]", "", w["word"].lower())


def reconcile(first, second, spans):
    out = []
    match = SequenceMatcher(
        None, list(map(key, first)), list(map(key, second)), autojunk=False
    )
    for op, a, b, c, d in match.get_opcodes():
        old = first[a:b]
        new = second[c:d]
        if op == "replace" and len(old) <= 6 and len(new) <= len(old) + 2:
            # Keep repeated responses when one pass collapsed them.
            for length in range(min(len(old) - 1, a), 1, -1):
                if list(map(key, old[:length])) == list(
                    map(key, first[a - length : a])
                ):
                    out.extend(old[:length])
                    old = old[length:]
                    new = [dict(w) for w in new]
                    new[0]["start"] = max(new[0]["start"], old[0]["start"])
                    new[0]["end"] = max(new[0]["end"], new[0]["start"] + 0.06)
                    break
            low = min(w["confidence"] for w in old)
            avg = sum(w["confidence"] for w in new) / len(new)
            if (
                low < 0.69
                and avg >= max(0.44, low + 0.09)
                and abs(old[0]["start"] - new[0]["start"]) < 1.6
                and abs(old[-1]["end"] - new[-1]["end"]) < 2.1
            ):
                old = new
        elif (
            op == "insert"
            and len(new) <= 3
            and all(w["confidence"] > 0.37 for w in new)
        ):
            gap = (
                first[a - 1]["end"] if a else 0,
                first[b]["start"] if b < len(first) else float("inf"),
            )
            if (
                gap[1] - gap[0] > 1.2
                and new[0]["start"] > gap[0] - 0.12
                and new[-1]["end"] < gap[1] + 0.05
                and any(x <= new[0]["start"] <= y for x, y in spans)
            ):
                old = new
        out.extend(old)
    ordered = []
    for word in out:
        w = dict(word)
        if ordered:
            w["start"] = max(w["start"], ordered[-1]["start"])
            w["end"] = max(w["end"], round(w["start"] + 0.06, 3))
        ordered.append(w)
    return ordered


def decode(result, scale, left, start, end):
    words = []
    for segment in result["segments"]:
        if segment["avg_logprob"] < -1.2 or segment["compression_ratio"] > 2.45:
            continue
        for w in segment["words"]:
            a = max(start - 0.12, left + scale * w["start"])
            b = min(end + 0.2, left + scale * w["end"])
            if not re.search("[a-zA-Z]", w["word"]) or a >= end + 0.04 or b < start:
                continue
            words.append(
                dict(
                    word=w["word"].strip(),
                    start=round(float(a), 3),
                    end=round(float(max(b, a + 0.06)), 3),
                    confidence=round(float(w["probability"]), 3),
                )
            )
    return words


def verify(first, x, spans, model_path, title, progress, mix=None):
    import lyrics, whisper

    model = whisper.load_model(str(model_path), device="cpu")
    intervals = list(lyrics.chunks([s for s in spans if s[1] - s[0] > 0.7]))
    second = []
    for i, (l, r) in enumerate(intervals):
        progress(i, len(intervals) * (3 if mix is not None else 1))
        left = max(0, l - 0.5)
        seg = signal.resample_poly(
            x[round(left * 16000) : round((r + 0.5) * 16000)], 100, 86
        )
        res = model.transcribe(
            seg,
            language="en",
            fp16=False,
            beam_size=4,
            condition_on_previous_text=False,
            temperature=0,
            word_timestamps=True,
            initial_prompt=title
            + ". Song lyrics including background vocals in parentheses.",
        )
        second.extend(decode(res, 0.86, left, l, r))
    baseline = reconcile(first, lyrics.clean(second, spans), spans)
    if mix is None:
        return baseline
    import song_memory

    candidates = []
    for run, (scale, amount) in enumerate(((0.94, 0.42), (0.82, 0.18)), 1):
        blend = x * (1 - amount) + amount * mix
        extra = []
        for i, (l, r) in enumerate(intervals):
            progress(i + run * len(intervals), 3 * len(intervals))
            left = max(0, l - 0.5)
            seg = signal.resample_poly(
                blend[round(left * 16000) : round((r + 0.5) * 16000)],
                100,
                round(scale * 100),
            )
            result = model.transcribe(
                seg,
                language="en",
                fp16=False,
                beam_size=5,
                condition_on_previous_text=False,
                temperature=0,
                word_timestamps=True,
                initial_prompt=title
                + ". English song lyrics with backing vocals and echoes.",
            )
            extra.extend(decode(result, scale, left, l, r))
        candidates.append(lyrics.clean(extra, spans))
    return song_memory.learn(song_memory.agree(baseline, candidates), x)


def check(words, voice, spans, app, source, title, progress):
    import json, subprocess
    import whisper

    model = app / "models/large-v3-turbo.pt"
    if not model.is_file() or not words:
        return words
    metadata = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-show_entries",
            "format_tags=artist",
            "-of",
            "json",
            str(source),
        ],
        capture_output=True,
        timeout=12,
    )
    if metadata.returncode == 0:
        artist = (
            json.loads(metadata.stdout)
            .get("format", {})
            .get("tags", {})
            .get("artist", "")
        )
        if artist:
            title = artist[:80] + " - " + title
    import numpy as np

    x = whisper.load_audio(str(voice))
    mix = None
    from pathlib import Path

    if Path(source).is_file():
        try:
            raw = whisper.load_audio(str(source))
            if abs(len(raw) - len(x)) < 8000:
                mix = np.pad(raw, (0, max(0, len(x) - len(raw))))[: len(x)]
        except (RuntimeError, OSError):
            pass
    return verify(words, x, spans, model, title, progress, mix)
