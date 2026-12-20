"""Listen before and after the edit, sharing stem gains and sample clock."""

from pathlib import Path
import tempfile
import io
import json
import sys
import os
import numpy as np
import soundfile as sf

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
os.environ["SDL_AUDIODRIVER"] = "dummy"
import mixer
import stem_audio as stems


def check(folder):
    cache = folder / "cache"
    cache.mkdir()
    g = folder / "Generated (2)"
    g.mkdir()
    e = folder / "Lyric edit 002"
    e.mkdir()
    source = folder / "Source.flac"
    rate = 44100
    t = np.arange(4 * rate) / rate

    def wave(frequency):
        y = 0.045 * np.sin(2 * np.pi * frequency * t + 0.37)
        return np.stack((y, y * 0.72), axis=1).astype("float32")

    def write(path, audio):
        sf.write(path, audio, rate, subtype="PCM_24")

    write(source, wave(209))
    write(g / "Backing.flac", wave(507))
    files = stems.generated_files(g)
    samples = [wave(311 + i * 41) for i in range(len(files))]
    for f, x in zip(files, samples):
        write(f, x)
    edited = []
    for f, x in zip(files, samples):
        y = x.copy()
        if f.stem in ("Singing", "Backing"):
            y[rate : 2 * rate] *= -0.75
            write(e / f.name, y)
        edited.append(y)
    write(e.with_suffix(".flac"), sum(edited))
    data = dict(
        original_recording=False,
        base=g.name,
        changes=[dict(start=1.0, end=2.0, old="one", new="two")],
    )
    e.with_suffix(".json").write_text(json.dumps(data))
    fs, info = mixer.prepare_stems(source, folder / "lead.mid", cache, edit=e.name)
    assert (
        len(info["before_parts"]) == 2 and abs(info["edit_lengths"][0] - 3.18) < 0.00001
    )
    mix = mixer.Mix(fs, info)
    try:
        # Keep the levels asymmetric to catch swapped vocal indices.
        faders = np.linspace(0.25, 0.95, len(samples))
        for seek in (0.50, 1.30, 2.50):
            for original, parts in ((True, samples), (False, edited)):
                mix.command(dict(blend=1.0, before=original, faders=faders, seek=seek))
                begin = round(rate * seek)
                expected = (
                    sum(x[begin : begin + 2000] * v for x, v in zip(parts, faders))
                    * info["levels"][1]
                )
                assert np.max(abs(mix.block(2000) - expected)) < 2.0e-6
        mask = [float(f.stem not in ("Singing", "Backing")) for f in files]

        def band(before):
            mix.command(dict(blend=1.0, before=before, faders=mask, seek=1.325))
            return mix.block(6000)

        assert np.array_equal(band(True), band(False))
        mix.command(dict(seek=0.4, loop=0.4, loop_seconds=2.451))
        begin, end = mix.loop
        assert begin == round(0.4 * rate) and end - begin == round(2.451 * rate)
        block = mix.block(end - begin)
        assert (
            np.max(abs(block[[0, -1]])) == 0.0 and np.max(abs(block[180:-180])) > 0.001
        )
        mix.command(dict(loop=0.0, seek=0.0))
        assert mix.loop == (0, 4 * rate)
        mix.command(dict(loop=None))
        assert mix.loop is None
    finally:
        mix.close()


def clips():
    rate = 44100
    clips = []
    for level in (0.125, 0.375, 0.125, 0.25):
        body = io.BytesIO()
        sf.write(body, np.full((rate, 2), level), rate, format="WAV", subtype="PCM_16")
        clips.append(body.getvalue())
    clips *= 4
    sizes = list(map(len, clips))
    for invalid in [sizes + [sizes[0]], [8 * 1024**2] * 9, [None, 0], [42, 56]]:
        try:
            mixer.clip_sources(invalid, io.BytesIO())
            raise AssertionError("Invalid buffer count or size")
        except ValueError:
            pass
    streams, info = mixer.clip_sources(sizes, io.BytesIO(b"".join(clips)))
    mix = mixer.Mix(streams, info)

    def select(index):
        mix.command(
            dict(
                blend=float(index != 0),
                faders=[float(i == index) for i in range(1, len(clips))],
            )
        )

    try:
        mix.playing = True
        edge = mix.block(5500)
        assert edge[0, 0] == 0.0 and edge[-1, 0] == 0.125
        select(2)
        # Two copies of the same band must sum to the original at all times.
        block = np.concatenate([mix.block(n) for n in (74, 512, 3612)])
        assert np.allclose(block, 0.125, atol=2e-7)
        select(1)
        up = mix.block(1701)
        assert 0.125 < up[-1, 0] < 0.375 and np.all(np.diff(up[:, 0]) >= 0)
        select(14)
        returning = np.concatenate([mix.block(n) for n in (221, 417, 2860)])
        assert abs(float(up[-1, 0]) - returning[0, 0]) < 0.00005
        assert np.all(np.diff(returning[:, 0]) <= 0) and returning[-1, 0] == 0.125
        assert all(stream.tell() == mix.frame for stream in mix.files)
        mix.playing = False
        select(1)
        assert np.all(mix.block(150) == 0.375)
        mix.command(dict(volume=0, seek=0.25, play=True))
        mix.pump()
        assert mix.device.level == 0
        frame, target = mix.frame, mix.target.copy()
        mix.command(dict(volume=35))
        assert mix.frame == frame and np.array_equal(mix.target, target)
        # The monitor gain must never be baked into an individual track.
        assert np.all(mix.block(150) == 0.375)
        mix.command(dict(seek=0.25))
        mix.pump()
        assert mix.device.level == 35
    finally:
        mix.close()


if __name__ == "__main__":
    clips()
    with tempfile.TemporaryDirectory() as name:
        check(Path(name))
    print(
        "Edit mixer passed. Shared stems, clock, solo, before and after levels and bounded playback."
    )
