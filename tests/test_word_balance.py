"""Vocal-only changes, headroom and the continuity of the backing track."""

from pathlib import Path
import sys, tempfile
from unittest.mock import Mock, patch
from types import SimpleNamespace
import numpy as np
import soundfile as sf
from scipy import signal

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_balance as wb
import word_cache
import word_edits as we
import word_echo
import word_reuse
import word_recording

R = wb.RATE


def tone(f, scale=0.12, pan=0.8, seconds=2):
    a = np.sin(2 * np.pi * f * np.arange(round(seconds * R)) / R)
    return (np.column_stack([a, pan * a]) * scale).astype("f")


def peak(signal, f):
    a = np.arange(len(signal)) / R
    return abs(np.mean(signal.mean(1) * np.exp(2j * np.pi * f * a)))


def check(root):
    cut = dict(phrase=1, first=0, last=1, start=0.5, end=1.5, old="old", new="new")
    assert we.balance(cut) == "smooth"
    assert word_reuse.key(cut) == word_reuse.key(dict(cut, mix_balance="raw"))
    assert len({word_reuse.key(dict(cut, mix_balance=m)) for m in we.BALANCES}) == 3
    for mode in ("unknown", False, [], None):
        try:
            we.balance(dict(cut, mix_balance=mode))
            raise AssertionError("Invalid balance")
        except ValueError:
            pass
    g = 0.78
    band = tone(345, 0.21, -0.68) + tone(2116, 0.045, 0.58)
    lead = tone(212) + tone(1354, 0.046)
    second = tone(409, 0.045, -0.8)
    master = band + g * (lead + second)
    dest = root / "Generated"
    dest.mkdir()
    paths = [dest / f"{name}.wav" for name in ("master", "lead", "second")]
    for path, sig in zip(paths, (master, lead, second)):
        sf.write(path, sig, R, subtype="FLOAT")
    sf.write(root / "vocals.flac", lead + second, R)
    u, v = R // 2, 3 * R // 2
    s = slice(u, v)
    changed = tone(212, 0.091) + tone(2120, 0.094, -0.42)
    newmix = band + g * (changed + second)
    edits = (u, v, [newmix[s], changed[s], second[s]])
    passage = wb.Passage(paths, g, cut, edits)
    raw, stats = passage.make("raw")
    assert raw is edits and not stats
    before = [x.copy() for x in edits[2]]
    model_file = root / "models/large-v3-turbo.pt"
    model_file.parent.mkdir()
    model_file.write_bytes(b"reader")
    passes = word_cache.Passes(root, root / "models/performance", root)
    for mode in ("smooth", "music"):
        adjusted, stats = passage.make(mode)
        a, b, (mix, x, y) = adjusted
        assert stats and a == u and b == v
        assert np.allclose(mix - g * (x + y), band[s], rtol=0, atol=2.0e-7)
        assert np.array_equal(mix[[0, -1]], newmix[s][[0, -1]])
        assert peak(x + y, 2120) < 0.91 * peak(changed[s] + second[s], 2120)
        # A note exclusive to the previous vowel cannot enter the new voice.
        assert peak(x + y, 1354) < 0.001
        copy = dict(cut, recognized={"mix": False}, voice_fit=0.87)
        wb.finish(copy, mode, stats)
        assert "recognized" not in copy and copy["dry_voice_fit"] == 0.87
        assert "voice_fit" not in copy and copy["mix_balance"] == mode

        def verify(v, m, lo, hi, word):
            assert word == cut["new"] and np.array_equal(m[lo:hi], mix)
            assert np.array_equal(v[lo:hi], x + y)
            return dict(mix=True)

        with patch.object(wb.word_review, "speaker", return_value=0.91):
            wb.verify(paths, copy, adjusted, object(), SimpleNamespace(audit=verify))
        assert copy["recognized"]["mix"] and copy["voice_fit"] == 0.91
        audit = Mock(return_value=dict(mix=True, vocal=False, alone=True))
        with patch.object(wb.word_review, "speaker", return_value=0.91):
            for _ in range(2):
                wb.verify(paths, copy, adjusted, object(), SimpleNamespace(audit=audit), passes=passes)
                assert copy["recognized"] == audit.return_value
        assert audit.call_count == 1
        assert all(np.array_equal(a, b) for a, b in zip(edits[2], before))
    # Checking a wet mix never changes the raw audition. A reader that
    # misses the word must not silently lower its level further.
    cut["recognized"] = {"mix": True}
    passage.protect_words(SimpleNamespace(decode=lambda _: "try the new sound"))
    assert "mix_guard" not in cut
    assert cut["smooth_heard"]
    decoder = Mock(return_value="try the new sound")
    for _ in range(2):
        passage.protect_words(SimpleNamespace(decode=decoder), passes=passes)
        assert cut["smooth_heard"] and "mix_guard" not in cut
    assert decoder.call_count == 1
    smooth_check = dict(cut, recognized=dict(mix=True, alone=True))
    wb.finish(smooth_check, "smooth", passage.make("smooth")[1])
    assert smooth_check["recognized"] == {"mix": True}
    deep_check = dict(cut, recognized=dict(mix=True, alone=True))
    wb.finish(deep_check, "music", passage.make("music")[1])
    assert "recognized" not in deep_check
    assert deep_check["dry_recognized"]["alone"]
    cut["recognized"] = {"mix": False}
    passage.protect_words(SimpleNamespace(decode=lambda _: "not clear"))
    assert cut["smooth_heard"] is False and "mix_guard" not in cut
    cut["recognized"] = {"mix": True}
    answers = iter(("try the sound", "the new sound"))
    with patch.object(wb, "_soften_attack", return_value=None):
        passage.protect_words(SimpleNamespace(decode=lambda _: next(answers)))
    assert cut["mix_guard"] == dict(amount=0.62)
    sample, stats = passage.make("smooth")
    assert stats["amount"] == 0.62 and sample is not edits
    passage.protect_words(SimpleNamespace(decode=lambda _: "missed"))
    dry, stats = passage.make("smooth")
    assert dry is edits and not stats
    assert passage.make("music")[1]
    assert passage.make("raw")[0] is edits
    cut.pop("mix_guard", None)
    # A full-strength lead EQ can make a clear word sound like a different
    # singer. Measure the adjusted stems and leave the stereo change in place.
    cut["voice_fit"] = 0.912
    normal = passage.make("smooth")[0][2]
    decoder = SimpleNamespace(decode=lambda _: "try the new sound")
    with patch.object(wb.word_review, "speaker", side_effect=[0.842, 0.894, 0.906]) as fits:
        passage.protect_words(decoder, object())
        guarded, stats = passage.make("smooth")
    assert cut["mix_guard"] == {"center_mix": 0.36}
    assert cut["smooth_fit"] == 0.906 and cut["smooth_heard"]
    mix, x, y = guarded[2]
    assert np.array_equal(fits.call_args.args[2], x + y)
    assert np.allclose(mix - g * (x + y), band[s], rtol=0, atol=2.0e-7)
    assert np.allclose(np.diff(mix, axis=1), np.diff(normal[0], axis=1), atol=1e-7)
    assert not np.array_equal(mix, normal[0])
    assert all(np.array_equal(a, b) for a, b in zip(edits[2], before))
    for mode in ("raw", "music", "smooth"):
        preview = dict(cut)
        wb.finish(preview, mode, passage.make(mode)[1])
        assert "smooth_fit" not in preview
        assert preview.get("voice_fit") == {"raw": 0.912, "smooth": 0.906}.get(mode)
    with patch.object(wb.word_review, "speaker", return_value=0.895):
        passage.protect_words(None, object())
    assert passage.make("smooth")[0] is edits and "smooth_fit" not in cut
    # A song without the English reader still gets the local tone check.
    with patch.object(wb.word_review, "speaker", return_value=0.919):
        passage.protect_words(None, object())
    assert cut["smooth_fit"] == 0.919 and "mix_guard" not in cut
    assert "smooth_heard" not in cut
    # A rescheduled lyric has a different reference duration.
    cut["sung_span"] = [cut["start"], cut["end"]]
    with patch.object(wb.word_review, "speaker", side_effect=AssertionError):
        passage.protect_words(None, object())
    assert "smooth_fit" not in cut
    cut.pop("sung_span")
    burst = changed.copy()
    burst[u + 1700 : u + 3100] += tone(6200, 0.068)[:1400]
    protected = wb._soften_attack(burst, u, v)
    assert protected is not None and not np.array_equal(protected, burst)
    assert np.array_equal(protected[:u], burst[:u]) and np.array_equal(
        protected[u + 6400 :], burst[u + 6400 :]
    )
    assert np.max(abs(np.diff((burst - protected), axis=1))) < 1e-7
    assert wb.shape(changed, lead, band * 0, u, v, v, "smooth") == (None, {})
    assert wb.shape(changed, lead, band, u, u + 100, v, "music") == (None, {})
    assert wb.shape(changed * 0, lead, band, u, v, v, "smooth") == (None, {})
    # A quiet stereo side and a long word must survive tiling and joins.
    mono = tone(360, 0.1, 1, 6)
    delta, stats = wb.shape(
        mono, mono * 0.90, mono * 0.82, 1, len(mono) - 1, len(mono), "smooth"
    )
    assert np.isfinite(delta).all() and np.max(np.abs(np.diff(delta[:, 0]))) < 0.005
    assert not np.any(delta[:2]) and not np.any(delta[-1])
    hot = tone(910, 0.91)
    portion = wb._safe_fraction([hot], [hot * 0.4])
    assert (
        0 < portion < 0.15
        and np.max(abs(signal.resample_poly(hot * (1 + portion * 0.4), 4, 1, axis=0)))
        <= 0.941
    )


