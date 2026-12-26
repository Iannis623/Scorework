"""Windows x64 desktop integration checks. Run with Install.cmd --test."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / "Scorework"))
sys.path.insert(0, str(SOURCE / "tests"))
import platform_support as host
import gpu_audio
import model_store
import requirements_check
import setup_cli
import worker_setup
from run_all import ASSET_TESTS


def install(root, args):
    with worker_setup.lock(root):
        setup_cli.deploy(root)
        model_store.install(root, "playback", offline=args.offline, cache=args.cache, log=print)
    assert (root / "Scorework.cmd").is_file()
    assert not model_store.inspect_pack(root, "playback", hashes=True)["issues"]
    report = requirements_check.report(root, detailed=True)
    assert not requirements_check.failures(report), report
    print("Windows desktop and playback bank verified.", flush=True)


def check_song_runtime():
    """Run the pinned Windows CLI on CI without downloading any Song weights."""
    pack = model_store.CATALOG["song"]
    source = next(s for s in pack["sources"] if "audiocpp_cli.exe" in s.get("zip", {}))
    with tempfile.TemporaryDirectory(prefix="Scorework audio ") as tmp:
        root = Path(tmp)
        archive = root / "runtime.zip"
        worker_setup.download(source["url"], archive, source["sha256"], source["bytes"])
        model_store.unpack(archive, source, pack, root / "models")
        for path in source["zip"].values():
            assert worker_setup.digest(root / "models" / path) == pack["files"][path][1], path
        cli = gpu_audio.runtime(root)
        assert cli.name == "audiocpp_cli.exe" and cli.is_file()
        help_text = gpu_audio.run([cli, "--help"], timeout=30)
        for flag in ("--list-devices", "--batch-audio-dir", "--batch-manifest-out", "--out-dir"):
            assert flag in help_text, flag
        text = gpu_audio.run([cli, "--list-devices", "--json"], timeout=30)
        report = json.JSONDecoder().raw_decode(text[text.index("{"):])[0]
        assert any(item["backend"] == "cpu" for item in report["devices"]), report
        assert gpu_audio.select_device(text, "cpu") is None
        print("Windows Song runtime, lyric batch options and device detection passed.", flush=True)


def worker_checks(root):
    """Check that cancelling a worker also stops a native child."""
    import _winapi

    script = """
import socket, subprocess, sys, time
import windows_worker
windows_worker.offline_worker()
for family in (socket.AF_INET, socket.AF_INET6):
    try:
        socket.socket(family)
    except PermissionError:
        continue
    raise AssertionError("Offline socket guard failed")
child = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(20)"])
print(child.pid, flush=True)
time.sleep(20)
"""
    proc = subprocess.Popen(
        [sys.executable, "-B", "-c", script], cwd=root / "app", stdout=subprocess.PIPE
    )
    handle = None
    try:
        pid = int(proc.stdout.readline())
        handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
        assert _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT
        proc.kill()
        proc.wait(timeout=10)
        assert _winapi.WaitForSingleObject(handle, 5000) == _winapi.WAIT_OBJECT_0
    finally:
        if handle:
            _winapi.CloseHandle(handle)
        proc.kill()
        proc.wait(timeout=10)
        proc.stdout.close()
    print("Offline guard and process cancellation passed.", flush=True)


def desktop(root, folder):
    """Transcribe a real WAV from a path with spaces. Use the installed GUI and worker."""
    from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox
    from PyQt6.QtCore import QTimer
    from PyQt6.QtTest import QTest

    folder.mkdir()
    demo = runpy.run_path(str(SOURCE / "examples/demo.py"))
    audio = folder / "Étude 1.wav"
    demo["melody_wav"](audio)
    fingerprint = hashlib.sha256(audio.read_bytes()).digest()
    app = QApplication([])
    ui = runpy.run_path(str(root / "app/scorework"))
    app.setStyle("Fusion")
    app.setStyleSheet(ui["STYLE"])
    w = ui["Studio"]()
    w.out = folder / "Test results"
    dialogs = []

    def reject_modal():
        dialog = app.activeModalWidget()
        if isinstance(dialog, QDialog):
            dialogs.append(dialog.text() if isinstance(dialog, QMessageBox) else dialog.windowTitle())
            dialog.reject()

    def wait(ready, limit):
        end = time.monotonic() + limit
        while time.monotonic() < end and not dialogs:
            QTest.qWait(100)
            if ready():
                return
        raise AssertionError((w.status.text(), w.errors, w.log, dialogs))

    timer = QTimer()
    timer.timeout.connect(reject_modal)
    timer.start(200)
    try:
        w.show()
        QTest.qWait(250)
        assert w.mode == "Instrument" and w.modelsButton.isVisible()
        manager = ui["setup_dialog"].ModelDialog(w, root)
        manager.show()
        assert manager.rows["computer"].text(1) == "Ready"
        manager.list.setCurrentItem(manager.rows["playback"])
        assert manager.verify_action
        manager.action.click()
        wait(lambda: not manager.proc, 30)
        log = manager.log.toPlainText()
        assert "Verified " + model_store.CATALOG["playback"]["title"] in log, log
        playback = json.loads(manager.raw)["playback"]
        assert playback["state"] == "ready" and not playback["issues"], playback
        manager.reject()
        w.addFiles([str(audio)])
        w.fields["bpm"][1].setValue(120)
        assert w.start.isEnabled()
        w.start.click()
        if w.job:
            w.job.finished.connect(lambda code, status: print(
                f"Transcription worker exit {code} ({status.name})", flush=True
            ))
        wait(lambda: not w.job and w.sheet.canvas and w.player.length, 200)
        assert not w.errors and not dialogs and len(w.sheet.canvas.model.notes) > 10
        for name in (
            "Performance.mid", "Score.mid", "Performance.flac", "Score.flac",
            "Instrument.musicxml", "Instrument.pdf", "Session.json",
        ):
            assert (w.result / name).stat().st_size > 0, name
        assert not json.loads((w.result / "Session.json").read_text(encoding="utf-8"))["warnings"]
        assert hashlib.sha256(audio.read_bytes()).digest() == fingerprint
        w.changeDoc(forcePDF=True)
        wait(lambda: w.viewer.currentIndex() == 0 and w.paper.pixmap() and
             not w.paper.pixmap().isNull(), 15)
        print("Desktop transcription, playback files, notation and PDF preview passed.", flush=True)
    finally:
        if w.job:
            w.stopJob()
        w.close()
        QTest.qWait(100)
        timer.stop()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--offline", action="store_true")
    cli.add_argument("--cache", type=Path)
    args = cli.parse_args()
    root = host.app_dir()
    if not (host.WINDOWS and root.parent.name.startswith("qa-")
            and Path(sys.executable) == host.interpreter(root)
            and os.environ.get("QT_QPA_PLATFORM") == "offscreen"):
        cli.error("Use Install.cmd --test to create a dedicated test profile.")
    host.configure(root)
    os.environ["PYTHONFAULTHANDLER"] = "1"
    install(root, args)
    worker_checks(root)
    if os.environ.get("GITHUB_ACTIONS") == "true" and not args.offline:
        check_song_runtime()
    with tempfile.TemporaryDirectory() as tmp:
        desktop(root, Path(tmp) / "Audio demo")
    # The Linux setup and source guard tests use Linux paths, symlinks, Git
    # and dpkg. The Windows install and first-use checks above cover setup.
    skip = {"test_setup", "test_setup_ui", "test_source_guard"}
    skip.update(set(ASSET_TESTS) - {"test_mixer", "test_sheet_ui"})
    tests = [p for p in sorted((SOURCE / "tests").glob("test_*.py")) if p.stem not in skip]
    for path in tests:
        print("Running", path.name, flush=True)
        subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", path],
            check=True, timeout=300, stdin=subprocess.DEVNULL,
        )
    print(f"Passed Windows setup, worker, desktop and {len(tests)} test files.")


if __name__ == "__main__":
    main()
