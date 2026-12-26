"""Project discovery, queue changes and sheet recovery in disposable sessions."""

import json
import os
import runpy
import tempfile
import traceback
from pathlib import Path
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy")
from PyQt6.QtCore import QMimeData, QPointF, QSettings, QTimer, Qt, QUrl
from PyQt6.QtGui import QDropEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton,
    QStyleOptionViewItem,
)


ABC = """X:1
T:Echo
M:4/4
L:1/4
Q:1/4=120
V: Vocal clef=treble name="Voice"
V: Ins clef=treble name="Lead"
K:C
V: Vocal
CDEF|GABc|
w: Far a- way now! Far a- way now!
V: Ins
G4|G4|
"""


def exercise(base):
    os.environ.update(XDG_CONFIG_HOME=str(base / "settings"))
    ui = runpy.run_path(str(Path(__file__).resolve().parents[1] / "Scorework/scorework"))
    projects, editor = ui["project_files"], ui["sheet_editor"]
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(ui["STYLE"])
    # Windows stores preferences beside the runtime, outside XDG_CONFIG_HOME.
    # Keep both the recent list and the user's output directory private to this test.
    config = QSettings(str(base / "projects.ini"), QSettings.Format.IniFormat)
    with patch.object(ui["playback"], "settings", return_value=config):
        w = ui["Studio"]()
    w.out = base / "Saved music"
    w.show()
    w.activateWindow()
    failed = []

    def modal(callback):
        def act():
            dialog = app.activeModalWidget()
            try:
                # The timer can fire before Qt activates the modal on a busy
                # runner. Shortcuts need the active window to receive keys.
                dialog.activateWindow()
                assert QTest.qWaitForWindowActive(dialog, 3000), dialog.windowTitle()
                callback(dialog)
            except Exception:
                failed.append(traceback.format_exc())
                if dialog:
                    dialog.reject()
        QTimer.singleShot(60, act)

    def project(name, **options):
        folder = w.out / name
        folder.mkdir(parents=True)
        default = dict(source=str(folder / "unavailable.wav"), mode="Song")
        (folder / "Session.json").write_text(json.dumps({"options": dict(default, **options)}))
        return folder

    a = project("North")
    b = project("South")
    c = project("Songs · third")
    project(".incoming")
    wrong = project("Corrupt", bpm=[3])
    assert projects.recent("bad value") == [] and projects.recent('{"a": 1}') == []
    assert set(projects.discover(w.out)) == {a, b, c, wrong}
    assert w.addFiles([a]) and w.result == a
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(b / "Session.json"))])
    event = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier)
    w.dropEvent(event)
    assert event.isAccepted() and w.result == b and w.history[:2] == [str(b), str(a)]
    with patch.object(QMessageBox, "warning") as warn:
        assert not w.addFiles([wrong])
        assert warn.called and w.result == b and w.source.parent == b
    assert not w.addFiles([a, b]) and w.result == b
    assert not w.addFiles([a / "missing.pdf"]) and w.result == b
    assert not w.queue

    def browse(d):
        search, items = d.findChild(QLineEdit), d.findChild(QListWidget)
        search.setFocus()
        assert search.hasFocus(), app.focusWidget()
        assert items.count() == 4 and items.currentItem().text() == b.name
        QTest.keyClick(search, Qt.Key.Key_Down)
        assert items.currentItem().text() == a.name
        search.setText("saved music third")
        assert items.currentItem().text() == c.name
        QTest.keyClick(search, Qt.Key.Key_Return)

    modal(browse)
    w.openHistory()
    assert not failed and w.result == c, failed
    # Attach a sheet in memory, without invoking any transcription models.
    sheet = w.sheet
    source = c / "Lead sheet.abc"
    source.write_text(ABC)
    sheet.source, sheet.session = source, c
    w.doc = str(source.with_suffix(".pdf"))
    w.docBox.blockSignals(True)
    w.docBox.addItem("Lead sheet", w.doc)
    w.docBox.addItem("Another", str(c / "Other.pdf"))
    w.docBox.blockSignals(False)
    w.viewer.setCurrentWidget(sheet)
    score = editor.sheet_lyrics.sheet_read.abc(source)
    editor.sheet_lyrics.sheet_read.clocks(score, c, use_midi=False)
    sheet.open_score(score)
    model = sheet.canvas.model
    (c / "Lyrics.lrc").write_text("[00:00.00]Far away now!\n[00:02.00]Far away now!\n")
    w.player.pos = 2.2

    def lyrics(d):
        search, items = d.findChild(QLineEdit), d.findChild(QListWidget)
        assert items.currentRow() == 1 and items.currentItem().text().startswith("00:02.00")
        follow = next(p for p in d.findChildren(QCheckBox) if p.text() == "Follow playback")
        items.setCurrentRow(0)
        assert not follow.isChecked()
        follow.click()
        assert items.currentRow() == 1
        jump = next(p for p in d.findChildren(QPushButton) if p.text() == "Show on sheet")
        search.setText("unavailable")
        assert not jump.isEnabled()
        search.setText("away")
        assert items.currentRow() == 0 and not follow.isEnabled()
        items.grab()
        assert items.matches.targets.keys() == {0, 1}
        items.sync(2.4, True, force=True)
        assert items.sounding == 1 and items.currentRow() == 0
        QTest.keyClick(search, Qt.Key.Key_F3, Qt.KeyboardModifier.ShiftModifier)
        assert items.currentRow() == 1
        QTest.keyClick(search, Qt.Key.Key_F3)
        assert items.currentRow() == 0
        repeat = next(p for p in d.findChildren(QCheckBox) if p.text() == "Repeat line")
        clip = next(p for p in d.findChildren(QPushButton) if p.text() == "Save clip…")
        assert not clip.isVisible()
        with patch.object(ui["playback"], "save_excerpt", return_value="Saved the line") as save:
            w.player.length = 5
            repeat.click()
            assert clip.isVisible() and clip.isEnabled()
            clip.click()
            assert save.call_args.args[2:5] == (0, 2, c)
            assert any(lab.text() == "Saved the line" for lab in d.findChildren(QLabel))
            repeat.click()
            QTest.keyClick(search, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
            assert save.call_count == 2
            w.player.length = 0
        QTest.keyClick(search, Qt.Key.Key_Down)
        assert any("Match 2 of 2" in lab.text() for lab in d.findChildren(QLabel))
        jump.click()

    modal(lyrics)
    w.showLyrics()
    assert not failed and model.selection == {"5", "6", "7", "8"}, (model.selection, failed)
    assert sheet.bar.value() == 2 and not sheet.unsaved
    assert w.viewer.currentWidget() == sheet
    lines = ui["ListeningLines"]([
        (0, "One"), (0, "(Echo)"), (1, "(Answer)"), (2, ""), (4, "Hold " * 70 + "🎶 sunset"),
    ], ui["clock"])
    lines.find("", 0)
    assert lines.currentRow() == 0 and lines.next_time(0) == 2
    lines.setCurrentRow(1)
    assert lines.next_time(0) == 1
    lines.sync(2.8, True)
    assert lines.sounding is None
    lines.find("sunset", 0)
    assert lines.currentRow() == 3 and lines.next_time(4) is None
    opt = QStyleOptionViewItem()
    opt.text = lines.currentItem().text()
    opt.textElideMode = Qt.TextElideMode.ElideRight
    text = lines.matches.visible_text(opt, 330)
    assert text.startswith("0:04") and "sunset" in text
    spans = lines.matches.spans(lines.currentIndex(), True, text)
    assert spans[0][1:3] == (len(text.split("sunset")[0]) + 1, 6)
    sheet.show_lyric(0, 2)
    assert model.selection == {"1", "2", "3", "4"} and not model.history
    songs = [base / f"piece {i}.MIDI" for i in range(6)]
    for path in songs:
        path.write_bytes(b"untouched")
    assert not w.addFiles([a, songs[0]]) and w.result == c

    def stay(prompt):
        assert prompt.defaultButton().text() == "Keep editing"
        assert "read only" in prompt.informativeText()
        prompt.reject()

    backup = base / "Backup.json"
    atomic = editor.sm.atomic

    def read_only(path, data):
        if path != backup:
            raise PermissionError("read only")
        atomic(path, data)

    def save_elsewhere(prompt):
        next(btn for btn in prompt.buttons() if "Save a copy" in btn.text()).click()

    with patch.object(editor.sm, "atomic", side_effect=read_only):
        sheet.canvas.do("Change", lambda: model.lyrics({"1": "Here"}))
        assert sheet.unsaved and not sheet.retry_save.isHidden()
        assert not w.prepareUpdate() and sheet.unsaved
        for action in (lambda: w.addFiles(songs), lambda: w.restore(a),
                       lambda: w.docBox.setCurrentIndex(1), w.toggleSheet, w.close):
            modal(stay)
            action()
            assert not failed and sheet.unsaved and w.result == c and not w.queue, failed
            assert w.docBox.currentIndex() == 0 and w.doc == str(source.with_suffix(".pdf"))
            assert sheet.canvas.model is model and model.notes["1"]["lyric"] == "Here"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(backup), "")):
            modal(save_elsewhere)
            sheet.retry_save.click()
            assert not failed and not sheet.unsaved and backup.is_file(), failed
    sheet.canvas.do("Change", lambda: model.lyrics({"1": "Next"}))
    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(backup), "")):
        sheet.restore_copy()
    assert model.notes["1"]["lyric"] == "Here" and not sheet.unsaved
    sheet.undo.click()
    assert model.notes["1"]["lyric"] == "Next"
    invalid = json.loads(backup.read_bytes())
    invalid["hash"] = "different"
    backup.write_text(json.dumps(invalid))
    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(backup), "")), \
            patch.object(QMessageBox, "warning") as warn:
        sheet.restore_copy()
        assert warn.called and model.notes["1"]["lyric"] == "Next"
    with patch.object(editor.sm, "atomic", side_effect=PermissionError("read only")):
        sheet.canvas.do("Change", lambda: model.lyrics({"1": "Again"}))
        assert sheet.unsaved
    sheet.retry_save.click()
    assert not sheet.unsaved and sheet.retry_save.isHidden()
    assert json.loads(sheet.path.read_bytes())["notes"][0]["lyric"] == "Again"
    assert w.addFiles([*songs[:4], backup]) and w.source == songs[0]
    assert "Skipped 1" in w.status.text()
    assert w.addFiles(songs[4:]) and w.source == songs[0] and w.queue == songs[1:]
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
        assert not w.restore(b) and w.queue == songs[1:] and w.source == songs[0]

    def manage(queue):
        queue.items.setCurrentRow(3)
        queue.up.click()
        assert w.queue[2] == songs[4] and queue.selected() == songs[4]
        # A job can consume the first file with the queue open.
        w.queue.pop(0)
        w.countQueue()
        assert queue.selected() == songs[4] and queue.index() == 1
        QTest.keyClick(queue.items, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
        assert queue.selected() == songs[4] and queue.index() == 2
        QTest.keyClick(queue.items, Qt.Key.Key_Delete)
        assert w.queue == [songs[2], songs[3], songs[5]]
        queue.clear.click()
        assert not queue.take_out.isEnabled() and not queue.down.isEnabled()
        queue.accept()

    modal(manage)
    w.showQueue()
    assert not failed and not w.queue and w.queueBtn.isHidden(), failed
    assert all(f.read_bytes() == b"untouched" for f in songs)
    w.close()
    app.processEvents()


with tempfile.TemporaryDirectory() as work:
    exercise(Path(work))
print("Project search, file drops, guarded navigation, draft recovery and live queue passed")
