"""Small RVC integration tests without downloads or private inputs."""

from pathlib import Path
from tempfile import TemporaryDirectory
import sys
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
    ref.guide.sing = lambda q: np.ones(1000, "f")
    ref.reconstruct = lambda x, j: x * 2
    ref.convert = lambda x, j, aligned: x * 3 if not aligned else None
    assert (ref.sing(q) == 2).all() and (ref.sing(edited) == 3).all()
    assert (ref.sing(q) == 2).all()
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
