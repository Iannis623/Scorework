"""Small offline regressions for band continuity and the lyric tools."""

from pathlib import Path
import tempfile
import json
import sys
import numpy as np
import soundfile as sf

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_edits as we
import word_timing as wt
import word_review
import word_flow
import word_phones
import word_texture
import word_studio
import word_mix
import word_echo
import word_voice

RATE = 44100


def check_speech():
    assert word_phones.aliases("dancing", {"dance": ["D", "AE1", "N", "S"]}) == [
        "D",
        "AE1",
        "N",
        "S",
        "IH0",
        "NG",
    ]
    assert word_phones.aliases("painted", {"paint": ["P", "EY1", "N", "T"]})[-2:] == [
        "IH0",
        "D",
    ]
    assert word_phones.aliases("hats", {"hat": ["HH", "AE1", "T"]})[-1] == "S"
    assert word_phones.aliases(
        "rainstorm", {"rain": ["R", "EY1", "N"], "storm": ["S", "T", "AO1", "R", "M"]}
    ) == ["R", "EY1", "N", "S", "T", "AO1", "R", "M"]
    assert word_phones.unstressed(["T", "AH0", "N"]) == ["t", "ax", "n"]
    assert word_phones.aliases("zoradilly", {}) and not word_phones.predict("14??")
    assert word_review.found("Wait, it's you!", "It's you")
    assert not word_review.found("today", "day")
    assert not word_review.found("we are glad", "we glad")
    assert word_review.exact("We're GOOD!", "we’re good")
    assert not word_review.exact("the day", "day")
    assert not word_review.exact("day is", "day")
    assert not word_review.exact("day day", "day")
    assert word_review.exact("day day", "day day")
    assert not word_review.exact("...", "")
    guide = dict(pitches=[60.0, 60.0, 61.0], times=[0.0, 0.3, 0.7], units=[["one", 60]])
    assert word_studio.same_melody(guide, dict(guide, pitches=[61.0, 60.1, 61.1]))
    assert not word_studio.same_melody(guide, dict(guide, pitches=[72.0, 72.0, 73.0]))
    assert not word_studio.same_melody(guide, dict(guide, units=[["one", 80]]))


def check_release():
    # A fricative in the synthetic post-roll must fit within the word
    # even with another singer or instrument immediately after it.
    n = round(0.52 * RATE)
    padding = 15 * 512
    t = (np.arange(n + 2 * padding) - padding) / RATE
    body = 0.26 * np.sin(2 * np.pi * 227 * t) * (t > -0.02) * (t < 0.505)
    fricative = np.sin(2 * np.pi * 5370 * t) * 0.09 * (t > 0.614) * (t < 0.667)
    guide = body + fricative
    phones = ["b", "ae", "th"]
    assert word_voice.delayed_release(guide, n, phones)
    assert not word_voice.delayed_release(body, n, phones)
    assert not word_voice.delayed_release(guide, n, ["p", "ey"])
    assert not word_voice.delayed_release(guide, n, ["p", "ey", "ah", "f"])
    assert not word_voice.delayed_release(guide, 790, phones)
    x = word_voice.release_crop(guide, n)
    assert len(x) == n and np.isfinite(x).all()
    assert np.max(np.abs(np.diff(x[-2500:]))) > 0.04
    assert not word_voice.release_crop(np.zeros(50), n).any()
    assert len(word_voice.release_crop(body[:8000], n)) == n
    old = np.zeros((n + 4096, 2), dtype="f")
    old[2048:-2048] = np.column_stack(
        (body[padding : padding + n], body[padding : padding + n])
    )
    wet, mask = word_texture.render(
        old, guide, None, phones, 2048, n + 2048, 0, "plain", full_release=True
    )
    assert wet.shape == old.shape
    assert np.array_equal(old[mask == 0], wet[mask == 0])
    assert np.std(wet[-4048:-2700]) > 1e-3


