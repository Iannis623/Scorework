"""Integration tests with renderer, queue and a variable-tempo synthetic score."""

from pathlib import Path
import tempfile, sys, os

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / "app" if (root / "app").is_dir() else root.parent / "Scorework"))
os.environ["SDL_AUDIODRIVER"] = "dummy"
import mixer as mx
import mido
import soundfile as sf
import numpy as np
from time import sleep


def source(directory):
    mid = mido.MidiFile()
    mid.tracks.append(
        mido.MidiTrack(
            [
                mido.MetaMessage("set_tempo", tempo=500000),
                mido.MetaMessage("set_tempo", time=3840, tempo=400000),
            ]
        )
    )
    mid.tracks.append(mido.MidiTrack([mido.MetaMessage("text", text="note track")]))
    for ch in [1, 3]:
        t = mido.MidiTrack()
        t.append(mido.MetaMessage("text", text="gchord track" if ch == 1 else "note track"))
        if ch == 3:
            t.append(mido.MetaMessage("text", text=" chorus", time=4320))
        for i in range(10):
            t.append(mido.Message("note_on", channel=ch, note=30 + 12 * ch + i, velocity=75))
            t.append(mido.Message("note_off", channel=ch, note=30 + 12 * ch + i, time=480))
        mid.tracks.append(t)
    path = directory / "test.mid"
    mid.save(path)
    original = directory / "audio.wav"
    sf.write(original, np.sin(np.arange(11 * 44100) * 0.05) * 0.2, 44100)
    return original, path


def verify():
    with tempfile.TemporaryDirectory() as td:
        folder = Path(td)
        original, midi = source(folder)
        files, info = mx.prepare(original, midi, folder)
        assert info["parts"] == ["Bass", "Instrumental lead"]
        assert any(p == "Chorus" and abs(t - 4.4) < 0.001 for t, p in info["markers"])
        assert info["matched"] and abs(info["duration"] - 11) < 0.001
        assert mx.prepare(original, midi, folder) == (files, info)
        mix = mx.Mix(files, info)
        try:

            def level(b, vol):
                mix.command(dict(blend=b, faders=vol, seek=0.1))
                return mix.block(2048)

            a = level(0, [0, 0])
            b = level(1, [1, 1])
            assert np.max(abs(a)) > 0.01 and np.max(abs(b)) > 0.01
            assert np.allclose(level(0.5, [1, 1]), (a + b) / 2, atol=0.00001)
            assert np.max(abs(level(1, [0, 1]))) == 0
            assert np.max(abs(level(1, [0, 0]))) == 0
            mix.command(dict(seek=10, blend=1, faders=[1, 1]))
            assert np.max(abs(mix.block(2048))) == 0
            mix.command(dict(loop=1, seek=8.97, play=True))
            for _ in range(23):
                mix.pump()
                sleep(0.006)
            assert 1 < mix.position() / mx.RATE < 1.6
            mix.command(dict(play=False))
            frozen = mix.position()
            sleep(0.01)
            assert mix.position() == frozen
            mix.command(dict(loop=None, play=True, seek=10.95))
            for _ in range(32):
                mix.pump()
                sleep(0.006)
            assert not mix.playing and mix.position() == mix.end
        finally:
            mix.close()
        print(
            "Channel detection, MIDI tempo, levels, blend, silence, looping, pause and end passed."
        )


if __name__ == "__main__":
    verify()


def verify_stems():
    import errno
    from unittest.mock import patch
    import stem_audio as stems

    with tempfile.TemporaryDirectory() as td:
        folder = Path(td)
        cache = folder / "temp"
        cache.mkdir()
        original, midi = source(folder)
        midi.unlink()
        for i, path in enumerate(stems.files(folder)):
            x = np.sin(np.arange(11 * 44100) * (0.02 + 0.003 * i)) * 0.22
            sf.write(path, np.stack((x, x * 0.75), axis=1), 44100, subtype="PCM_24")
        assert stems.complete(folder)
        path = folder / stems.MIX_FILE
        scale = stems.render(folder, path)
        assert scale < 1
        saved = folder / "saved"
        saved.mkdir()
        prior = saved / "bass.flac"
        sf.write(prior, np.zeros((11 * 44100, 2)), 44100)
        previous = prior.stat()
        stems.keep_for_editing(saved, folder, path)
        assert stems.complete(saved)
        assert prior.stat().st_ino == previous.st_ino and not sf.read(prior)[0].any()
        # A drive without hard links gets independent copies. A failed
        # copy must not leave a partial track or remove a pre-existing one.
        portable = folder / "portable"
        portable.mkdir()
        existing = portable / "piano.flac"
        existing.write_bytes(prior.read_bytes())
        with patch.object(stems.os, "link", side_effect=OSError(errno.ENOTSUP, "no links")):
            with patch.object(stems.shutil, "copyfileobj", side_effect=OSError(errno.ENOSPC, "full")):
                try:
                    stems.keep_for_editing(portable, folder, path)
                except OSError as exc:
                    assert exc.errno == errno.ENOSPC
                else:
                    raise AssertionError("Full drive was ignored")
            assert list(portable.iterdir()) == [existing]
            stems.keep_for_editing(portable, folder, path)
            assert stems.complete(portable) and existing.read_bytes() == prior.read_bytes()
            assert (portable / "vocals.flac").read_bytes() == (folder / "vocals.flac").read_bytes()
            assert not (portable / "vocals.flac").samefile(folder / "vocals.flac")
        # A partial pre-existing set with mismatched lengths stays untouched.
        conflict = folder / "conflict"
        conflict.mkdir()
        sf.write(conflict / "guitar.flac", np.zeros((500, 2)), 44100)
        try:
            stems.keep_for_editing(conflict, folder, path)
        except ValueError as exc:
            assert "guitar.flac" in str(exc)
        else:
            raise AssertionError("Incompatible stems were accepted")
        assert list(conflict.iterdir()) == [conflict / "guitar.flac"]
        files, info = mx.prepare_stems(original, midi, cache)
        assert files[1:] == stems.files(folder) and len(info["parts"]) == 6
        mix = mx.Mix(files, info)
        try:
            assert mix.rate == 44100 and info["matched"]
            for i, stem in enumerate(files[1:]):
                mix.command(dict(blend=1, faders=[int(i == k) for k in range(6)], seek=2))
                part = mx.sf.read(stem, start=88200, frames=1024)[0]
                assert np.allclose(mix.block(1024), part * info["levels"][1], atol=2e-6)
            mix.command(dict(blend=1, faders=[1] * 6, seek=0))
            for samples in sf.blocks(path, 16384):
                assert np.allclose(
                    mix.block(len(samples)) * scale / info["levels"][1], samples, atol=2e-6
                )
            mix.command(dict(blend=1, faders=[0] * 6, seek=3))
            assert not mix.block(1024).any()
            mix.command(dict(loop=1, seek=8.97, play=True))
            for _ in range(23):
                mix.pump()
                sleep(0.006)
            assert 1 < mix.position() / mix.rate < 1.6
        finally:
            mix.close()
        print("Native stems, six solos, mix, headroom and 44.1 kHz looping passed.")


if __name__ == "__main__":
    verify_stems()
