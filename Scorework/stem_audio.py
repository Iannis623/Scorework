"""Audio sources used by the Song and Separate stems workflows."""

from contextlib import ExitStack
import errno
import os
import shutil

NAMES = ("bass", "drums", "guitar", "other", "piano", "vocals")
MIX_FILE = "Stem mix.flac"


def files(directory):
    return [directory / (name + ".flac") for name in NAMES]


def complete(directory):
    return all(path.is_file() for path in files(directory))


def format_of(paths):
    import soundfile as sf

    formats = {(f.samplerate, f.channels, f.frames) for f in map(sf.info, paths)}
    if len(formats) != 1:
        raise ValueError("The six stems must have the same sample rate, length and channel count.")
    rate, channels, frames = formats.pop()
    if channels != 2 or not frames:
        raise ValueError("Expected stereo FLAC stems with audio.")
    return rate


def keep_for_editing(folder, separated, mix):
    """Keep only missing tracks. Both directories are on the project volume."""
    incoming = files(separated)
    if format_of([*incoming, mix]) != 44100:
        raise ValueError("Vocal editing requires 44.1 kHz stereo tracks.")
    pending = []
    for source, target in zip(incoming, files(folder)):
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError(f"Check {target.name} in the project folder. Existing files are protected.")
        if target.exists():
            try:
                format_of([target, mix])
            except (ValueError, RuntimeError, OSError) as exc:
                raise ValueError(
                    f"{target.name} does not match the performance. Use Transcribe again to start a new project."
                ) from exc
        else:
            pending.append((source, target))
    added = []
    try:
        for source, target in pending:
            # Exclusive creation prevents a concurrent render replacing an
            # existing file. Removing the temporary directory leaves the link.
            try:
                os.link(source, target)
            except OSError as exc:
                # Removable drives and some network shares lack hard links.
                # Never turn a collision into a replacement, even on retry.
                if (exc.errno not in (errno.ENOTSUP, errno.EPERM, errno.ENOSYS, errno.EXDEV)
                        and getattr(exc, "winerror", None) not in (1, 50)):
                    raise
                with source.open("rb") as src, target.open("xb") as dst:
                    added.append((target, os.fstat(dst.fileno())))
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
            else:
                added.append((target, source.stat()))
    except (OSError, KeyboardInterrupt):
        for target, original in reversed(added):
            try:
                if os.path.samestat(target.lstat(), original):
                    target.unlink()
            except FileNotFoundError:
                pass
        raise


def render(directory, output):
    """Sum just the six saved tracks and leave headroom without changing their balance."""
    import numpy as np
    import soundfile as sf

    paths = files(directory)
    rate = format_of(paths)
    if output.exists():
        raise FileExistsError(output)
    with ExitStack() as stack:
        tracks = [stack.enter_context(sf.SoundFile(p)) for p in paths]

        def blocks():
            for track in tracks:
                track.seek(0)
            for x in tracks[0].blocks(65536, dtype="float32"):
                for track in tracks[1:]:
                    x += track.read(len(x), dtype="float32")
                yield x

        peak = max(float(np.max(np.abs(x))) for x in blocks())
        scale = 0.94 / max(peak, 0.94)
        with sf.SoundFile(output, "x", rate, 2, subtype="PCM_24", format="FLAC") as dest:
            for x in blocks():
                dest.write(x * scale)
    return scale


GENERATED_MIX = "Generated performance.flac"
GENERATED_PARTS = ("Bass", "Drums", "Guitar", "Piano", "Keys", "Singing")


def generated_files(directory):
    parts = [directory / (name + ".flac") for name in GENERATED_PARTS]
    if (directory / "Backing.flac").is_file():
        parts.append(directory / "Backing.flac")
    return parts


def generated(folder):
    """Ignore incomplete jobs, including those interrupted while rendering."""
    import re

    versions = []
    for path in folder.glob("Generated*"):
        match = re.fullmatch(r"Generated(?: \((\d+)\))?", path.name)
        if match and (path / "Performance.json").is_file() and (path / GENERATED_MIX).is_file():
            import json

            try:
                info = json.loads((path / "Performance.json").read_text())
                if "backing" in info.get("notes", {}) and not (path / "Backing.flac").is_file():
                    continue
            except (OSError, ValueError, TypeError, AttributeError):
                continue
            if all(p.is_file() for p in generated_files(path)):
                versions.append((int(match[1] or 1), path))
    return max(versions, default=(0, None))[1]