def check_retake():
    phrases = [
        dict(
            start=1.332,
            units=[
                ("keep", 33),
                ("it", 27),
                ("bright", 14),
                ("and", 15),
                ("light", 45),
            ],
        )
    ]
    a = "[ar:artist]\n[00:01.33](and light)\n[00:01.33]Keep it bright and light!\n"
    b = a.replace("Keep it bright and light!", "🎵 Keep it very warm and warm!")
    patches = we.plans(a, b, phrases)
    assert len(patches) == 2
    line, lo, hi = we.locate_edit(b, phrases, patches, 1)
    assert line == 2
    text = b.splitlines()[line]
    assert text[lo:hi] == "warm" and lo == text.rindex("warm")
    _, lo, hi = we.locate_edit(b, phrases, patches, 0)
    assert text[lo:hi] == "very warm"
    assert we.locate_edit(b.splitlines()[1], phrases, patches, 1) is None


def check_captions(folder):
    old = "[00:02.30]As we\n[00:04.20]run, we wait.\n"
    aligned = "[00:02.10]As we run,\n[00:04.90]we wait.\n"
    name = folder / "Lyric edit 004"
    name.with_suffix(".lrc").write_text(aligned)
    name.with_suffix(".flac").touch()
    name.with_suffix(".json").write_text(
        json.dumps(
            dict(
                base="Generated",
                reviewed_captions=True,
                editor_text=old,
                changes=[
                    dict(
                        reviewed=True,
                        phrase=2,
                        first=1,
                        last=2,
                        start=2.2,
                        end=2.6,
                        old="walk",
                        new="run",
                        pronounce="rah n",
                        take=3,
                        voicing="harmony",
                        guide="phrase",
                    )
                ],
            )
        )
    )
    assert we.captions(folder, "Generated", old) == aligned
    assert we.captions(folder, "Generated (2)", old) == old
    assert we.captions(
        folder, "Generated", old.replace("run", "fly")
    ) == aligned.replace("run", "fly")
    assert we.captions(
        folder, "Generated", old.replace("run", "fly away")
    ) == old.replace("run", "fly away")
    fix = dict(phrase=2, first=1, last=2, start=2.0, end=2.66, old="walk", new="fly")
    got = we.previous(folder, "Generated", [fix])[0]
    assert got["start"] == 2.2 and got["end"] == 2.6 and "pronounce" not in got
    assert we.take_number(got) == 1
    assert we.voicing(got) == "auto"
    assert we.guide(got) == "auto"
    kept = we.previous(folder, "Generated", [dict(fix, new="run")])[0]
    assert kept["pronounce"] == "rah n" and we.take_number(kept) == 3
    assert we.guide(kept) == "phrase"
    assert word_mix.adjust_cuts([dict(fix)], [kept], 8.0)[0]["guide"] == "phrase"
    for bad in [None, "", 9, True, ["word"], "weird"]:
        try:
            word_mix.adjust_cuts([dict(fix)], [dict(kept, guide=bad)], 8.0)
        except ValueError:
            continue
        raise AssertionError("Invalid guide accepted")
    assert word_mix.adjust_cuts([dict(fix)], [kept], 8.0)[0]["take"] == 3
    assert word_mix.adjust_cuts([dict(fix)], [kept], 8.0)[0]["voicing"] == "harmony"
    older = folder / "Lyric edit 000"
    older.with_suffix(".flac").touch()
    older.with_suffix(".json").write_text(
        json.dumps(
            dict(
                base="Generated",
                lead_mode="word_studio",
                changes=[
                    dict(
                        fix, new="run", take=4, start=2.1, guide="notes", reviewed=False
                    )
                ],
            )
        )
    )
    assert we.revisions(folder, "Generated")[-1] == older.name
    assert we.revisions(folder, "Generated (7)") == []
    saved = we.previous(folder, "Generated", [dict(fix, new="run")], older.name)[0]
    assert saved["take"] == 4 and saved["start"] == 2.1 and saved["guide"] == "notes"
    assert we.previous(folder, "Generated", [dict(fix, new="run")])[0]["take"] == 3
    for bad in [None, "echo", "alternate", 2, ["front"]]:
        try:
            we.voicing(dict(voicing=bad))
        except ValueError:
            continue
        raise AssertionError("Invalid blend accepted")
    for bad in [None, 0, -1, 5, "1", True, 2.0]:
        try:
            we.take_number(dict(take=bad))
        except ValueError:
            continue
        raise AssertionError("Invalid take accepted")


