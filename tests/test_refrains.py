"""Automatic chorus repair, timing and protection of independent lyric takes."""

from pathlib import Path
import numpy as np
import sys
import copy

home = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(home / ("app" if (home / "app").exists() else "Scorework")))
import refrains as rf
from align_words import LABELS


def line(text, offset=0.0, conf=0.94):
    return [
        dict(
            word=s,
            start=round(4 + offset + i * 0.5, 3),
            end=round(4.5 + offset + i * 0.5, 3),
            confidence=conf,
        )
        for i, s in enumerate(text.split())
    ]


def selection():
    first = line("come into the room while we wait")
    original = (
        first
        + line("come to the room while we wait", 14)
        + line("come into the room while we wait", 26)
    )
    group = [(390, 985, [0, 1400, 2600])]

    def take(words):
        return list(rf.candidates(words, group))

    assert len(take(original)) == 1
    assert not take(original[:-7])
    assert not take([dict(w, backing=True) if w in first else w for w in original])
    assert not take(
        [dict(w, recovered="repeat") if w in first else w for w in original]
    )
    assert not take(
        first
        + line("come into the room while we wait", 14)
        + line("come into the room while we wait", 26)
    )
    other = line("come to the room while we wait")
    assert not rf.agreement([first, other])
    assert not rf.agreement(
        [first, line("come into the room while we wait", conf=0.52)]
    )
    assert len(rf.agreement([other, first, copy.deepcopy(first)])) == 7


def recognition():
    offered = line("let the sun come out again", conf=0.97)
    lyric = line("let the rain come out again", conf=0.56)
    old = copy.deepcopy(lyric)
    lyric[2]["confidence"] = 0.98
    strong = copy.deepcopy(lyric)
    assert rf.reconcile(strong, [(0, strong)], offered)[1] == 0
    repaired, n = rf.reconcile(old, [(0, old)], offered)
    assert n == 1 and list(map(rf.key, repaired)) == list(map(rf.key, offered))
    assert old[2]["word"] == "rain"
    assert all(
        a["start"] < a["end"] <= b["start"] for a, b in zip(repaired, repaired[1:])
    )
    assert repaired[2].get("recovered") == "refrain"
    assert rf.reconcile(old, [(4400, old)], offered)[1] == 0
    assert (
        rf.reconcile(old, [(0, old)], line("an unrelated line has little weight"))[1]
        == 0
    )
    times = [4.0, 4.5, 5.12, 5.32, 6.0, 6.5, 7.0]
    bounded = rf.boundaries(times, [w["word"] for w in repaired], repaired)
    assert bounded[3] - bounded[2] > 0.37 and all(np.diff(bounded) > 0.12)
    assert times[2] == 5.12
    assert rf.boundaries(times, ["irrelevant"], repaired) == times
    assert rf.boundaries(times, [w["word"] for w in repaired], strong) == times
    # A mistaken cue extending into the next line must never reorder words.
    assert rf.reconcile(old + [dict(old[-1], start=6.38)], [(0, old)], offered)[1] == 0


def retiming():
    # An otherwise recognizable phrase was timestamped during a long
    # instrumental break. Two independent performances agree on its onset.
    rng = np.random.default_rng(855)
    spec = rng.standard_normal((3850, 16))
    spec /= np.linalg.norm(spec, axis=1, keepdims=True)
    env = np.ones(len(spec))
    first = line("where are we now", offset=7)
    second = line("where are we now", offset=17)
    third = line("where are we now", offset=27)
    for j in (2100, 3100):
        spec[j - 23 : j + 211] = spec[1077:1311]
    env[900:1100] = 0
    bad = copy.deepcopy(first)
    bad[0].update(start=3.0, end=3.007, confidence=0.15)
    bad[1].update(start=3.007, end=3.025)
    bad[2].update(start=3.025, end=12.50)
    words = bad + second + third
    repaired, moved, removed = rf.retime(words, env, spec)
    assert moved == 4 and not removed
    assert abs(repaired[0]["start"] - 11.0) < 0.08 and repaired[3]["end"] == 13.0
    assert words[0]["start"] == 3.0
    assert rf.retime(bad + second, env, spec)[1] == 0
    assert rf.retime(words, env, spec[::-1].copy() * 0.25)[1] == 0
    assert rf.retime(first + second + third, env, spec)[1] == 0
    duplicate = dict(first[0], end=11.06, confidence=0.03)
    assert rf.retime([duplicate] + first, env, spec) == (first, 0, 1)
    assert rf.retime([dict(duplicate, confidence=0.97)] + first, env, spec)[2] == 0


def time_edges():
    take = [
        dict(word="half", start=1.0, end=1.72),
        dict(word="step", start=2.65, end=2.80),
    ]
    z = np.full((160, len(LABELS)), -10.0)
    z[:, 0] = -1.0
    z[82, LABELS.index("S")] = -0.1
    z[85, LABELS.index("T")] = -0.15
    a, n = rf.squeezed(take, z, np.ones(320))
    assert (
        n == 1
        and abs(a[1]["start"] - 1.616) < 0.001
        and a[0]["end"] == a[1]["start"]
        and take[0]["end"] == 1.72
    )
    for prob in [None, np.zeros_like(z), z[:20]]:
        assert rf.squeezed(take, prob, np.ones(320)) == (take, 0)
    quiet = np.ones(320)
    quiet[143:270] = 0
    assert rf.squeezed(take, z, quiet) == (take, 0)
    assert rf.squeezed([take[0], dict(take[1], backing=True)], z, np.ones(320))[1] == 0
    assert rf.squeezed([take[0], dict(take[1], word="next")], z, np.ones(320))[1] == 0


def spectra():
    r = np.random.default_rng(16)
    t = np.arange(50181) / 16000
    y = 0.1 * np.sin(2 * np.pi * (130 * t + 15 * t * t))
    x = rf.ensemble([y + r.normal(0, 0.01, len(t)) for _ in range(3)])
    assert (
        x.shape == y.shape and np.isfinite(x).all() and np.corrcoef(x, y)[0, 1] > 0.98
    )


if __name__ == "__main__":
    selection()
    recognition()
    retiming()
    time_edges()
    spectra()
    print(
        "Repeated lead, alternate verse, quiet gaps, boundary and spectrum checks passed"
    )
