"""Model-free coverage for matching a vocal register and fitting fast words."""

from pathlib import Path
import tempfile, sys
import numpy as np
import soundfile as sf

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_studio
import word_register
import word_voice
import word_texture
from singing import RATE


def tone(note, seconds, level=0.15):
    t = np.arange(round(RATE * seconds)) / RATE
    phase = t * 2 * np.pi * 440 * (2 ** ((note - 69) / 12))
    y = level * (np.sin(phase) + 0.27 * np.cos(2 * phase))
    return np.column_stack((y, 0.93 * y)).astype("float32")


def register(folder):
    file = folder / "isolated.flac"
    x = np.concatenate((tone(57, 3), tone(69, 3), tone(57, 3)))
    sf.write(file, x, RATE)
    phrases = [
        dict(start=t, units=[["one", 71], ["two", 67], ["three", 68]], pitches=[n] * 3)
        for t, n in ((0.0, 57.0), (3.0, 69.0))
    ]
    pool = word_register.References(file, phrases, [0, 1])
    q = dict(pitches=[57.0, 57.0])
    change = dict(start=7.1, end=7.7)
    assert pool.choose(q, change, True) == 0
    assert pool.choose(q, change, False) == 1
    assert pool.choose(q, dict(change, reference="closest"), False) == 0
    assert pool.choose(q, dict(change, reference=0), False) == 0
    assert pool.choose(q, dict(change, reference="lead"), True) == 1
    try:
        pool.choose(q, dict(change, reference=9), False)
    except ValueError:
        pass
    else:
        raise AssertionError
    assert np.isfinite(word_register.describe(x[:6000])["tone"]).all()
    # Reversed polarity must not hide a clear reference from the selector.
    opposite = x.copy()
    opposite[:, 1] = -opposite[:, 0]
    assert word_register.describe(opposite)["level"] > -30
    sf.write(file, opposite, RATE)
    assert sorted(word_studio.prompt_indices(file, phrases)) == [0, 1]


def compact():
    q = dict(
        start=1.5, units=[["open", 24]], times=[0.0, 0.14, 0.28], pitches=[62, 63, 64]
    )
    phones = ["ow", "p", "ax", "n"]
    longer = word_studio.rehearse(q, phones)
    assert longer["units"] == [["open", 52]]
    assert longer["pitches"][0] == 62 and longer["pitches"][-1] > 63.9
    assert word_studio.rehearse(q, ["ow"]) is q
    assert word_studio.rehearse(longer, phones) is longer
    n = 24 * 512
    samples = tone(57, 0.62)[:, 0]
    target = word_voice.compress(samples, n)
    hz = np.argmax(np.abs(np.fft.rfft(target))) * RATE / n
    assert len(target) == n and abs(hz - 220) < 3.0 and np.all(np.isfinite(target))
    left = RATE
    right = left + n
    dry = np.pad(samples, (15 * 512, 15 * 512))
    x = tone(57, 2)
    y, mask = word_texture.render(
        x, dry, None, phones, left, right, 0, "front", rehearsal=52
    )
    assert np.max(abs(y[mask == 0] - x[mask == 0])) == 0
    assert np.std(y[left:right]) > 0.03
    assert np.max(abs(y)) < 1.0


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as name:
        register(Path(name))
    compact()
    print(
        "Closest register, manual reference, guide timing and pitch-preserving compression passed"
    )
