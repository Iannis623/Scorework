"""Private, network-disabled worker for recording imports, song words and speech."""

import base64
import json
import math
import os
from functools import lru_cache
from pathlib import Path
import subprocess
import sys

if __name__ == "__main__":
    import engine  # Apply the same network restriction as the other vocal jobs.
import numpy as np
from scipy import signal
import soundfile as sf
from singing import RATE
import stem_audio
import word_samples as ws
import word_recording as wr
import word_timing
import model_store
import model_audio
import word_edits as we

WINDOW = 12


def encode(x):
    if not len(x) or not np.isfinite(x).all():
        raise ValueError("No audio found there. Try an earlier time.")
    peak = max(1.0, float(abs(x).max()) / 0.98)
    return np.rint(np.clip(x / peak, -1, 1) * 32767).astype("<i2").tobytes()


def imported(file, offset):
    path = Path(file).resolve(strict=True)
    if not path.is_file() or not math.isfinite(offset) or not 0 <= offset <= 86400:
        raise ValueError("Choose a local audio file and a start time.")
    try:
        # Restrict both the container types and the input to local audio.
        # Decode a bounded window even for an hour-long external source.
        result = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                "-protocol_whitelist",
                "file",
                "-format_whitelist",
                "wav,flac,ogg,mp3,mov,mp4,m4a,3gp,3g2,mj2,aac,matroska,webm,aiff,asf",
                "-ss",
                str(offset),
                "-i",
                str(path),
                "-vn",
                "-sn",
                "-dn",
                "-map",
                "0:a:0",
                "-t",
                str(WINDOW),
                "-ac",
                "2",
                "-ar",
                str(RATE),
                "-f",
                "s16le",
                "pipe:1",
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        pcm = result.stdout
    except (OSError, subprocess.SubprocessError) as err:
        raise ValueError(
            "Could not read the audio. Try a WAV, FLAC, MP3, M4A or Ogg file."
        ) from err
    if len(pcm) < 4 * RATE * ws.MIN_SEC:
        raise ValueError("No audio at this position. Choose an earlier start.")
    return pcm


def selected(phrases, p):
    i, j, k = ws.index(p)
    if not 0 <= i < len(phrases) or phrases[i].get("response"):
        raise ValueError("Select a lead word.")
    q = phrases[i]
    if not 0 <= j < k <= len(q["units"]):
        raise ValueError("Choose a word from the selected performance.")
    start = q["start"] + sum(d for w, d in q["units"][:j]) * 512 / RATE
    end = start + sum(d for w, d in q["units"][j:k]) * 512 / RATE
    label = " ".join(w for w, n in q["units"][j:k])
    return dict(phrase=i, first=j, last=k, old=label, new=label, start=start, end=end)


def take(root, base):
    latest = stem_audio.generated(root)
    if not latest or latest.name != base:
        raise ValueError("The performance changed. Reopen Edit vocals.")
    return latest, json.loads((latest / "Arrangement.json").read_text())["phrases"]


def match_prefix(ref, phrases, source, target):
    """Align the same lead-in across two choruses, before copying a word."""

    def prefix(p):
        words = phrases[p["phrase"]]["units"]
        j = p["first"]
        if j < 2 or p["last"] != len(words):
            return None
        return tuple(we.clean(w) for w, d in words[j - 2 : j])

    if (
        not prefix(source)
        or prefix(source) != prefix(target)
        or source["phrase"] == target["phrase"]
    ):
        return None
    n = target["end"] - target["start"]
    if not 0.37 <= n <= 2.4 or min(source["start"], target["start"]) < 1.34:
        return None
    src = source["start"]
    if not 0.5 * n < source["end"] - src < 1.9 * n:
        return None

    def spectral(t, a, b):
        x = model_audio.mono(word_timing.extract(ref, t + a, t + b))
        f, u, z = signal.stft(
            signal.resample_poly(x, 160, 441), 16000, nperseg=768, noverlap=688
        )
        z = np.log1p(abs(z) * 2300)
        z -= z.mean(0)
        return z / np.maximum(np.linalg.norm(z, axis=0), 0.00001)

    x = spectral(target["start"], -0.83, -0.045)
    z = spectral(src, -1.33, 0.455)
    if z.shape[1] < x.shape[1]:
        return None
    cc = signal.fftconvolve(z, x[::-1, ::-1], mode="valid")[0] / x.shape[1]
    shift = np.arange(len(cc)) * 0.005 - 0.5
    i = int(np.argmax(cc - 0.1 * shift**2))
    t = src + float(shift[i])
    following = min(
        [sf.info(ref).duration] + [p["start"] for p in phrases if p["start"] > src]
    )
    if cc[i] < 0.61 or abs(shift[i]) > 0.38 or t + n > following + 0.025:
        return None
    return dict(source, start=t, end=t + n, timing="matched lead-in")


