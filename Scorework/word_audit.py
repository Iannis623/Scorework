"""Recheck the saved files with separate local models after rendering.

Nothing here affects take selection, mix levels, lyric timing or speaker EQ.
Read-only imports are light enough for Qt. Audio and model code stays in the
offline worker. The review contains scalar values, never voices or embeddings.
"""

from contextlib import ExitStack
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

import model_store
import stem_audio
import word_edits as we

SPEAKER = "voxceleb_resnet34_LM.onnx"
VERSION = "word-review-2"
RATE = 44100


def paths(session, name):
    mix = we.by_name(session, name)
    metadata = mix.with_suffix(".json")
    data = json.loads(metadata.read_text())
    base = data.get("base", "")
    if (
        not we.BASE.fullmatch(base)
        or data.get("original_recording", True)
        or data.get("lead_mode") != "word_studio"
    ):
        raise ValueError("This review needs a Studio words edit with separate vocals.")
    folder = mix.with_suffix("")
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError("The edited vocal folder is unavailable.")
    original = Path(session) / base
    before = [original / stem_audio.GENERATED_MIX, original / "Singing.flac"]
    if (original / "Backing.flac").is_file():
        before.append(original / "Backing.flac")
    after = [mix] + [folder / f.name for f in before[1:]]
    return data, before, after, Path(session) / "vocals.flac"


def identity(session, name, app):
    _, before, after, reference = paths(session, name)
    digest = hashlib.sha256(VERSION.encode())
    digest.update(after[0].with_suffix(".json").read_bytes())
    digest.update(model_store.fingerprint(app, "lyrics", "review").encode())
    for path in [
        *before,
        *after,
        reference,
    ]:
        try:
            s = path.stat()
        except FileNotFoundError:
            digest.update(b"missing")
            continue
        digest.update(repr((s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)).encode())
    return digest.hexdigest()


def cache_file(session, name, key):
    return we.by_name(session, name).with_suffix("") / f"Review-{key[:16]}.json"


def saved(session, name, app):
    try:
        key = identity(session, name, app)
        file = cache_file(session, name, key)
        if file.is_symlink() or file.stat().st_size > 4096000:
            return None
        info = json.loads(file.read_text())
        if (
            info.get("id") == key
            and isinstance(info.get("cuts"), list)
            and isinstance(info.get("audio"), dict)
        ):
            return info
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None


def save(session, name, info):
    path = cache_file(session, name, info["id"])
    if path.parent.is_symlink():
        return False
    # Reserve only our new cache entry. Never replace a session file.
    try:
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".review-") as work:
            part = Path(work) / path.name
            content = json.dumps(info, indent=2, allow_nan=False) + "\n"
            part.write_text(content)
            try:
                os.link(part, path)
            except FileExistsError:
                return (
                    path.is_file()
                    and not path.is_symlink()
                    and path.stat().st_size < 4096000
                    and path.read_text() == content
                )
    except OSError:
        return False
    return True


def verify_audio(before, after, intervals, gain):
    """Check all unchanged frames and subtract only the new vocal contribution."""
    import numpy as np
    import soundfile as sf

    with ExitStack() as stack:
        inputs = [
            [stack.enter_context(sf.SoundFile(p)) for p in paths]
            for paths in (before, after)
        ]
        n = len(inputs[0][0])
        if (
            not n
            or len(inputs[0]) != len(inputs[1])
            or any(
                (s.samplerate, s.channels, len(s)) != (RATE, 2, n)
                for group in inputs
                for s in group
            )
        ):
            raise ValueError(
                "The original and edited files have different audio formats."
            )
        edge = 0
        for a, b in intervals:
            if not (type(a) is int and type(b) is int and edge <= a < b <= n):
                raise ValueError("The saved edit ranges are invalid.")
            edge = b
        if not intervals or not math.isfinite(gain) or gain <= 0:
            raise ValueError("Missing mix settings.")
        outside = 0
        error = 0.0
        for start in range(0, n, 65536):
            keep = np.ones(min(65536, n - start), dtype=bool)
            for a, b in intervals:
                if a < start + len(keep) and b > start:
                    keep[max(0, a - start) : min(len(keep), b - start)] = False
            mismatch = np.zeros(len(keep), dtype=bool)
            for j, (pre, post) in enumerate(zip(*inputs)):
                x = pre.read(len(keep), dtype="float64")
                y = post.read(len(keep), dtype="float64")
                mismatch |= np.any(x != y, axis=1)
                if j == 0:
                    residual = y - x
                else:
                    residual -= (y - x) * gain
            outside += int((keep & mismatch).sum())
            error = max(error, float(np.max(np.abs(residual))))
        return dict(
            frames=n, outside=outside, maximum_error=error, band_preserved=error < 2e-6
        )


