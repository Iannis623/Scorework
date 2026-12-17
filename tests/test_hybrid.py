"""Both singers are stand-ins. No model or network access required."""

import tempfile, sys
from pathlib import Path
import numpy as np
import soundfile as sf

root = Path(__file__).resolve().parent
sys.path.insert(
    0, str(root / "app" if (root / "app").is_dir() else root.parent / "Scorework")
)
import hybrid, diction
from singing import RATE, HOP


class Tone:
    prompt = {"start": 0.0}

    def __init__(self, x):
        self.x = x
        self.calls = 0

    def sing(self, q):
        self.calls += 1
        return self.x.copy()


def run():
    t = np.arange(128 * HOP) / RATE
    x = (0.12 * np.sin(2 * np.pi * 330 * t)).astype("f")
    y = (0.11 * np.sin(2 * np.pi * 405 * t)).astype("f")
    x[: 15 * HOP] = y[: 15 * HOP] = 0
    seq = [(["ae"], 42), (["ao"], 49)]
    for extra in [y[:-600], np.pad(y, (0, 700)), np.zeros_like(x)]:
        for chorus in [False, True]:
            out = hybrid.support(x, extra, seq, chorus)
            assert len(out) == len(x) and np.isfinite(out).all()
            assert np.array_equal(out, hybrid.support(x, extra, seq, chorus))
    a = hybrid.support(x, y, seq, False)
    b = hybrid.support(x, np.zeros_like(y), seq, False)
    assert (
        np.allclose(a[: 15 * HOP], b[: 15 * HOP], atol=1e-6)
        and np.max(np.abs(a - b)) > 0.01
    )
    with tempfile.TemporaryDirectory() as path:
        root = Path(path)
        (root / "cmudict.dict").write_text("rain R EY1 N\nfalls F AO1 L Z\n")
        p = root / "vocals.flac"
        sf.write(p, x, RATE)
        q = dict(start=0, units=[["Rain", 42], ["falls!", 49]])
        main, ref = Tone(x), Tone(y)
        model = hybrid.Hybrid(
            p, main, ref, root, [q, dict(q, start=2), dict(q, start=3)]
        )
        assert np.isfinite(model.sing(q)).all() and model.sections == {"refrain": 1}
        model.sing(dict(q, units=[["falls", 42], ["rain", 49]]))
        assert model.sections["verse"] == 1 and ref.calls == 2
        model.sing(dict(q, units=[["rain", 91]]))
        assert model.sections["solo"] == 1 and ref.calls == 2
        assert diction.describe("hybrid", model)["conditioned_lead"]
    print(
        "Hybrid timing, ducking, cache-independent repeat detection and solo checks passed"
    )


if __name__ == "__main__":
    run()
