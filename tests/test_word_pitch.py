"""Pitch-only edits and mixed lyric / melody plans. No singer model needed."""

from pathlib import Path
import tempfile
import json
import sys
import subprocess
import numpy as np
from scipy import signal
import soundfile as sf

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import stem_audio as stems
import word_mix
import word_edits as we
from singing import RATE


def hz(samples):
    freq, power = signal.periodogram(samples.mean(1), fs=RATE, nfft=RATE * 3)
    return freq[power.argmax()]


def run(folder):
    g = folder / "Generated"
    g.mkdir()
    t = np.arange(4 * RATE) / RATE
    lead = np.stack(
        [0.092 * np.sin(480 * np.pi * t), 0.076 * np.sin(480 * np.pi * t)], axis=1
    ).astype("float32")
    back = np.stack(
        [0.038 * np.sin(640 * np.pi * t), 0.031 * np.sin(640 * np.pi * t)], axis=1
    ).astype("float32")
    band = np.stack(
        [0.068 * np.sin(170 * np.pi * t), 0.052 * np.sin(178 * np.pi * t)], axis=1
    ).astype("float32")

    def write(p, x):
        sf.write(p, x, RATE, subtype="PCM_24")

    write(g / "Backing.flac", back)
    for path in stems.generated_files(g):
        if path.stem == "Singing":
            write(path, lead)
        elif path.stem == "Bass":
            write(path, band)
        elif path.stem != "Backing":
            write(path, np.zeros_like(band))
    gain = 0.81
    write(g / stems.GENERATED_MIX, (lead + back + band) * gain)
    write(folder / "vocals.flac", lead + back)
    (g / "Performance.json").write_text(json.dumps(dict(master_gain=gain)))
    words = "[00:01.00]Open eyes\n"
    phrases = [dict(start=1.0, units=[["Open", 129], ["eyes", 55]])]
    (g / "Lyrics.lrc").write_text(words)
    curve = [dict(cue=1.0, index=0, token="Open", steps=[[0.0, 2], [0.5, -3]])]
    only = we.plans(words, words, phrases, melody=curve)
    assert len(only) == 1 and only[0]["pitch_only"]
    assert we.pitch_label(only[0]) == "+2 → -3 st"
    both = we.plans(words, words.replace("Open", "Blue"), phrases, melody=curve)
    assert len(both) == 1 and not both[0].get("pitch_only") and both[0]["new"] == "Blue"
    for plan in [
        curve * 2,
        [dict(curve[0], cue=1.2)],
        [dict(curve[0], token="unknown")],
        [dict(curve[0], steps=[[0.0, 5], [0.0, -4]])],
    ]:
        try:
            we.plans(words, words, phrases, melody=plan)
        except ValueError:
            pass
        else:
            raise AssertionError
    if (
        "rubberband"
        not in subprocess.run(
            ["ffmpeg", "-v", "error", "-filters"], capture_output=True, text=True
        ).stdout
    ):
        print(
            "Routing tested. Local pitch processing unavailable on this installation."
        )
        return

    class Worker:
        APP = folder

        @staticmethod
        def tell(*args, **kwargs):
            pass

    opts = dict(
        new_text=words,
        sheet_melody=curve,
        cuts=[dict(only[0], reviewed=True)],
        match_tone=True,
        check_words=True,
    )
    word_mix.render(opts, Worker, folder, g, folder, phrases)
    changed = folder / "Lyric edit 001"
    meta = json.loads(changed.with_suffix(".json").read_text())
    assert meta["sheet_melody"] == curve and meta["changes"][0]["pitch_only"]
    a, b = meta["changed_samples"][0]
    assert a == RATE and b == RATE + 129 * 512
    old = sf.read(g / "Singing.flac", dtype="float32")[0]
    new = sf.read(changed / "Singing.flac", dtype="float32")[0]
    for u, n in ((0.25, 2), (0.75, -3)):
        centre = a + round(u * (b - a))
        actual = hz(new[centre - 9700 : centre + 9700])
        assert abs(1200 * np.log2(actual / (240 * 2 ** (n / 12)))) < 10, actual
    assert np.array_equal(old[:a], new[:a]) and np.array_equal(old[b:], new[b:])
    assert np.array_equal(
        sf.read(g / "Backing.flac", dtype="int32")[0],
        sf.read(changed / "Backing.flac", dtype="int32")[0],
    )
    x = sf.read(g / stems.GENERATED_MIX, dtype="float32")[0]
    y = sf.read(changed.with_suffix(".flac"), dtype="float32")[0]
    assert abs(y - x - gain * (new - old)).max() < 1.0e-6
    assert np.array_equal(x[:a], y[:a]) and np.array_equal(x[b:], y[b:])
    print(
        "Both semitone shifts measured within 10 cents. Band, backing and untouched samples preserved."
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as name:
        run(Path(name))
