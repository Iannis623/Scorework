"""Offscreen first run, setup guidance and manager behaviour without any downloads."""

import os
import runpy
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy")
from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox, QTabWidget

src = Path(__file__).resolve().parents[1] / "Scorework"
app = QApplication([])


def wait(done):
    for _ in range(600):
        QTest.qWait(20)
        if done():
            return
    raise AssertionError("Setup window timed out")


def check(home):
    os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home / "config"))
    ui = runpy.run_path(str(src / "scorework"))
    app.setStyleSheet(ui["STYLE"])
    app.setStyle("Fusion")
    studio = ui["Studio"]()
    studio.show()
    QTest.qWait(90)
    assert "Setup needed" in studio.status.text()
    assert "All models installed" not in studio.status.text()
    assert studio.mode == "Instrument"
    loaded = {}

    def credits():
        window = app.activeModalWidget()
        try:
            pages = window.findChild(QTabWidget)
            for i in range(pages.count()):
                loaded[pages.tabText(i)] = pages.widget(i).toPlainText()
            pages.widget(0).anchorClicked.emit(QUrl("Scorework/rvc_core/LICENSE"))
            loaded["selected"] = pages.tabText(pages.currentIndex())
        finally:
            window.accept()

    QTimer.singleShot(60, credits)
    studio.licenses(studio)
    assert "GNU GENERAL PUBLIC LICENSE" in loaded["GNU GPL v3"]
    assert "MIT License" in loaded["RVC"] and loaded["selected"] == "RVC"
    assert "Creative Commons Attribution" in loaded["YingMusic"]
    assert "Powered by Stability AI" in loaded["Credits"]
    assert "Stability AI" in loaded
    dialog_class = ui["setup_dialog"].ModelDialog
    dialog = dialog_class(studio, ui["APP"])
    dialog.show()
    QTest.qWait(80)
    assert dialog.rows["computer"].text(1) == "Setup needed"
    assert "worker" in dialog.info.text().lower()
    assert set(dialog.rows) == {
        "computer",
        *ui["model_store"].CATALOG,
        *ui["model_store"].WORKFLOWS,
    }
    dialog.action.click()
    wait(lambda: dialog.proc is None)
    assert "Setup needed" in dialog.log.toPlainText()
    dialog.list.setCurrentItem(dialog.rows["reconstruct"])
    assert "CHiAKi" in dialog.info.text() and "Clear words" not in dialog.info.text()
    assert dialog.action.text() == "Install…"
    dialog.list.setCurrentItem(dialog.rows["piano"])
    assert "DuET" in dialog.about.text()
    assert "CC BY-NC" in dialog.terms.text()
    assert not dialog.action.isEnabled() and dialog.retire.isHidden()
    # Make the download preview accessible. Reject it before any subprocess.
    py = ui["APP"] / "env/bin/python"
    py.parent.mkdir(parents=True)
    py.write_text("#!/bin/sh\nexit 1\n")
    py.chmod(0o700)
    dialog.refresh.click()
    assert dialog.action.isEnabled()
    with patch.object(dialog, "run") as run:

        def cancel():
            message = app.activeModalWidget()
            if isinstance(message, QMessageBox):
                message.reject()

        QTimer.singleShot(40, cancel)
        dialog.action.click()
        assert not run.called and not (ui["APP"] / "models").exists()
    for k in dialog.rows:
        dialog.list.setCurrentItem(dialog.rows[k])
        assert dialog.heading.text()
    models = ui["APP"] / "models"
    models.mkdir()
    (models / "TimGM6mb.sf2").write_bytes(b"partial")
    dialog.list.setCurrentItem(dialog.rows["playback"])
    dialog.refresh.click()
    assert dialog.rows["playback"].text(1) == "Check files"
    assert dialog.action.text() == "Verify" and dialog.retire.isHidden()
    dialog.action.click()
    wait(lambda: dialog.proc is None)
    assert "Unexpected size" in dialog.log.toPlainText(), dialog.log.toPlainText()
    # Same size as the originals, but wrong contents. A quick refresh and
    # diagnostics should both retain a known failure instead of turning green.
    for name, (size, _) in ui["model_store"].CATALOG["playback"]["files"].items():
        with (models / name).open("wb") as file:
            file.truncate(size)
    dialog.refresh.click()
    assert dialog.rows["playback"].text(1) == "Installed"
    dialog.action.click()
    wait(lambda: dialog.proc is None)
    assert "Checksum mismatch" in dialog.log.toPlainText()
    dialog.refresh.click()
    assert dialog.rows["playback"].text(1) == "Check files"
    assert dialog.summary.text().startswith("0 of")
    dialog.list.setCurrentItem(dialog.rows["reconstruct"])
    assert dialog.action.text() == "Check files…"
    dialog.action.click()
    assert dialog.key() == "playback" and dialog.proc is None
    dialog.list.setCurrentItem(dialog.rows["computer"])
    dialog.action.click()
    wait(lambda: dialog.proc is None)
    assert dialog.rows["playback"].text(1) == "Check files"
    dialog.close()
    with patch.object(dialog_class, "exec", return_value=0) as opened:
        studio.modelsButton.click()
        assert opened.call_count == 1
        assert not studio.checkSetup({"mode": "Stems", "stem": "mix"})
        assert opened.call_count == 2
    with patch.object(ui["setup_check"], "failures", return_value=[]):
        requests = []
        def check_install():
            window = app.activeModalWidget()
            requests.append(window.request)
            window.reject()

        QTimer.singleShot(40, check_install)
        assert not studio.checkSetup({"mode": "Song", "lyrics": True})
        assert len(requests) == 1
        assert {"playback", "song", "lyrics", "dictionary", "stems"} <= set(requests[0][1])
        options = {"mode": "Instrument", "companion": True}

        def partial():
            window = app.activeModalWidget()
            requests.append(window.request)
            assert window.alternative.text() == "Skip optional models"
            assert not window.extras.isVisible() and "Optional" in window.terms.text()
            window.alternative.click()

        QTimer.singleShot(40, partial)
        assert studio.checkSetup(options)
        assert len(requests) == 2 and "song" in requests[1][1]
        assert not options["companion"]
        # A combined request must let the user install just the essentials.
        inventory = ui["model_store"].inventory(ui["APP"])
        for key in inventory:
            inventory[key]["state"] = "missing"
        selected = []

        def just_scores():
            window = app.activeModalWidget()
            selected.append((window.extras.isVisible(), window.terms.text()))
            window.extras.click()
            selected.append(window.terms.text())
            window.action.click()

        def finish(dialog, args):
            selected.append(args)
            for key in args[-1].split(","):
                inventory[key]["state"] = "ready"
            dialog.accept()

        options = dict(mode="Song", song_timing=True, keep_parts=True, lyrics=True, double_check=True)
        with patch.object(ui["model_store"], "inventory", return_value=inventory), \
                patch.object(dialog_class, "run", finish):
            QTimer.singleShot(60, just_scores)
            assert studio.checkSetup(options)
        assert selected[0][0] and "Optional" in selected[0][1]
        assert "Optional" not in selected[1] and selected[-1] == ["--models", "playback,song"]
        assert not any(options[name] for name in ("song_timing", "keep_parts", "lyrics", "double_check"))
        with patch.object(ui["model_store"], "inventory", return_value=inventory), \
                patch.object(dialog_class, "exec", return_value=1) as malicious_success:
            assert not studio.requestModels(studio, "Check voice", ["review"])
            assert studio.requestModels(studio, "Create score", ["song"])
            assert malicious_success.call_count == 1
    studio.close()
    app.processEvents()


with tempfile.TemporaryDirectory() as work:
    check(Path(work))
print("Fresh desktop, diagnostics, download consent and damaged pack feedback passed")
