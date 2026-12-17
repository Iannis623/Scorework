"""Small offline regression tests for score-based guitar, phrase memory and lyric edits."""

import sys
from pathlib import Path
import numpy as np

root = Path(__file__).resolve().parent
sys.path.insert(
    0, str(root / "app" if (root / "app").is_dir() else root.parent / "Scorework")
)
import engine  # noqa: F401  (activates the offline worker)
import partials, song_memory, lyric_edit, voice_profile, vocal_cues
from singing import RATE, HOP


def check():
    t = np.arange(RATE * 2) / RATE
    x = (0.2 * np.sin(2 * np.pi * (200 * t + 40 * t * t))).astype("f")
    model = partials.fit(x)
    assert set(model) == {"curves", "hop", "voices"}
    y = partials.stereo(model, len(x))
    assert y.shape == (len(x), 2) and np.all(np.isfinite(y))
    assert np.max(abs(y)) < 0.96 and abs(y).max() > 0.01
    assert np.max(abs(y.mean(1) - 0.84 * partials.synth(model, len(x)))) < 2e-6
    assert not np.allclose(y[:, 0], x)
    for i in range(1, 18):
        w = y[i * 4410 : (i + 1) * 4410].mean(1)
        assert abs(np.abs(np.fft.rfft(w)).argmax() * 10 - (200 + 8 * (i + 0.5))) < 8
    for n in [4410, 10000, 84323]:
        m = partials.fit(np.zeros(n, dtype="float32"))
        assert not partials.stereo(m, n).any()

    def word(s, a, c=0.95):
        return dict(start=a, end=a + 0.36, word=s, confidence=c)

    old = [
        word("can", 0),
        word("you", 0.5),
        word("hear", 1),
        word("me", 1.45),
        word("now", 4.5),
    ]
    alt = old[:-1] + [word("hear", 2.4), word("me", 3)] + old[-1:]
    out = song_memory.agree(old, [alt])
    assert len(out) == 7 and out[4]["backing"]
    assert len(song_memory.learn(out, np.zeros(90000, "f"))) == 7
    cues = vocal_cues.from_words(out)
    assert any(back and line == "hear me" for _, line, back in cues)
    q = dict(
        start=1.0,
        units=[["On", 32], ["our", 32], ["way", 64]],
        times=[0, 1.5],
        pitches=[60, 61],
        dynamics=[1, 1],
    )
    updated = lyric_edit.changed_lines(
        "[00:01.00]On our way", "[00:01.00]On my way", [q], {}
    )[0]
    assert q["units"][1][0] == "our" and updated["units"][1][0] == "my"
    z = np.ones((4 * RATE, 2), "f") * 0.1
    original = z.copy()
    ranges = lyric_edit.replace(
        z, z * 0.7, z, updated, np.ones(220 * HOP, "f") * 0.25, q
    )
    a, b = ranges[0]
    assert (
        RATE < a < b < RATE * 2
        and np.array_equal(z[:a], original[:a])
        and np.array_equal(z[b:], original[b:])
    )
    assert np.any(z[a:b] != original[a:b])
    assert voice_profile.fit([], z, None, set()) == {}
    try:
        lyric_edit.changed_lines("[00:01.00]One", "[00:03.00]Two", [q], {})
    except ValueError:
        pass
    else:
        raise AssertionError("Changed timestamp accepted")
    print(
        "Guitar sweeps, silence, lyric echoes, lead timing and edit boundaries passed"
    )


if __name__ == "__main__":
    check()
