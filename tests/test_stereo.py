"""Offline stereo tests. All test signals and timestamps are synthetic."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import sys
import numpy as np
import soundfile as sf

root = Path(__file__).resolve().parent
sys.path.insert(
    0, str(root / "app" if (root / "app").is_dir() else root.parent / "Scorework")
)
import engine
import full_stereo as full
import stereo_dsp as dsp
import stem_audio as st
import cue_recovery as cues
import lyrics
import vocal_review


def bark(p):
    return lambda n, label, **kwargs: p.append((n, label, kwargs))


def cue_check(temp):
    seq = [
        dict(word=k, start=i, end=i + 0.43, confidence=0.8)
        for i, k in enumerate(
            "English song lyrics with backing vocals and echoes end".split()
        )
    ]
    assert [w["word"] for w in cues.unprompt(seq)] == ["end"]
    assert cues.unprompt(seq[1:3]) == seq[1:3]
    rate = 12000
    t = np.arange(4 * rate) / rate
    rng = np.random.default_rng(16)
    f = 240 + 130 * np.sin(2 * t) + 45 * np.cos(11 * t)
    a = (
        0.07
        * np.sin(2 * np.pi * np.cumsum(f) / rate)
        * (0.67 + 0.2 * np.cos(13.71 * t) + 0.13 * np.sin(32 * t))
    )
    x = np.r_[np.zeros(rate), a, np.zeros(2 * rate), a, np.zeros(rate)]
    sf.write(temp / "voice.wav", x, rate)
    w = [
        dict(start=1.1 + i * 0.7, end=1.54 + i * 0.7, word=k, confidence=0.97)
        for i, k in enumerate(("red", "yellow", "blue", "pink", "gold", "grey"))
    ]
    alerts = []
    result, data = cues.recover(w, temp / "voice.wav", temp, bark([]), alerts, False)
    assert not alerts and 5 <= data["repeat_words"] <= 6 and not data["retry_words"], (
        data
    )
    for new in result[len(w) :]:
        assert (
            abs(
                new["start"]
                - next(t["start"] for t in w if t["word"] == new["word"])
                - 6
            )
            < 0.04
        )
    assert len(
        cues.recover(result, temp / "voice.wav", temp, bark([]), alerts, False)[0]
    ) == len(result)
    # A different passage sharing the same loudness rhythm must not inherit the text.
    x[rate * 7 : rate * 11] = rng.standard_normal(len(t)) * abs(a)
    sf.write(temp / "voice.wav", x, rate)
    assert not cues.recover(w, temp / "voice.wav", temp, bark([]), alerts, False)[1][
        "repeat_words"
    ]
    assert not cues.gaps([], np.zeros(3000))
    # A long vowel followed by an attack from the next line.
    import align_words

    prob = np.zeros((225, len(align_words.LABELS)))
    intensity = np.full(450, 0.08)
    one = [
        dict(word="sound", start=0.0, end=0.5),
        dict(word="next", start=4.0, end=4.4),
    ]
    prob[190, align_words.LABELS.index("N")] = 2.0
    missing, held = cues.classify(one, intensity, prob)
    assert held and not missing
    prob[95, align_words.LABELS.index("T")] = 2.0
    missing, held = cues.classify(one, intensity, prob)
    assert missing and not held
    original = []
    for i, offset in enumerate((0, 10, 20)):
        for j, k in enumerate("rising high above the rush into the light".split()):
            item = dict(
                start=offset + 0.45 + j * 0.68,
                end=offset + 0.9 + j * 0.68,
                word=k,
                confidence=0.93,
            )
            if j == 3 and i == 2:
                item.update(word="teh", recovered="repeat", confidence=0.29)
            original.append(item)
    with patch.object(cues, "choruses", return_value=[(0, 630, [0, 1000, 2000])]):
        fixed, count = cues.consensus(original, None, None)
    assert count == 1 and fixed[-5]["word"] == "the" and original[-5]["word"] == "teh"

    # Bare ABC notes, compact rests, chord labels, ties and fields.
    sys.path.insert(0, str(engine.APP / "song-libs"))
    try:
        abc = 'X:1\nV:Vocal\n"C#"gzg12z2|[K:G]c2-c2 d/2| % end\n'
        text, n = lyrics.underlay(
            abc, w[:3], [(i, 60, 1) for i in range(4)], np.arange(12) * 0.25
        )
        assert n == 3 and len(text.split("w: ")[1].strip().split()) == 5
    finally:
        sys.path.pop(0)


def check_context():
    def line(tokens, start, step=0.50):
        return [
            dict(
                word=word,
                start=start + i * step,
                end=start + i * step + 0.38,
                confidence=0.87,
            )
            for i, word in enumerate(tokens.split())
        ]

    template = line("through the clouds", 2)
    delayed = line("Through the clouds!", 3.6)
    delayed[1].update(confidence=0.31, start=4.6)
    shifted, n = cues.merge_repeats(delayed, template)
    assert n == 3 and len(shifted) == 3 and shifted[0]["start"] == 2
    assert shifted[-1]["end"] == delayed[-1]["end"] and delayed[0]["start"] == 3.6
    # Real repetitions, responses and high-confidence calls remain distinct.
    for following in [
        line("through the clouds", 3.6),
        [dict(w, backing=True) for w in delayed],
        [dict(w, confidence=0.92) for w in delayed],
        [dict(w, word="late") for w in delayed],
    ]:
        both, n = cues.merge_repeats(following, template)
        assert len(both) == 6 and n == 0

    previous = line("over the water", 2.0)
    gap = line("the water", 4.0) + line("we can sail", 6.2)
    first = previous + gap
    other = [dict(w, start=w["start"] + 0.05, end=w["end"] + 0.05) for w in first]
    new = cues.agreed_gap([first, other], previous, 3.62, 8.0)
    assert len(new) == 5 and all(w["backing"] for w in new[:2])
    assert not any(w.get("backing") for w in first + new[2:])
    for disagree in [
        other[3:],
        other[:-1],
        other[:-1] + [dict(other[-1], start=8.1)],
        [dict(w, confidence=0.2) for w in other],
        other[:-1] + [dict(other[-1], word="rain")],
    ]:
        assert not cues.agreed_gap([first, disagree], previous, 3.62, 8)

    # A quiet continuing vocal may extend the final gap. Hard silence and
    # another line at the far side must both stop this extension.
    tone = 0.02 * np.cos(2 * np.pi * 190 * np.arange(10 * 16000) / 16000).astype("f")
    for continuing, last, length in [
        (True, True, 5),
        (False, True, 2),
        (True, False, 2),
    ]:
        x = tone.copy()
        if not continuing:
            x[5 * 16000 :] = 0
        with patch.object(cues, "decode_clip", side_effect=[first, other]):
            kept = cues.contextual_retry(None, x, 3.62, 5.0, previous, last)
            assert len(kept) == length


def stereo_check(temp):
    n = 2 * 44100 + 17
    t = np.arange(n) / 44100
    stems = temp / "parts"
    out = temp / "out"
    stems.mkdir()
    out.mkdir()
    mix = np.zeros((n, 2), "f")
    quiet = ["vocals", "piano"]
    for i, k in enumerate(st.NAMES):
        a, b = (i % 3) * 0.65, (i % 3 + 1) * 0.65
        ref = (
            0.07
            * np.sin(2 * np.pi * t * (80 * (i + 1)))
            * np.where((t > a) & (t < b), 1, 0.1)
        )
        if k in quiet:
            ref *= 0
        y = np.column_stack([ref, 0.77 * ref])
        mix += y
        sf.write(stems / (k + ".flac"), y / (1 + 0.08 * i), 44100, subtype="PCM_24")
        sf.write(full.label_file(out, k), y * 0, 44100, subtype="PCM_24")
    src = temp / "source.wav"
    sf.write(src, mix, 44100, subtype="FLOAT")
    report = dict(warnings=[], frames=n)
    events = []
    # Exercise crossfades at both scales, ending only 17 frames past a boundary.
    with (
        patch.object(full, "STEM_BLOCK", 44100),
        patch.object(full, "SECTION", 44100),
        patch.object(full, "HALO", 13000),
        patch.dict(dsp.SETTINGS, {k: (1024, 3) for k in st.NAMES}),
    ):
        full.finish(stems, src, out, temp, n, bark(events), engine, report)
    test = sf.read(out / st.GENERATED_MIX)[0]
    assert np.max(np.abs(test)) <= 0.985 and len(test) == n and np.std(test) > 0.01
    assert not report["source_audio_in_mix"] and report["true_peak_dbtp"] <= -0.95
    assert abs(report["stem_gains"]["drums"] - 1.08) < 0.001
    assert not report["warnings"], report
    assert (out / "Stereo review.txt").exists()
    assert report["mix_comparison"]["level_correlation"] > 0.94
    assert sf.info(out / full.MP3).frames == n
    assert not sf.read(out / "Singing.flac")[0].any()
    assert not np.allclose(test, mix)
    assert (
        np.max(
            abs(
                sum(sf.read(f)[0] for f in st.generated_files(out))
                * report["master_gain"]
                - test
            )
        )
        < 1e-6
    )
    progress = [a for a, _, _ in events]
    assert progress == sorted(progress)
    notes = []
    path, scale, origin = full.reference_audio(
        stems, temp / "missing.flac", temp, n, engine, notes
    )
    assert (
        notes
        and origin == "separated tracks"
        and len(scale) == 6
        and sf.info(path).frames == n
    )
    voice = np.random.default_rng(61).normal(0, 0.1, (n, 2)).astype("f")
    lead, back = dsp.split_backing(voice, voice * 0.7, voice * 0.25)
    assert np.max(abs(lead + back - voice)) < 1e-6
    assert vocal_review.measure(stems, out, temp, [], bark(events)) is None
    sf.write(stems / "vocals.flac", voice, 44100)
    sf.write(out / "Backing.flac", voice, 44100)
    coverage = vocal_review.measure(stems, out, temp, [], bark(events))
    assert coverage["coverage"]["quiet_lead_seconds"] == 2.0
    assert coverage["coverage"]["quiet_combined_seconds"] == 0
    assert "model" not in coverage
    sections = vocal_review.phrase_ranges(
        [dict(start=0, units=[("tone", 52)]), dict(start=1, units=[("oh", 100)])], n
    )
    assert sections == [(0, 26624), (44100, n)]
    x, y = np.eye(2)
    with patch.object(vocal_review, "embedding", side_effect=[x, x, y, y]):
        stats = vocal_review.compare(None, None, None, sections, lambda i, n: None)
    assert stats["mean"] == 1 and stats["above"] == 2 and stats["different"] == 0
    assert all(set(w) == {"start", "end", "cosine"} for w in stats["intervals"])
    with patch.object(vocal_review, "embedding", side_effect=[x, y]):
        one = vocal_review.compare(None, None, None, sections[:1], lambda i, n: None)
    assert one["mean"] == 0 and one["different"] is None
    sf.write(stems / "drums.flac", mix[:-20], 44100)
    try:
        st.format_of(st.files(stems))
    except ValueError:
        pass
    else:
        raise AssertionError("Accepted unsynchronized track lengths")


def transaction_check(temp):
    import performance, resing

    initial = temp / "Generated"
    initial.mkdir()
    (initial / "Performance.json").write_text(json.dumps({}))
    new = temp / "new"
    new.mkdir()
    assert resing.publish(temp, new).name == "Generated (2)"
    assert (initial / "Performance.json").exists()
    assert st.generated(temp) is None
    opts = dict(source="test", mode="Song", full_stereo=True, keep_parts=False)
    progress = []

    def first(o, tell):
        assert o["keep_parts"] and o["full_stereo"]
        tell(50, "transcribe")
        return temp, ["preflight"]

    def second(request, worker, tell, warnings):
        assert request["session"] == str(temp) and request["singer"] == "rvc_ref"
        assert request["mode"] == "Generate" and warnings == ["preflight"]
        tell(50, "reconstruct")
        tell(100, "Ready", result=str(temp))

    with (
        patch.object(engine, "tell", bark(progress)),
        patch.object(engine, "transcribe", first),
        patch.object(performance, "generate", second),
    ):
        engine.process(opts)
    assert [p for p, _, _ in progress] == [15, 65, 100]
    assert opts["keep_parts"] is False
    assert full.Guide(None, []).sing({"units": [("song", 50)]}).shape == (80 * 512,)


if __name__ == "__main__":
    with TemporaryDirectory() as name:
        temp = Path(name)
        cue_check(temp)
        check_context()
        stereo_check(temp)
        transaction_check(temp)
    print(
        "Stereo integration, missing-line checks, compact ABC and automatic workflow passed"
    )
