"""Test device routing, transcript caching and optional models without a GPU."""

import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import numpy as np
import soundfile as sf

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base / ("app" if (base / "app").exists() else "Scorework")))
import gpu_audio as gpu
import lyric_fusion as fusion
import model_store
import requirements_check as check
import word_listen as listen


def probe(root):
    cli = gpu.runtime(root)
    cli.parent.mkdir(parents=True)
    cli.touch()
    integrated = dict(backend="vulkan", type="igpu", index=0, description="Shared")
    discrete = dict(backend="vulkan", type="gpu", index=2, description="Dedicated (driver)")
    output = "loading\n" + json.dumps(dict(devices=[integrated, discrete]))
    with patch.object(gpu, "run", return_value=output) as call:
        assert gpu.device(root, "cpu") is None and not call.called
        assert gpu.device(root) == gpu.device(root, "vulkan") == dict(index=2, name="Dedicated")
        call.return_value = json.dumps(dict(devices=[integrated]))
        assert gpu.device(root) is None
        assert gpu.device(root, "vulkan") == dict(index=0, name="Shared")
        call.return_value = "driver error"
        assert gpu.device(root) is None
        source = root / "example.wav"
        source.touch()
        errors = []
        assert gpu.separator(root, source, "vulkan", errors) is None and not errors
        pack = root / gpu.SEPARATOR
        pack.parent.mkdir(parents=True)
        pack.touch()
        assert gpu.separator(root, source, "cpu", errors) is None and not errors
        assert gpu.separator(root, source, "vulkan", errors) is None and errors
    with patch.object(gpu, "device") as detect:
        data = check.report(root)
        assert not detect.called
    opts = dict(mode="Generate", lyrics=True, double_check=True, backend="vulkan")
    assert "song" in check.recommended(opts, data)
    assert "song" not in check.recommended(dict(opts, backend="cpu"), data)
    data["gpu"] = "Dedicated"
    assert "separator" not in check.recommended(opts, data)
    opts["clean_vocals"] = True
    assert "separator" not in check.needs(opts, data)
    for workflow in ("song-lyrics", "reconstruct", "edit-words"):
        assert "separator" not in model_store.plan([workflow])
    assert "separator" in check.recommended(opts, data)
    assert "separator" not in check.recommended(dict(opts, backend="cpu"), data)
    assert "separator" not in check.recommended(dict(opts, latest_words=True), data)


def cleanup_path(root):
    """Run the packaged FFmpeg on Windows. Only simulate the GPU hardware."""
    source = root / "Café & piano.wav"
    voice = root / "original.flac"
    sf.write(source, np.sin(np.arange(32000) / 10) * 0.1, 32000)
    sf.write(voice, np.zeros(44100), 44100)
    original = voice.read_bytes()
    card = dict(index=2, name="Dedicated")
    warnings = []
    voices = []
    execute = gpu.run

    def separate(args):
        if args[0] != gpu.runtime(root):
            assert args[0] == gpu.host.media("ffmpeg")
            return execute(args)
        assert args[1:3] == ["--task", "sep"]
        assert args[args.index("--device") + 1] == 2
        mix = args[args.index("--audio") + 1]
        data, rate = sf.read(mix)
        assert data.shape == (44100, 2) and rate == 44100
        out = args[args.index("--out-dir") + 1]
        sf.write(out / "Vocals.wav", data, rate)

    def read(path, recording, app, checked, tell, errors, backend):
        assert path.is_file() and recording == source
        voices.append(path)
        return []

    def transcribe(mode, enabled):
        fusion.transcribe(voice, source, root, True, lambda *_: None, warnings,
                          mode, clean_vocals=enabled)

    with (
        patch.object(gpu, "device", return_value=card) as detect,
        patch.object(gpu, "run", side_effect=separate) as run,
        patch.object(fusion, "read", read),
    ):
        transcribe("vulkan", False)
        transcribe("cpu", True)
        assert voices == [voice, voice] and not detect.called and not run.called
        transcribe("auto", True)
        assert not warnings and run.call_count == 2
        assert voices[-1] != voice and not voices[-1].exists()
        run.side_effect = RuntimeError("decoder failed")
        transcribe("vulkan", True)
        assert voices[-1] == voice and "decoder failed" in warnings[-1]
    assert voice.read_bytes() == original


def reader(root):
    model = root / gpu.READER
    model.mkdir(parents=True)
    (model.parent / "installed.json").write_text("{}")
    voice = root / "vocals.flac"
    sf.write(voice, 0.1 * np.sin(np.arange(88200) / 10), 44100)
    card = dict(index=2, name="Dedicated")
    output = "request_id=part-0000\r\ntext_output=Two voices.\r\nelapsed=3\r\n"
    with (
        patch.object(listen, "available", return_value=True),
        patch.object(listen, "Reader") as cpu,
        patch.object(gpu, "device", side_effect=lambda app, b: None if b == "cpu" else card),
        patch.object(gpu, "run", return_value=output) as run,
    ):
        cpu.return_value.read.return_value = "One voice."
        updates = []
        cpu_rows = listen.transcribe(voice, root, updates.append, "cpu")
        assert not run.called and listen.load(voice, root, "vulkan") is None
        gpu_rows = listen.transcribe(voice, root, updates.append, "vulkan")
        assert listen.as_text(gpu_rows) == "Two voices." and gpu_rows != cpu_rows
        assert listen.check(voice, root, updates.append, "cpu") == cpu_rows
        assert listen.check(voice, root, updates.append, "vulkan") == gpu_rows
        assert run.call_count == cpu.call_count == 1
        run.side_effect = RuntimeError("driver failure")
        assert listen.transcribe(voice, root, updates.append, "auto") == cpu_rows
        assert cpu.call_count == 2 and run.call_count == 2
        listen.cache_file(voice, root, "vulkan").unlink()
        try:
            listen.transcribe(voice, root, updates.append, "vulkan")
        except ValueError as exc:
            assert "driver failure" in str(exc)
        else:
            raise AssertionError("Explicit GPU requests must surface a failure.")
        assert cpu.call_count == 2


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        probe(Path(folder))
        cleanup_path(Path(folder))
        reader(Path(folder))
    print("Device choice, optional packs, reader cache and CPU fallback passed")
