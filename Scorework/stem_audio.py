"""Audio sources used by the Song and Separate stems workflows."""

from contextlib import ExitStack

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
