"""Offline regression for local singer EQ and session-safe lead re-rendering."""

from pathlib import Path
import tempfile, json, sys
import numpy as np
import soundfile as sf

root = Path(__file__).resolve().parent
sys.path.insert(
    0, str(root / "app" if (root / "app").is_dir() else root.parent / "Scorework")
)
import engine, diction, stem_audio, singing
from singing import RATE, HOP


def check():
    t = np.arange(RATE * 2) / RATE
    tone = np.sin(2 * np.pi * 330 * t)
    high = np.sin(2 * np.pi * 2640 * t)
    src = (0.15 * tone + 0.10 * high).astype("f")
    dry = (0.15 * tone + 0.02 * high).astype("f")
    assert np.array_equal(diction.match_bands(dry, np.zeros_like(src)), dry)
    assert np.array_equal(
        diction.match_bands(np.zeros_like(dry), src), np.zeros_like(src)
    )
    mixed = diction.match_bands(dry, src)
    assert np.abs(mixed @ high) > np.abs(dry @ high) and not np.allclose(mixed, src)
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        base = folder / "Generated"
        base.mkdir()
        sf.write(folder / "vocals.flac", np.stack([src] * 2, axis=1), RATE)
        for f in [*stem_audio.generated_files(base), base / stem_audio.GENERATED_MIX]:
            sf.write(f, np.stack([dry] * 2, axis=1), RATE, subtype="PCM_24")
        q = dict(
            start=0.0,
            units=[["welcome", 80]],
            times=[0, 80 * HOP / RATE],
            pitches=[64, 64],
        )
        score = dict(phrases=[q], frames=len(src), levels={"vocals": 0.14})
        (base / "Arrangement.json").write_text(json.dumps(score))
        (base / "Lyrics.lrc").write_text("[00:00.00]welcome\n")
        (base / "Performance.json").write_text(
            '{"phrases":1,"lyrics_source":"Automatic"}'
        )
        model = diction.Cached(engine.APP / "models/performance", folder)
        test = model.key(q)
        valid = dry[: 117 * HOP]
        for damaged in (dry[:1000], dry, np.zeros_like(valid), np.full_like(valid, np.nan),
                        np.column_stack((valid, valid))):
            sf.write(test, damaged, RATE, subtype="FLOAT")
            assert singing.cached_phrase(test, q) is None
        sf.write(test, valid, 22050, subtype="FLOAT")
        assert singing.cached_phrase(test, q) is None
        singing.save_wave(test, valid)
        assert np.array_equal(singing.cached_phrase(test, q), valid)
        try:
            singing.save_wave(test, np.zeros_like(valid))
        except ValueError:
            pass
        else:
            raise AssertionError("A silent cache replacement should fail")
        assert np.array_equal(model.sing(q), valid)
        engine.process(dict(mode="Resing", session=str(folder), singer="clear"))
        dest = stem_audio.generated(folder)
        assert dest != base and dest.name == "Generated (2)"
        assert (dest / "Bass.flac").read_bytes() == (base / "Bass.flac").read_bytes()
        assert (dest / "Singing.flac").read_bytes() != (
            base / "Singing.flac"
        ).read_bytes()
        assert (
            json.loads((dest / "Performance.json").read_text())["lead_mode"] == "clear"
        )
    print("Lead re-synthesis, EQ, padding, silence and saved take checks passed")


if __name__ == "__main__":
    check()