def check_timing(folder):
    # Replacing just one word can use the other two unedited lines to align.
    phrases = [
        dict(start=3.0 + 6 * i, units=[["one", 23], ["more", 27], ["time", 62]])
        for i in range(3)
    ]
    p = dict(phrase=0, first=2, last=3, old="time", start=3.63, end=4.35)
    groups = list(wt._repetitions(phrases, [p]))
    assert (
        len(groups) == 1
        and len(groups[0][1]) == 3
        and sum(not v.get("reference") for v in groups[0][1]) == 1
    )
    t = np.arange(20 * RATE) / RATE
    phase = t % 6
    song = (
        (phase > 2.91)
        * (phase < 4.2)
        * 0.24
        * np.sin(2 * np.pi * (218.0 * phase + 71.0 * phase**2))
    )
    source = folder / "voice.flac"
    sf.write(source, np.column_stack((song, song)), RATE)
    result = wt.timings(source, phrases, [p])
    assert len(result) == 1 and result[0]["timing"] == "repeated phrase"
    assert result[0]["start"] < result[0]["end"]
    assert p["start"] == 3.63
    assert wt.timings(source, phrases, [dict(p, reviewed=True)])[0]["start"] == 3.63


def check_room(folder):
    rng = np.random.default_rng(551)
    n = RATE * 4
    a = round(RATE * 1.41)
    lag = round(RATE * 0.472)
    b = a + round(lag * 1.77)
    impulse = rng.normal(size=(n, 2)) * 0.04
    assert not word_echo.estimate(impulse)
    impulse[a + lag - 1700 : b + 12000] = 0
    reflection = impulse.copy()
    reflection[lag:] += impulse[:-lag] * 0.31
    assert word_echo.estimate(reflection) == lag
    path = folder / "voice.flac"
    sf.write(path, reflection, RATE, subtype="PCM_24")
    phrase = dict(
        start=a / RATE, units=[["demo", 72]], times=[0, 1.0], pitches=[60.0, 61.0]
    )
    clipped = (a + lag) / RATE
    recovered = word_echo.bounds(path, a / RATE, clipped, 0.98)
    assert (
        recovered
        and recovered[0] == round(a / RATE, 5)
        and clipped + 0.14 < recovered[1] < clipped + 0.6
    )
    assert word_echo.bounds(path, a / RATE, clipped, 0.18) is None
    assert word_echo.bounds(path, a / RATE, b / RATE, 1.2) is None
    # A singer about to start a new line leaves no safe room to expand.
    cue = dict(phrase=0, first=0, last=1, start=a / RATE, end=clipped, old="demo")
    after = dict(phrase, start=clipped + 0.16)
    assert not wt.timings(path, [phrase, after], [cue])[0].get("echo_checked")
    assert wt.timings(path, [phrase], [cue])[0].get("echo_checked")
    assert wt.timings(path, [phrase], [dict(cue, reviewed=True)])[0]["end"] == clipped
    assert word_echo.plan(path, phrase, a / RATE, b / RATE, 0.08) is None
    q, actual = word_echo.plan(path, phrase, a / RATE, b / RATE, 0.38)
    assert actual == lag and q["units"][0][1] < phrase["units"][0][1]
    wave = np.sin(2 * np.pi * 311 * np.arange(64000) / RATE).astype("f") * 0.18
    head = q["units"][0][1]
    y, mask = word_echo.render(
        reflection, wave, ["d", "eh", "m", "ow"], a, b, 12000, actual, head
    )
    assert np.all(np.isfinite(y)) and not mask[:a].any() and not mask[b + 12000 :].any()
    assert np.allclose(y[mask == 0], reflection[mask == 0], atol=1e-7)
    assert y[a + actual : a + actual + 5000].std() > 0.0001
    # A synthesized echo cannot restore the old vowels from the replaced slot.
    flipped = reflection.copy()
    flipped[a + lag : b] *= -1
    x, _ = word_echo.render(
        flipped, wave, ["d", "eh", "m", "ow"], a, b, 12000, actual, head
    )
    assert np.allclose(x[a + lag : b], y[a + lag : b], atol=1e-7)
    tail = word_echo.imprint(reflection, a, lag, b + 12000)
    assert (
        tail is not None and np.isfinite(tail).all() and np.allclose(tail, tail[::-1])
    )
    assert word_echo.imprint(reflection, a, lag, a + lag + 5) is None
    two, active = word_echo.render(
        reflection,
        wave,
        ["d", "eh", "m", "ow"],
        a,
        b,
        12000,
        actual,
        head,
        style="front",
        reference=reflection,
    )
    assert np.isfinite(two).all() and np.allclose(
        two[active == 0], reflection[active == 0]
    )
    assert np.std(two[a + lag : a + lag + 5000]) > 0.0001


