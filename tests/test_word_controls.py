"""Non-destructive controls, playback trim, timbre matching and peak protection."""

import io
from pathlib import Path
import sys
import numpy as np
from scipy import signal
import soundfile as sf

root = Path(__file__).resolve().parents[1]
src = root / ("app" if (root / "app").exists() else "Scorework")
sys.path.insert(0, str(src))
import word_fine as wf
import word_levels as wl
import word_balance as wb
import word_edits as we
import word_reuse

R = 44100
u, v = R, 2 * R
t = np.arange(3 * R) / R


def tone(hz, amplitude):
    return amplitude * np.sin(2 * np.pi * t * hz)


def encode(x):
    buf = io.BytesIO()
    sf.write(buf, x, R, format="WAV", subtype="PCM_16")
    buf.seek(0)
    return buf


def check():
    for value in (
        None,
        {"width": -101},
        {"level": True},
        {"extra": 0},
        {"body": 72},
        {"brightness": -67},
        {"consonants": -91},
        {"consonants": 61},
    ):
        try:
            we.fine({"vocal_controls": value})
        except ValueError:
            pass
        else:
            raise AssertionError(value)
    assert not we.fine({"vocal_controls": {"level": 0}})
    assert not np.any(wf.consonants(np.zeros((3, 2), dtype="f")))
    base = dict(start=1, end=2, phrase=0, first=0, last=1, old="day", new="night")
    mid = tone(347, 0.125) + tone(950, 0.07) + tone(3800, 0.025)
    wide = tone(684, 0.030)
    voice = np.column_stack((mid + wide, mid - wide)).astype("f")
    lead, backing = voice * 0.77, voice * 0.23
    gain = 0.72
    bed = np.column_stack((tone(535, 0.13), tone(224, 0.14))).astype("f")
    master = bed + gain * voice
    tracks = [master.copy(), lead.copy(), backing.copy()]
    audio = (0, len(master), tracks)
    assert wf.apply(base, gain, audio) is audio
    assert word_reuse.key(base) != word_reuse.key(
        dict(base, vocal_controls={"level": 1})
    )
    shadow = master.copy() * 2.5
    shadow[u:v] = 0.001
    a, b = encode(shadow).getvalue(), encode(master).getvalue()
    assert np.allclose(wl.match(a, b, [(1, 2)]), (0.4, 1.0), atol=0.001)
    assert np.allclose(wl.match(b, a, [(1, 2)]), (1.0, 0.4), atol=0.001)
    assert wl.match(b, b, [(1, 2)]) == wl.UNITY
    assert wl.match(a, b, [(0, 3)]) == wl.UNITY
    assert wl.match(b"", a, [(1, 2)]) == wl.UNITY
    assert wl.match(encode(master * 0).getvalue(), a, [(1, 2)]) == wl.UNITY
    ctrl = wf.Monitor([encode(master), encode(voice)], [u, v], gain)
    files = [sf.read(f, dtype="float32")[0] for f in ctrl.files]
    for values in (
        {"level": -30},
        {"body": -50},
        {"brightness": 30},
        {"width": -100},
        {"level": -14, "width": 44, "body": 30, "brightness": -55},
    ):
        cut = dict(base, vocal_controls=values, voice_fit=0.9, recognized={"mix": True})
        _, _, data = wf.apply(cut, gain, audio)
        mix, l, r = data
        assert np.allclose(mix - gain * (l + r), bed, atol=1e-7, rtol=0)
        assert np.array_equal(mix[: u + 1], master[: u + 1]) and np.array_equal(
            mix[v - 1 :], master[v - 1 :]
        )
        assert np.isfinite(mix).all() and np.max(abs(mix - master)) > 0.004
        assert "recognized" not in cut and "voice_fit" not in cut
        assert cut["control_fit"]["amount"] == 1
        assert we.fine_summary(cut)
        for solo in (False, True):
            for bypass in (False, True):
                faders, amount = ctrl.trims(values, solo, bypass)
                assert amount == 1
                monitor = sum(f * w for f, w in zip(files, faders))
                expected = (
                    (voice if solo else master) if bypass else (l + r if solo else mix)
                )
                assert np.max(abs(monitor - expected)) < 0.000098
        focus = slice(u + R // 4, v - R // 4)
        if "width" in values and len(values) == 1:
            assert np.max(abs((l + r)[focus, 0] - (l + r)[focus, 1])) < 2e-7
            assert np.max(abs((l + r)[focus].mean(1) - voice[focus].mean(1))) < 1e-7
    loud = voice * 3.7
    cut = dict(base, vocal_controls={"level": 60, "body": 60})
    _, _, (hot, _) = wf.apply(cut, 1, (0, len(loud), [loud, loud]))
    assert 0 < cut["control_fit"]["amount"] < 1
    assert np.max(abs(signal.resample_poly(hot, 4, 1, axis=0))) < 0.941
    assert np.array_equal(master, tracks[0]) and np.array_equal(backing, tracks[2])
    # Keep a sustained vowel stable while raising or softening short
    # unvoiced bursts. The same mask must work for different backing vocals.
    burst = (t > 1.28) & (t < 1.36)
    dry = np.repeat(tone(320, .09)[:, None], 2, axis=1).astype("f")
    dry[burst] += tone(7700, .13)[burst, None]
    dry_mix = bed + gain * (dry + backing)
    ctrl = wf.Monitor([encode(dry_mix), encode(dry + backing)], [u, v], gain)
    files = [sf.read(f, dtype="float32")[0] for f in ctrl.files]
    for db in (-90, 60):
        values = {"consonants": db}
        cut = dict(base, vocal_controls=values)
        _, _, (mix, lead_out, back_out) = wf.apply(
            cut, gain, (0, len(dry_mix), [dry_mix, dry, backing])
        )
        change = lead_out - dry
        assert np.max(abs(change[burst])) > .038
        assert np.max(abs(change[(t > 1.46) & (t < 1.88)])) < 1e-6
        assert (np.std(lead_out[burst]) > np.std(dry[burst])) == (db > 0)
        assert np.max(abs(mix - gain * (lead_out + back_out) - bed)) < 1e-7
        levels, amount = ctrl.trims(values)
        assert amount == 1 and len(levels) == len(files)
        actual = sum(f * k for f, k in zip(files, levels, strict=True))
        assert np.max(abs(actual - mix)) < .000098
        assert "Consonants" in we.fine_summary(cut)
    same = wb._match_body(voice, voice, bed, u, v)
    assert same is None
    dry = np.repeat(tone(330, 0.12)[:, None], 2, axis=1).astype("f")
    bright = dry + tone(1050, 0.10)[:, None].astype("f")
    d = wb._match_body(bright, dry, bed, u, v)
    assert d is not None and np.max(abs(d)) > 0.01 and not np.any(d[[0, -1]])
    assert wb._match_body(voice, dry, bed, u, u + 1000) is None
    print(
        "Vowel matching, reference levels, five live controls, reset, band integrity and peak protection passed"
    )


if __name__ == "__main__":
    check()
