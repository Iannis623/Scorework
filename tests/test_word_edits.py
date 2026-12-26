"""Offline lyric-edit tests. Synthetic audio, no models, no accounts."""

import json
from pathlib import Path
import tempfile
import sys

import numpy as np
import soundfile as sf

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_edits as we
import word_voice as vv
import word_mix as wm
import word_reuse
import word_try
import word_timing as wt
import stem_audio


def test_text():
    text = "[ar:demo]\n[00:01.00]A line\n[00:03.00]ends, another ends.\n[00:08.00](A line ends.)\n[00:10.00]A line ends.\n[00:12.00]A line endsomething.\n"
    y, c = we.substitute(text, "a line ends", "A line begins")
    assert (
        c == 2
        and "begins, another ends." in y
        and "(A line ends.)" in y
        and "endsomething" in y
    )
    assert we.substitute(text, "ends", "stops", True)[1] == 1
    positions = we.lead_matches(text, "ends")
    assert len(positions) == 3 and all(text[a:b] == "ends" for a, b in positions)
    changed, count = we.substitute(text, "ends", "stops", occurrence=1)
    assert changed == text.replace("another ends", "another stops") and count == 1
    assert len(we.lead_matches(text, "a line ends")) == 2 and not we.lead_matches(text, "")
    assert we.substitute(text, "ends", "stops", occurrence=8) == (text, 0)
    assert we.substitute(text, "another ends", "another one arrives")[1] == 1
    assert we.substitute(text, "line endsomething", "thing")[0].endswith("A thing.\n")
    for replacement in ["", "word\n[00:10]"]:
        try:
            we.substitute(text, "ends", replacement)
        except ValueError:
            pass
        else:
            raise AssertionError
    orig = "[00:01.00]I see the ocean.\n[00:04.00](hello)\n"
    phrase = dict(
        start=1.0, units=[["I", 15], ["see", 40], ["the", 14], ["ocean.", 50]]
    )

    def plans(line):
        return we.plans(orig, "[00:01.00]" + line + "\n[00:04.00](hello)\n", [phrase])

    edits = plans("I feel the sea.")
    assert len(edits) == 2 and edits[0]["new"] == "feel" and edits[1]["old"] == "ocean."
    for change in [
        "I see the silent ocean.",
        "I see ocean.",
        "I see.",
        "See the ocean.",
        "And I see the ocean.",
        "We are here.",
    ]:
        for p in plans(change):
            assert (
                0 <= p["first"] < p["last"] <= 4 and p["new"] and p["start"] < p["end"]
            )
    for changed in [orig.replace("01.00", "02.00"), orig.replace("hello", "hi"), orig]:
        try:
            we.plans(orig, changed, [phrase])
        except ValueError:
            pass
        else:
            raise AssertionError
    stats = we.comparison(
        "[Chorus]\nWe're singing the same tune", "[00:00.01]Were singing a tune!"
    )
    assert stats["words"] == 5 and stats["wer"] == 0.4
    scripted = (
        "[ar:artist]\n[00:02.03]Stay, sing it.\n[00:06.99](Stay!)\n[00:12.45]Say it."
    )
    ref = "[Refrain]\ngo sing it go don't it"
    result = we.comparison(ref, scripted)
    rows = we.reference_rows(ref, scripted, result)
    assert len(rows) == 3 and rows[0]["cue"] == "00:02.03"
    assert rows[1]["correction"] is None
    assert rows[2]["line"] == 3
    fixed, count = we.apply_reference(scripted, rows)
    assert count == 2 and fixed == scripted.replace("Stay,", "Go,").replace(
        "Say", "Don't"
    )
    assert we.apply_reference(scripted, [rows[1]]) == (scripted, 0)
    sparse = we.reference_rows(
        "read a line",
        "[01:03.00]read line",
        we.comparison("read a line", "[01:03.00]read line"),
    )
    assert (
        len(sparse) == 1
        and sparse[0]["kind"] == "add"
        and sparse[0]["cue"] == "01:03.00"
    )
    assert we.apply_reference("[01:03.00]read line", sparse) == (
        "[01:03.00]read a line",
        1,
    )

    def apply(ref, src):
        diff = we.reference_rows(ref, src, we.comparison(ref, src))
        return we.apply_reference(src, list(reversed(diff)))

    assert apply("sing a simple song", "[00:04.10]sing song.\r\n") == (
        "[00:04.10]sing a simple song.\r\n",
        2,
    )
    assert apply("sing a song", "[00:04.10]sing the new, song.") == (
        "[00:04.10]sing a song.",
        2,
    )
    assert apply("sing a song", "[00:04.10]sing a song too!") == (
        "[00:04.10]sing a song!",
        1,
    )
    assert apply("sing a song", "[00:04.10]sing a a song!") == (
        "[00:04.10]sing a song!",
        1,
    )
    for r, original in [
        ("night and day", "[00:00.50]night\n[00:02.30]day"),
        ("night and day", "[00:00.50](night day)"),
        ("night day", "[00:00.50](night and day)"),
        ("night day", "[00:00.50]night\n[00:02.30]mid\n[00:03.40]day"),
    ]:
        assert apply(r, original) == (original, 0)
    try:
        apply("night day", "[00:00.50]night\n[00:02.30]or and\n[00:03.40]day")
    except ValueError as exc:
        assert "at least one word" in str(exc)
    else:
        raise AssertionError("A whole timed cue disappeared.")
    try:
        we.by_name(Path("."), "../../etc/passwd")
    except ValueError:
        pass
    else:
        raise AssertionError


