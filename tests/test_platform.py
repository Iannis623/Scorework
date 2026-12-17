"""Verify Windows installer pins and platform boundaries even on Linux."""

import hashlib
import importlib.util
import io
import re
import runpy
import stat
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Scorework"))
import model_store
import platform_support as host
import record_windows
import windows_setup as setup
import worker_setup


def rejected(function, *args, error=ValueError):
    try:
        function(*args)
    except error:
        return
    raise AssertionError(f"Unexpectedly accepted {function.__name__} {args!r}")


def manifest():
    bootstrap = (ROOT / "Install.cmd").read_text(encoding="ascii")
    python = setup.LOCK["python"]
    assert python["url"].replace("%", "%%") in bootstrap
    assert f'SWSHA={python["sha256"]}"' in bootstrap
    assert f'--max-filesize {python["bytes"]} ' in bootstrap
    assert bootstrap.index("-hashfile") < bootstrap.index('tar.exe" -xzf')
    assert bootstrap.index(":verify\n") < bootstrap.index('tar.exe" -xzf')
    assert "--offline" in bootstrap and "--cache" in bootstrap
    items = [python]
    for group in ("worker", "tools", "song", "soul"):
        group_items = setup.LOCK[group]
        assert len({item["sha256"] for item in group_items}) == len(group_items)
        items.extend(group_items)
    for item in items:
        assert item["url"].startswith("https://")
        assert re.fullmatch("[a-f0-9]{64}", item["sha256"]) and item["bytes"] > 0
        if item["file"].endswith(".whl"):
            assert item["file"].endswith(("-win_amd64.whl", "-any.whl")), item["file"]
        if "source" in item:
            assert item["source"] in setup.SOURCE_PACKAGES
    linux, windows = model_store.catalog(False), model_store.catalog(True)
    assert windows.keys() == linux.keys()
    assert {k for k in windows if windows[k] != linux[k]} == {"reader", "speech", "song"}
    song = windows["song"]
    outputs = set()
    for entry in song["sources"]:
        assert entry["url"].startswith("https://") and entry["bytes"] > 0
        assert re.fullmatch("[a-f0-9]{64}", entry["sha256"])
        if "file" in entry:
            outputs.add(entry["file"])
            assert entry in linux["song"]["sources"]
        else:
            outputs.update((entry.get("zip") or entry["tar"]).values())
    assert outputs == set(song["files"])
    for exe in ("abc2midi.exe", "audiocpp_cli.exe"):
        assert any(p.lower().endswith("/" + exe) for p in outputs)
    # The 12 Hz speech model must import without probing a system SoX binary.
    adapt = runpy.run_path(str(ROOT / "vocal-tools/install_vocal_tools.py"))["windows_speech_module"]
    module = b"import sox\nclass Unused:\n    def load(self):\n        self.tfm = sox.Transformer()\n"
    modified = adapt(module)
    assert b"\n        import sox\n" in modified
    compile(modified, "example", "exec")
    rejected(adapt, b"unexpected tokenizer")
    assert any(p.endswith("/speech_vq.py") for p in windows["speech"]["files"])


def files(base):
    for name in (
        "../escape", "/absolute", "C:/escape", r"..\bad", "trailing./file", "nul",
        "con.txt", "folder/prn", "a:b", "name ", "LPT1/abc",
    ):
        rejected(setup._write, base, name, io.BytesIO())
        rejected(model_store.safe, base, name)
    assert not list(base.iterdir())
    archive = base / "input.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("lib.data/platlib/test.pyd", b"test")
        z.writestr("lib.data/scripts/launch.exe", b"skip")
        z.writestr("torch/lib/extra.lib", b"skip")
    setup._zip(archive, base)
    assert (base / "test.pyd").read_bytes() == b"test"
    assert not (base / "lib.data").exists() and not (base / "torch").exists()
    with zipfile.ZipFile(archive, "w") as z:
        link = zipfile.ZipInfo("link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        z.writestr(link, "../unsafe")
    rejected(setup._zip, archive, base)
    digest = hashlib.sha256(b"valid").hexdigest()
    item = dict(file="private.whl", sha256=digest, bytes=5)
    path = base / digest
    with patch.object(worker_setup, "cache_dir", return_value=base), patch.object(
        worker_setup, "download", side_effect=AssertionError("Tried to download in offline mode")
    ):
        rejected(setup._verified, item, True, error=RuntimeError)
        path.write_bytes(b"other")
        rejected(setup._verified, item, True)
        path.write_bytes(b"valid")
        assert setup._verified(item, True) == path
    with worker_setup.lock(base):
        rejected(lambda: worker_setup.lock(base).__enter__(), error=RuntimeError)


def audio():
    assert not host.playback_error(b"\x1b[2K\r\n")
    assert host.playback_error(b"\x1b[31moutput error\x1b[0m\r\n") == "output error"

    class Mic:
        def start(self):
            self.started = True

        def read(self, count):
            assert self.started and 0 < count <= 1024
            return b"\x01\x00" * count, False

    device, result = Mic(), io.BytesIO()
    record_windows.record(device, result, 44100)
    assert result.getvalue() == b"\x01\x00" * 44100
    with patch.object(device, "read", return_value=(b"", True)):
        rejected(record_windows.record, device, result, 1, error=RuntimeError)

    class StereoMic(Mic):
        PortAudioError = OSError

        def check_input_settings(self, *, samplerate, channels, dtype):
            if (samplerate, channels, dtype) != (48000, 2, "int16"):
                raise OSError

        def query_devices(self, *, kind):
            assert kind == "input"
            return dict(default_samplerate=48000, max_input_channels=2)

        def read(self, count):
            assert self.started
            self.total += count
            return b"\x00\x20\x00\x10" * count, False

    stereo = StereoMic()
    stereo.total = 0
    assert record_windows.device_format(stereo, 44100) == (48000, 2)
    if host.WINDOWS or importlib.util.find_spec("soxr"):
        import numpy as np
        result = io.BytesIO()
        record_windows.record(stereo, result, 44100, 48000, 2)
        samples = np.frombuffer(result.getvalue(), dtype="<i2")
        assert stereo.total == 48000 and len(samples) == 44100
        assert abs(float(samples[200:-200].mean()) - 6144) < 2


if __name__ == "__main__":
    manifest()
    with tempfile.TemporaryDirectory() as tmp:
        files(Path(tmp))
    audio()
    print("Windows manifests, archive safety, locks, offline cache and audio checks passed")
