"""Private caching, bounded listening and section selection without models."""

from pathlib import Path
import tempfile
import sys
import json
from unittest.mock import patch
import numpy as np
import soundfile as sf

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base / "tests"))
from link_support import make_link

sys.path.insert(0, str(base / ("app" if (base / "app").exists() else "Scorework")))
import word_listen as wl, word_edits as we


def test_bounds():
    lines = "Intro\n[00:00.15]A\n[00:00.15](echo)\n[00:02.30]B\n[01:17.55]C"
    assert we.audition_span(lines, 0) is None
    assert we.audition_span(lines, None) is None
    assert np.allclose(we.audition_span(lines, 1), (0, 2.59))
    assert np.allclose(we.audition_span(lines, 3), (1.96, 10.0))
    assert np.allclose(we.audition_span(lines, 4), (77.21, 5.63))
    assert we.audition_span(lines, 4, 1) is None
    assert we.audition_span(lines, 0, 4) is None
    assert we.audition_span(lines, 1, 5) is None
    assert np.allclose(we.audition_span(lines, 1, 2), (0, 2.59))
    assert np.allclose(we.audition_span(lines, 1, 3), (0, 12.15))
    assert np.allclose(we.audition_span(lines, 3, 4), (1.96, 80.88))
    rate = 16000
    x = np.ones(205 * rate, dtype="f")
    x[round(52.4 * rate) : round(52.8 * rate)] = 0
    bounds = list(wl.sections(x, [(0.0, 132.0), (136.0, 145.0), (195.0, 201.0)]))
    assert 52.4 < bounds[0][1] < 52.8 and len(bounds) == 4
    assert all(0 <= a < b <= 205 and b - a < 65 for a, b in bounds)
    assert all(b <= c for (a, b), (c, d) in zip(bounds, bounds[1:]))
    assert list(wl.sections(x, [])) == []


def test_retry():
    rate = 16000
    active = [(1, 10), (10.6, 19.5)]
    x = np.full(20 * rate, 0.2, dtype="f")
    x[10 * rate : int(10.6 * rate)] = 0

    class Reader:
        def __init__(self, *texts):
            self.results = iter(texts)

        def read(self, samples):
            return next(self.results)

    calls = []
    result = wl.read_section(
        Reader("oh", "sing one line", "and one more"),
        x,
        0.0,
        20.0,
        active,
        calls.append,
    )
    assert len(result) == 2 and len(calls) == 1
    assert result[0]["end"] == result[1]["start"] and 10 <= result[0]["end"] <= 10.6
    # Do not silently fill a long rest with invented words.
    sparse = wl.read_section(Reader(""), x, 0.0, 20.0, [(2, 3)], calls.append)
    assert len(calls) == 1 and sparse[0]["text"] == ""
    failed = wl.read_section(
        Reader("oh", "sing sing", "sing sing"), x, 0.0, 20.0, active, calls.append
    )
    assert len(failed) == 1 and failed[0]["text"] == "oh"
    # A decoder can also get trapped on a single vowel, or keep emitting
    # a short phrase. Keep real chants, ordinary repetitions and fast rap.
    loop = "Ooh, ooh! " * 85 + "Ooh."
    assert wl.without_loop(loop, 16.1) == ""
    assert wl.without_loop("The sky. " + "Sing with me! " * 60 + "One day.", 16) == "The sky. One day."
    for words in ("oh " * 24, "Here we go! " * 9, "one two three four five six seven " * 20):
        assert wl.without_loop(words, 20) == words
    result = wl.read_section(
        Reader(loop, "stand with me", "when I call"), x, 0, 20, active, calls.append
    )
    assert [r["text"] for r in result] == ["stand with me", "when I call"]
    failed = wl.read_section(
        Reader("One line. " + loop, loop, loop), x, 0, 20, active, calls.append
    )
    assert wl.as_text(failed) == "One line."
    for ending in ("nothing like the opening", "line one is backwards"):
        retry = wl.read_section(
            Reader("One line. " + loop, ending, "another phrase"), x, 0, 20, active, calls.append
        )
        assert wl.as_text(retry) == "One line."
    kept = wl.read_section(
        Reader("One line. " + loop, "one line", "another phrase"), x, 0, 20, active, calls.append
    )
    assert len(kept) == 2 and "another" in wl.as_text(kept)
    silent = wl.read_section(Reader(loop), x, 0, 20, [(7, 9)], calls.append)
    assert not wl.as_text(silent)
    # Adjacent sections may overlap the breath, never the active spans.
    bounds = list(wl.sections(x, active, limit=12))
    assert bounds[1][0] == 10.6 - 0.48
    assert 10 < bounds[1][0] <= bounds[0][1] < 10.6


