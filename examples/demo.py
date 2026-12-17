"""Write an original 16-second melody and piano MIDI using only Python's standard library."""

import argparse
import math
import struct
import sys
import wave
from array import array
from pathlib import Path

SR = 44100
# Eight bars at 120 BPM. Durations are in eighth notes.
BARS = [
    (48, [(64, 2), (67, 1), (69, 1), (72, 3), (71, 1)]),
    (45, [(69, 2), (64, 2), (60, 2), (62, 2)]),
    (41, [(65, 3), (69, 1), (72, 2), (76, 2)]),
    (43, [(74, 2), (71, 2), (67, 4)]),
    (48, [(76, 2), (72, 1), (71, 1), (69, 2), (67, 2)]),
    (45, [(64, 2), (69, 2), (72, 3), (76, 1)]),
    (41, [(77, 2), (76, 1), (74, 1), (72, 2), (71, 2)]),
    (48, [(67, 2), (64, 2), (60, 4)]),
]


def number(value):
    out = [value & 127]
    while value > 127:
        value >>= 7
        out.insert(0, 128 | (value & 127))
    return bytes(out)


def midi():
    events = []
    for bar, (bass, melody) in enumerate(BARS):
        for pitch, start, duration in [(bass, 0, 4), (bass + 7, 4, 4)]:
            tick = (8 * bar + start) * 240
            events += [(tick, 0x90, pitch, 52), (tick + duration * 240 - 14, 0x80, pitch, 0)]
        tick = bar * 1920
        for pitch, length in melody:
            events.append((tick, 0x90, pitch, 85))
            tick += length * 240
            events.append((tick - 12, 0x80, pitch, 0))
    track = bytearray.fromhex("00 ff 51 03 07 a1 20 00 ff 58 04 04 02 18 08")
    last = 0
    for tick, op, pitch, vel in sorted(events):
        track.extend(number(tick - last) + bytes((op, pitch, vel)))
        last = tick
    track.extend(number(8 * 1920 - last) + bytes.fromhex("ff 2f 00"))
    return (
        b"MThd"
        + struct.pack(">IHHH", 6, 0, 1, 480)
        + b"MTrk"
        + struct.pack(">I", len(track))
        + track
    )


def melody_wav(path):
    pcm = array("h")
    for _, melody in BARS:
        for note, duration in melody:
            freq = 440 * 2 ** ((note - 69) / 12)
            length = SR * duration // 4
            for i in range(length):
                t = i / SR
                phase = 2 * math.pi * freq * t
                value = math.sin(phase) + 0.25 * math.sin(2 * phase) + 0.13 * math.sin(3 * phase)
                shape = max(0, min(1, t / 0.008, (length - i - 0.026 * SR) / (SR * 0.044)))
                pcm.append(round(15000 * value * shape * math.exp(-1.6 * t)))
    if sys.byteorder == "big":
        pcm.byteswap()
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, SR, 0, "NONE", "not compressed"))
        w.writeframes(pcm.tobytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "folder", nargs="?", type=Path, default=Path.home() / "Music/Scorework demo"
    )
    folder = parser.parse_args().folder.expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    solo, piano = folder / "Daybreak.wav", folder / "Daybreak.mid"
    if any(p.exists() or p.is_symlink() for p in (solo, piano)):
        parser.error("Choose a new folder. A demo file already exists here.")
    melody_wav(solo)
    piano.write_bytes(midi())
    print("Single instrument ·", solo)
    print("Piano score ·", piano)
