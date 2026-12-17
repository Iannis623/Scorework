"""Re-use only identical audio in one song. No models or user files needed."""

import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
import numpy as np

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tests"))
from link_support import make_link

sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_cache as cache
from singing import RATE


def run(root):
    home = root / "app"
    assets = home / "models/performance"
    file = assets / "WavLM/pytorch_model.bin"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"model")
    file.with_name("config.json").write_text("{}")
    (home / "models/large-v3-turbo.pt").write_bytes(b"asr")
    rng = np.random.default_rng(42)
    voice = rng.normal(0, 0.1, (2 * RATE, 2)).astype("f")
    source = voice * 0.93
    wet = voice[:RATE].copy() * 0.71
    fit = dict(
        model="WavLM Base Plus SV",
        bands=22,
        limit_db=5.85,
        steps=17,
        before=0.62,
        fit=0.91,
    )
    opts = dict(limit=5.85, steps=40, aim=0.928, direct=None)

    def calc():
        return wet, fit

    def cached():
        raise AssertionError("this should be a cache hit")

    session = cache.Passes(root, assets, home)
    (out, stats), hit = session.equalize(source, voice, 0, RATE, opts, calc)
    assert not hit and stats == fit
    saved = next(session.folder.glob("tone-*.swc"))
    assert saved.is_file()
    if sys.platform != "win32":
        assert not saved.stat().st_mode & 0o077
    reopened = cache.Passes(root, assets, home)
    (out, stats), hit = reopened.equalize(source, voice, 0, RATE, opts, cached)
    assert hit and stats == fit and np.array_equal(out, wet)
    out[:] = 0.0
    # No stale result after any change in the input or settings.
    altered = voice.copy()
    altered[-1, -1] *= -1
    assert not reopened.equalize(source, altered, 0, RATE, opts, calc)[1]
    assert not reopened.equalize(source, voice, 0, RATE, dict(opts, limit=4.8), calc)[1]
    assert not reopened.equalize(source * 0.95, voice, 0, RATE, opts, calc)[1]
    assert not reopened.equalize(source, voice, 441, RATE + 441, opts, calc)[1]
    assert not reopened.equalize(source, voice, 0, 500, opts, calc)[1]
    # Damaged, partial and misplaced entries cannot contribute audio.
    saved.write_bytes(saved.read_bytes()[:-100])
    assert not reopened.equalize(source, voice, 0, RATE, opts, calc)[1]
    payload = saved.read_bytes()
    saved.write_bytes(payload[:155] + bytes([payload[155] ^ 1]) + payload[156:])
    assert not reopened.equalize(source, voice, 0, RATE, opts, calc)[1]
    file.write_bytes(b"another model")
    assert not cache.Passes(root, assets, home).equalize(
        source, voice, 0, RATE, opts, calc
    )[1]

    class Reader:
        def __init__(self):
            self.calls = 0

        def audit(self, *args):
            self.calls += 1
            return dict(mix=True, alone=False, vocal=True)

    reader = Reader()

    def test(target):
        return session.listen(reader, voice, source, 0, RATE, target)

    result, first = test("word")
    assert not first and test("word") == (result, True)
    assert not test("other")[1] and reader.calls == 2
    assert not session.listen(reader, voice, altered, 0, RATE, "word")[1]
    assert reader.calls == 3
    # Limit only owned files. No writes through links.
    mine = session.folder / "lyrics.txt"
    mine.write_text("test")
    link = session.folder / ("tone-" + "a" * 64 + ".swc")
    linked = make_link(link, mine)
    if linked:
        session.put(link.name, fit, wet)
        assert not session.get(link.name, RATE) and link.is_symlink()
    with patch.object(cache, "BUDGET", 0):
        session.prune()
    assert mine.read_text() == "test" and (not linked or link.is_symlink())
    assert not any(p for p in session.folder.glob("*.swc") if not p.is_symlink())
    path = root / "session"
    path.mkdir()
    x = cache.Passes(path, assets, home)
    if linked and make_link(x.folder, session.folder):
        assert not x.equalize(source, voice, 0, RATE, opts, calc)[1]
    assert not any(p for p in session.folder.glob("*.swc") if not p.is_symlink())
    print("Audio identity, model changes, safe local reuse and corrupt checks passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as name:
        run(Path(name))
