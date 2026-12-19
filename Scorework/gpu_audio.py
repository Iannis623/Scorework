"""Optional GPU models for lyrics, run by the audio.cpp build in Song lead sheets.

The separator only runs on a GPU. Its voice is used to read and time lyrics.
The six tracks in a project always come from Demucs.
"""

import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

import platform_support as host
from model_store import song_home

CHOICES = ("auto", "vulkan", "cpu")
SEPARATOR = "models/separator/mel-band-roformer-f16.gguf"
READER = "models/performance/Qwen3-ASR-1.7B-hf/model"


def runtime(app):
    return song_home(Path(app)) / "runtime" / host.executable("audiocpp_cli")


def run(args, timeout=1800):
    """Return standard output. Report every failure as a RuntimeError."""
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if host.WINDOWS else {}
    try:
        result = subprocess.run(
            [str(a) for a in args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **flags,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{Path(args[0]).name} did not finish in time.") from None
    except OSError as exc:
        raise RuntimeError(f"Cannot start {Path(args[0]).name}. {exc.strerror}") from None
    if result.returncode:
        detail = (result.stderr.strip() or result.stdout.strip())[-400:]
        raise RuntimeError(detail or f"{Path(args[0]).name} returned {result.returncode}")
    return result.stdout


def device(app, backend="auto", timeout=20):
    """Choose a Vulkan GPU, or None to use the CPU.

    Auto needs a dedicated card. An explicit GPU choice can use an integrated
    one, which shares the computer's memory and can be slower than the CPU.
    """
    if backend not in CHOICES:
        raise ValueError("Choose Auto, GPU or CPU.")
    cli = runtime(app)
    if backend == "cpu" or not cli.is_file():
        return None
    try:
        text = run([cli, "--list-devices", "--json"], timeout=timeout)
    except RuntimeError:
        return None
    return select_device(text, backend)


def select_device(text, backend):
    """Use the same selection rules for the desktop probe and the worker."""
    if backend not in ("auto", "vulkan"):
        return None
    try:
        found = json.JSONDecoder().raw_decode(text[text.index("{") :])[0]["devices"]
        for kind in ("gpu",) if backend == "auto" else ("gpu", "igpu"):
            for item in found:
                if item["backend"] == "vulkan" and item["type"] == kind:
                    name = re.sub(r"\s*\(.*", "", item["description"]).strip()
                    return dict(index=int(item["index"]), name=name or "GPU")
    except (ValueError, KeyError, TypeError, OverflowError):
        pass
    return None


def separator(app, source, backend="auto", warnings=None):
    """Return the GPU when the cleaner lyric voice can be made for this song."""
    if not source or not Path(source).is_file() or not (Path(app) / SEPARATOR).is_file():
        return None
    chosen = device(app, backend)
    if backend == "vulkan" and chosen is None and warnings is not None:
        warnings.append("Clean vocals needs a Vulkan GPU. Using the standard vocal track.")
    return chosen


def lyric_voice(voice, source, app, gpu, folder):
    """Separate the original recording again. Return a voice on the same clock."""
    import soundfile as sf

    folder = Path(folder)
    mix = folder / "mix.wav"
    run(
        [
            host.media("ffmpeg"), "-nostdin", "-v", "error", "-y", "-protocol_whitelist", "file",
            "-i", source, "-map", "0:a:0", "-vn", "-ar", "44100", "-ac", "2",
            "-c:a", "pcm_s16le", mix,
        ]
    )
    out = folder / "separated"
    out.mkdir()
    run(
        [
            runtime(app), "--task", "sep", "--family", "mel_band_roformer",
            "--model", Path(app) / SEPARATOR, "--backend", "vulkan",
            "--device", gpu["index"], "--audio", mix, "--out-dir", out,
        ]
    )
    found = [p for p in out.rglob("*.wav") if p.stem.lower() == "vocals"]
    if len(found) != 1:
        raise RuntimeError("The separator did not return one vocal track.")
    data, rate = sf.read(found[0], dtype="float32", always_2d=True)
    before = sf.info(str(voice))
    if not len(data) or rate != 44100 or abs(len(data) / rate - before.frames / before.samplerate) > 0.25:
        raise RuntimeError("The separated voice does not match the recording length.")
    path = folder / "vocals.flac"
    sf.write(path, data / max(1.0, abs(data).max() * 1.01), rate, subtype="PCM_24")
    return path


class Reader:
    """Qwen3 ASR on the GPU, with the interface of word_listen.Reader."""

    def __init__(self, app, gpu):
        self.cli = runtime(app)
        self.model = Path(app) / READER
        self.gpu = gpu
        self.known = {}

    @staticmethod
    def key(wave):
        import numpy as np

        return hashlib.sha256(np.ascontiguousarray(wave, dtype="float32").tobytes()).digest()

    def prepare(self, waves):
        """Read several passages with a single model load."""
        import soundfile as sf

        waves = [w for w in waves if len(w)]
        if not waves:
            return
        with tempfile.TemporaryDirectory(prefix="scorework-lyrics-") as name:
            clips = Path(name) / "clips"
            out = Path(name) / "out"
            clips.mkdir()
            out.mkdir()
            for i, wave in enumerate(waves):
                sf.write(clips / f"part-{i:04}.wav", wave, 16000, subtype="PCM_16")
            text = run(
                [
                    self.cli, "--task", "asr", "--family", "qwen3_asr",
                    "--model", self.model, "--backend", "vulkan",
                    "--device", self.gpu["index"], "--language", "en",
                    "--batch-audio-dir", clips, "--batch-audio-role", "audio",
                    "--out-dir", out, "--batch-manifest-out", out / "manifest.json",
                ]
            )
        results = transcripts(text)
        for i, wave in enumerate(waves):
            part = f"part-{i:04}"
            if part not in results:
                raise RuntimeError("The GPU reader skipped a passage.")
            self.known[self.key(wave)] = results[part]

    def read(self, wave):
        if not len(wave):
            return ""
        key = self.key(wave)
        if key not in self.known:
            self.prepare([wave])
        return self.known[key]


def transcripts(text):
    """Collect the text of each request from the runtime's batch report."""
    found = {}
    starts = list(re.finditer(r"(?m)^request_id=(\S+)[ \t]*\r?$", text))
    for i, start in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        match = re.search(
            r"(?ms)^text_output=(.*?)(?=^\[|^[a-z][a-z0-9_.]*=|\Z)", text[start.end() : end]
        )
        if match:
            found[start[1]] = " ".join(match[1].split())
    return found
