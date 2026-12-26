"""Small, session-local cache for repeated vocal EQ and pronunciation checks.

Inputs include the actual floating-point samples on both sides of the edit.
Keep no reference waveform, transcript, embedding or executable object.
If storage or validation fails the worker simply recomputes the result.
"""

import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile

import numpy as np
from singing import RATE

MAGIC = b"Scorework word pass 1\n"
FILE = re.compile(r"(tone|words|mix)-[a-f0-9]{64}\.swc")
BUDGET = 96 * 1024**2
RECORDS = 640


def fingerprint(files):
    """Allow replacement of a local model or its inference code."""
    try:
        keys = [sys.version_info[:3], np.__version__]
        for name in ("torch", "scipy", "whisper", "transformers"):
            keys.append(str(getattr(sys.modules.get(name), "__version__", None)))
        for path in files:
            # Installing a release copies unchanged code to new inodes.
            # Only count actual changes to the inference source. Keep
            # identity checks for the much larger model and audio files.
            if path.suffix == ".py":
                keys.append([path.name, hashlib.sha256(path.read_bytes()).hexdigest()])
                continue
            stat = path.stat()
            keys.append(
                [
                    path.name,
                    stat.st_dev,
                    stat.st_ino,
                    stat.st_size,
                    stat.st_mtime_ns,
                    stat.st_ctime_ns,
                ]
            )
        return keys
    except OSError:
        return None


def key(kind, signature, params, sources):
    if not signature:
        return None
    h = hashlib.sha256(MAGIC)
    h.update(json.dumps([kind, signature, params], sort_keys=True).encode())
    for data in sources:
        arr = np.ascontiguousarray(data)
        h.update(str((arr.dtype.str, arr.shape)).encode())
        h.update(memoryview(arr).cast("B"))
    return f"{kind}-{h.hexdigest()}.swc"


def valid(info, tone, *, mix_only=False):
    if not isinstance(info, dict):
        return False
    if mix_only:
        return not tone and set(info) == {"mix"} and isinstance(info["mix"], bool)
    if not tone:
        return set(info) == {"vocal", "mix", "alone"} and all(
            isinstance(v, bool) for v in info.values()
        )
    return (
        set(info) == {"model", "steps", "bands", "limit_db", "before", "fit"}
        and info["model"] == "WavLM Base Plus SV"
        and info["bands"] == 22
        and type(info["steps"]) is int
        and 0 <= info["steps"] <= 100
        and all(
            type(info[k]) in (int, float) and math.isfinite(info[k])
            for k in ("before", "fit", "limit_db")
        )
        and -1.001 <= info["before"] <= info["fit"] <= 1.001
        and 0 < info["limit_db"] <= 10
    )


class Passes:
    def __init__(self, root, assets, home):
        self.folder = root / ".word-passes"
        src = Path(__file__).parent
        self.tone = fingerprint(
            [
                assets / "WavLM/pytorch_model.bin",
                assets / "WavLM/config.json",
                src / "model_audio.py",
                src / "vocal_review.py",
                src / "word_tone.py",
            ]
        )
        self.words = fingerprint(
            [
                home / "models/large-v3-turbo.pt",
                src / "model_audio.py",
                src / "word_review.py",
                src / "whisper_local.py",
                src / "word_edits.py",
            ]
        )

    def get(self, name, frames=0):
        if not name or not FILE.fullmatch(name):
            return None
        path = self.folder / name
        try:
            if self.folder.is_symlink() or path.is_symlink() or not path.is_file():
                return None
            size = frames * 8
            if path.stat().st_size > size + 2048:
                return None
            with path.open("rb") as f:
                if f.read(len(MAGIC)) != MAGIC:
                    return None
                check = f.read(32)
                body = f.read(size + 2049)
            if (
                len(body) > size + 2048
                or hashlib.sha256(name.encode() + body).digest() != check
            ):
                return None
            meta, audio = body.split(b"\n", 1)
            item = json.loads(meta)
            if len(audio) != size or not valid(
                item, frames > 0, mix_only=name.startswith("mix-")
            ):
                return None
            if not frames:
                return item
            samples = np.frombuffer(audio, dtype="<f4").reshape(-1, 2)
            if not np.isfinite(samples).all() or abs(samples).max() >= 4:
                return None
            return samples.copy(), item
        except (OSError, ValueError, TypeError, OverflowError, RecursionError):
            return None

    def put(self, name, data, audio=None):
        if not name or not FILE.fullmatch(name) or not valid(
            data, audio is not None, mix_only=name.startswith("mix-")
        ):
            return
        try:
            self.folder.mkdir(exist_ok=True, mode=0o700)
            dest = self.folder / name
            if self.folder.is_symlink() or dest.is_symlink():
                return
            body = json.dumps(data, allow_nan=False).encode() + b"\n"
            if audio is not None:
                body += np.ascontiguousarray(audio, dtype="<f4").tobytes()
            header = MAGIC + hashlib.sha256(name.encode() + body).digest()
            with tempfile.TemporaryDirectory(dir=self.folder, prefix=".saving-") as tmp:
                part = Path(tmp) / "pass"
                part.write_bytes(header + body)
                part.chmod(0o600)
                os.replace(part, dest)
            self.prune()
        except (OSError, ValueError, OverflowError, TypeError):
            pass

    def prune(self):
        # Limit only this cache. Preserve all published audio and drafts.
        items = []
        for f in self.folder.iterdir():
            if FILE.fullmatch(f.name) and not f.is_symlink() and f.is_file():
                st = f.stat()
                items.append((st.st_mtime_ns, st.st_size, f))
        total = 0
        for i, (_, size, f) in enumerate(sorted(items, reverse=True)):
            total += size
            if total > BUDGET or i >= RECORDS:
                with f.open("rb") as src:
                    owned = src.read(len(MAGIC)) == MAGIC
                if owned:
                    f.unlink(missing_ok=True)

    def equalize(self, source, voice, left, right, options, compute):
        n = right - left
        if not 0.37 * RATE <= n <= 4 * RATE:
            return compute(), False
        name = key("tone", self.tone, [left, right, options], [source, voice])
        prior = self.get(name, n)
        if prior is not None:
            return prior, True
        wet, info = compute()
        if info and wet.shape == (n, 2):
            self.put(name, info, wet)
        return (wet, info), False

    def mix_check(self, checker, pcm, target):
        """Reuse only the playback check, never stand in for a vocal audit."""
        import word_review

        name = key("mix", self.words, ["balanced mix", target], [pcm])
        prior = self.get(name)
        if prior is not None:
            return prior["mix"]
        heard = word_review.found(checker.decode(pcm), target)
        self.put(name, {"mix": heard})
        return heard

    def listen(self, checker, voice, mix, left, right, target):
        name = key("words", self.words, ["whole cut", left, right, target], [voice, mix])
        prior = self.get(name)
        if prior is not None:
            return prior, True
        heard = checker.audit(voice, mix, left, right, target)
        self.put(name, heard)
        return heard, False
