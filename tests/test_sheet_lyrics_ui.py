"""Save lyrics in the actual vocal editor and reopen both lead sheets."""

import os
from pathlib import Path
import runpy
import tempfile
import traceback
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton


ABC = """X:1
T:Echo
M:4/4
L:1/4
Q:1/4=120
V: Vocal clef=treble name="Voice"
V: Ins clef=treble name="Lead"
K:C
V: Vocal
CDEF|GABc|Z|
w: Far a- way now! Far a- way now!
V: Ins
G4|G4|G4|
"""
START = "[00:00.00]Far away now!\n[00:02.00]Far away now!\n"


def exercise(folder):
    os.environ["XDG_CONFIG_HOME"] = str(folder / "settings")
    ui = runpy.run_path(str(Path(__file__).resolve().parents[1] / "Scorework/scorework"))
    audio = ui["stem_audio"]
    reader = ui["sheet_editor"].sheet_lyrics.sheet_read
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(ui["STYLE"])
    w = ui["Studio"]()
    w.show()
    w.result = folder
    w.source = folder / "demo.wav"
    original = folder / "Lead sheet.abc"
    for label in ("Generated", "Generated (2)"):
        take = folder / label
        take.mkdir()
        (take / "Performance.json").write_text("{}")
        for f in [*audio.generated_files(take), take / audio.GENERATED_MIX]:
            f.touch()
        vocal = take / "Vocal lead sheet.abc"
        vocal.write_text(ABC)
        (take / "Lyrics.lrc").write_text(START)
    original.write_text(ABC)
    (folder / "Lyrics.lrc").write_text(START)
    path = folder / "Vocal cues.lrc"
    sheet = w.sheet

    def show(source):
        sheet.discard_view()
        sheet.source, sheet.session = source, folder
        w.doc = str(source.with_suffix(".pdf"))
        w.view.setCurrentIndex(1)
        w.viewer.setCurrentWidget(sheet)
        base = reader.abc(source)
        reader.clocks(base, folder, use_midi=False)
        sheet.open_score(base)
        QTest.qWait(20)
        return sheet.canvas.model

    def edit(text, *, cancel=False):
        errors = []

        def act():
            dialog = app.activeModalWidget()
            try:
                editor = dialog.lines.editor
                editor.setPlainText(text)
                save = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Save lyrics")
                assert "sheet" in save.toolTip()
                if cancel:
                    dialog.reject()
                else:
                    editor.setFocus()
                    QTest.keyClick(editor, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
                    assert not dialog.isVisible()
            except Exception:
                errors.append(traceback.format_exc())
                dialog.lines.editor.document().setModified(False)
                dialog.reject()

        QTimer.singleShot(100, act)
        with patch.object(w, "requestModels", return_value=None), patch.object(w, "begin") as worker:
            w.editVocals()
            assert not errors and not worker.called, errors

    model = show(vocal)
    model.selection = {"5"}
    sheet.canvas.do("Transpose", lambda: model.transpose(2))
    pitch = model.notes["5"]["step"]
    first = START.replace("02.00]Far away now!", "02.00]Far away today!")
    edit(first, cancel=True)
    assert not path.exists() and model.notes["8"]["lyric"] == "now!"
    edit(first)
    assert path.read_text() == first and "Lead sheets updated" in w.status.text()
    assert model.notes["4"]["lyric"] == "now!" and model.notes["8"]["lyric"] == "today!"
    assert model.notes["5"]["step"] == pitch
    assert len(model.history) == 2 and not sheet.unsaved
    sheet.undo.click()
    assert model.notes["8"]["lyric"] == "now!" and model.notes["5"]["step"] == pitch
    sheet.redo.click()
    assert model.notes["8"]["lyric"] == "today!"
    assert show(original).notes["8"]["lyric"] == "today!"
    sheet.canvas.do("Hand edit", lambda: sheet.canvas.model.lyrics({"1": "Here"}))
    revised = first.replace("Far", "Near")
    edit(revised)
    assert "manual" in w.status.text()
    assert sheet.canvas.model.notes["1"]["lyric"] == "Here"
    assert sheet.canvas.model.notes["5"]["lyric"] == "Near"
    model = show(vocal)
    assert model.notes["1"]["lyric"] == "Near" and model.notes["5"]["step"] == pitch
    # A separate successful mix supplies its own captions. The saved
    # transcript and earlier takes must remain available for comparison.
    rendered = folder / "Lyric edit 001.lrc"
    rendered.write_text(revised.replace("today!", "again!"))
    assert "updated" in w.syncRenderedLyrics(rendered)
    assert model.notes["8"]["lyric"] == "again!" and path.read_text() == revised
    assert not (folder / "Score edits/Vocal lead sheet").exists()
    assert show(folder / "Generated/Vocal lead sheet.abc").notes["8"]["lyric"] == "now!"
    assert original.read_text() == vocal.read_text() == ABC
    assert (take / "Lyrics.lrc").read_text() == START
    # If one draft cannot be read, save the transcript and keep that draft.
    show(vocal)
    sheet.path.write_text("invalid")
    bad = sheet.path
    show(original)
    edit(first)
    assert "could not sync" in w.status.text() and path.read_text() == first
    assert bad.read_text() == "invalid"
    # Opening an unreadable draft still offers the original sheet. The
    # first subsequent change preserves a byte-for-byte recovery copy.
    model = show(vocal)
    assert sheet.unreadable and bad.read_text() == "invalid"
    assert not list(bad.parent.glob("Unreadable draft *.json"))
    sheet.canvas.do("Change word", lambda: model.lyrics({"1": "Welcome"}))
    copies = list(bad.parent.glob("Unreadable draft *.json"))
    assert [p.read_text() for p in copies] == ["invalid"]
    model = show(vocal)
    assert model.notes["1"]["lyric"] == "Welcome" and not sheet.unreadable
    # A line without pitched notes still gets a visible target on the sheet.
    sheet.sync_lyrics(folder, vocal, first + "[00:04.80]Wait\n")
    before = len(model.history)
    sheet.show_lyric(4.8, None)
    assert sheet.canvas.lyric_cues and not model.selection
    assert "rest" in sheet.canvas.accessibleDescription()
    sheet.canvas.grab()
    QTest.keyClick(sheet.canvas, Qt.Key.Key_Escape)
    assert not sheet.canvas.lyric_cues and len(model.history) == before
    w.close()
    app.processEvents()


with tempfile.TemporaryDirectory() as work:
    exercise(Path(work))
print("Timed words sync to the open and closed lead drafts, with undo and protected edits")
