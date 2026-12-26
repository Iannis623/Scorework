"""Portable, private recordings, edits, timing, audio fitting and song swaps."""

import base64
import json
from pathlib import Path
import tempfile
import sys
import numpy as np
import soundfile as sf
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tests"))
from link_support import make_link

sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import stem_audio
import word_samples as ws
import word_recording as wr
import word_sample_io as sio
import word_edits as we
import word_clips
import word_timing
import word_context
import word_reuse
import word_mix

R = ws.RATE
before = "[00:01.00]A little light,\n[00:03.00](Oh)\n[00:04.00]A little light!\n[00:06.00]Try the rain.\n"
phrases = [
    dict(start=1.0, units=[["A", 15], ["little", 32], ["light,", 53]]),
    dict(start=3.0, units=[["Oh", 32]], response=True),
    dict(start=4.0, units=[["A", 15], ["little", 32], ["light!", 53]]),
    dict(start=6.0, units=[["Try", 18], ["the", 24], ["rain.", 56]]),
]


def source_choices():
    rows = ws.slots(before, before, phrases)
    target = rows[-1]
    original = json.dumps(rows)
    matches = ws.matching_takes(rows, [target], phrases, "LITTLE light…")
    assert [ws.index(p) for p in matches] == [(0, 1, 3), (2, 1, 3)]
    assert matches[0]["old"] == "little light"
    assert matches[0]["end"] == rows[2]["end"]
    assert not ws.matching_takes(rows, [target], phrases, "light try")
    assert not ws.matching_takes(rows, [target], phrases, "Oh")
    assert not ws.matching_takes(rows, [target], phrases, "")
    # Identical rhythms in different registers. The nearer note comes first.
    pitches = [dict(p, times=[0.6, 0.7], pitches=[n, n]) for p, n in zip(phrases, (52, 48, 65, 66))]
    assert [p["phrase"] for p in ws.matching_takes(rows, [target], pitches, "light")] == [2, 0]
    # When no pitch is available prefer the closest duration, also for a
    # selection containing several targets. Do not change any original row.
    slow = [dict(row, end=row["end"] + (0.7 if i == 2 else 0)) for i, row in enumerate(rows)]
    assert ws.matching_takes(slow, rows[-2:], (), "light")[0]["phrase"] == 2
    assert json.dumps(rows) == original


