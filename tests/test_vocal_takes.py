"""Short take comparison and conservative fallback without voice models."""

import copy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import soundfile as sf

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base / ("app" if (base / "app").is_dir() else "Scorework")))
import model_store
import requirements_check
import vocal_takes as takes
import word_listen


def models():
    packs = {k: {"state": "ready"} for k in model_store.CATALOG}
    for k in ("song", "reader"):
        packs[k]["state"] = "missing"

    def need(**change):
        opts = dict(mode="Generate", singer="chiaki", lyrics=True, compare_takes=True)
        opts.update(change)
        return requirements_check.needs(opts, dict(models=packs), has_stems=True)

    assert need() == ["reader"]
    assert set(need(backend="vulkan")) == {"reader", "song"}
    for singer in takes.SINGERS:
        assert need(singer=singer) == ["reader"]
    assert not need(compare_takes=False) and not need(lyrics=False)
    assert not need(full_stereo=True) and not need(singer="matched")
    assert not need(mode="Resing")


def exercise():
    phrases = [
        dict(start=i * 2, units=[["Sing", 44], ["again", 43]], pitches=[61, 64], times=[0, 1])
        for i in range(6)
    ]
    phrases[4]["role"] = "harmony"
    phrases[5]["response"] = True
    before = copy.deepcopy(phrases)
    first = (0.25 * np.sin(np.arange(44100) * 0.077)).astype("f")
    other = -first * 0.92
    assert takes.consistent(first, other)
    assert not takes.consistent(first, other / 2)
    assert not takes.consistent(first, other[1:])
    assert not takes.consistent(first, np.full_like(other, np.nan))
    dropout = other.copy()
    dropout[11000:23000] = 0
    assert not takes.consistent(first, dropout)
    assert takes.errors(dict(units=[["21", 80]]), "twenty one") == 0
    assert takes.errors(dict(units=[["21", 80]]), "21") == 0
    assert takes.errors(phrases[0], "") == 1
    called = []

    class Singer:
        def sing(self, q):
            called.append((q["start"], q.get("vocal_take")))
            if "vocal_take" in q:
                return dropout if q["start"] == 6 else other
            return first

    files = []
    responses = iter([["Sing again", "Sing a game", "Swing again", "Sing"], ["Sing again", "Sing along"]])

    def listen(path, app, notify, backend, *, windows):
        files.append(path)
        assert backend == "cpu" and path.name == "vocals.flac"
        wav, rate = sf.read(path)
        assert rate == 44100 and wav.size == (rate + 441) * len(windows)
        expected = first if len(files) == 1 else other
        for i, (start, end) in enumerate(windows):
            assert abs(start - i * 1.01) < .00001 and abs(end - start - 1) < .00001
            assert np.allclose(wav[round(start * rate):round(end * rate)], expected, atol=1e-6)
        return [dict(start=a, end=b, text=text) for (a, b), text in zip(windows, next(responses))]

    warnings = []
    with patch.object(word_listen, "check", side_effect=listen):
        stats = takes.compare(phrases, Singer(), base, "cpu", lambda _: None, warnings)
    assert not warnings and len(files) == 2 and not any(p.exists() for p in files)
    assert [a for a, _ in called] == [0, 2, 4, 6, 2, 4, 6]
    assert stats == dict(checked=4, compared=2, alternate=1, review_ranges=[[4, 5.01], [6, 7.01]])
    assert json.loads(json.dumps(phrases[1])) == dict(before[1], vocal_take=2)
    phrases[1].pop("vocal_take")
    assert phrases == before
    for result in (ValueError("Busy"), [], [dict(start=3, end=4, text="yes")]):
        warnings = []
        with patch.object(word_listen, "check", side_effect=[result]):
            stats = takes.compare(phrases, Singer(), base, "cpu", lambda _: None, warnings)
        assert len(warnings) == 1 and not stats["alternate"] and phrases == before
    groups = list(takes.batches(phrases * 12))
    assert [len(g) for g in groups] == [24, 24]
    long = dict(phrases[0], units=[["Long", 850]])
    assert all(sum(length + 0.6 for _, _, length in g) <= 120
               for g in takes.batches([long] * 30))
    assert not list(takes.batches([dict(long, units=[]), dict(long, units=[["No", 930]])]))

    with TemporaryDirectory() as name:
        project = Path(name)
        receipt = project / "models/performance" / word_listen.MODEL / "installed.json"
        receipt.parent.mkdir(parents=True)
        receipt.write_text("{}")
        previous = project / "Performance.json"
        with patch.object(takes, "read", return_value=["Sing again"]) as reader:
            def measure(backend="cpu"):
                return takes.compare(phrases[:1], Singer(), project, backend,
                                     lambda _: None, [], previous=project)

            cold = measure()
            assert len(cold["scores"]) == 1 and reader.call_count == 1
            previous.write_text(json.dumps({"vocal_takes": cold}))
            assert measure()["reused"] == 1 and reader.call_count == 1
            assert "reused" not in measure("auto")
            first[100] += .00001
            assert "reused" not in measure()
            first[100] -= .00001
            phrases[0]["units"][0][0] = "Fly"
            assert "reused" not in measure()
            phrases[0]["units"][0][0] = "Sing"
            receipt.write_text('{"new":true}')
            assert "reused" not in measure()
            for value in ("null", "[]", "{}", '{"vocal_takes":{"scores":[]}}', "x"):
                previous.write_text(value)
                assert not takes.previous_scores(project)


if __name__ == "__main__":
    models()
    exercise()
    print("Sung line selection, playback shape, model requirements and fallback passed.")