def test_cached(root):
    voice = root / "vocals.flac"
    path = root / "models/performance" / wl.MODEL
    path.mkdir(parents=True)
    (path / "installed.json").write_text("{}")
    t = np.arange(44100 * 2) / 44100
    x = np.sin(2 * np.pi * 440 * t) * 0.2
    sf.write(voice, x, 44100)
    assert not wl.available(root) and wl.load(voice, root) is None

    class TestReader:
        def __init__(self, home):
            assert root == home

        def read(self, samples):
            assert len(samples) == 32000
            return "A new line. Another one!"

    with (
        patch.object(wl, "available", lambda app: True),
        patch.object(wl, "Reader", TestReader),
    ):
        calls = []
        result = wl.transcribe(voice, root, calls.append)
        assert calls and wl.as_text(result) == "A new line.\nAnother one!"
        calls.clear()
        assert wl.transcribe(voice, root, calls.append) == result and not calls
        assert wl.load(voice, root) == result
        p = wl.cache_file(voice, root)
        p.write_text(
            json.dumps(
                dict(version=wl.VERSION, sections=[dict(start=1, end=-1, text="bad")])
            )
        )
        assert wl.load(voice, root) is None
        for invalid in (
            [dict(start=0, end=7600, text="too long")],
            [dict(start=0, end=1, text="ah " * 8000)],
            [dict(start=0, end=16, text="ah " * 171)],
            [dict(start=3, end=4, text="late"), dict(start=1, end=2, text="early")],
        ):
            assert wl.store(p, invalid)
            assert wl.load(voice, root) is None
        p.write_text("{")
        assert wl.load(voice, root) is None
        assert wl.store(p, result)
        assert wl.load(voice, root) == result
        (path / "installed.json").write_text('{"new":true}')
        assert wl.load(voice, root) is None
        assert wl.store(wl.cache_file(voice, root), result)
        sf.write(voice, x[:44100], 44100)
        assert wl.load(voice, root) is None
        other = root / "distinct"
        other.mkdir()
        if make_link(other / "vocals.flac", voice) and make_link(
            other / ".lyric-checks", root / ".lyric-checks"
        ):
            assert not wl.store(wl.cache_file(other / "vocals.flac", root), result)
            assert wl.load(other / "vocals.flac", root) is None


def test_clip_reader():
    import gpu_audio

    wave = np.tile(np.sin(.08 * np.arange(24000))[:, None], (1, 2)).astype("f")
    clips = [wave, np.zeros_like(wave), .15 * wave]
    with patch.object(wl, "available", return_value=True), \
            patch.object(wl.model_store, "ready", return_value=True), \
            patch.object(gpu_audio, "device", return_value={"index": 1}) as gpu, \
            patch.object(gpu_audio, "Reader") as fast, patch.object(wl, "Reader") as cpu:
        fast.return_value.read.side_effect = ["one", "two"]
        cpu.return_value.read.return_value = "cpu"
        assert wl.read_clips(base, clips) == (["one", "", "two"], "vulkan")
        (waves,) = fast.return_value.prepare.call_args.args
        assert len(waves) == 2 and max(np.max(abs(x)) for x in waves) < .89
        assert not cpu.called
        fast.return_value.prepare.side_effect = RuntimeError("offline")
        assert wl.read_clips(base, clips) == (["cpu", "", "cpu"], "cpu")
        try:
            wl.read_clips(base, clips, "vulkan")
        except ValueError as exc:
            assert "GPU" in str(exc)
        else:
            raise AssertionError("A forced GPU run must explain failure.")
        gpu.reset_mock()
        assert wl.read_clips(base, clips, "cpu")[1] == "cpu" and not gpu.called
        assert wl.read_clips(base, [clips[1]]) == ([""], "silent")
        assert not gpu.called
    with patch.object(wl, "available", return_value=False):
        try:
            wl.read_clips(base, clips)
        except ValueError as exc:
            assert "Models" in str(exc)
        else:
            raise AssertionError("Missing or damaged weights cannot run.")


if __name__ == "__main__":
    test_bounds()
    test_retry()
    test_clip_reader()
    with tempfile.TemporaryDirectory() as name:
        test_cached(Path(name))
    print(
        "Vocal sections, cue playback limits, isolated reader and cache changes passed"
    )
