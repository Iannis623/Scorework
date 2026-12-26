"""Small RVC integration tests without downloads or private inputs."""

from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from unittest.mock import patch
import numpy as np

root = Path(__file__).resolve().parent
sys.path.insert(
    0, str(root / "app" if (root / "app").is_dir() else root.parent / "Scorework")
)
import engine, diction, local_rvc as vc
import soundfile as sf
import torch

with TemporaryDirectory() as tmp:
    folder = Path(tmp)
    (folder / "cmudict.dict").write_text("sun S AH1 N\nrise R AY1 Z\n")
    path = folder / "vocals.flac"
    sf.write(path, np.zeros((88200, 2), "f"), 44100)
    q = {
        "start": 0.0,
        "units": [["sun", 40], ["rise", 52]],
        "times": [0, 1.1],
        "pitches": [64, 65],
    }
    v = diction.build("rvc_time", folder, path, folder, [q])
    assert v.backing.name == "chiaki-1.8.1"
    assert v.backing.key(q) != diction.Cached(folder, folder).key(q)
    assert vc.coarse(torch.tensor([0.0, 50.0, 1100.0, 1400.0])).tolist() == [
        1,
        1,
        255,
        255,
    ]
    k = v.converter.key
    assert k != vc.file_id(path, [dict(q, start=0.1)])
    edited = dict(q, units=[["rise", 40], ["sun", 52]])
    seen = []
    v.converter.front = True
    v.converter.convert = lambda x, j, aligned: seen.append(aligned) or x
    for p in (q, edited):
        sf.write(
            v.backing.key(p),
            np.sin(0.02 * np.arange(65536)).astype("f") * 0.1,
            44100,
            subtype="FLOAT",
        )
        a = v.sing(p)
        assert np.isfinite(a).all() and np.array_equal(a, v.sing(p))
    assert seen == [True, False]
    # Damage a single cached phrase. Only that phrase should need work.
    files = sorted(v.converter.cache.glob("*.wav"))
    assert len(files) == 2
    keep = files[1].read_bytes()
    files[0].write_bytes(b"unfinished header")
    for p in (q, edited):
        v.sing(p)
    assert len(seen) == 3 and files[1].read_bytes() == keep
    assert sf.info(files[0]).frames == 65536
    for p in (q, edited):
        v.sing(p)
    assert len(seen) == 3
    with patch.object(vc.model_store, "fingerprint", return_value="new"):
        assert diction.Cached(folder, folder, v.backing.name).key(q) != v.backing.key(q)
        updated = diction.build("rvc_time", folder, path, folder, [q])
        assert updated.converter.profile == v.converter.profile
        assert updated.converter.models != v.converter.models
    # Keep compatible profiles across upgrades, reject malformed tensors
    # and incomplete weights before applying any of them to the generator.
    profile = folder / "test-profile.pt"
    generator = torch.nn.Module()
    generator.enc_p = torch.nn.Linear(8, 4)
    generator.flow = torch.nn.Linear(4, 2)
    weights = generator.state_dict()
    rows = [(torch.zeros(16, 768), torch.ones(32), torch.zeros(16, 384))]
    for bad in (b"", b"truncated", b"PK\x03\x04"):
        profile.write_bytes(bad)
        assert not vc.profile_data(profile, generator, 1)
    torch.save(dict(weights=weights, rows=rows), profile)
    assert vc.profile_data(profile, generator, 1)
    vc.store(profile, weights, rows)
    assert vc.profile_data(profile, generator, 1) and not vc.profile_data(profile, generator, 2)
    with patch.object(vc, "profile_version", return_value="changed"):
        assert not vc.profile_data(profile, generator, 1)
    for broken in ([], [rows[0][:2]], [(rows[0][0], torch.ones(3), rows[0][2])],
                   [(torch.zeros(16, 768, device="meta"), rows[0][1], rows[0][2])]):
        vc.store(profile, weights, broken)
        assert not vc.profile_data(profile, generator, 1)
    vc.store(profile, {}, rows)
    assert not vc.profile_data(profile, generator, 1)
    rows[0][1][0] = float("nan")
    vc.store(profile, weights, rows)
    assert not vc.profile_data(profile, generator, 1)
    sf.write(path, np.ones((88200, 2), "f") * 0.01, 44100)
    assert k != vc.file_id(path, [q])
print(
    "Guide isolation, pitch bins, cache keys, edited phrase fallback and repeat render passed"
)

import reconstruct as rc

with TemporaryDirectory() as tmp:
    folder = Path(tmp)
    (folder / "cmudict.dict").write_text("sun S AH1 N\nrise R AY1 Z\n")
    path = folder / "vocals.flac"
    sf.write(path, np.zeros((88200, 2), "f"), 44100)
    ref = diction.build("rvc_ref", folder, path, folder, [q])
    assert ref.backing.name == "chiaki-1.8.1"
    assert "Nishiren" not in str(diction.describe("rvc_ref", ref))
    ref.front = True
    signal = np.sin(np.arange(1000, dtype="f") * 0.06) * 0.12
    ref.guide.sing = lambda q: signal
    ref.reconstruct = lambda x, j: x * 2
    ref.convert = lambda x, j, aligned: x * 3 if not aligned else None
    assert np.array_equal(ref.sing(q), signal * 2)
    assert np.array_equal(ref.sing(edited), signal * 3)
    with patch.object(ref, "reconstruct", side_effect=AssertionError):
        assert np.array_equal(ref.sing(q), signal * 2)
# Include a seam and a short final block. Don't copy reference phase.
x = np.sin(np.arange(44100 * 9 + 351) * 0.06).astype("f") * 0.14
src = np.column_stack([x, x])
seed = np.zeros_like(src)
y = rc.synth(src, seed, "bass")
assert np.array_equal(y, rc.synth(src, seed, "bass"))
assert np.all(y[:, 0] == y[:, 1]) and not np.array_equal(src, y)
assert np.all(rc.synth(seed, src, "bass") == 0)
assert 0.75 < y.std() / src.std() < 1.2
assert abs(np.argmax(abs(np.fft.rfft(x))) - np.argmax(abs(np.fft.rfft(y[:, 0])))) < 10
try:
    rc.synth(src, seed[:-1], "bass")
except ValueError:
    pass
else:
    raise AssertionError("Expected length mismatch")
print(
    "Reference isolation, silence, synchronization, pitch and deterministic overlap passed"
)
