"""Exercise the actual desktop updater without launching an installer or contacting GitHub."""

import hashlib
import io
import os
from pathlib import Path
import runpy
import tempfile
import time
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PyQt6.QtCore import QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QPushButton

app = QApplication([])
ui = runpy.run_path(str(Path(__file__).resolve().parents[1] / "Scorework/scorework"))
app.setStyleSheet(ui["STYLE"])
updates = ui["update_dialog"]
releases = ui["releases"]
payload = b"stand-in installer for desktop tests"
info = releases.Release("9.9.9", "Fixed music playback <img src='forbidden'>",
                        len(payload), hashlib.sha256(payload).hexdigest())


def wait(dialog):
    until = time.monotonic() + 8
    while dialog.task is not None and time.monotonic() < until:
        QTest.qWait(15)
    assert dialog.task is None, dialog.status.text()


def show(parent, root, value):
    dialog = updates.UpdateDialog(parent, root, parent.prepareUpdate)
    dialog.show()
    with patch.object(releases, "latest", return_value=value):
        dialog.activate()
        wait(dialog)
    return dialog


with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    with patch.object(releases, "latest", side_effect=AssertionError("Unexpected startup check")) as check:
        studio = ui["Studio"]()
        studio.show()
        QTest.qWait(30)
        assert releases.VERSION in studio.versionButton.text()
        check.assert_not_called()
    with patch.object(studio, "checkUpdates") as action:
        def open_updates():
            dialog = app.activeModalWidget()
            for item in dialog.findChildren(QPushButton):
                if item.text().startswith("Check for updates"):
                    item.click()
                    return
            dialog.reject()

        QTimer.singleShot(40, open_updates)
        studio.help.click()
        action.assert_called_once()

    dialog = show(studio, root, releases.Release(releases.VERSION, "Installed"))
    assert "up to date" in dialog.status.text() and not dialog.path
    dialog.close()
    dialog = show(studio, root, releases.Release("9.9.9", "No installer"))
    assert "missing" in dialog.detail.text()
    dialog.close()
    dialog = show(studio, root, info)
    assert dialog.notes.toPlainText() == info.notes
    with patch.object(releases, "_open", return_value=io.BytesIO(b"bad")):
        dialog.action.click()
        wait(dialog)
    assert "verification" in dialog.detail.text() and not dialog.path
    with patch.object(releases, "_open", return_value=io.BytesIO(payload)):
        dialog.action.click()
        wait(dialog)
    assert dialog.path.is_file() and "Install and restart" == dialog.action.text()
    with patch.object(updates.QProcess, "startDetached", return_value=(True, 123)) as start:
        studio.queue.append(Path("waiting.wav"))
        dialog.action.click()
        start.assert_not_called()
        studio.queue.clear()
        with patch.object(studio.sheet, "unsaved", True), patch.object(studio.sheet, "save") as save:
            dialog.action.click()
            save.assert_called_once()
            start.assert_not_called()
        dialog.action.click()
        start.assert_called_once()
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.path.is_file()
        dialog.discard()

    dialog = updates.UpdateDialog(studio, root, studio.prepareUpdate)
    dialog.show()
    with patch.object(releases, "latest", side_effect=OSError("Offline test")):
        dialog.activate()
        wait(dialog)
    assert "Offline test" in dialog.detail.text() and dialog.action.isEnabled()
    with patch.object(releases, "latest", side_effect=lambda: (time.sleep(0.1), info)[1]):
        dialog.activate()
        dialog.close()
        wait(dialog)
    assert not dialog.isVisible()
    dialog = show(studio, root, info)
    with patch.object(releases, "_open", return_value=io.BytesIO(payload)):
        dialog.action.click()
        wait(dialog)
    installer = dialog.path
    dialog.reject()
    assert not installer.exists()

    setup = ui["setup_dialog"].ModelDialog(studio, root, "complete")
    setup.show()
    with patch.object(setup, "run") as run:
        def cancel_all():
            dialog = app.activeModalWidget()
            if dialog:
                dialog.reject()

        QTimer.singleShot(50, cancel_all)
        setup.activate()
        run.assert_not_called()
    setup.close()
    studio.close()
    QTest.qWait(40)

print("Manual updates, plain release notes, download consent, offline use and safe restart passed")