def invalid(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except ValueError:
        return
    raise AssertionError("Invalid input accepted")


def signal(n, base=205):
    t = np.arange(n) / R
    amp = np.minimum(1, np.minimum(t, t[-1] - t) * 18) * (0.15 + 0.04 * np.cos(17 * t))
    x = amp * np.sin(2 * np.pi * t * base)
    return np.column_stack((x, 0.68 * x)).astype("f")


def store(home):
    audio = sio.encode(signal(R))
    meta = dict(
        word="glow", name="Glow · short", origin="mic", mode="guide", style="short"
    )
    value = ws.save(home, meta, audio)
    assert ws.library(home) == [value]
    assert ws.save(home, meta, audio) == value
    assert ws.load(home, value["id"], full=True) == (value, audio)
    long = ws.save(home, dict(meta, name="Glow · sustain", style="held"), audio)
    assert value["id"] != long["id"] and len(ws.library(home)) == 2
    invalid(ws.save, home, meta, b"\0" * 19)
    invalid(ws.save, home, dict(meta, name=""), audio)
    invalid(ws.save, home, dict(meta, id=long["id"]), audio)
    invalid(ws.recording, long, "x")
    invalid(ws.assignment, {"sample": {"id": "../voice", "mode": "voice"}})
    invalid(ws.assignment, dict(sample=dict(ws.recording(long), window=[-1, 2])))
    invalid(ws.location, home, "..")
    fake = ws.folder(home) / ("0" * 32)
    if make_link(fake, ws.location(home, long["id"])):
        invalid(ws.load, home, fake.name)
    invalid(wr.decode, b"\0" * (4 * R))
    invalid(wr.check_phones, ["P", "B"])
    invalid(wr.check_phones, ["A?"])
    return value, long


def mapping(home, value, long):
    rows = ws.slots(before, before, phrases)
    assert len(rows) == 9 and all(p["phrase"] != 1 for p in rows)
    first, second, third = rows[2], rows[5], rows[-1]
    first.update(replacement="glow", new="glow", sample=ws.recording(value))
    second.update(replacement="glow", new="glow", sample=ws.recording(value, "voice"))
    third["sample"] = ws.recording(long)
    after = ws.revise(before, rows)
    assert after == before.replace("light", "glow") and after.endswith("rain.\n")
    links = ws.mappings(rows)
    out = we.plans(before, after, phrases, samples=links)
    assert len(out) == 3 and out[-1]["new"] == out[-1]["old"]
    assert out[0]["sample"]["id"] == out[1]["sample"]["id"] == value["id"]
    assert out[0]["sample"]["mode"] == "guide" and out[1]["sample"]["mode"] == "voice"
    assert out[2]["sample"]["id"] == long["id"]
    assert word_context.repeat_key(out[0]) is None
    changed = ws.slots(before, after, phrases)
    assert ws.key(changed[2]) == ws.key(first)
    auto = we.plans(before, after, phrases, samples=links[1:])
    assert not auto[0].get("sample") and auto[1]["sample"] == out[1]["sample"]
    assert word_reuse.key(auto[0]) != word_reuse.key(out[0])
    assert word_reuse.key(
        dict(out[0], sample=ws.recording(value, "voice"))
    ) != word_reuse.key(out[0])
    renamed = we.plans(before, after.replace("glow", "dawn", 1), phrases, samples=links)
    assert not renamed[0].get("sample") and renamed[1]["sample"] == out[1]["sample"]
    assert len(we.plans(before, before, phrases, samples=links)) == 1
    invalid(we.plans, before, before, phrases, samples=[dict(links[0], phrase=1)])
    invalid(ws.revise, before, [dict(first, replacement="a\nsong")])
    ws.draft(home, "Generated (2)", after, rows)
    assert ws.read_draft(home, "Generated (2)") == (after, links)
    assert ws.read_draft(home, "Generated") is None
    assert ws.read_draft(home, "../Generated") is None
    multi = before.replace("little light", "small round moon", 1)
    group = ws.slots(before, multi, phrases)
    assert len(group) == 8 and group[1]["initial"] == "small round moon"
    group[1].update(
        replacement="the dark night", new="the dark night", sample=ws.recording(long)
    )
    new = ws.revise(multi, group)
    assert "the dark night," in new
    assert ws.assignment(
        we.plans(before, new, phrases, samples=ws.mappings(group))[0]
    ) == ws.recording(long)
    v = we.plans(before, before, phrases, samples=[third])[0]
    assert not v.get("reviewed")
    word_mix.adjust_cuts([v], [dict(v, reviewed=False)], 10)
    assert not v.get("reviewed")
    word_mix.adjust_cuts([v], [dict(v, sample=None, reviewed=False)], 10)
    assert not v.get("sample")
    return out


def acoustics(home, value):
    x = signal(R, 245)
    y = signal(R // 2, 165)
    assert np.array_equal(wr.stretch(x, R), x)
    for n in [round(0.23 * R), round(0.97 * R), round(1.7 * R)]:
        for style in ws.STYLES:
            z = wr.stretch(x, n, style)
            assert z.shape == (n, 2) and np.isfinite(z).all() and z.std() > 0.01
            assert np.max(abs(z[:, 1] - 0.68 * z[:, 0])) < 0.0001
    invalid(wr.stretch, x, 200)
    invalid(wr.stretch, y, 7 * R)
    delta, _ = wr.align(x, y)
    assert (
        np.max(abs(delta)) <= 0.17
        and min(np.diff(np.linspace(0, 1, len(delta)) + delta)) > -0.005
    )

    def guide(style):
        z, move = wr.stress(x, y, style)
        assert 0 < move <= 140.01 and z.shape == x.shape and np.isfinite(z).all()
        return z

    a, b = guide("short"), guide("held")
    assert np.mean(abs(a - b)) > 0.001
    rec = wr.Recording(home, dict(sample=ws.recording(value)))
    cut = {}
    result = rec.guide(x, cut)
    # The example supplies timing, never a second speaker in guide mode.
    spec = np.abs(np.fft.rfft(result[:, 0]))
    assert spec[236:255].max() > spec[197:215].max() * 8
    assert cut["sample_info"]["name"] == value["name"]
    assert wr.clean_phone(["P", "IY", "TS", "AH0"]) == ["P", "IY1", "T", "S", "AH0"]
    # A quiet first frame cannot hide a stronger token in the same run.
    # A blank still separates repetitions and special symbols are filtered.
    prob = np.zeros((18, 12))
    prob[:, 0] = 1
    prob[11:13, :] = 0.075
    prob[11, 6] = 0.10
    prob[12, 6] = 0.81
    prob[14, 6] = prob[16, 1] = 1.0
    prob[[14, 16], 0] = 0
    heard = wr.sound_peaks(prob, {0: " ", 6: "K", 1: "<DEL>"})
    assert [p for _, p, _ in heard] == ["K", "K"]
    assert abs(heard[0][0] - 0.02) < 1e-6 and abs(heard[0][2] - 0.81) < 1e-6
    # A model can split one sound across several stress marks or allophones.
    # A different vowel cannot donate confidence. Preserve the strongest
    # actual stress and the raw events used to suggest trimming boundaries.
    labels = {0: "[PAD]", 1: "IH1", 2: "IH0", 3: "IY1", 4: "D", 5: "D*"}
    votes = np.array([
        [.42, .25, .31, .02, 0., 0.],
        [.43, .32, .04, .21, 0., 0.],
        [.40, 0., 0., 0., .33, .27],
        [.67, .22, .11, 0., 0., 0.],
    ])
    original = votes.copy()
    assert not wr.sound_peaks(votes, labels)
    combined = wr.sound_peaks(votes, labels, combine=True)
    assert [p for _, p, _ in combined] == ["IH0", "D"]
    assert np.allclose([c for _, _, c in combined], [.56, .60])
    assert np.array_equal(votes, original)
    assert not wr.sound_peaks(votes[:0], labels, combine=True)

    def phones(seq):
        return [(0, ph, 0.95) for ph in seq.split()]

    full = phones("R IY1 D")
    clipped = phones("R IY1")
    opts = [["R", "IY1", "D"]]
    with patch.object(wr, "events", side_effect=[clipped, full, full]) as net:
        assert wr.heard(home, x, opts) == opts[0] and net.call_count == 3
    with patch.object(wr, "events", return_value=full) as net:
        assert wr.heard(home, x, opts) == opts[0] and net.call_count == 1
    with patch.object(wr, "events", side_effect=[[], full, clipped]):
        assert wr.heard(home, x, opts) == []
    with patch.object(wr, "events", return_value=clipped) as net:
        assert wr.heard(home, x, opts) == ["R", "IY1"] and net.call_count == 3
    # A missing ending gets another chance if the first reads disagree.
    # No extra samples from outside the selection are sent to the reader.
    saved_input = x.copy()
    with patch.object(wr, "events", side_effect=[clipped, full, clipped, full, full]) as net:
        assert wr.heard(home, x, opts) == opts[0]
        assert [c.kwargs["margin"] for c in net.call_args_list] == [0, 0, 0, 1920, 1920]
        assert all(c.args[1] is x for c in net.call_args_list) and np.array_equal(x, saved_input)
    other = phones("R EH1 D")
    with patch.object(wr, "events", side_effect=[clipped, other, clipped, other, other]):
        assert wr.heard(home, x, opts) == ["R", "EH1", "D"]
    with patch.object(wr, "events", return_value=clipped) as net:
        assert wr.heard(home, x) == ["R", "IY1"] and net.call_count == 1
        assert wr.heard(home, np.zeros((2 * R + 1, 2)), opts) == ["R", "IY1"]
        assert net.call_count == 2
    lex = {"glow": ["G", "L", "OW1"]}
    dictionary = {}
    entry = dict(value, phones=["S", "N", "OW1"])
    alias = wr.pronounce({"new": "glow"}, entry, lex, dictionary)
    assert (
        alias != "glow"
        and lex[alias] == entry["phones"]
        and lex["glow"] == ["G", "L", "OW1"]
    )
    assert not wr.pronounce(dict(new="glow", pronounce="see"), entry, lex, dictionary)
    assert not wr.pronounce(dict(new="two words"), entry, lex, dictionary)
    with patch.object(wr, "heard", return_value=["G", "L", "OW1"]):
        (home / "cmudict.dict").write_text("glow G L OW1\n")
        assert wr.analyze(home, x, "glow")["standard"] == lex["glow"]
        assert not wr.options_for(home, "read")
        (home / "cmudict.dict").write_text(
            "glow G L OW1\nread R EH1 D\nread(2) R IY1 D # alt\n"
        )
    with patch.object(wr, "heard", return_value=["R", "IY1"]):
        take = wr.analyze(home, x, "read")
        assert take["check_ending"] and take["standard"] == ["R", "IY1", "D"]
        assert not wr.analyze(home, x, "read this")["check_ending"]
    raw = np.rint(x[:, 0] * 32767).astype("<i2").tobytes()
    data = sio.process(
        dict(root=str(home), op="mic", mono=base64.b64encode(raw).decode()), home
    )
    pcm = np.frombuffer(base64.b64decode(data["pcm"]), dtype="<i2").reshape(-1, 2)
    assert len(pcm) == R and (pcm[:, 0] == pcm[:, 1]).all()
    assert data["end"] > data["start"]
    invalid(
        sio.process,
        dict(root=str(home), op="save", pcm=base64.b64encode(bytes(4 * R)), meta=value),
        home,
    )


def focus_checks(home):
    assert wr.check_ending([["N", "AY1", "T"]], ["N", "AY1", "N"])
    assert wr.check_ending([["N", "AY1", "T"]], ["N", "AY1"])
    assert not wr.check_ending([["N", "AY1", "T"]], ["N", "AY1", "D"])
    assert not wr.check_ending(
        [["L", "IH1", "V"], ["L", "AY1", "V"]], ["L", "AY1", "F"]
    )
    assert not wr.check_ending([["P", "L", "EY1"]], ["P", "L", "EY0"])
    assert not wr.check_ending(
        [["R", "EH1", "D"], ["R", "IY1", "T"]], ["R", "EH1", "D"]
    )
    (home / "WordPhones").mkdir()
    (home / "WordPhones/model.int8.onnx").touch()
    word = signal(R, 210)
    window = np.concatenate([word, np.zeros_like(word)[: R // 3], word])
    seq = [
        (0.15, "F", 0.98),
        (0.3, "AY1", 0.97),
        (0.47, "N", 0.95),
        (1.39, "G", 0.94),
        (1.45, "L", 0.96),
        (1.51, "OW1", 0.92),
    ]
    with patch.object(wr, "events", return_value=seq):
        suggested = wr.focus(home, window, "glow")
        assert suggested["changed"] and not suggested["uncertain"]
        assert R < suggested["start"] < 1.46 * R and suggested["end"] > 2.12 * R
        assert wr.focus(home, window, "new phrase")["score"] is None
    with patch.object(wr, "events", return_value=[]):
        assert wr.focus(home, word, "glow")["uncertain"]
    rejected = dict(start=0, end=2 * R, score=0.12, uncertain=True, changed=False)
    assured = dict(start=100, end=R - 100, score=0.94, uncertain=False, changed=False)
    req = dict(
        root=str(home),
        base="Generated",
        src=rowsource(),
        text="glow",
        style="best",
        take=1,
        language="English",
    )
    with (
        patch.object(sio, "tts_sample", return_value=(sio.encode(word), 1.0)) as net,
        patch.object(
            wr,
            "focus",
            side_effect=[
                dict(assured, score=0.78, check_ending=True, start=0),
                assured,
            ],
        ),
    ):
        chosen = sio.speech_take(home, home, req)
        assert net.call_count == 2 and chosen["start"] == 100
    with (
        patch.object(
            sio,
            "tts_sample",
            side_effect=[(sio.encode(window), 1.0), (sio.encode(word), 2.0)],
        ) as net,
        patch.object(wr, "focus", side_effect=[rejected, assured]),
    ):
        good = sio.speech_take(home, home, req)
        assert good["offset"] == 2.0 and net.call_count == 2 and good["start"] == 100
        assert base64.b64decode(good["pcm"]) == sio.encode(word)
    with (
        patch.object(sio, "tts_sample", return_value=(sio.encode(word), 1.0)) as net,
        patch.object(wr, "focus", side_effect=[rejected] * 3 + [assured]),
    ):
        chosen = sio.speech_take(home, home, dict(req, take=4))
        assert chosen["start"] == 100 and "Take 2" in chosen["note"]
        assert [x.args[5:7] for x in net.call_args_list] == [
            ("phrase", 4),
            ("speaker", 4),
            ("speaker", 1),
            ("speaker", 2),
        ]
        assert all(x.args[3] == req["src"] for x in net.call_args_list)
    with (
        patch.object(sio, "tts_sample", return_value=(sio.encode(word), 1.0)) as net,
        patch.object(wr, "focus", return_value=rejected),
    ):
        chosen = sio.speech_take(home, home, dict(req, style="speaker"))
        assert net.call_count == 1 and "Unclear" in chosen["note"]
    with (
        patch.object(sio, "tts_sample", return_value=(sio.encode(word), 1.0)) as net,
        patch.object(wr, "focus", side_effect=AssertionError),
    ):
        sio.speech_take(home, home, dict(req, language="German"))
        assert net.call_count == 1


def rowsource():
    return dict(phrase=0, first=2, last=3)


def song(home, overrides):
    src = home / "Generated"
    src.mkdir()
    x = signal(8 * R)
    (src / "Performance.json").write_text("{}")
    (src / "Arrangement.json").write_text(json.dumps(dict(phrases=phrases)))
    for path in stem_audio.generated_files(src) + [src / stem_audio.GENERATED_MIX]:
        sf.write(path, x, R)
    sf.write(home / "vocals.flac", x * 0.5, R)
    raw = sio.imported(home / "vocals.flac", 2.5)
    assert len(raw) == round(5.5 * 4 * R)
    invalid(sio.imported, src, -0.1)
    invalid(sio.imported, home / "vocals.flac", 18)
    rows = ws.slots(before, before, phrases)
    pair = [rows[2], rows[-1]]
    with patch.object(
        word_timing,
        "timings",
        side_effect=lambda f, p, items: [
            dict(z, start=z["start"] + 0.027) for z in items
        ],
    ):
        out = sio.swap(home, "Generated", pair, "generated")
        assert [p["word"] for p in out] == ["light", "rain"]
        srcdata = sio.song_window(home, "Generated", pair[0], "isolated")
        assert abs(srcdata[1] + srcdata[2] / R - pair[0]["start"] - 0.027) < 0.00003
        assert np.array_equal(
            np.frombuffer(srcdata[0], "<i2").shape, (len(srcdata[0]) // 2,)
        )
    for row, entry, orig in zip(pair, reversed(out), out):
        row.update(
            new=entry["word"], replacement=entry["word"], sample=ws.swapped(entry, orig)
        )
    after = ws.revise(before, pair)
    assert "rain," in after and "light." in after
    mapped = we.plans(before, after, phrases, samples=ws.mappings(rows))
    checked = word_timing.timings(home / "vocals.flac", phrases, mapped)
    assert all(p["timing"] == "swap" for p in checked)
    assert [round((p["end"] - p["start"]) * R) for p in checked] == [
        p["frames"] for p in out
    ]
    assert ws.assignment(checked[0])["id"] == out[1]["id"]
    assert hash(word_reuse.key(checked[0]))
    ws.draft(home, src.name, after, checked)
    assert ws.read_draft(home, src.name)[1] == ws.mappings(checked)
    invalid(sio.swap, home, "Generated", [pair[0], pair[0]], "generated")
    invalid(sio.song_window, home, "Generated", pair[0], "unknown")
    link = overrides[0]["sample"]
    sha = word_clips.signature(home, src, {}, overrides, None)
    assert sha != word_clips.signature(
        home, src, {}, [dict(overrides[0], sample=None), *overrides[1:]], None
    )
    (ws.location(home, link["id"]) / "voice.wav").write_bytes(b"partial")
    invalid(ws.load, home, link["id"], full=True)
    assert sha != word_clips.signature(home, src, {}, overrides, None)


if __name__ == "__main__":
    source_choices()
    with tempfile.TemporaryDirectory() as name:
        home = Path(name)
        value, long = store(home)
        changes = mapping(home, value, long)
        acoustics(home, value)
        focus_checks(home)
        song(home, changes)
    print("Recordings, storage, Auto, phonetic overrides, stereo fits and swaps passed")