def test_audio(folder):
    sr = 44100
    boundary = np.arange(round(sr * 0.285)) / sr - 0.185
    pitch = 0.148 * np.sin(2 * np.pi * 188 * boundary)
    breath = 0.121 * np.sin(2 * np.pi * 7061 * boundary)
    for when in (-0.05, -0.012, 0, 0.03):
        hiss = np.exp(-(((boundary - when) / 0.023) ** 2))
        carrier = (1 - hiss) * pitch
        advance = wt.earlier_release(carrier + breath * hiss)
        if when == -0.05:
            assert -44 <= advance <= -32
        else:
            assert advance == 0
        assert wt.earlier_release(carrier) == 0
        assert wt.earlier_release(pitch + breath * hiss) == 0
    assert wt.earlier_release(np.zeros(50)) == 0
    boundary = np.arange(round(sr * 0.315)) / sr - 0.15
    low = np.sin(2 * np.pi * 199 * boundary) * (
        1 - 0.97 * np.exp(-(((boundary + 0.03) / 0.013) ** 2))
    )
    vowel = np.sin(2 * np.pi * 1800 * boundary) * np.clip(
        (boundary - 0.04) / 0.04, 0, 1
    )
    burst = np.sin(2 * np.pi * 8100 * boundary) * np.exp(
        -(((boundary + 0.017) / 0.009) ** 2)
    )
    for pair in (low + burst, low + vowel, burst + vowel):
        assert wt.joined_stop(0.14 * pair) == 0
    assert 77 <= wt.joined_stop(0.14 * (low + burst + vowel)) <= 88
    assert wt.joined_stop(np.zeros(200)) == 0
    t = np.arange(sr * 4) / sr
    x = np.array(
        [0.14 * np.sin(t * 2 * np.pi * 220), 0.09 * np.sin(t * 2 * np.pi * 223)]
    ).T.astype("f")
    a = sr
    b = a + sr // 2
    g = 0.14 * np.sin(t[: b - a] * 325 * 2 * np.pi)
    wave = np.pad(g, (15 * 512, 15 * 512))
    phones = ["m", "uw", "n"]
    guide = vv.word_crop(wave, b - a, phones)
    # A trailing plosive in the singer's padding belongs in the fixed cut.
    end = 15 * 512 + len(g)
    sharp = wave.copy()
    t_tail = np.arange(900) / sr
    sharp[end + 650:end + 1550] = .15 * np.hanning(900) * np.sin(2 * np.pi * 7440 * t_tail)
    assert not vv.final_stop(wave, end, len(g), ["ae", "t"])
    assert not vv.final_stop(sharp, end, len(g), phones)
    assert 1550 <= vv.final_stop(sharp, end, len(g), ["ae", "t"]) <= .135 * len(g)
    stop = vv.word_crop(sharp, len(g), ["ae", "t"])
    assert len(stop) == len(g) and np.max(np.abs(np.diff(stop[-4300:]))) > .075
    assert np.max(np.abs(np.diff(guide[-4300:]))) < .02
    assert np.isfinite(vv.fit_fast_word(sharp, len(g), len(g) // 2, ["ae", "t"])).all()

    v = x[a:b].copy()
    bed = np.ones_like(v) * .15
    active = np.ones(len(v))
    active[:150] = active[-150:] = 0
    shape = wm.word_texture.articulation
    assert np.array_equal(v, shape(v, bed, phones, active))
    assert np.array_equal(v, shape(v, np.zeros_like(v), ["d", "eh", "th"], active))
    altered = shape(v, bed, ["d", "eh", "th"], active)
    assert np.max(abs(altered - v)) > .001 and np.array_equal(altered[active == 0], v[active == 0])
    assert np.allclose(v[:, 0] - v[:, 1], altered[:, 0] - altered[:, 1], atol=1e-6)
    assert abs(vv.rms(altered) - vv.rms(v)) < .004
    clear = wm.word_texture.clear_lead(v, guide, bed, ["d", "eh", "th"])
    assert clear.shape == v.shape and np.isfinite(clear).all()
    assert .9 <= vv.rms(clear) / vv.rms(v) <= 1.15
    assert np.all(bed == .15)
    y, mask = vv.splice(x, guide, phones, a, b)
    assert np.array_equal(x[:a], y[:a]) and np.array_equal(x[b:], y[b:])
    assert vv.rms(x[a:b] - y[a:b]) > 0.008 and np.all(np.isfinite(y))
    z, mask = vv.splice(x, guide, phones, a, b, 8000)
    assert np.array_equal(x[b + 8000 :], z[b + 8000 :])
    assert not mask[:a].any() and not mask[b + 8000 :].any()
    assert vv.rms(z[a:b]) > 0.005
    parts = wm.split(x * 0.6, x * 0.4, z, mask)
    assert np.max(abs(sum(parts) - z)) < 1e-6
    song = folder / "Generated"
    song.mkdir()
    for path in stem_audio.generated_files(song) + [
        song / "Backing.flac",
        song / stem_audio.GENERATED_MIX,
    ]:
        sf.write(
            path,
            x if path.stem in ("Singing", "Generated performance") else x * 0,
            sr,
            subtype="PCM_24",
        )
    (song / "Performance.json").write_text("{}")
    paths = [
        song / stem_audio.GENERATED_MIX,
        song / "Singing.flac",
        song / "Backing.flac",
    ]
    clip = wm.build_patch(
        paths, paths[1], dict(start=1.0, end=1.5), 2.0, None, wave, phones, 1.0
    )
    mix, lead, start, end = word_try.samples(paths, clip, dict(start=1.0, end=1.5))
    assert start == round(0.78 * sr) and end - start == b - a
    assert np.max(abs(mix - lead)) < 1e-6
    assert np.max(abs(mix[:start] - x[a - start : a])) < 2e-7
    assert vv.rms(lead[start:end] - x[a:b]) > 0.008
    assert word_try.encode(mix).startswith("UklGR")
    assert not list(folder.glob("Lyric edit*"))
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        tmp = Path(temp)
        (tmp / "parts").mkdir()
        wm.write_outputs(
            paths,
            [tmp / "take.flac", tmp / "parts/Singing.flac", tmp / "parts/Backing.flac"],
            [clip],
        )
        meta = dict(
            original_recording=False,
            base=song.name,
            changed_samples=[[clip[0], clip[1]]],
        )
        (folder / "Lyric edit 001.json").write_text("{}")
        file = wm.publish(folder, tmp, meta, "[00:01.00]moon\n")
    assert we.all_edits(folder) == ["Lyric edit 002"]
    assert len(we.tracks(folder, file.stem)) == 7
    edited = sf.read(file, dtype="int32")[0]
    prior = sf.read(paths[0], dtype="int32")[0]
    assert (edited[: clip[0]] == prior[: clip[0]]).all() and (
        edited[clip[1] :] == prior[clip[1] :]
    ).all()
    assert (edited != prior).any() and edited.shape == prior.shape
    change = dict(
        phrase=2, first=1, last=2, start=1.0, end=1.5, old="light", new="moon"
    )
    meta.update(
        lead_mode="word_studio", sample_rate=sr, master_gain=1.0, changes=[change]
    )
    file.with_suffix(".json").write_text(json.dumps(meta))
    opts = dict(keep_from=file.stem, match_tone=False, check_words=False)

    def saved(cut=change, options=opts, gain=1.0, extra=()):
        return word_reuse.retained(folder, paths, options, [cut, *extra], gain)

    kept = saved()
    assert 0 in kept and kept[0][0]["kept_from"] == file.stem
    left, right, tracks = kept[0][1]
    assert (left, right) == clip[:2] and len(tracks) == 3
    assert np.array_equal(tracks[0], sf.read(file, dtype="float32")[0][left:right])
    assert not saved(dict(change, new="moonlight"))
    assert not saved(dict(change, start=1.02))
    assert not saved(dict(change, pronounce="mun"))
    assert saved(dict(change, take=1))
    assert not saved(dict(change, take=2))
    assert saved(dict(change, guide="auto"))
    for how in ("phrase", "notes", "word"):
        assert not saved(dict(change, guide=how))
    assert saved(dict(change, voicing="auto"))
    assert not saved(dict(change, voicing="harmony"))
    assert not saved(options=dict(opts, match_tone=True))
    assert not saved(options=dict(opts, keep_from="../other"))
    assert not saved(gain=0.9)
    assert not saved(extra=[dict(change, phrase=3, start=1.52, end=1.78)])
    sf.write(paths[0], x * 0.6, sr, subtype="PCM_24")
    assert not saved()
    badmeta = file.with_suffix(".json")
    badmeta.write_text(json.dumps(dict(base="../escape", original_recording=False)))
    try:
        we.tracks(folder, file.stem)
    except ValueError:
        pass
    else:
        raise AssertionError
    limited = wm.limit(x * 4.5, x * 6, x, 1.0, np.ones(len(t)))
    assert np.max(abs(x * 4.5 + limited)) < 0.95
    assert wt.timings(
        paths[1], [dict(units=[["hi", 45]])], [dict(reviewed=True, start=1.0, end=1.5)]
    ) == [dict(reviewed=True, start=1.0, end=1.5)]
    try:
        wm.adjust_cuts([dict(start=2.0, end=1.0)], [], 3.0)
    except ValueError:
        pass
    else:
        raise AssertionError


if __name__ == "__main__":
    test_text()
    with tempfile.TemporaryDirectory() as d:
        test_audio(Path(d))
    print(
        "Word matching, lead-only edits, timing, clipping, safe publishing, neutral mix and unchanged sample checks passed"
    )
