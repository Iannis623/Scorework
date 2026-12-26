"""Short-lived local storage for finished clip auditions.

Store just the changed samples from the synthesized tracks and their
measurements, never the isolated recording or the surrounding song. These
files are previews only. No cached value is used to export a performance.
"""

import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile

import numpy as np
import soundfile as sf
import stem_audio

RATE = 44100
MAGIC = b"Scorework audition 1\n"
PATTERN = re.compile(r"clip-[a-f0-9]{64}\.swp")
MAX_AUDIO = 10 * RATE
MAX_RECORDS = 72
MAX_BYTES = 96 * 1024**2
MAX_HEADER = 131072
CHECKS = (
    "mix_balance",
    "vocal_controls",
    "control_fit",
    "mix_guard",
    "smooth_heard",
    "smooth_fit",
    "balance_fit",
    "dry_voice_fit",
    "dry_delivery",
    "dry_recognized",
    "lyric_fit",
    "recognized",
    "voice_fit",
    "flow",
    "melody_check",
    "register_check",
    "phrasing_check",
    "delivery",
    "detected_delivery",
    "delivery_used",
    "accent_fit",
    "harmony_fit",
    "upper_fit",
    "sample_info",
    "syllable_gap",
    "variants",
    "letter_choice",
    "applied_ms",
    "guide_used",
    "guide_take",
    "sung_span",
    "direct_seconds",
    "repeat_guide",
    "style",
    "line_check",
)


def checks(cut):
    return {k: cut[k] for k in CHECKS if k in cut}


def stamp(file):
    try:
        if file.suffix == ".py":
            return hashlib.sha256(file.read_bytes()).hexdigest()
        stat = file.stat()
    except FileNotFoundError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size


