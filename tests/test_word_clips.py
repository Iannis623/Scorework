"""Reopen short comparisons without resynthesis. Reject stale or damaged data."""

from pathlib import Path
import os
import json
import io
import base64
import tempfile
import sys
from unittest.mock import patch
from types import SimpleNamespace
import numpy as np
import soundfile as sf

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tests"))
from link_support import make_link

sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import stem_audio
import word_clips as wc
import word_clip_audit
import word_try
import word_mix

RATE = wc.RATE


def fixture(session):
    latest = session / "Generated"
    latest.mkdir()
    rng = np.random.default_rng(42)
    voice, harmony, bed = rng.normal(0.0, 0.065, (3, RATE * 6, 2)).astype("f")
    gain = 0.74
    mix = bed + gain * (voice + harmony)
    tracks = [
        latest / f for f in (stem_audio.GENERATED_MIX, "Singing.flac", "Backing.flac")
    ]
    for path, sound in zip(tracks, (mix, voice, harmony)):
        sf.write(path, sound, RATE, subtype="PCM_24")
    for path in stem_audio.generated_files(latest):
        if not path.exists():
            sf.write(path, bed, RATE)
    sf.write(session / "vocals.flac", voice + harmony, RATE)
    sf.write(session / "original.wav", mix, RATE)
    (latest / "Performance.json").write_text(json.dumps(dict(master_gain=gain)))
    (latest / "Arrangement.json").write_text(
        json.dumps(dict(phrases=[dict(units=[["cold", 48]])]))
    )
    start = RATE * 2
    end = start + RATE // 2
    segment = slice(start, end)
    first = voice[segment] * 0.81
    second = harmony[segment] * 0.52
    changed = bed[segment] + gain * (first + second)
    cuts = [
        dict(
            phrase=0,
            first=0,
            last=1,
            start=start / RATE,
            end=end / RATE,
            old="cold",
            new="unpublished",
            reviewed=True,
        )
    ]
    audio = [(start, end, [changed, first, second])]
    return latest, tracks, dict(_final_preview=True), gain, cuts, audio


