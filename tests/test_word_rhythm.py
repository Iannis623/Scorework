"""Opt-in local vocal retiming, synchronized previews and unmodified stereo accompaniment."""

from pathlib import Path
import tempfile
import json
import sys
import numpy as np
from scipy import signal
import soundfile as sf

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import stem_audio as stems
import word_mix, word_edits as we, word_rhythm as wr, word_try, word_audit, word_reuse
from singing import RATE


def refuses(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError("Invalid phrasing accepted")


def hz(x):
    f, p = signal.periodogram(x[:, 0], RATE, nfft=RATE * 5, window="hann")
    return f[p.argmax()]


def check():
    original = dict(start=1.0, end=1.28)
    for value in (None, 0, [0], [251, 0], [True, 0], [-4, -401], [0, 0.5], ["0", "0"]):
        refuses(lambda: we.rhythm(dict(original, rhythm_ms=value)))
    assert not we.phrasing_plan([original], 2 * RATE)
    early = dict(original, rhythm_ms=[-80, 160])
    plan = we.phrasing_plan([early], 2 * RATE)[0]
    assert plan[4] == round(0.92 * RATE) and plan[5] == round(1.36 * RATE)
    clipped = dict(original, rhythm_ms=[-250, 400])
    *_, a, b, u, v = we.phrasing_plan([clipped], 2 * RATE)[0]
    assert 0 < a - u < 0.2 * RATE and v - u <= 1.6 * (b - a) + 1
    short = dict(start=0.0, end=0.12, rhythm_ms=[-100, 200])
    plan = we.phrasing_plan([short], 2 * RATE)[0]
    assert plan[4] == 0 and plan[5] > plan[3]
    refuses(lambda: we.phrasing_plan([dict(short, rhythm_ms=[-50, 0])], 2 * RATE))
    adjacent = [early, dict(start=1.45, end=1.93, rhythm_ms=[-60, 110])]
    p = we.phrasing_plan(adjacent, 3 * RATE)
    assert p[0][1] == p[1][0] and p[0][5] < p[1][4]
    assert we.phrasing_plan([early], 3 * RATE, [None, adjacent[1]])[0] == p[0]
    assert we.phrasing_plan([adjacent[1]], 3 * RATE, [early, None])[0] == p[1]
    # Two distinct frequency bands and coherent stereo channels use one
    # jointly selected warp. Timing moves, carrier frequency does not.
    t = np.arange(RATE * 3) / RATE
    phase = np.cumsum(np.where((t >= 1.0) & (t < 1.6), 346.0, 231.0) * 2 * np.pi / RATE)
    mono = (0.09 * np.sin(phase)).astype("f")
    lead = np.stack([mono, mono * 0.75], axis=1)
    backing = np.stack(
        [0.032 * np.cos(284 * np.pi * t), 0.021 * np.sin(284 * np.pi * t)], axis=1
    ).astype("f")
    moved, copy = wr.warp(
        [lead, lead * 0.25],
        (RATE, round(1.6 * RATE)),
        (round(1.11 * RATE), round(1.79 * RATE)),
    )
    assert np.max(abs(moved * 0.25 - copy)) < 1e-6
    for start, stop, freq in [
        (1.0, 1.08, 231.0),
        (1.16, 1.74, 346.0),
        (1.83, 1.94, 231.0),
    ]:
        freq2 = hz(moved[round(start * RATE) : round(stop * RATE)])
        assert abs(freq2 - freq) < 2.7, (freq2, freq)
    assert np.array_equal(moved[:100], lead[:100]) and np.array_equal(
        moved[-100:], lead[-100:]
    )
    silent = wr.warp(
        [np.zeros_like(lead)], (RATE, RATE * 2), (RATE + 3000, RATE * 2 - 1800)
    )[0]
    assert not np.any(silent)
    return t, lead, backing


def run(folder):
    t, lead, back = check()
    g = folder / "Generated"
    g.mkdir()
    band = np.stack(
        [0.09 * np.cos(148 * np.pi * t), 0.12 * np.sin(164 * np.pi * t)], axis=1
    ).astype("f")
    gain = 0.83

    def write(path, audio):
        sf.write(path, audio, RATE, subtype="PCM_24")

    write(g / "Backing.flac", back)
    for path in stems.generated_files(g):
        if path.name != "Backing.flac":
            write(
                path,
                lead
                if path.stem == "Singing"
                else band
                if path.stem == "Bass"
                else band * 0.0,
            )
    write(g / stems.GENERATED_MIX, (lead + back + band) * gain)
    write(folder / "vocals.flac", lead + back)
    (g / "Performance.json").write_text(json.dumps(dict(master_gain=gain)))
    words = "[00:01.00]Fly away\n"
    phrases = [dict(start=1.0, units=[["Fly", 52], ["away", 64]])]
    (g / "Lyrics.lrc").write_text(words)
    (g / "Arrangement.json").write_text(json.dumps(dict(phrases=phrases)))
    timing = [dict(cue=1.0, index=0, token="Fly", steps=[], rhythm_ms=[60, 80])]
    p = we.plans(words, words, phrases, melody=timing)[0]
    assert p["pitch_only"] and p["sheet_rhythm"] and not p.get("pitch_steps")
    assert we.pitch_label(p) == "Start +60 ms   ·   Length +80 ms"
    q = we.plans(words, words.replace("Fly", "Rise"), phrases, melody=timing)[0]
    assert (
        not q.get("pitch_only")
        and q["new"] == "Rise"
        and q["rhythm_ms"] == p["rhythm_ms"]
    )
    refuses(
        lambda: we.plans(
            words, words, phrases, melody=[dict(timing[0], rhythm_ms=[0, 0])]
        )
    )

    class Worker:
        APP = folder

        @staticmethod
        def tell(*args, **kw):
            pass

    options = dict(
        new_text=words,
        sheet_melody=timing,
        cuts=[dict(p, reviewed=True)],
        match_tone=False,
        check_words=False,
    )
    word_mix.render(options, Worker, folder, g, folder, phrases)
    name = "Lyric edit 001"
    meta, src, dst, ref = word_audit.paths(folder, name)
    a, b = meta["changed_samples"][0]
    c = meta["changes"][0]
    assert c["applied_ms"] == [60, 80]
    assert a == RATE - we.VOICE_MARGIN and b == RATE + 52 * 512 + we.VOICE_MARGIN
    audit = word_audit.verify_audio(src, dst, meta["changed_samples"], gain)
    assert (
        audit["outside"] == 0 and audit["band_preserved"] and audit["frames"] == len(t)
    )
    old, y = [sf.read(path, dtype="float32")[0] for path in (src[1], dst[1])]
    assert np.array_equal(old[:a], y[:a]) and np.array_equal(old[b:], y[b:])
    assert not np.array_equal(old[a:b], y[a:b])
    assert abs(hz(y[round(1.63 * RATE) : round(1.71 * RATE)]) - 346.0) < 3.0
    m, v, i, j, _ = word_try.audition(
        dict(session=str(folder), base=g.name, cut=p), Worker
    )
    assert 0 < i < j < len(m) == len(v)
    assert j - i == 52 * 512 + round(0.08 * RATE)
    original = round(1.06 * RATE) - i
    exported = sf.read(dst[0], start=original, frames=len(m), dtype="float32")[0]
    assert abs(m - exported).max() < 2.0e-7
    plan = we.phrasing_plan([p], len(t))
    prior = word_reuse.retained(
        folder, src, dict(options, keep_from=name), [p], gain, plan
    )
    assert 0 in prior
    assert not word_reuse.retained(
        folder,
        src,
        dict(options, keep_from=name),
        [dict(p, rhythm_ms=[90, 30])],
        gain,
        plan,
    )
    # Also exercise a short newly sung word. No model is downloaded.
    test = dict(q, end=1.28, rhythm_ms=[-50, 140], guide_used="word")
    plan = we.phrasing_plan([test], len(t))[0]
    wave = lead[: plan[5] - plan[4]].copy()
    lo, hi, sounds = word_mix.build_patch(
        src,
        ref,
        test,
        1.28,
        None,
        wave,
        ["r", "ay", "z"],
        gain,
        style="plain",
        rhythm=plan,
    )
    assert (lo, hi) == plan[:2] and test["voice_fit"] is None and test["sung_to_length"]
    before = [sf.read(x, start=lo, stop=hi, dtype="float32")[0] for x in src]
    assert (
        abs(before[0] - sounds[0] - (sum(before[1:]) - sum(sounds[1:])) * gain).max()
        < 2e-7
    )
    assert np.isfinite(sounds[0]).all()
    print(
        "Sung timing, retakes, placement, pitch preservation, solo preview and stereo bed passed"
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as name:
        run(Path(name))