def signature(home, latest, options, cuts, until):
    """Include the recording, generation, models, code, neighbours and timing."""
    import model_store

    packs = ["studio", "guide", "phones"]
    if options.get("match_tone", True):
        packs.append("tone")
    if options.get("check_words"):
        packs.append("turbo")
    worker = Path(__file__).parent
    files = [
        latest.parent / "vocals.flac",
        latest / "Arrangement.json",
        latest / "Performance.json",
        latest / stem_audio.GENERATED_MIX,
        *stem_audio.generated_files(latest),
        # The transport, audit and review widgets do not synthesize the
        # samples. A layout change should not require re-singing each word.
        *(
            f
            for f in sorted(worker.glob("word_*.py"))
            if f.name
            not in (
                "word_dialog.py",
                "word_panel.py",
                "word_levels.py",
                "word_adjust.py",
                "word_wave.py",
                "word_clip_audit.py",
                "word_report.py",
                "word_library.py",
                "word_capture.py",
                # Imported, recorded and spoken takes are immutable and
                # fingerprinted individually below. The importer is not
                # part of a preview, but the fitting code is.
                "word_sample_io.py",
                "word_example.py",
            )
        ),
        *(
            worker / name
            for name in (
                "singing.py",
                "model_audio.py",
                "align_words.py",
                "whisper_local.py",
                "lyric_rhythm.py",
                "vocal_review.py",
                "vocal_activity.py",
                "stem_audio.py",
                "reference_voice.py",
                "local_rvc.py",
                "engine.py",
            )
        ),
    ]
    import word_samples

    for cut in cuts:
        sample = word_samples.assignment(cut)
        if sample:
            src = word_samples.location(latest.parent, sample["id"])
            files += [src / "take.json", src / "voice.wav"]
    inputs = [
        sys.version_info[:3],
        np.__version__,
        sf.__version__,
        str(latest),
        model_store.fingerprint(home, *packs),
        [(f.name, stamp(f)) for f in files],
        options,
        cuts,
        until,
    ]
    return hashlib.sha256(
        MAGIC + json.dumps(inputs, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


class Clips:
    def __init__(self, home, latest, options, cuts, until):
        self.folder = latest.parent / ".word-previews"
        self.path = None
        if not (1 <= len(cuts) <= 6 and 0 < cuts[-1]["end"] - cuts[0]["start"] <= 8.0):
            return
        self.parts = [latest / stem_audio.GENERATED_MIX, latest / "Singing.flac"]
        if (latest / "Backing.flac").is_file():
            self.parts.append(latest / "Backing.flac")
        self.inputs = home, latest, copy.deepcopy(options), copy.deepcopy(cuts), until
        try:
            self.key = signature(*self.inputs)
            self.path = self.folder / ("clip-" + self.key + ".swp")
        except (OSError, ValueError, TypeError):
            pass

    def get(self):
        try:
            if (
                self.path is None
                or self.folder.is_symlink()
                or self.path.is_symlink()
                or not self.path.is_file()
            ):
                return None
            with self.path.open("rb") as f:
                if f.read(len(MAGIC)) != MAGIC:
                    return None
                expected = f.read(32)
                header = f.readline(MAX_HEADER + 1)
                if not header.endswith(b"\n") or len(header) > MAX_HEADER:
                    return None
                data = f.read(MAX_AUDIO * 8 * len(self.parts) + 1)
            if hashlib.sha256(self.key.encode() + header + data).digest() != expected:
                return None
            info = json.loads(header)
            gain = float(info["gain"])
            records = info["changes"]
            original = self.inputs[3]
            if not math.isfinite(gain) or gain <= 0 or len(records) != len(original):
                return None
            frames = sf.info(self.parts[0]).frames
            clips, cuts = [], []
            pos = previous = 0
            for record, item in zip(records, original):
                a, b = record["span"]
                if (
                    type(a) is not int
                    or type(b) is not int
                    or not previous <= a < b <= frames
                ):
                    return None
                if not item["start"] - 0.96 < a / RATE < item["end"]:
                    return None
                size = b - a
                if size > MAX_AUDIO:
                    return None
                parts = []
                for file in self.parts:
                    samples = np.frombuffer(
                        data, dtype="<f4", count=size * 2, offset=pos
                    ).reshape(-1, 2)
                    if not np.all(np.isfinite(samples)) or np.max(np.abs(samples)) > 1:
                        return None
                    parts.append(samples)
                    pos += size * 8
                # Check that the generated backing still cancels exactly.
                base = [
                    sf.read(p, start=a, stop=b, dtype="float32", always_2d=True)[0]
                    for p in self.parts
                ]
                if any(x.shape != (size, 2) for x in base):
                    return None
                delta = (parts[0] - base[0]) - (sum(parts[1:]) - sum(base[1:])) * gain
                if not np.all(abs(delta) < 1.9e-6):
                    return None
                previous = b
                clips.append((a, b, parts))
                cuts.append(dict(item, **checks(record["check"])))
            if len(data) == pos:
                return self.parts, gain, cuts, clips
        except (
            OSError,
            TypeError,
            ValueError,
            KeyError,
            IndexError,
            AttributeError,
            RuntimeError,
            OverflowError,
            RecursionError,
        ):
            pass
        return None

    def save(self, gain, cuts, clips):
        if self.path is None:
            return
        try:
            if (
                self.folder.is_symlink()
                or self.path.is_symlink()
                or signature(*self.inputs) != self.key
            ):
                return
            if len(cuts) != len(clips) or sum(b - a for a, b, _ in clips) > MAX_AUDIO:
                return
            changes = [
                dict(span=[a, b], check=checks(c)) for c, (a, b, _) in zip(cuts, clips)
            ]
            header = (
                json.dumps(dict(gain=gain, changes=changes), allow_nan=False).encode()
                + b"\n"
            )
            if len(header) > MAX_HEADER:
                return
            data = b"".join(
                x.astype("<f4", copy=False).tobytes()
                for _, _, tracks in clips
                for x in tracks
            )
            digest = hashlib.sha256(self.key.encode() + header + data).digest()
            self.folder.mkdir(mode=0o700, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.folder, prefix=".clip-") as temp:
                part = Path(temp) / "preview"
                part.write_bytes(MAGIC + digest + header + data)
                part.chmod(0o600)
                os.replace(part, self.path)
            self.prune()
        except (OSError, TypeError, ValueError, OverflowError):
            pass

    def prune(self):
        records = []
        for path in self.folder.iterdir():
            if (
                PATTERN.fullmatch(path.name)
                and not path.is_symlink()
                and path.is_file()
            ):
                stat = path.stat()
                records.append((stat.st_mtime_ns, stat.st_size, path))
        total = 0
        for idx, (_, size, path) in enumerate(sorted(records, reverse=True)):
            total += size
            if idx >= MAX_RECORDS or total > MAX_BYTES:
                with path.open("rb") as f:
                    owned = f.read(len(MAGIC)) == MAGIC
                if owned:
                    path.unlink(missing_ok=True)
