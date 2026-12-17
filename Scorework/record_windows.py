"""Bounded microphone capture for the word editor, with no files on disk."""

from contextlib import closing
from pathlib import Path
import sys


def device_format(device, rate):
    """Prefer direct mono capture. Some Windows drivers expose only 48 kHz stereo."""
    try:
        device.check_input_settings(channels=1, dtype="int16", samplerate=rate)
        return rate, 1
    except device.PortAudioError:
        info = device.query_devices(kind="input")
    native = round(info["default_samplerate"])
    if not 8000 <= native <= 384000:
        raise RuntimeError("The microphone reported an unsupported sample rate.")
    for channels in (1, 2):
        if channels > info["max_input_channels"]:
            break
        try:
            device.check_input_settings(channels=channels, dtype="int16", samplerate=native)
            return native, channels
        except device.PortAudioError:
            continue
    raise RuntimeError("The microphone does not support mono or stereo input.")


def record(stream, output, frames, source_rate=44100, channels=1, target_rate=44100):
    """Start capture after loading any resampler to avoid an initial buffer overrun."""
    converter = None
    if channels != 1 or source_rate != target_rate:
        import numpy as np
        if source_rate != target_rate:
            import soxr
            converter = soxr.ResampleStream(source_rate, target_rate, 1, dtype="int16")
    remaining = (frames * source_rate + target_rate - 1) // target_rate
    written = 0
    stream.start()
    while remaining:
        count = min(1024, remaining)
        data, overflow = stream.read(count)
        if overflow:
            raise RuntimeError("The microphone could not keep up.")
        remaining -= count
        if channels != 1 or converter is not None:
            pcm = np.frombuffer(data, dtype="<i2")
            if channels == 2:
                pcm = pcm.reshape(-1, 2).mean(axis=1).astype("<i2")
            if converter is not None:
                pcm = converter.resample_chunk(pcm, last=not remaining)
            data = pcm[:frames - written].tobytes()
        if data:
            output.write(data)
            written += len(data) // 2
    if written != frames:
        raise RuntimeError("The microphone recording ended early.")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from word_samples import RATE, MAX_SEC
    import sounddevice

    rate, channels = device_format(sounddevice, RATE)
    with closing(sounddevice.RawInputStream(
        samplerate=rate, channels=channels, dtype="int16"
    )) as mic:
        record(mic, sys.stdout.buffer, MAX_SEC * RATE, rate, channels, RATE)