def embedding(model, x):
    """WeSpeaker ResNet34-LM, 80-bin log-Mel features at 16 kHz."""
    import numpy as np
    import torch, torchaudio
    import word_review

    if len(x) < 0.37 * RATE or len(x) > 12 * RATE:
        return None
    samples = word_review.waveform(x)
    if samples.std() < 1e-5:
        return None
    wav = torch.from_numpy(samples[None]) * 32768
    features = torchaudio.compliance.kaldi.fbank(
        wav,
        num_mel_bins=80,
        frame_length=25,
        frame_shift=10,
        sample_frequency=16000,
        window_type="hamming",
    )
    inputs = (features - features.mean(0)).numpy()[None]
    vector = model.run(None, {model.get_inputs()[0].name: inputs})[-1].reshape(-1)
    norm = np.linalg.norm(vector)
    return vector / norm if norm > 1e-9 and np.isfinite(norm) else None


def compare(model, x, y):
    if model is None:
        return None
    a, b = embedding(model, x), embedding(model, y)
    if a is None or b is None:
        return None
    return round(max(-1.0, min(1.0, float(a @ b))), 6)


def assess(session, name, app, emit=lambda **message: None, *, persist=True):
    import numpy as np
    import soundfile as sf
    import singing
    import word_review

    previous = saved(session, name, app) if persist else None
    if previous:
        return previous
    key = identity(session, name, app)
    data, before, after, reference = paths(session, name)
    changes = data["changes"]
    if not changes or len(data["changed_samples"]) != len(changes):
        raise ValueError("The edit contains incomplete timing information.")
    emit(status="Comparing the saved band and vocal tracks frame by frame…")
    audio = verify_audio(
        before, after, data["changed_samples"], float(data["master_gain"])
    )
    emit(status="Loading local review models…")
    reader = None
    model = None
    speaker = app / "models/performance" / SPEAKER
    if model_store.ready(app, "review") and reference.is_file():
        f = sf.info(reference)
        if (f.samplerate, f.channels, f.frames) != (RATE, 2, audio["frames"]):
            raise ValueError("The isolated reference has changed length.")
        model = singing.onnx(speaker)
    if model_store.ready(app, "lyrics") and any(
        we.check_english(c) for c in changes
    ):
        reader = word_review.Reader(app, "medium.en")
    results = []
    for i, cut in enumerate(changes):
        emit(status=f"Checking the saved audio   ·   {i + 1} of {len(changes)}")
        a, b = [round(RATE * float(cut[field])) for field in ("start", "end")]
        if not 0 <= a < b <= audio["frames"]:
            raise ValueError("A word lies outside the recording.")
        if b - a > RATE * 12:
            results.append({})
            continue
        u, v = [round(RATE * t) for t in we.audible_span(cut)]
        if (
            not 0 <= u < v <= audio["frames"]
            or max(abs(a - u), abs(b - v)) > 0.25 * RATE
        ):
            raise ValueError("Check the stored position of the performed word.")
        start = max(0, min(a, u) - round(1.30 * RATE))
        end = min(audio["frames"], max(b, v) + round(1.18 * RATE))

        def read(p):
            return sf.read(p, start=start, stop=end, dtype="float32", always_2d=True)[0]

        voice = sum(read(p) for p in after[1:])
        if not np.isfinite(voice).all():
            raise ValueError("Invalid vocal samples.")
        reference_spot = slice(a - start, b - start)
        spot = slice(u - start, v - start)
        item = {}
        if model is not None:
            ref = read(reference)
            item["word"] = compare(model, ref[reference_spot], voice[spot])
            item["context"] = compare(model, ref, voice)
        if reader is not None and we.check_english(cut):
            item["recognition"] = reader.audit(
                voice, read(after[0]), spot.start, spot.stop, cut["new"]
            )
        results.append(item)
        emit(row=i, item=item)
    if identity(session, name, app) != key:
        raise ValueError("The edit changed during the check. Open it again.")
    info = dict(
        id=key,
        version=VERSION,
        cuts=results,
        audio=audio,
        speaker=model is not None,
        recognition=reader is not None,
    )
    if persist and not save(session, name, info):
        info["temporary"] = True
    return info


if __name__ == "__main__":
    import engine  # Apply the same network restrictions as the rendering worker.
    import sys

    def send(**message):
        print(json.dumps(message, allow_nan=False), flush=True)

    try:
        if len(sys.argv) != 3:
            raise ValueError("Choose a session and a lyric edit.")
        result = assess(Path(sys.argv[1]), sys.argv[2], engine.APP, send)
        send(report=result)
    except Exception as exc:
        send(error=str(exc)[:280])
        sys.exit(1)
