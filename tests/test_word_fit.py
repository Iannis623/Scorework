"""Reversible local syllable, stress and timing checks without any models."""

from pathlib import Path
import copy
import random
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_fit as fit
import word_edits as we

LEX = {
    k: v.split()
    for k, v in {
        "it": "IH1 T",
        "death": "D EH1 TH",
        "clear": "K L IH1 R",
        "yes": "Y EH1 S",
        "pizza": "P IY1 T S AH0",
        "ruin": "R UW1 AH0 N",
        "early": "ER1 L IY0",
        "before": "B IH0 F AO1 R",
        "winter": "W IH1 N T ER0",
        "satellite": "S AE1 T AH0 L AY2 T",
        "x": "EH1 K S",
        "planetary": "P L AE1 N AH0 T EH2 R IY0",
        "cafe": "K AE0 F EY1",
    }.items()
}
frames = we.VOICE_RATE * 12


def cut(a=1, n=0.279, old="it", new="pizza", **kwargs):
    return dict(start=a, end=a + n, new=new, old=old, **kwargs)


def report(*args, **kwargs):
    return fit.assess(cut(*args, **kwargs), lex=LEX)


assert report()["label"] == "Tight fit"
assert "1 → 2" in fit.short(report())
assert report(new="satellite", n=0.13)["blocked"]
assert report(old="ruin", n=1.08)["level"] == 0
assert report(old="before", new="winter", n=0.65)["label"] == "Stress moves"
assert report(old="winter", new="death", n=0.66)["label"] == "Longer vowels"
assert report(new="zz", pronounce="yes")["label"] == "Timing fits"
assert report(new="satellite", n=1.2)["label"] == "New rhythm"
assert report(new="café", n=1.2)["replacement"]["accent"] == 2
assert report(new="кино")["label"] == "Check spelling"
assert report(new="it", pitch_only=True)["label"] == "Same words"
assert fit.profile("brightnewword", lex=LEX)["approximate"]
assert fit.profile("36", lex=LEX)["syllables"] >= 1
assert "pizza" not in fit.dictionary("/path/that/does/not/exist")
assert fit.summary([], frames, LEX) == ("", 0)

original = [cut(), cut(2.0), cut(2.7, rhythm_ms=[0, 24]), cut(3.2, sheet_rhythm=True)]
saved = copy.deepcopy(original)
fit_one, changed = fit.fit(original, frames, [0], LEX)
assert changed == {0} and fit_one[0]["rhythm_ms"] == [-47, 140]
assert fit_one[1:] == original[1:]
assert fit.read(fit_one, frames, LEX)[0]["ms"] == 419
result, changed = fit.fit(original, frames, None, LEX)
assert changed == {0, 1} and original == saved
assert result[2:] == original[2:]
assert fit.fit(result, frames, None, LEX)[1] == set()
assert "Timing and preview" in fit.summary(original, frames, LEX)[0]
for slot in [cut(0.0), cut(11.721)]:
    updated, changed = fit.fit([slot], frames, None, LEX)
    assert changed == {0}
    assert fit.read(updated, frames, LEX)[0]["ms"] == 419
    before = we.phrasing_plan(updated, frames)[0]
    assert 0 <= before[0] <= before[4] < before[5] <= before[1] <= frames
packed = [cut(0, 0.15), cut(0.15, 0.15), cut(0.3, 0.15)]
assert not fit.fit(packed, round(0.45 * we.VOICE_RATE), None, LEX)[1]
impossible = [cut(1, 0.119, new="planetary")]
assert not fit.fit(impossible, frames, None, LEX)[1]
alias = [cut(1, 0.15, new="satellite")]
assert fit.read(alias, frames, LEX)[0]["blocked"]
adjusted, touched = fit.fit(alias, frames, None, LEX)
assert touched == {0} and not fit.read(adjusted, frames, LEX)[0]["blocked"]

# Exercise many word lengths and dense edits, including adjacent releases.
rng = random.Random(301243)
for _ in range(120):
    cuts = []
    a = rng.uniform(0, 0.60)
    while a < 10.5:
        p = cut(
            a, rng.uniform(0.14, 0.46), rng.choice(list(LEX)), rng.choice(list(LEX))
        )
        cuts.append(p)
        a = p["end"] + rng.uniform(0, 0.32)
    saved = copy.deepcopy(cuts)
    updated, changed = fit.fit(cuts, frames, None, LEX)
    assert cuts == saved
    plans = we.phrasing_plan(updated, frames)
    assert set(plans) == changed
    tail = 0
    for i, c in enumerate(updated):
        assert c["start"] == cuts[i]["start"] and c["end"] == cuts[i]["end"]
        if i in changed:
            lo, hi, a, b, u, v = plans[i]
            assert 0 <= lo <= u < v <= hi <= frames
            assert v - u > b - a and v - u <= 1.6 * (b - a) + 2
        else:
            lo, hi = [round(t * we.VOICE_RATE) for t in (c["start"], c["end"])]
        assert lo >= tail
        tail = hi
print(
    "Lyric fit, stress, manual timing, tight passages and 120 random sequences passed"
)
