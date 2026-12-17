"""Offline smoke test with symbolic input only. Requires installed Scorework assets."""

from pathlib import Path
import tempfile
import sys
import socket

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / "app" if (root / "app").is_dir() else root.parent / "Scorework"))
import engine
import band_render as render
import stem_audio as st
import numpy as np
import soundfile as sf
import mido


def verify():
    try:
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).close()
    except PermissionError:
        pass
    else:
        raise AssertionError("Offline filter inactive")
    assets = engine.APP / "models/performance"
    score = dict(
        notes={k: [[0.25, 0.95, p, 95]] for k, p in zip(render.PATCH, [38, 38, 57, 62, 69, 62])},
        levels=dict.fromkeys(render.PATCH, 0.08),
        frames=2 * 44100,
        phrases=[dict(start=0.25, units=[["Hello", 60]], times=[0, 0.6], pitches=[62, 64])],
    )
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "Generated"
        folder.mkdir()
        gain = render.render(score, assets, folder, lambda *args: None)
        assert not st.generated(folder.parent)
        (folder / "Performance.json").write_text("{}")
        assert st.generated(folder.parent) == folder
        parts = [sf.read(p)[0] for p in st.generated_files(folder)]
        mix, sr = sf.read(folder / st.GENERATED_MIX)
        assert all(abs(part).max() > 0.001 for part in parts)
        assert (
            sr == 44100 and len(mix) == 88200 and np.allclose(mix, gain * sum(parts), atol=0.000002)
        )
        assert any(e.type == "lyrics" for e in mido.MidiFile(folder / "Arrangement.mid"))
        (folder.parent / "Generated (2)").mkdir()
        assert st.generated(folder.parent) == folder
    print("Offline singing, virtual instruments, MIDI, mix and incomplete-job checks passed.")


if __name__ == "__main__":
    verify()