def check_neighbours(folder):
    # A quiet S in "stay" follows a vowel almost directly. Do not steal
    # that S simply because the lowest point is later in the plosive.
    t = np.arange(2 * RATE) / RATE
    y = 0.115 * np.sin(2 * np.pi * 219 * t)
    edge = (t >= 0.79) & (t < 0.95)
    y[edge] = 0.073 * np.sin(2 * np.pi * 7600 * t[edge])
    path = folder / "next.flac"
    sf.write(path, np.stack((y, y), axis=1), RATE)
    q = dict(units=[["we", 45], ["stay", 64]])
    orig = dict(first=0, last=1, start=0.22, end=0.86)
    cut = dict(orig, end=0.96)
    wt.protect_edges(path, q, orig, cut, 2.0)
    assert 0.764 < cut["end"] < 0.808 and cut.get("edge_checked")
    assert orig["end"] == 0.86
    other = dict(orig)
    wt.protect_edges(path, dict(units=[["we", 45], ["go", 64]]), orig, other, 2.0)
    assert other == orig
    # A quiet unvoiced start and a very short stop immediately before
    # the next vowel. The cue starts and ends inside neighbouring sounds.
    y = 0.13 * np.sin(2 * np.pi * 232 * t)
    breath = (t >= 0.49) & (t < 0.60)
    y[breath] = 0.009 * np.sin(2 * np.pi * 5790 * t[breath])
    close = (t >= 0.885) & (t < 0.913)
    y[close] = 0.012 * np.sin(2 * np.pi * 6000 * t[close])
    sf.write(path, np.stack((y, y), axis=1), RATE)
    q = dict(units=[["soft", 21], ["flick", 50], ["away", 37]])
    orig = dict(first=1, last=2, start=0.565, end=1.169)
    cut = dict(orig)
    wt._single(path, q, cut, 2.0)
    assert 0.46 < cut["start"] < 0.525 and 0.90 < cut["end"] < 0.96, cut
    # A later sustained note, without the stop, must stay intact.
    q["units"][1] = ["fly", 50]
    cut = dict(orig)
    wt._single(path, q, cut, 2.0)
    assert cut["end"] == orig["end"]


