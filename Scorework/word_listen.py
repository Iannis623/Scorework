"""Optional second transcription of the local isolated vocal.

Only the worker imports neural inference packages. The desktop can read
the cache and launch that worker without loading PyTorch or the tokenizer.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import model_store

MODEL = "Qwen3-ASR-1.7B-hf"
VERSION = "isolated-en-v3"
WORD = re.compile(r"[a-zA-Z]+(?:['’][a-zA-Z]+)*")


def without_loop(text, seconds):
    """Keep the text around an implausibly fast, exact decoder loop.

    Real choruses repeat and a rap can be very fast. Require both a long
    identical cycle and more repetitions than fit in the *whole* passage.
    Punctuation and case alone do not count as a different word.
    """
    limit = max(24, round(5.2 * seconds) + 6)
    if len(text) < limit:
        return text
    tokens = list(WORD.finditer(text))
    if len(tokens) < limit:
        return text
    words = [token.group().lower() for token in tokens]
    for period in range(1, 7):
        begin = 0
        for i in range(period, len(words) + 1):
            if i < len(words) and words[i] == words[i - period]:
                continue
            if i - begin >= max(limit, 6 * period):
                end = tokens[i].start() if i < len(words) else len(text)
                return (text[:tokens[begin].start()] + text[end:]).strip()
            begin = i - period + 1
    return text


def available(app):
    return model_store.ready(Path(app), "reader")


def cache_file(voice, app, backend="auto"):
    # The CPU and Vulkan decoders can disagree on identical audio. Keep Auto
    # separate too, as its result may have come from either implementation.
    keys = [VERSION, backend, reader_stamp(app, backend)]
    for name in (
        Path(voice),
        Path(app) / "models/performance" / MODEL / "installed.json",
    ):
        stat = name.stat()
        keys.extend([stat.st_size, stat.st_mtime_ns, stat.st_dev, stat.st_ino])
    tag = hashlib.sha256(json.dumps(keys).encode()).hexdigest()[:20]
    return Path(voice).parent / ".lyric-checks" / ("Qwen3-" + tag + ".json")


def reader_stamp(app, backend):
    packs = ["reader"]
    if backend != "cpu":
        packs.append("song")
    return model_store.fingerprint(Path(app), *packs)


def load(voice, app, backend="auto"):
    try:
        p = cache_file(voice, app, backend)
        if p.parent.is_symlink() or p.is_symlink() or p.stat().st_size > 4_000_000:
            return None
        doc = json.loads(p.read_text(encoding="utf-8"))
        if doc["version"] != VERSION or not isinstance(doc["sections"], list):
            return None
        rows = doc["sections"]
        if not all(
            isinstance(row, dict)
            and isinstance(row.get("text"), str)
            and len(row["text"]) <= 16000
            and 0 <= row["start"] < row["end"] < 86400
            and row["end"] - row["start"] <= 66
            for row in rows
        ):
            return None
        if any(a["start"] > b["start"] or a["end"] > b["end"] for a, b in zip(rows, rows[1:])):
            return None
        if any(without_loop(r["text"], r["end"] - r["start"]) != r["text"] for r in rows):
            return None
        return rows
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return None


def store(p, rows):
    """The cache is optional and contains only text and section boundaries."""
    try:
        p.parent.mkdir(mode=0o700, exist_ok=True)
        if p.parent.is_symlink() or p.is_symlink():
            return False
        with tempfile.TemporaryDirectory(dir=p.parent, prefix=".listen-") as name:
            part = Path(name) / "words.json"
            part.write_text(
                json.dumps(dict(version=VERSION, sections=rows), ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(part, p)
        return True
    except OSError:
        return False


def as_text(rows):
    return "\n".join(
        re.sub(r"(?<=[.!?])\s+", "\n", row["text"].strip())
        for row in rows
        if row["text"].strip()
    )


def sections(x, spans, limit=64):
    """Favor real breaths over clipping held syllables at a fixed duration."""
    import numpy as np

    rate = 16000
    spans = list(spans)
    i = 0
    while i < len(spans):
        lo, hi = spans[i]
        # Preserve the whole breath before the onset even when a short
        # stretch of silence was also used as the preceding release.
        lo = max(0.0, lo - 0.48)
        if hi - lo > limit:
            low = x[round((lo + limit * 0.68) * rate) : round((lo + limit) * rate)]
            power = np.square(low[: len(low) // 160 * 160]).reshape(-1, 160).mean(1)
            energy = np.convolve(power, np.hanning(29), mode="same")
            pos = float(lo + limit * 0.68 + 0.15 + np.argmin(energy[15:-15]) * 0.01)
            spans[i] = (pos + 0.48, hi)
            yield float(lo), pos
            continue
        i += 1
        while i < len(spans) and spans[i][1] - lo <= limit and spans[i][0] - hi < 11.0:
            hi = spans[i][1]
            i += 1
        tail = min(0.42, (spans[i][0] - hi) / 2 if i < len(spans) else 0.42)
        end = float(min(len(x) / rate, hi + tail))
        if end > lo:
            yield float(lo), end


def read_section(reader, audio, start, end, voiced, notify):
    """Retry an empty or looping decode once, in two shorter musical phrases."""
    import numpy as np

    rate = 16000
    wave = audio[round(start * rate) : round(end * rate)]
    raw = reader.read(wave)
    text = without_loop(raw, end - start)
    loop = text != raw
    original = [dict(start=start, end=end, text=text)]
    busy = sum(max(0.0, min(end, b) - max(start, a)) for a, b in voiced)
    count = len(WORD.findall(text))
    if busy < (4.0 if loop else 8.0) or (not loop and count >= 0.4 * busy):
        return original
    # A quiet valley near the middle avoids repeating the same pre-roll
    # that made the model lose its place. Do not retry instrumental rests.
    frames = np.square(wave[: len(wave) // 160 * 160]).reshape(-1, 160).mean(1)
    level = np.convolve(frames, np.hanning(29), mode="same")
    t = np.arange(len(level)) / len(level)
    energy = level / max(1e-8, np.percentile(level, 85))
    split_idx = int(
        np.argmin(energy + 2 * (t - 0.5) ** 2 + 10 * ((t < 0.27) | (t > 0.73)))
    )
    split = start + split_idx * 0.01
    notify("Listening again in shorter phrases…")
    halves = []
    for a, b in ((start, split), (split, end)):
        if not any(min(y, b) - max(a, x) > 0.25 for x, y in voiced):
            continue
        value = without_loop(reader.read(audio[round(a * rate) : round(b * rate)]), b - a)
        if value:
            halves.append(dict(start=a, end=b, text=value))
    words = WORD.findall(as_text(halves).lower())
    if (len(set(words)) < 3 and not loop) or not count + 2 <= len(words) <= 5.2 * busy + 6:
        return original
    if loop and count:
        # A long run of vowels can follow a perfectly good opening line.
        # Keep the surviving words in order, even when the retry is longer.
        newer = iter(words)
        if not all(word in newer for word in WORD.findall(text.lower())):
            return original
    return halves


class Reader:
    def __init__(self, app):
        # A separate worker avoids version conflicts with the note singer's
        # older copy of Transformers. Runtime networking is blocked in engine.
        os.environ.update(
            TOKENIZERS_PARALLELISM="false", HF_HUB_DISABLE_PROGRESS_BARS="1"
        )
        root = Path(app) / "models/performance" / MODEL
        sys.path[:0] = [str(root / "packages"), str(Path(app) / "song-libs")]
        import torch
        from transformers import AutoProcessor, AutoModelForMultimodalLM

        torch.set_num_threads(min(6, os.cpu_count() or 2))
        self.torch = torch
        self.proc = AutoProcessor.from_pretrained(
            root / "model", local_files_only=True, trust_remote_code=False
        )
        self.net = AutoModelForMultimodalLM.from_pretrained(
            root / "model",
            local_files_only=True,
            trust_remote_code=False,
            dtype=torch.bfloat16,
            attn_implementation="sdpa",
            use_safetensors=True,
        ).eval()

    def read(self, wave):
        import numpy as np

        samples = np.ascontiguousarray(wave, dtype="float32")
        with self.torch.inference_mode():
            inputs = self.proc.apply_transcription_request(
                audio=samples,
                language="en",
            ).to(self.net.device, self.net.dtype)
            maximum = int(28 + len(samples) / 16000 * 6)
            ids = self.net.generate(**inputs, max_new_tokens=maximum, do_sample=False)
            new = ids[:, inputs["input_ids"].shape[1] :]
            text = self.proc.decode(new, return_format="transcription_only")[0]
        return " ".join(text.split()).strip()


def read_clips(app, clips, backend="auto"):
    """Unprompted, independent reading of a short edit in a fresh worker.

    These are the rendered clips, never the isolated reference or a text
    hint. Keep silent slots in place and load the decoder only once.
    """
    import numpy as np
    import gpu_audio
    import word_review

    if backend not in ("auto", "cpu", "vulkan"):
        raise ValueError("Choose Auto, GPU or CPU.")
    if not available(app):
        raise ValueError("Install or repair the Qwen3 lyric reader in Models.")
    if not 1 <= len(clips) <= 8:
        raise ValueError("Choose one to six words to check.")
    waves, positions = [], []
    output = [""] * len(clips)
    for i, clip in enumerate(clips):
        if (clip.ndim != 2 or clip.shape[1] != 2 or not 0 < len(clip) <= 38 * 44100
                or not np.isfinite(clip).all()):
            raise ValueError("Use a short stereo preview.")
        row = word_review.waveform(clip)
        if len(row) < 1000 or row.std() < .0001:
            continue
        scale = min(.88 / np.max(abs(row)), .134 / row.std())
        waves.append(np.pad((row * scale).astype("float32"), (2400, 3520)))
        positions.append(i)
    if not waves:
        return output, "silent"
    gpu = None
    if backend != "cpu" and model_store.ready(Path(app), "song"):
        gpu = gpu_audio.device(app, backend)
    if backend == "vulkan" and gpu is None:
        raise ValueError("The GPU reader is unavailable. Check Song lead sheets or choose Auto or CPU.")
    if gpu is not None:
        try:
            decoder = gpu_audio.Reader(app, gpu)
            decoder.prepare(waves)
            texts = [decoder.read(wave) for wave in waves]
        except (RuntimeError, ValueError, OSError) as exc:
            if backend == "vulkan":
                raise ValueError("The GPU could not read this clip. Try Auto or CPU.") from exc
            gpu = None
    if gpu is None:
        decoder = Reader(app)
        texts = [decoder.read(wave) for wave in waves]
    for i, text in zip(positions, texts):
        output[i] = text.strip()
    return output, "vulkan" if gpu is not None else "cpu"


def transcribe(voice, app, notify, backend="auto", *, windows=None):
    import gpu_audio
    import lyrics
    import numpy as np
    import soundfile as sf
    from scipy import signal

    path = Path(voice)
    if path.name != "vocals.flac" or not path.is_file():
        raise ValueError("This song needs an isolated vocal track.")
    if not available(app):
        raise ValueError("The optional local lyric reader is unavailable.")
    dest = cache_file(path, app, backend)
    known = load(path, app, backend) if windows is None else None
    if known is not None:
        return known
    notify("Finding sung phrases…")
    with sf.SoundFile(path) as file:
        if file.samplerate != 44100 or file.channels not in (1, 2):
            raise ValueError("Use a 44.1 kHz isolated vocal track.")
        # Read in ten-second blocks to bound peak memory for long songs.
        blocks = [
            block.mean(1)
            for block in file.blocks(10 * 44100, dtype="float32", always_2d=True)
        ]
    if not blocks:
        raise ValueError("The isolated voice is empty.")
    audio = signal.resample_poly(np.concatenate(blocks), 160, 441)
    del blocks
    if windows is None:
        voiced = lyrics.regions(audio)
        spans = list(sections(audio, voiced))
    else:
        # A retry contains just the passages selected by the first pass.
        # Never use it to answer a request for the isolated transcript.
        # A take comparison may have more, shorter clips than a retry.
        too_many = len(windows) > 24 or (
            len(windows) > 8 and sum(b - a for a, b in windows) > 120
        )
        if too_many or not all(
            0 <= a < b <= len(audio) / 16000 + 0.001 and b - a <= 66
            for a, b in windows
        ):
            raise ValueError("Check the lyric passage times.")
        spans = windows
    if not spans:
        raise ValueError("No clear vocal sections were found.")

    def listen(engine):
        rows = []
        for i, (l, r) in enumerate(spans, 1):
            if windows is not None:
                notify(f"Checking uncertain singing   ·   {i} of {len(spans)}")
                text = engine.read(audio[round(l * 16000) : round(r * 16000)])
                rows.append(dict(start=l, end=r, text=without_loop(text, r - l)))
                continue
            notify(f"Listening to the isolated voice   ·   {i} of {len(spans)}")
            rows.extend(read_section(engine, audio, l, r, voiced, notify))
        return rows

    results = None
    if backend == "vulkan" and not gpu_audio.runtime(app).is_file():
        raise ValueError("Install Song lead sheets to use the GPU reader, or choose Auto or CPU.")
    gpu = gpu_audio.device(app, backend)
    if backend == "vulkan" and gpu is None:
        raise ValueError("No compatible GPU was found. Set Run models on to Auto or CPU.")
    if gpu:
        notify(f"Qwen3 is reading on {gpu['name']}…")
        try:
            engine = gpu_audio.Reader(app, gpu)
            engine.prepare([audio[round(l * 16000) : round(r * 16000)] for l, r in spans])
            results = listen(engine)
        except RuntimeError as exc:
            if backend == "vulkan":
                raise ValueError("The GPU could not read the vocals. " + str(exc)) from exc
            notify("The GPU is unavailable. Continuing on the CPU…")
    if results is None:
        notify("Loading the local Qwen3 lyric reader…")
        results = listen(Reader(app))
    if cache_file(path, app, backend) != dest:
        raise ValueError("The vocal track changed. Open the song and try again.")
    # A blank first take is a valid reason to try a clearer delivery.
    # Whole-song transcription still needs at least one recognized line.
    if windows is None and not as_text(results):
        raise ValueError("The reader could not make out the words.")
    if windows is None:
        store(dest, results)
    return results


def check(voice, app, notify, backend="auto", *, windows=None):
    """Read in a separate worker to keep the two model libraries independent."""
    import subprocess

    rows = load(voice, app, backend) if windows is None else None
    if rows is not None:
        return rows
    command = [sys.executable, "-B", "-u", str(Path(__file__).absolute()), str(voice),
               backend]
    if windows is not None:
        command.append(json.dumps(windows))
    with subprocess.Popen(
        command, stdout=subprocess.PIPE, text=True, encoding="utf-8"
    ) as worker:
        for line in worker.stdout:
            try:
                result = json.loads(line)
            except ValueError:
                continue
            if "status" in result:
                notify(result["status"])
            if "error" in result:
                raise ValueError(result["error"])
            if "sections" in result:
                rows = result["sections"]
        if worker.wait() or rows is None:
            raise ValueError("The optional local lyric reader could not finish.")
    return rows


def main():
    if sys.platform == "linux":
        # The desktop can cancel an active job. Do not leave an orphaned
        # child decoding an entire song if its parent is closed.
        import ctypes
        import signal

        parent = os.getppid()
        # A stopped Song job also needs to unwind the temporary WAV directory.
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        ctypes.CDLL(None).prctl(1, signal.SIGTERM, 0, 0, 0)
        if os.getppid() != parent:
            return 1
    import engine

    def send(**item):
        print(json.dumps(item), flush=True)

    try:
        backend = sys.argv[2] if len(sys.argv) > 2 else "auto"
        windows = json.loads(sys.argv[3]) if len(sys.argv) > 3 else None
        rows = transcribe(Path(sys.argv[1]), engine.APP, lambda x: send(status=x), backend, windows=windows)
        send(sections=rows)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, ImportError, RuntimeError, IndexError) as err:
        send(error=str(err)[:260])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
