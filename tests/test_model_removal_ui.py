"""Exercise real setup subprocesses against a temporary model directory."""

import json
import os
import runpy
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy")
from PyQt6.QtCore import QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox


def exercise(home):
    os.environ.update(HOME=str(home), LOCALAPPDATA=str(home), XDG_CONFIG_HOME=str(home / "config"))
    app = QApplication([])
    src = Path(__file__).resolve().parents[1] / "Scorework"
    ui = runpy.run_path(str(src / "scorework"))
    app.setStyleSheet(ui["ui"].appearance(ui["STYLE"], True, True))
    app.setStyle("Fusion")
    root = ui["APP"]
    assert root.is_relative_to(home)
    store = ui["model_store"]
    dialog_class = ui["setup_dialog"].ModelDialog

    def install_fixture(key):
        for name, (size, _) in store.CATALOG[key]["files"].items():
            path = root / "models" / name
            path.parent.mkdir(exist_ok=True, parents=True)
            with path.open("wb") as stream:
                stream.truncate(size)
        receipt = root / f"receipts/{key}.json"
        receipt.parent.mkdir(exist_ok=True, parents=True)
        receipt.write_text(json.dumps({"pack": key, "paths": store.roots(key)}))

    def press(button, choice):
        results = []

        def respond():
            box = app.activeModalWidget()
            if not isinstance(box, QMessageBox):
                return
            results.append((box.defaultButton() == box.button(QMessageBox.StandardButton.Cancel),
                            box.text(), box.informativeText()))
            for option in box.buttons():
                if option.text().replace("&", "") == choice:
                    option.click()
                    break
            else:
                box.reject()

        QTimer.singleShot(30, respond)
        button.click()
        assert results, choice
        return results[0]

    def finish():
        assert dialog.proc and not dialog.cancel.isVisible()
        dialog.reject()  # Closing during a critical file move must never terminate the worker.
        assert not dialog.cancelled and dialog.isVisible()
        for _ in range(600):
            QTest.qWait(20)
            if dialog.proc is None:
                break
        assert dialog.proc is None, dialog.log.toPlainText()
        assert "Removed " in dialog.log.toPlainText(), dialog.log.toPlainText()

    install_fixture("playback")
    install_fixture("dictionary")
    (root / "models/duet").mkdir()
    piano = next(iter(store.CATALOG["piano"]["files"]))
    (root / "models" / piano).write_bytes(b"partial")
    dialog = dialog_class(None, root, "dictionary")
    dialog.resize(720, 470)
    dialog.show()
    QTest.qWait(60)
    assert dialog.about.geometry().right() < dialog.scroll.viewport().width()
    assert dialog.scroll.horizontalScrollBar().maximum() == 0
    dialog.on_disk.click()
    assert dialog.rows["song"].isHidden() and not dialog.rows["playback"].isHidden()
    assert dialog.rows["playback"].text(1).endswith("MiB")
    dialog.list.setCurrentItem(dialog.rows["playback"])
    assert dialog.remove.isVisible() and not dialog.retire.isVisible()
    assert "Piano scores" in press(dialog.remove, "Show first pack")[2]
    assert dialog.key() == "piano" and dialog.proc is None
    dialog.search.setText("pronunciation")
    assert dialog.key() == "dictionary"
    assert dialog.retire.isVisible() and dialog.remove.isVisible()
    cancel, name, info = press(dialog.remove, "Cancel")
    assert cancel and "English pronunciation" in name and "MiB" in info
    assert dialog.proc is None and (root / "models/performance/cmudict.dict").exists()
    # Keep an earlier copy. Remove the active one, then the saved one.
    saved = store.retire(root, "dictionary")
    install_fixture("dictionary")
    dialog.refresh.click()
    assert dialog.delete_saved.isVisible() and dialog.restore.isHidden()
    assert press(dialog.remove, "Remove model")[0]
    finish()
    assert saved.exists() and not (root / "models/performance/cmudict.dict").exists()
    assert dialog.key() == "dictionary" and dialog.remove.isHidden()
    assert dialog.restore.isVisible() and dialog.action.text() == "Install…"
    assert dialog.rows["dictionary"].text(1) == "Saved copy"
    assert press(dialog.delete_saved, "Delete saved copy")[0]
    finish()
    assert not saved.exists() and dialog.rows["dictionary"].text(1) == "Available"
    assert dialog.restore.isHidden() and dialog.delete_saved.isHidden()
    assert (root / "models/TimGM6mb.sf2").exists()
    dialog.close()
    install = dialog_class(None, root, request=("Edit vocals", ("dictionary",)))
    install.show()
    QTest.qWait(30)
    assert not any(w.isVisible() for w in (install.folder, install.remove, install.retire,
                                           install.restore, install.delete_saved, install.on_disk))
    install.close()


with tempfile.TemporaryDirectory() as temp:
    # The isolated Windows profile has no env of its own. Run setup with the
    # same bundled Python that is running this test.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Scorework"))
    import platform_support as host

    with patch.object(host, "interpreter", return_value=Path(sys.executable)):
        exercise(Path(temp))
print("Model storage filters, dependency navigation, cancel, removal and saved copies passed")