def song_window(root, base, src, origin="generated", dest=None, offset=None):
    latest, phrases = take(root, base)
    ref = root / "vocals.flac"
    raw = selected(phrases, src)
    cut = word_timing.timings(ref, phrases, [raw])[0]
    if dest is not None:
        other = word_timing.timings(ref, phrases, [selected(phrases, dest)])[0]
        cut = match_prefix(ref, phrases, raw, other) or cut
    dur = sf.info(ref).duration
    start = max(0, cut["start"] - 0.85) if offset is None else float(offset)
    if not math.isfinite(start) or not 0 <= start < dur:
        raise ValueError("Choose a time inside the song.")
    stop = min(dur, start + WINDOW, cut["end"] + 0.85 if offset is None else dur)
    if stop - start < ws.MIN_SEC:
        raise ValueError("Choose a longer section of the song.")
    if origin == "isolated":
        tracks = [ref]
    elif origin == "generated":
        tracks = [latest / "Singing.flac"]
        if (latest / "Backing.flac").is_file():
            tracks.append(latest / "Backing.flac")
    else:
        raise ValueError("Choose the isolated or generated vocals.")
    wave = sum(word_timing.extract(path, start, stop) for path in tracks)
    pcm = encode(wave)
    a = round(cut["start"] * RATE) - round(start * RATE)
    b = round(cut["end"] * RATE) - round(start * RATE)
    if a < 0 or a >= len(wave) or b <= a or b > len(wave):
        a, b = 0, min(len(wave), round(RATE * 1.6))
    return pcm, round(start * RATE) / RATE, a, min(b, a + RATE * ws.MAX_SEC), cut


@lru_cache(maxsize=1)
def speech_model(home):
    # Kept only in this short-lived, network-disabled worker. The retry
    # shares model weights with the first attempt.
    os.environ.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        TOKENIZERS_PARALLELISM="false",
        HF_HUB_DISABLE_PROGRESS_BARS="1",
    )
    sys.path[:0] = [str(home / "packages"), str(home.parents[2] / "song-libs")]
    import torch
    from qwen_tts import Qwen3TTSModel

    torch.set_num_threads(min(6, os.cpu_count() or 4))
    return Qwen3TTSModel.from_pretrained(
        str(home),
        device_map="cpu",
        dtype=torch.bfloat16,
        attn_implementation="sdpa",
        local_files_only=True,
        trust_remote_code=False,
    )


