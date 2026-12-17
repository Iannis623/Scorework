"""Grouped short auditions keep the inter-word material and the outside neighbors."""

from pathlib import Path
import tempfile
import sys
import numpy as np
import soundfile as sf

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_edits as we
import word_try
import word_line

RATE = 44100


def check():
    cuts = [
        dict(
            phrase=i // 2,
            start=0.72 + i * 1.03,
            end=1.30 + i * 1.03,
            new="sing",
            rhythm_ms=[-31, 92],
        )
        for i in range(10)
    ]
    assert we.clip_window(cuts, 3) == (1, 6)
    cuts[3]["phrase"] = 2
    left, right = we.clip_window(cuts, 3)
    neighbors = [cuts[left - 1], cuts[right]]
    all_spans = we.phrasing_plan(cuts, 12 * RATE)
    alone = we.phrasing_plan(cuts[left:right], 12 * RATE, neighbors)
    for i in range(left, right):
        assert alone[i - left] == all_spans[i]
    line = [dict(c, phrase=2) for c in cuts]
    for i in range(len(line)):
        l, r = we.clip_window(line, i)
        assert l <= i < r and r - l <= 6
        assert line[r - 1]["end"] - line[l]["start"] <= 8
    assert we.clip_window(cuts[:1], 0) == (0, 1)
    with tempfile.TemporaryDirectory() as name:
        paths = [Path(name) / (part + ".wav") for part in ["Mix", "Lead", "Harmony"]]
        t = np.arange(4 * RATE) / RATE
        old = 0.051 * np.sin(2 * np.pi * 245 * t[:, None]) * np.array([0.84, 0.77])
        bed = 0.044 * np.cos(2 * np.pi * 92 * t[:, None]) * np.array([0.66, 0.86])
        for path, samples in zip(paths, [bed + old, old * 0.72, old * 0.28]):
            sf.write(path, samples, RATE, subtype="FLOAT")
        changes = []
        for i, cut in enumerate(cuts[:2]):
            a, b = [round(cut[key] * RATE) for key in ("start", "end")]
            y = -old[a + 1 : b - 1] * (1.0 + i * 0.25)
            changes.append((a + 1, b - 1, [bed[a + 1 : b - 1] + y, y * 0.72, y * 0.28]))
        details = {}
        mix, voice, start, stop = word_try.samples(
            paths,
            changes[1],
            cuts[1],
            passage=(changes, cuts[:2]),
            pad=1.65,
            details=details,
        )
        assert (
            details["offset"] == 0
            and start == changes[0][0] - 1
            and stop == changes[1][1] + 1
        )
        assert len(mix) == stop + round(1.65 * RATE)
        np.testing.assert_allclose(mix - voice, bed[: len(mix)], atol=2e-7)
        a, b = changes[0][1], changes[1][0]
        np.testing.assert_allclose(voice[a:b], old[a:b], atol=2e-7)
        for a, b, x in changes:
            np.testing.assert_allclose(voice[a:b], x[1] + x[2], atol=2e-7)
        assert word_line.matched("one two three", ["one", "two three"]) == [True, True]
        assert word_line.matched("one two", ["two", "one"]) == [False, False]
        assert word_line.matched("unknown", ["known"]) == [False]
        assert word_line.matched("sing", ["sing", "sing"]) == [False, False]
        assert word_line.matched("sing sing", ["sing", "sing"]) == [True, True]
        assert word_line.excess("sing sing", ["sing"]) == [1]
        assert word_line.excess("sing sing", ["sing", "sing"]) == [0, 0]
        assert word_line.excess("moon summer moon", ["moon", "summer moon"]) == [0, 0]
        assert word_line.excess("a new day, a new day", ["new day"]) == [1]
        assert word_line.excess("unknown", ["known"]) == [0]

        class Reader:
            def __init__(self):
                self.audio = []

            def decode(self, audio):
                self.audio.append(audio)
                return "sing sing" if len(self.audio) == 1 else "sing"

        reader = Reader()
        word_line.audit(paths, cuts[:2], changes, reader, lambda *_: None)
        assert len(reader.audio) == 2
        for expected, actual in zip((mix, voice), reader.audio):
            np.testing.assert_allclose(expected[: len(actual)], actual, atol=2e-7)
        for p in cuts[:2]:
            assert p["line_check"]["count"] == 2
            assert p["line_check"]["mix_hits"] == 2
            assert p["line_check"]["mix"] and not p["line_check"]["vocal"]
        word_line.audit(paths, cuts[:2], changes, None, lambda *_: None)
        assert all("line_check" not in p for p in cuts)
        try:
            word_try.samples(
                paths, changes[0], cuts[0], passage=([changes[0]] * 2, cuts[:2])
            )
            raise AssertionError("overlap ignored")
        except ValueError:
            pass
    print("Grouped previews, unchanged gaps and outer timing guards passed")


if __name__ == "__main__":
    check()