def recordings():
    t = tone(260, 0.16, seconds=0.66)
    hiss = tone(6480, 0.017, seconds=0.27)
    t[-len(hiss) :] = hiss
    warp = word_recording.release_map(t, R)
    assert warp is not None and np.max(abs(warp)) > 0.05
    assert np.all(np.diff(warp + np.linspace(0, 1, len(warp))) > 0)
    assert word_recording.release_map(tone(265), R) is None
    t[-len(hiss) :] = 9 * hiss
    assert word_recording.release_map(t, R) is None
    frames = 36
    delay = round(R * 0.55)
    direct = tone(565, seconds=frames * 512 / R)
    old = tone(235, 0.13)
    left = R // 4
    output, mask = word_echo.render(
        old, direct, [], left, left + R, R // 4, delay, frames, fitted=True
    )
    assert len(output) == len(mask) == len(old)
    assert np.array_equal(output[:left], old[:left])
    assert peak(output[left + delay : left + delay + R // 4], 565) > 0.004
    try:
        word_echo.render(
            old, direct[:-1], [], left, left + R, R // 4, delay, frames, fitted=True
        )
        raise AssertionError("Accepted misaligned direct voice")
    except ValueError:
        pass


def stereo():
    # Test the extra adjustment on a wide chorus and on a centered singer.
    before = tone(230, 0.13) + tone(750, 0.16, -1)
    edited = tone(230, 0.15) + tone(1050, 0.16, -1)
    band = tone(1041, 0.20, -0.35) + tone(155, 0.14)
    a, b = R // 2, 3 * R // 2
    widening = wb._harmonies(edited, before, band, a, b)
    assert widening is not None and np.max(np.abs(widening)) > 0.002
    assert not widening[: a + 1].any() and not widening[b - 1 :].any()
    result = edited + np.column_stack((widening, -widening))
    assert np.max(abs(result.mean(1) - edited.mean(1))) < 1e-7
    assert wb._harmonies(edited, tone(250, 0.11, 1.0), band, a, b) is None
    assert wb._harmonies(tone(220, 0.15, 1.0), before, band, a, b) is None
    # A long phrase uses overlap and bounded working memory.
    tiling = [np.tile(x, (3, 1)) for x in (edited, before, band)]
    width = wb._harmonies(*tiling, a, len(tiling[0]) - a)
    assert width is not None and np.isfinite(width).all()
    assert len(width) == 6 * R and np.max(abs(np.diff(width))) < 0.03


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as name:
        check(Path(name))
    recordings()
    stereo()
    print(
        "Three balance profiles, backing, levels, release, recorded echoes and reuse passed."
    )