def tts_sample(assets, root, base, item, text, style, take_number, language="Auto"):
    """Short, optional TTS candidate. Only trusted local weights and packages."""
    home = Path(assets) / "Qwen3-TTS-12Hz-0.6B-Base"
    if not model_store.ready(Path(assets).parent.parent, "speech"):
        raise ValueError("Open Models and install or repair the Qwen speech voice first.")
    if not we.TOKEN.search(text) or len(text) > 80:
        raise ValueError("Enter one word or a short phrase to speak.")
    if language not in ws.LANGUAGES:
        raise ValueError("Choose a supported speech language.")
    _, phrases = take(root, base)
    q = phrases[selected(phrases, item)["phrase"]]
    a = max(0, q["start"] - 0.30)
    b = min(a + 6.0, q["start"] + sum(d for w, d in q["units"]) * 512 / RATE + 0.21)
    phrase = " ".join(w for w, d in q["units"])
    samples = model_audio.mono(word_timing.extract(root / "vocals.flac", a, b))
    if len(samples) < 0.45 * RATE or wr.rms(samples) < 0.001:
        raise ValueError("Choose a clearer reference line for speech.")
    x = signal.resample_poly(samples, 80, 147)
    x = (x * 0.8 / max(abs(x).max(), 0.01)).astype("float32")
    net = speech_model(home)
    import torch

    torch.manual_seed((232, 981, 660, 1234)[we.take_number(dict(take=take_number)) - 1])
    spoken = text.strip()
    if not spoken.endswith((".", "?", "!")):
        spoken += "."
    audio, sr = net.generate_voice_clone(
        text=spoken[0].upper() + spoken[1:],
        language=language,
        ref_audio=(x, 24000),
        ref_text=phrase if style == "phrase" else None,
        x_vector_only_mode=style != "phrase",
        max_new_tokens=min(87, 48 + len(text)),
        temperature=0.72,
    )
    y = audio[0]
    if not np.isfinite(y).all() or abs(y).max() < 0.01 or wr.rms(y) < 0.001:
        raise ValueError(
            "That speech take was too quiet. Try another line or use Tone only."
        )
    g = math.gcd(RATE, int(sr))
    y = signal.resample_poly(y, RATE // g, int(sr) // g)
    y = y * 0.78 / abs(y).max()
    return encode(np.column_stack([y, y])), a


def speech_take(assets, root, req):
    """Prefer one clean word. A weak phone match can trigger a tone-only retry."""
    lang = req.get("language", "Auto")
    method = req.get("style", "best")
    if method not in ("best", "phrase", "speaker"):
        raise ValueError("Choose a local speech method.")
    take_num = we.take_number(req)
    attempts = [(method, take_num)]
    if method == "best":
        attempts = [("phrase", take_num), ("speaker", take_num)]
        if lang in ("English", "Auto") and len(we.TOKEN.findall(req["text"])) == 1:
            # A screamed or very high reference can turn a short word into
            # one long vowel. Retry with the same speaker and reference.
            attempts.extend(
                ("speaker", (take_num + i) % len(we.TAKES) + 1) for i in range(2)
            )
    best = None
    for pos, (mode, number) in enumerate(attempts):
        try:
            pcm, offset = tts_sample(
                assets,
                root,
                req["base"],
                req["src"],
                req["text"],
                mode,
                number,
                lang,
            )
            x = wr.decode(pcm)
        except ValueError:
            if not best and pos == len(attempts) - 1:
                raise
            continue
        a, b = wr.trim(x)
        if lang in ("English", "Auto") and len(we.TOKEN.findall(req["text"])) == 1:
            check = wr.focus(assets, x, req["text"])
        else:
            check = dict(start=a, end=b, changed=False, score=None, uncertain=False)
        a, b = check["start"], check["end"]
        large = b - a > 1.8 * RATE and len(we.TOKEN.findall(req["text"])) == 1
        score = check["score"] if check["score"] is not None else 0.5
        score -= 0.14 * int(check["changed"]) + 0.22 * int(large)
        ending = check.get("check_ending", False)
        if ending:
            score -= 0.18
        note = "Tone only" if mode == "speaker" else "Line and tone"
        if number != take_num:
            note += f"  ·  Take {number} after a weak match"
        if check["uncertain"] or large:
            note += "  ·  Unclear result. Preview before using it or try a different line or take."
        elif ending:
            note += (
                "  ·  Check the final consonant. Try another take if it sounds clipped."
            )
        elif check["changed"]:
            note += "  ·  Selected the likely word. Adjust the edges to include more of the take."
        else:
            note += "  ·  Preview the speech and check for extra sounds before saving."
        if not best or score > best[0]:
            best = (
                score,
                dict(
                    pcm=base64.b64encode(pcm).decode("ascii"),
                    start=a,
                    end=b,
                    offset=offset,
                    note=note,
                ),
            )
        if not (check["uncertain"] or large or check["changed"] or ending) or (
            pos > 0 and (check["score"] is None or (not ending and best[0] >= 0.56))
        ):
            break
    return best[1]


def save_item(root, info, pcm):
    wr.decode(pcm)
    meta = {k: info[k] for k in ("name", "word", "origin", "style", "mode")}
    if info.get("source_start") is not None:
        meta["source_start"] = float(info["source_start"])
    if info.get("phones"):
        meta["phones"] = wr.check_phones(info["phones"])
    return ws.save(root, meta, pcm)


def swap(root, base, rows, origin):
    """Read both sources before making either assignment."""
    if len(rows) != 2 or ws.index(rows[0]) == ws.index(rows[1]):
        raise ValueError("Choose two different words.")
    before = [
        song_window(root, base, row, origin, rows[1 - i]) for i, row in enumerate(rows)
    ]
    result = []
    for block, offset, a, b, cut in before:
        if b - a > RATE * ws.MAX_SEC - 1:
            raise ValueError("Choose shorter words for the swap.")
        word = ws.spelling(cut)
        pos = offset + a / RATE
        item = dict(
            origin=origin,
            name=f"{word[:88]} · {int(pos) // 60}:{pos % 60:05.2f}",
            word=word[:120],
            source_start=pos,
            style="auto",
            mode="voice",
        )
        wr.decode(block[4 * a : 4 * b])
        result.append((item, block[4 * a : 4 * b]))
    return [save_item(root, meta, audio) for meta, audio in result]


def process(req, assets):
    op = req["op"]
    root = Path(req["root"])
    if not root.is_dir():
        raise ValueError("Open the song before adding recordings.")
    if op == "swap":
        return dict(
            entries=swap(root, req["base"], req["rows"], req.get("origin", "generated"))
        )
    if op == "tts":
        return speech_take(assets, root, req)
    if op == "locate":
        pcm = base64.b64decode(req["pcm"], validate=True)
        if (
            len(pcm) > 4 * WINDOW * RATE
            or len(pcm) < 4 * round(ws.MIN_SEC * RATE)
            or len(pcm) % 4
        ):
            raise ValueError("Use a short audio window to find a word.")
        x = np.frombuffer(pcm, dtype="<i2").reshape(-1, 2).astype("f") / 32768
        return wr.focus(assets, x, req["word"])
    if op in ("analyze", "save"):
        pcm = base64.b64decode(req["pcm"], validate=True)
        wave = wr.decode(pcm)
        if op == "analyze":
            return wr.analyze(assets, wave, req["word"])
        return dict(entry=save_item(root, req["meta"], pcm))
    offset = float(req.get("offset") or 0)
    note = ""
    matched = None
    if op == "song":
        pcm, offset, a, b, cut = song_window(
            root,
            req["base"],
            req["src"],
            req["origin"],
            req.get("dest"),
            req.get("offset"),
        )
        matched = [round(cut[key] * RATE) - round(offset * RATE) for key in ("start", "end")]
        note = (
            "Matched the start of the other line"
            if cut.get("timing") == "matched lead-in"
            else "Check the selected edges"
        )
    else:
        if op == "file":
            pcm = imported(req["file"], offset)
        elif op == "mic":
            data = base64.b64decode(req["mono"], validate=True)
            pcm = np.repeat(np.frombuffer(data, dtype="<i2"), 2).astype("<i2").tobytes()
        else:
            raise ValueError("Unknown input.")
        if len(pcm) > 4 * WINDOW * RATE:
            raise ValueError("Choose a shorter audio file.")
        wave = np.frombuffer(pcm, dtype="<i2").reshape(-1, 2).astype("f") / 32768
        if len(wave) < RATE * ws.MIN_SEC:
            raise ValueError("Record at least a tenth of a second.")
        if len(wave) <= (ws.MAX_SEC + 0.01) * RATE:
            a, b = wr.trim(wave)
        else:
            a, b = 0, round(RATE * 1.6)
            note = "Use Start to move through a longer file"
    return dict(
        pcm=base64.b64encode(pcm).decode("ascii"),
        start=a,
        end=b,
        offset=offset,
        note=note,
        matched=matched,
    )


if __name__ == "__main__":
    import contextlib

    try:
        with contextlib.redirect_stdout(sys.stderr):
            result = process(
                json.loads(sys.stdin.buffer.read(4_000_000)),
                engine.APP / "models/performance",
            )
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        RuntimeError,
        ImportError,
    ) as exc:
        result = dict(error=str(exc)[:280])
    print(json.dumps(result, allow_nan=False))