def check_audio():
    # Fake an isolated performance with a clear high harmony in one side,
    # and unrelated, hard-panned instruments including a sharp onset.
    t = np.arange(RATE * 2) / RATE
    v = 0.116 * np.sin(2 * np.pi * 239 * t) + 0.06 * np.sin(2 * np.pi * 478 * t)
    side = 0.084 * np.sin(2 * np.pi * 482 * t)
    old = np.column_stack((v + side, v - side)).astype("f")
    band = np.column_stack(
        (0.143 * np.sin(2 * np.pi * 110 * t), 0.145 * np.sin(2 * np.pi * 155 * t))
    ).astype("f")
    band[36000:36100, 1] += 0.55
    gain = 0.81
    master = band + old * gain
    start, stop = RATE // 2, RATE
    mask = np.zeros(len(old), "f")
    mask[start:stop] = 1.0
    # A quiet final vowel over a hard-panned attack should not pull down
    # either instrument. The two faders also sum to the same neutral bus.
    soft = old.copy()
    soft[start:stop] *= 0.63
    wet = word_flow.support(old, soft, mask, band / gain)
    wet = word_mix.limit(band, wet, old, gain, mask)
    assert np.array_equal(old[mask == 0], wet[mask == 0])
    assert np.isfinite(wet).all()
    parts = word_mix.split(old * 0.7, old * 0.3, wet, mask)
    assert abs(sum(parts) - wet).max() < 1.0e-6
    quiet = word_review.error_db(master, band + gain * soft, start, stop)
    checked = word_review.error_db(master, band + gain * wet, start, stop)
    assert (
        checked["low_db"] > quiet["low_db"] + 1.0
        and checked["mean_absolute_db"] < quiet["mean_absolute_db"] * 0.5
    )
    assert (
        abs(((master + gain * (wet - old)) - sum(parts) * gain) - band).max() < 1.0e-6
    )
    # Both a dip and a swell can sound like an altered backing level.
    for scale in (0.62, 1.41):
        changed = old.copy()
        changed[start:stop] *= scale
        saved_band = band.copy()
        before = word_review.error_db(master, band + gain * changed, start, stop)
        assert word_flow.needs_ride(before)
        leveled = word_flow.ride(old, changed, mask, band / gain)
        assert np.array_equal(old[mask == 0], leveled[mask == 0])
        assert np.array_equal(saved_band, band)
        after = word_review.error_db(master, band + gain * leveled, start, stop)
        assert word_flow.smoother(before, after), (before, after)
        assert not word_flow.smoother(after, before)
        assert after["mean_absolute_db"] < before["mean_absolute_db"] * 0.5
    zeros = np.zeros_like(old)
    assert not word_flow.ride(old, zeros, mask, band / gain).any()
    assert not word_flow.needs_ride({})
    decay = dict(mean_absolute_db=0.16, low_db=-1.05, high_db=0.61)
    assert word_flow.needs_ride(decay)
    assert not word_flow.needs_ride(decay, echo=True)
    assert word_flow.needs_ride(dict(decay, low_db=-1.6), echo=True)
    assert word_flow.needs_ride(dict(decay, high_db=1.6), echo=True)
    assert we.minimum_ms("example") == 105
    assert we.minimum_ms("two words") >= 162
    try:
        word_mix.adjust_cuts([dict(start=1.0, end=1.095, new="example")], [], 2.0)
    except ValueError as exc:
        assert "105 ms" in str(exc)
    else:
        raise AssertionError("Too short for the singing model")
    y = 0.15 * np.sin(2 * np.pi * 253 * t[: stop - start])
    wave = np.pad(y, (15 * 512, 15 * 512))
    for style in ["front", "texture", "plain", "close", "shout", "rasp", "harmony"]:
        phones = (
            ["d", "eh", "th"] if style in ("shout", "rasp") else ["p", "aa", "t", "s"]
        )
        wet, mask = word_texture.render(
            old, wave, wave, phones, start, stop, 8000, style
        )
        wet = word_flow.fill(old, wet, mask, band / gain, 0.8)
        wet = word_mix.limit(band, wet, old, gain, mask)
        assert np.isfinite(wet).all()
        assert np.array_equal(old[mask == 0], wet[mask == 0])
        assert (abs(wet - old) > 0.01).any()
        edited = master + (wet - old) * gain
        assert np.max(abs(edited - wet * gain - band)) < 1e-6
        assert np.array_equal(edited[mask == 0], master[mask == 0])
        assert np.max(abs(edited)) < 1
        check = word_review.error_db(master, edited, start, stop)
        assert check["mean_absolute_db"] < 1.6, (style, check)
        assert np.std((wet[start:stop, 0] - wet[start:stop, 1]) / 2) > 0.019


if __name__ == "__main__":
    check_retake()
    check_speech()
    check_release()
    with tempfile.TemporaryDirectory() as tmp:
        check_captions(Path(tmp))
        check_timing(Path(tmp))
        check_room(Path(tmp))
        check_neighbours(Path(tmp))
    check_audio()
    print(
        "Band continuity, pronunciation, repeat guides, cue reuse and all seven voice settings passed"
    )
