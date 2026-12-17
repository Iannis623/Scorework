"""Small deterministic tests without recordings or network access."""

from pathlib import Path
import tempfile, sys
import numpy as np
import soundfile as sf
import mido

root = Path(__file__).resolve().parent
sys.path[:0] = [
    str(root / "app"),
    str(root.parent / "Scorework"),
]
import platform_support as host
sys.path.insert(0, str(host.app_dir() / "song-libs"))
import songpulse as pulse
import lyrics

with tempfile.TemporaryDirectory() as temp:
    audio = Path(temp) / "pulse.wav"
    sr = 44100
    x = np.zeros(sr * 45, dtype=np.float32)
    sf.write(audio, x, sr)
    assert pulse.tempo([audio], 110) == (110, [])
    for start in range(0, len(x) - 500, sr // 2):
        x[start : start + 500] = np.hanning(500) * np.sin(0.3 * np.arange(500))
    sf.write(audio, x, sr)
    assert pulse.tempo([audio], 114)[0] == 120
    assert not lyrics.regions(x[:200])
    assert not lyrics.clean([dict(word="hi", start=0, end=0.2, confidence=0.5)], [(0, 0.2)])
    words = [
        dict(word="Blue", start=0, end=0.4, confidence=0.9),
        dict(word="sky", start=0.75, end=1, confidence=0.9),
    ]
    lyrics.sidecars(Path(temp), words)
    assert (Path(temp) / "Lyrics.lrc").read_text().startswith("[00:00.00]Blue sky")
    abc = 'M:4/4\nL:1/8\nK:C\nV: Vocal\n"C"C2-C1D5|\n'
    times = np.arange(17) * 0.25
    out, n = lyrics.underlay(abc, words, [(0, 60, 1.5), (1.5, 62, 2.5)], times)
    assert n == 2 and "w: Blue _ sky" in out
    assert lyrics.underlay(abc, words, [], times) == (abc, 0)
    mid = mido.MidiFile(ticks_per_beat=480)
    mid.tracks.append(
        mido.MidiTrack(
            [mido.MetaMessage("time_signature"), mido.MetaMessage("set_tempo", tempo=550000)]
        )
    )
    mid.tracks.append(
        mido.MidiTrack(
            [mido.Message("note_on", note=60), mido.Message("note_off", note=60, time=8 * 480)]
        )
    )
    pulse.retime(mid, times)
    assert abs(mid.length - 4) < 0.001 and pulse.midi_events(mid, 1) == [(0, 60, 8)]
    block = 'V: Vocal\n"C"z8|"G"z8|\nV: Ins\nC2E2G2B2|z3d1c1d1B2|\n'
    repeated = "M:4/4\nL:1/8\nK:C\n" + 3 * block
    clock = np.arange(49) * 0.25
    spec = np.zeros((500, 128))
    assert not pulse.complete_figures(repeated, clock, spec)[1]
    spec[:, 71] = 1
    revised, edits = pulse.complete_figures(repeated, clock, spec)
    assert len(edits) == 3 and revised.count("B2-|B3") == 3
    assert not pulse.complete_figures(repeated.replace('"G"z8', '"G"G8'), clock, spec)[1]
    assert not pulse.repeated_meter(repeated, clock, 120)[1]
    assert not pulse.complete_figures(repeated.replace("K:C", "K:none"), clock, spec)[1]
print("Song tests passed")


def section(notes, signature="4/4"):
    chords = ["C", "F", "G", "Am"]
    vocal = "".join(
        '"' + chords[k] + '"z' + str(8 if signature == "4/4" else 4) + "|"
        for k in range(len(notes))
    )
    return (
        "V: Vocal\nM:"
        + signature
        + "\n"
        + vocal
        + "\nV: Ins\nM:"
        + signature
        + "\n"
        + "|".join(notes)
        + "|\n"
    )


figure = ["C2E2D2C2", "A2F2G2A2", "B2A2G2D2", "E2D2C2A2"]
early = section(figure)
late = section(figure[:-1] + ["z4E2D2"]) + section(["C2A2"], "2/4").replace('"C"', '"Am"')
piece = "M:4/4\nL:1/8\nK:C\n" + early + late + section(["C8"])
warped = np.interp(np.arange(77) * 0.5, [0, 16, 34, 38], [0, 8, 16, 18])
fixed, changes = pulse.repeated_meter(piece, warped, 120)
assert len(changes) == 1 and "M:2/4" not in fixed and fixed.count("E2D2C2A2") == 2
assert not pulse.repeated_meter(piece, np.arange(77) * 0.25, 120)[1]
assert not pulse.repeated_meter(piece.replace("z4E2", "z4B2"), warped, 120)[1]
assert not pulse.repeated_meter(piece.replace('"Am"z4', '"Am"G4'), warped, 120)[1]
print("Repeated phrase checks passed")
