"""Install a missing dependency through Edit vocals in an isolated home."""

import os
import json
from pathlib import Path
import runpy
import shutil
import tempfile
import traceback
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy")
from PyQt6.QtCore import QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication


def exercise(home, original):
    os.environ.update(
        HOME=str(home),
        XDG_CONFIG_HOME=str(home / "config"),
        USERPROFILE=str(home),
        LOCALAPPDATA=str(home / "local"),
    )
    src = Path(__file__).resolve().parents[1] / "Scorework"
    gui = runpy.run_path(str(src / "scorework"))
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(gui["STYLE"])
    packs = gui["model_store"]
    root = gui["APP"]
    # Model installation checks worker presence. This direct-file pack uses
    # only system Python and never runs the audio worker.
    worker = gui["PY"]
    assert worker.is_relative_to(home)
    worker.parent.mkdir(parents=True)
    worker.write_text("#!/bin/sh\nexit 1\n")
    worker.chmod(0o700)
    assert root.is_relative_to(home)
    # Present a previously installed singer whose dictionary has gone
    # missing. Only existing dependencies are linked into this temporary home.
    for key in ("pitch", "studio", "band"):
        for name in (*packs.CATALOG[key]["files"], *packs.EXTRA.get(key, ())):
            source = original / name
            assert source.is_file(), name
            dest = root / "models" / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.symlink_to(source)
    assert packs.inventory(root)["studio"]["state"] == "blocked"
    project = home / "Saved song"
    previous = project / "Generated"
    previous.mkdir(parents=True)
    audio = gui["stem_audio"]
    for f in [
        *audio.files(project),
        *audio.generated_files(previous),
        previous / audio.GENERATED_MIX,
    ]:
        f.touch()
    (previous / "Performance.json").write_text("{}")
    (previous / "Lyrics.lrc").write_text("[00:01.00]Test line\n")
    (previous / "Arrangement.json").write_text('{"phrases":[]}')
    (project / "Session.json").write_text(
        json.dumps({"options": {"mode": "Song", "source": str(home / "test.wav")}})
    )
    w = gui["Studio"]()
    w.show()
    w.restore(project)
    assert w.editCues.isVisible()
    cache = home / "Local cache"
    cache.mkdir()
    host = gui["setup_dialog"].host
    start = host.start_group
    attempts = []
    errors = []
    resumed = []

    def offline(proc, program, args):
        # Exercise the actual CLI, checksum checks, subprocess, error display,
        # retry and post-install inventory. No network, even on the first try.
        attempts.append(args[-2:])
        start(proc, program, [*args, "--offline", "--cache", str(cache)])

    def consent():
        dialog = app.activeModalWidget()
        try:
            assert dialog.request == ("Edit vocals", ("studio",))
            assert "English pronunciation" in dialog.terms.text()
            assert "Studio words" not in dialog.terms.text()
            assert dialog.done_btn.isDefault() and dialog.action.isEnabled()
            dialog.action.click()
            assert not dialog.action.isEnabled()
            assert dialog.cancel.isVisible() and not dialog.done_btn.isVisible()
            for _ in range(300):
                if not dialog.proc:
                    break
                QTest.qWait(20)
            assert not dialog.proc and dialog.isVisible()
            assert "Offline source missing" in dialog.log.toPlainText()
            assert dialog.action.isEnabled() and dialog.done_btn.isEnabled()
            assert dialog.action.text() == "Retry installation" and dialog.done_btn.isVisible()
            assert packs.inventory(root)["dictionary"]["state"] == "missing"
            for entry in packs.CATALOG["dictionary"]["sources"]:
                shutil.copyfile(original / entry["file"], cache / entry["sha256"])
            dialog.accepted.connect(lambda: QTimer.singleShot(60, editor))
            dialog.action.click()
        except Exception:
            errors.append(traceback.format_exc())
            if dialog:
                dialog.reject()

    def editor():
        dialog = app.activeModalWidget()
        try:
            assert isinstance(dialog, gui["ui"].Workspace)
            assert dialog.lines.entry.text() == "Test line"
            resumed.append(True)
        except Exception:
            errors.append(traceback.format_exc())
        finally:
            if dialog:
                dialog.reject()

    timer = QTimer(w)
    timer.setSingleShot(True)
    timer.timeout.connect(lambda: app.activeModalWidget() and app.activeModalWidget().reject())
    timer.start(15000)
    with patch.object(host, "start_group", offline):
        QTimer.singleShot(60, consent)
        w.editCues.click()
        assert not errors and resumed == [True], errors
        # A second invocation must open the editor directly.
        QTimer.singleShot(60, editor)
        w.editCues.click()
        assert not errors and resumed == [True, True], errors
    timer.stop()
    assert attempts == [["--models", "dictionary"]] * 2
    assert packs.inspect_pack(root, "dictionary", hashes=True)["state"] == "ready"
    assert set(k for k, item in packs.inventory(root).items() if item["state"] == "ready") == set(
        packs.plan(["studio"])
    )
    w.close()
    app.processEvents()


with tempfile.TemporaryDirectory() as directory:
    exercise(Path(directory), Path.home() / ".local/share/scorework/models")
print("Local model installation, offline error, retry and verified continuation passed")
