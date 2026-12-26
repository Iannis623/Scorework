"""Recheck the audition sent to the speakers without exporting the song."""

import base64
import io
import json
import math
import sys

import numpy as np
import soundfile as sf
import model_store
import word_audit
import word_edits

RATE = 44100
LAYERS = ("before", "before_voice", "mix", "voice", "isolated")


def decode(encoded):
    with sf.SoundFile(io.BytesIO(base64.b64decode(encoded, validate=True))) as f:
        if (f.format, f.subtype, f.samplerate, f.channels) != (
            "WAV",
            "PCM_16",
            RATE,
            2,
        ):
            raise ValueError("This check requires synchronized stereo clips.")
        if not 0 < len(f) <= 38 * RATE:
            raise ValueError("Choose a shorter clip.")
        return f.read(dtype="float32", always_2d=True)


def limits(item, total):
    a, b, u, v = item["limits"]
    if not (
        all(type(i) is int for i in (a, b, u, v))
        and 0 <= a < b <= total
        and 0 <= u < v <= total
    ):
        raise ValueError("The chosen word lies outside the clip.")
    if max(b - a, v - u) > 12 * RATE:
        raise ValueError("Use a word or a phrase of up to 12 seconds.")
    return a, b, u, v


def voice_score(item, data, speaker):
    total = len(data["mix"])
    a, b, u, v = limits(item, total)
    left = max(0, min(a, u) - round(1.30 * RATE))
    right = min(total, max(b, v) + round(1.18 * RATE))
    scope = slice(left, right)
    recording = data["isolated"]
    edited = data["voice"]
    return dict(
        word=word_audit.compare(speaker, recording[a:b], edited[u:v]),
        context=word_audit.compare(speaker, recording[scope], edited[scope]),
    )


def assess(request, speaker=None, reader=None, *, read_clips=None):
    """Verify all audible changes in one pass, without prompting the reader."""
    data = {key: decode(request[key]) for key in LAYERS}
    if len({v.shape for v in data.values()}) != 1:
        raise ValueError("These clips have different lengths.")
    total = len(data["mix"])
    parts = request.get("changes", [request])
    focus = request.get("focus", 0)
    if not (1 <= len(parts) <= 6 and type(focus) is int and 0 <= focus < len(parts)):
        raise ValueError("Select one to six consecutive lyric edits.")
    spans = [limits(p, total) for p in parts]
    if any(x[3] > y[2] for x, y in zip(spans, spans[1:])):
        raise ValueError("These words overlap. Review the timing.")
    scores = [voice_score(p, data, speaker) for p in parts]
    edited = data["voice"]
    levels = float(request["band_gain"]), float(request["solo_gain"])
    if not all(math.isfinite(g) and g > 0 for g in levels):
        raise ValueError("Invalid preview level.")
    ratio = levels[0] / levels[1]
    if not math.isfinite(ratio) or ratio <= 0:
        raise ValueError("Invalid preview level.")
    # Four independently rounded PCM16 signals. Use their joint error
    # bound, with a small allowance for single-precision summing.
    error = (data["mix"] - data["before"]) - ratio * (edited - data["before_voice"])
    peak = float(np.max(abs(error)))
    result = dict(band=peak <= (2 * (1.0 + ratio) / 32768 + 1.9e-6), residual=peak)
    targets = [i for i, p in enumerate(parts) if word_edits.check_english(p)]
    if (reader is not None or read_clips is not None) and targets:
        # A nearby edit can change the transcript. Read the actual line,
        # then match complete words in order, even for repeated lyrics.
        a, b, u, v = spans[targets[0]]
        left = max(0, min(a, u) - round(1.30 * RATE))
        end = spans[targets[-1]]
        right = min(total, max(end[1], end[3]) + round(1.18 * RATE))
        import word_line
        import word_review

        # Show the actual free readings to the listener. These strings are
        # returned to the open player only. They never enter the disk cache.
        words = [parts[i]["new"] for i in targets]
        clips = [data["mix"][left:right], edited[left:right]]
        clips.extend(edited[slice(*spans[i][2:])] for i in targets)
        if read_clips is not None:
            texts, result["backend"] = read_clips(clips)
        else:
            texts = [reader.decode(x) for x in clips]
        mix_text, vocal_text, *alone = texts
        mix = word_line.matched(mix_text, words)
        vocal = word_line.matched(vocal_text, words)
        mix_extra = word_line.excess(mix_text, words)
        vocal_extra = word_line.excess(vocal_text, words)
        for j, i in enumerate(targets):
            alone_text = alone[j]
            # Share the exact sample boundaries with the player. A timing
            # change can move this word relative to its original position.
            scores[i]["listening_frames"] = [left, right, *spans[i][2:]]
            scores[i]["readings"] = dict(
                mix=mix_text, vocal=vocal_text, alone=alone_text
            )
            scores[i]["recognized"] = dict(
                mix=mix[j],
                vocal=vocal[j],
                alone=word_review.exact(alone_text, words[j]),
            )
            extra = {"mix": mix_extra[j], "vocal": vocal_extra[j]}
            if any(extra.values()):
                scores[i]["extra_words"] = extra
        if len(targets) > 1:
            result["line"] = dict(
                count=len(targets), mix_hits=sum(mix), vocal_hits=sum(vocal)
            )
    result.update(scores[focus])
    if len(parts) > 1:
        result["items"] = scores
    return result


def main(app):
    payload = sys.stdin.buffer.read(64 * 1024**2 + 1)
    if len(payload) > 64 * 1024**2:
        raise ValueError("Choose a shorter clip.")
    request = json.loads(payload)
    if request.get("reader") == "qwen":
        import word_listen

        def listen(clips):
            return word_listen.read_clips(app, clips, request.get("backend", "auto"))

        print(json.dumps(assess(request, read_clips=listen), allow_nan=False), flush=True)
        return
    speaker = reader = None
    file = app / "models/performance" / word_audit.SPEAKER
    if model_store.ready(app, "review"):
        import singing

        speaker = singing.onnx(file)
    if (
        any(word_edits.check_english(p) for p in request.get("changes", [request]))
        and model_store.ready(app, "lyrics")
    ):
        import word_review

        reader = word_review.Reader(app, "medium.en")
    print(json.dumps(assess(request, speaker, reader), allow_nan=False), flush=True)


if __name__ == "__main__":
    import engine

    try:
        main(engine.APP)
    except Exception as exc:
        print(json.dumps({"error": str(exc) or type(exc).__name__}), flush=True)
        sys.exit(1)