def run(folder):
    latest, paths, options, gain, cuts, edits = fixture(folder)
    home = folder / "mock"
    cache = wc.Clips(home, latest, options, cuts, None)
    assert cache.get() is None
    checked = [dict(cuts[0], voice_fit=0.923, delivery=dict(timing_ms=12.4))]
    cache.save(gain, checked, edits)
    assert cache.path.is_file()
    if sys.platform != "win32":
        assert cache.path.stat().st_mode & 0o077 == 0
    assert b"unpublished" not in cache.path.read_bytes()
    tracks, level, stored, clips = cache.get()
    assert tracks == paths and level == gain and stored == checked
    assert clips[0][:2] == edits[0][:2]
    for a, b in zip(clips[0][2], edits[0][2]):
        assert np.array_equal(a, b)
    assert (
        wc.Clips(home, latest, dict(options, match_tone=False), cuts, None).get()
        is None
    )
    assert wc.Clips(home, latest, options, cuts, 3.0).get() is None
    assert wc.Clips(home, latest, options, [dict(cuts[0], take=2)], None).get() is None
    assert wc.Clips(home, latest, options, [dict(cuts[0], end=17.0)], None).path is None
    contents = cache.path.read_bytes()
    cache.path.write_bytes(contents[:-1] + bytes([contents[-1] ^ 127]))
    assert cache.get() is None
    a, b, parts = edits[0]
    cache.save(gain, checked, [(a, b, [parts[0] * 0.79, *parts[1:]])])
    assert cache.get() is None
    cache.save(gain, checked, edits)
    untouched = cache.path.with_name("notes.txt")
    untouched.write_text("test")
    with patch.object(wc, "MAX_RECORDS", 0):
        cache.prune()
    assert cache.get() is None and untouched.read_text() == "test"
    if make_link(cache.path, untouched):
        cache.save(gain, checked, edits)
        assert cache.get() is None and untouched.read_text() == "test"
        cache.path.unlink()
    cache.save(gain, checked, edits)
    os.utime(paths[1], (0, 0))
    assert wc.Clips(home, latest, options, cuts, None).get() is None
    engine = SimpleNamespace(APP=home)
    request = dict(
        session=str(folder),
        base=latest.name,
        cut=cuts[0],
        final=True,
        references=True,
        recording=str(folder / "original.wav"),
    )

    def audition():
        report = {}
        result = word_try.audition(request, engine, details=report, use_cache=True)
        return result, report

    with patch.object(
        word_mix, "perform", return_value=(paths, gain, None, 0, checked, edits)
    ) as sing:
        fresh, data = audition()
        other, hit = audition()
        assert sing.call_count == 1 and not data.pop("cached") and hit.pop("cached")
        assert hit == data and fresh[2:] == other[2:]
        assert all(np.array_equal(a, b) for a, b in zip(fresh[:2], other[:2]))
        trial = dict(hit["audit_request"])
        trial.update(mix=word_try.encode(fresh[0]), voice=word_try.encode(fresh[1]))
        trial.update({k: hit[k] for k in ("before", "before_voice", "isolated")})
        report = word_clip_audit.assess(trial)
        assert report["band"] and report["word"] is None
        request["balances"] = True
        current, variants = audition()
        assert sing.call_count == 1 and variants["cached"]
        assert variants["check"]["mix_balance"] == "smooth"
        assert set(variants["balances"]) == {"raw", "music"}
        request["balances"] = False
        for mode, variant in variants["balances"].items():
            request["cut"] = dict(cuts[0], mix_balance=mode)
            chosen, playback = audition()
            assert sing.call_count == 1 and playback["cached"]
            assert variant["check"]["mix_balance"] == mode
            assert variant["check"] == playback["check"]
            assert variant["mix"] == word_try.encode(chosen[0])
            assert variant["voice"] == word_try.encode(chosen[1])
            params = dict(
                trial,
                **{
                    f: variant[f] for f in ("mix", "voice", "before_voice", "solo_gain")
                },
            )
            assert word_clip_audit.assess(params)["band"]
        request["cut"] = cuts[0]
        quieter = word_try.encode(fresh[0] * 0.89)
        assert not word_clip_audit.assess(dict(trial, mix=quieter))["band"]
        try:
            word_clip_audit.assess(dict(trial, limits=[1, 4, 0, len(fresh[0]) + 4]))
            raise AssertionError("Mismatched timing was accepted")
        except ValueError:
            pass
        clips = iter(
            [
                "unpublished work unpublished work",
                "still unpublished",
                "the unpublished",
            ]
        )
        reader = SimpleNamespace(decode=lambda clip: next(clips))
        report = word_clip_audit.assess(trial, reader=reader)
        assert report["recognized"] == dict(mix=True, vocal=True, alone=False)
        assert report["readings"]["alone"] == "the unpublished"
        assert report["extra_words"] == dict(mix=1, vocal=0)
        assert "recognized" not in word_clip_audit.assess(
            dict(trial, diction="it"), reader=reader
        )
        partials = [
            dict(new="sun", limits=[10, 510] * 2),
            dict(new="moon", limits=[590, 1090] * 2),
        ]
        line = dict(trial, changes=partials, focus=1)
        replies = iter(["sun moon", "moon", "sun", "moon"])
        checks = word_clip_audit.assess(
            line, reader=SimpleNamespace(decode=lambda clip: next(replies))
        )
        assert checks["line"] == dict(count=2, mix_hits=2, vocal_hits=1)
        assert checks["items"][0]["readings"] == dict(
            mix="sun moon", vocal="moon", alone="sun"
        )
        assert checks["readings"]["alone"] == "moon"
        a, b = checks["listening_frames"][:2]
        assert a == 0 and b == min(len(fresh[0]), 1090 + round(1.18 * RATE))
        assert checks["listening_frames"][2:] == [590, 1090]
        assert checks["items"][0]["listening_frames"] == [a, b, 10, 510]
        assert not checks["items"][0]["recognized"]["vocal"]
        assert all(checks["items"][1]["recognized"].values())
        assert checks["recognized"] == checks["items"][1]["recognized"]
        try:
            word_clip_audit.assess(dict(line, changes=partials[::-1]))
            raise AssertionError("Reversed times were accepted")
        except ValueError:
            pass
        for field in ("before", "before_voice", "isolated", "recording"):
            audio, sr = sf.read(
                io.BytesIO(base64.b64decode(hit[field])), dtype="float32"
            )
            assert audio.shape == other[0].shape and sr == RATE
            if field == "recording":
                ref = sf.read(
                    request["recording"],
                    start=hit["offset"],
                    frames=len(audio),
                    dtype="float32",
                )[0]
                assert np.array_equal(audio, ref)
        request["cut"] = dict(cuts[0], new="another")
        assert not audition()[1]["cached"] and sing.call_count == 2
        os.utime(latest / "Arrangement.json", (0, 0))
        assert not audition()[1]["cached"] and sing.call_count == 3
    pair = [
        dict(cuts[0], mix_balance="raw"),
        dict(cuts[0], mix_balance="music", start=2.8, end=3.3, new="second"),
    ]
    request.update(cut=pair[1], related=pair, index=1, nearby=True)

    def perform(options, *args, **kwargs):
        assert options["_finish_balance"]
        rows = args[-1]
        assert [p["mix_balance"] for p in rows] == [p["mix_balance"] for p in pair]
        blocks = []
        for row in rows:
            row["line_check"] = dict(mix=True, count=2, mix_hits=2)
            a, b = (round(row[f] * RATE) for f in ("start", "end"))
            blocks.append(
                (a, b, [sf.read(p, start=a, stop=b, dtype="float32")[0] for p in paths])
            )
        return paths, gain, None, 0, rows, blocks

    with patch.object(word_mix, "perform", side_effect=perform) as singer:
        with patch(
            "word_balance.Passage.make", side_effect=AssertionError("Applied mix twice")
        ):
            _, data = audition()
            assert (
                data["count"] == 2 and data["focus"] == 1 and not data.get("balances")
            )
            assert all(
                p["check"]["line_check"]["count"] == 2 for p in data["clip_words"]
            )
            assert audition()[1]["cached"] and singer.call_count == 1
            pair[0]["mix_balance"] = "smooth"
            assert not audition()[1]["cached"] and singer.call_count == 2
    print(
        "Sample-accurate playback, private clip reuse, file changes and corruption checks passed"
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder))
