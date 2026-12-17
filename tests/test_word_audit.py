"""Frame comparisons, audible masking and cache invalidation for saved edits."""

import json
from pathlib import Path
import tempfile
import numpy as np
import soundfile as sf
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import stem_audio as st
import word_audit as review


def check(folder):
    g = folder / "Generated (2)"
    g.mkdir()
    reel = folder / "Lyric edit 004"
    reel.mkdir()
    model_dir = folder / "unit-test-app"
    rate = 44100
    t = np.arange(4 * rate) / rate

    def wave(frequency):
        y = 0.1 * np.sin(2 * np.pi * frequency * t)
        return np.stack((y, y * 0.76), axis=1)

    def write(path, audio):
        sf.write(path, audio, rate, subtype="PCM_24")

    gain = 0.81
    band = wave(1020)
    first, second = rate * 3 // 2, rate * 2
    voice = wave(320)
    backing = wave(510)
    next_voice = voice.copy()
    next_voice[first:second] = wave(470)[first:second]
    for f, a in [
        (g / "Singing.flac", voice),
        (g / "Backing.flac", backing),
        (g / st.GENERATED_MIX, band + gain * (voice + backing)),
        (reel / "Singing.flac", next_voice),
        (reel / "Backing.flac", backing),
        (reel.with_suffix(".flac"), band + gain * (next_voice + backing)),
    ]:
        write(f, a)
    data = dict(
        original_recording=False,
        base=g.name,
        master_gain=gain,
        lead_mode="word_studio",
        changes=[dict(start=1.5, end=2.0, old="one", new="two")],
        changed_samples=[[first, second]],
    )
    meta = reel.with_suffix(".json")
    meta.write_text(json.dumps(data))
    args = folder, reel.name, model_dir
    assert review.saved(*args) is None
    samples = review.assess(*args)
    assert (
        samples["cuts"] == [{}]
        and not samples["speaker"]
        and not samples["recognition"]
    )
    assert samples["audio"]["band_preserved"] and samples["audio"]["outside"] == 0
    assert review.saved(*args) == samples == review.assess(*args)
    assert review.save(folder, reel.name, samples)
    saved = review.cache_file(folder, reel.name, samples["id"])
    assert all(
        v not in saved.read_text()
        for v in ("embedding", "two", "one", "lyric", "speaker_profile")
    )
    assert not review.save(folder, reel.name, dict(samples, audio={}))
    assert review.saved(*args) == samples
    # Simulate a short instrumental dropout inside the edited region.
    bad = band + gain * (next_voice + backing)
    bad[first:second] -= band[first:second] * 0.26
    write(reel.with_suffix(".flac"), bad)
    assert review.saved(*args) is None
    test = review.assess(*args, persist=False)
    assert not test["audio"]["band_preserved"] and test["audio"]["outside"] == 0
    bad[4:7] = 0.0
    write(reel.with_suffix(".flac"), bad)
    assert review.assess(*args, persist=False)["audio"]["outside"] == 3
    assert review.saved(*args) is None
    data["changed_samples"] = [[second, first]]
    meta.write_text(json.dumps(data))
    try:
        review.assess(*args)
    except ValueError:
        pass
    else:
        raise AssertionError("Reversed intervals should fail")
    data["base"] = "../Other"
    meta.write_text(json.dumps(data))
    try:
        review.assess(*args)
    except ValueError:
        pass
    else:
        raise AssertionError("Unsafe metadata accepted")
    assert not (folder / "Other").exists()
    assert not list(reel.glob(".review-*"))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as name:
        check(Path(name))
    print("Band continuity, copied frames and local review cache passed")
