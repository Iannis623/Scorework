"""Re-use only identical audio in one song. No models or user files needed."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock
import tempfile
from pathlib import Path
from unittest.mock import patch
import numpy as np

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tests"))
from link_support import make_link

sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import word_cache as cache
import word_review
import model_audio
from singing import RATE


def run(root):
    import word_clips

    # The selection sent to a reader must not vanish with reversed polarity.
    raw = np.sin(np.arange(RATE, dtype="float32") * 0.057) * 0.1
    stereo = np.column_stack((raw, raw * 0.9))
    opposed = np.column_stack((raw, -raw))
    keep = opposed.copy()
    assert np.array_equal(model_audio.mono(stereo), stereo.mean(1))
    assert np.array_equal(model_audio.mono(raw[:, None]), raw)
    assert np.array_equal(model_audio.mono(np.zeros_like(stereo)), np.zeros_like(raw))
    assert np.array_equal(model_audio.mono(opposed), raw)
    assert np.array_equal(word_review.waveform(opposed), word_review.waveform(raw[:, None]))
    assert np.array_equal(keep, opposed)

    # App-only updates copy source files. Reuse an identical implementation
    # across releases, but invalidate even a same-length change.
    current, updated = root / "current/script.py", root / "new/script.py"
    for script in (current, updated):
        script.parent.mkdir()
        script.write_text("a = 1")
    assert cache.fingerprint([current]) == cache.fingerprint([updated])
    assert word_clips.stamp(current) == word_clips.stamp(updated)
    updated.write_text("a = 2")
    assert cache.fingerprint([current]) != cache.fingerprint([updated])
    assert word_clips.stamp(current) != word_clips.stamp(updated)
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
    # A refined mix often gets checked again at export. Keep the decision
    # without storing the lyric or treating the solo voice as confirmed.
    check = Mock()
    check.decode.return_value = "listen carefully"
    assert session.mix_check(check, source, "listen")
    saved_mix = next(session.folder.glob("mix-*.swc"))
    assert b"listen" not in saved_mix.read_bytes()
    assert reopened.mix_check(check, source, "listen")
    assert check.decode.call_count == 1
    assert not session.mix_check(check, source, "other")
    assert not reopened.mix_check(check, source, "other")
    assert check.decode.call_count == 2
    assert session.mix_check(check, altered, "listen")
    assert check.decode.call_count == 3
    saved_mix.write_bytes(saved_mix.read_bytes()[:-2])
    assert reopened.mix_check(check, source, "listen")
    assert check.decode.call_count == 4
    (home / "models/large-v3-turbo.pt").write_bytes(b"new")
    assert cache.Passes(root, assets, home).mix_check(check, source, "listen")
    assert check.decode.call_count == 5
    assert not cache.valid({"mix": True}, False)
    assert not cache.valid({"mix": "yes"}, False, mix_only=True)
    assert not cache.valid(result, False, mix_only=True)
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


def recent_reads():
    # A line and an isolated word may have the same sound. Requests for
    # different texts must still compare the free transcript independently.
    model = Mock()
    model.decode.return_value.text = " Light "
    lib = SimpleNamespace(
        DecodingOptions=lambda **k: k,
        pad_or_trim=lambda x: x, log_mel_spectrogram=lambda x, **k: x,
    )
    with patch("whisper_local.load", return_value=model) as load, patch.dict(
        sys.modules, whisper=lib, torch=SimpleNamespace(set_num_threads=Mock(), Tensor=type("Tensor", (), {}))
    ):
        reader = word_review.Reader(Path("."))
        assert not reader.decode(np.zeros((4000, 2), dtype="f")) and not load.called
        clip = np.random.default_rng(42).normal(0, .1, (5000, 2)).astype("f")
        assert all(reader.audit(clip, clip, 0, len(clip), "light").values())
        assert not any(reader.audit(clip, clip, 0, len(clip), "night").values())
        assert model.decode.call_count == 1
        load.assert_called_once_with(Path("models/large-v3-turbo.pt"))
        for i in range(70):
            clip[i] = 0
            reader.decode(clip)
        assert model.decode.call_count == 71 and len(reader._recent) == 64
        second = word_review.Reader(Path("."), "medium.en")
        assert second.decode(clip) == "Light" and model.decode.call_count == 72
        load.assert_called_with(Path("models/medium.en.pt"))


def test_loader(folder):
    """A complete local checkpoint is required, including normal model buffers."""
    import torch
    import whisper_local

    class Tiny(torch.nn.Module):
        def __init__(self, dims):
            super().__init__()
            self.block = torch.nn.Linear(dims.width, 3)
            self.word = torch.nn.Embedding(3, dims.width)
            self.register_buffer("time", torch.arange(5))
            self.register_buffer("mask", torch.triu(torch.ones((3, 3))), persistent=False)

    dims = {"width": 4}
    ref = Tiny(SimpleNamespace(**dims))
    file = folder / "tiny.pt"
    archive = dict(dims=dims, model_state_dict=ref.state_dict())
    with patch.dict(sys.modules, whisper=SimpleNamespace(ModelDimensions=SimpleNamespace, Whisper=Tiny)):
        for mapped in (True, False):
            torch.save(archive, file, _use_new_zipfile_serialization=mapped)
            model = whisper_local.load(file)
            assert torch.equal(model.mask, ref.mask)
            assert all(torch.equal(value, ref.state_dict()[name]) for name, value in model.state_dict().items())
        archive["model_state_dict"].pop("block.weight")
        torch.save(archive, file)
        try:
            whisper_local.load(file)
        except RuntimeError as err:
            assert "block.weight" in str(err)
        else:
            raise AssertionError("A partially initialized model must never be returned")
        # No initialization override survives the worker context.
        torch.manual_seed(78)
        assert torch.equal(Tiny(SimpleNamespace(**dims)).block.weight, seeded_weight(torch, Tiny, dims))


def test_mapped_reader(folder):
    """The reader computes in float32 even with transposed half weights."""
    import torch
    import whisper_local

    class Linear(torch.nn.Linear):
        def forward(self, x):
            return torch.nn.functional.linear(x, self.weight.to(x.dtype), self.bias.to(x.dtype))

    class Reader(torch.nn.Module):
        def __init__(self, dims):
            super().__init__()
            self.encoder = torch.nn.Sequential(Linear(dims.width, 5), torch.nn.LayerNorm(5))
            self.decoder = torch.nn.Sequential(Linear(5, 2))

        def forward(self, x):
            return self.decoder(self.encoder(x))

    dims = {"width": 4}
    ref = Reader(SimpleNamespace(**dims))
    archive = {}
    for key, tensor in ref.state_dict().items():
        value = tensor.half()
        archive[key] = value.T.contiguous().T if value.ndim == 2 else value
    assert not archive["decoder.0.weight"].is_contiguous()
    ref.load_state_dict(archive, strict=True)
    file = folder / "transposed.pt"
    torch.save(dict(dims=dims, model_state_dict=archive), file)
    lib = SimpleNamespace(Whisper=Reader, ModelDimensions=SimpleNamespace, model=SimpleNamespace(Linear=Linear))
    with patch.dict(sys.modules, whisper=lib):
        model = whisper_local.load(file)
    x = torch.linspace(-1., 1., 20).reshape(-1, 4)
    assert model.encoder[0].weight.dtype == torch.float16 and model.encoder[0].weight.is_contiguous()
    assert model.encoder[1].weight.dtype == model.decoder[0].weight.dtype == torch.float32
    assert model.decoder[0].weight.is_contiguous()
    assert torch.equal(model(x), ref(x))
    del model


def test_mapped_singer(folder):
    import torch
    from reference_voice import _mapped_singer
    import word_studio
    import weakref

    class TinySinger(torch.nn.Module):
        def __init__(self, scratch=False):
            super().__init__()
            self.block = torch.nn.Linear(8, 3)
            self.register_buffer("time", torch.arange(5))
            self.register_buffer("phase", torch.linspace(1., 2., 3), persistent=False)
            if scratch:
                self.register_buffer("extra", torch.empty(4).fill_(2.), persistent=False)

        def forward(self, x):
            return self.block(x) * self.phase

    reference = TinySinger().eval()
    x = torch.linspace(-1., 1., 8)
    path = folder / "singer.pt"
    weights = reference.state_dict()
    torch.save(dict(state_dict=weights), path)
    original = path.read_bytes()
    model = _mapped_singer(TinySinger, path)
    assert not model.training and torch.equal(model(x), reference(x))
    assert torch.equal(model.time, reference.time) and not torch.empty(1).is_meta
    assert path.read_bytes() == original
    reference_to_model = weakref.ref(model)
    group = dict(model=model, dictionary={"one": ["W", "AH1", "N"]})
    singers = [SimpleNamespace(model=model, shared=group) for _ in range(3)]
    word_studio.release(singers)
    word_studio.release(singers)
    assert "dictionary" in group and "model" not in group
    assert all(singer.model is None for singer in singers)
    # On Windows the mapping must be released before rewriting the test file.
    del model
    assert reference_to_model() is None
    model = _mapped_singer(lambda: TinySinger(scratch=True), path)
    assert torch.equal(model.extra, torch.full((4,), 2.)) and torch.equal(model(x), reference(x))
    del model
    weights["block.weight"] = weights["block.weight"].double()
    torch.save(dict(state_dict=weights), path)
    model = _mapped_singer(TinySinger, path)
    assert model.block.weight.dtype == torch.float32 and torch.equal(model(x), reference(x))
    del model
    weights.pop("block.bias")
    torch.save(dict(state_dict=weights), path)
    try:
        _mapped_singer(TinySinger, path)
    except RuntimeError as err:
        assert "block.bias" in str(err)
    else:
        raise AssertionError("Missing singer weights must stop the load.")
    assert not torch.empty(1).is_meta


def seeded_weight(torch, cls, dims):
    torch.manual_seed(78)
    return cls(SimpleNamespace(**dims)).block.weight


if __name__ == "__main__":
    recent_reads()
    with tempfile.TemporaryDirectory() as name:
        test_loader(Path(name))
        test_mapped_reader(Path(name))
        test_mapped_singer(Path(name))
    with tempfile.TemporaryDirectory() as name:
        run(Path(name))
