"""End-to-end interactions on a temporary silent session. Run with Linux system Python, Qt, FFmpeg and the installed Scorework worker."""

import os, tempfile, sys, runpy, traceback, json
from pathlib import Path
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy")
from PyQt6.QtWidgets import QApplication, QComboBox
from PyQt6.QtTest import QTest
from PyQt6.QtCore import QTimer, Qt, QPoint

work = tempfile.TemporaryDirectory()
os.environ["XDG_CONFIG_HOME"] = str(Path(work.name) / "settings")
root_dir = Path(__file__).resolve().parents[1]
package = root_dir / ("app" if (root_dir / "app").exists() else "Scorework")
ui = runpy.run_path(str(package / "scorework"))
sm = ui["sheet_editor"].sm
app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(ui["STYLE"])
w = ui["Studio"]()
e = w.sheet
w.resize(1214, 850)
w.show()
w.activateWindow()
root = Path(work.name) / "project"
root.mkdir()
import subprocess

audio = root / "silence.wav"
subprocess.run(
    [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=44100:cl=stereo",
        "-t",
        "51",
        str(audio),
    ],
    check=True,
)
(root / "Session.json").write_text(
    json.dumps(
        dict(
            options=dict(source=str(audio), mode="Song", output=str(root)),
            summary=dict(notes=4, bpm=120),
        )
    )
)
(root / "Lead sheet.abc").write_text(
    'X:1\nT:Editing test\nM:4/4\nQ:1/4=120\nL:1/16\nV: Vocal clef=treble name="Voice"\nV: Ins clef=treble name="Lead"\nK:C\n'
    "V: Vocal\nZ16|C4D4E4F4|Z6|z2[K:F#m]z12z2|\nw: Hear the new score\n"
    "V: Ins\nZ23|z2[K:F#m]z12z2|\n"
)
sys.path.insert(0, str(package))
# Render the PDF view using the same offline notation engine as the app.
subprocess.run(
    [
        str(ui["PY"]),
        "-c",
        "import sys; sys.path.insert(0,sys.argv[1]); import engine,sheet_export,sheet_read; from pathlib import Path; s=Path(sys.argv[2]); data=sheet_read.read(s/'Lead sheet.abc',s); sheet_export.musicxml(data,s/'fixture.xml'); engine.pdf(s/'fixture.xml',s/'Lead sheet.pdf')",
        str(package),
        str(root),
    ],
    check=True,
)
w.restore(root)
L, R = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton
ctrl = Qt.KeyboardModifier.ControlModifier
key = Qt.Key


def wait(check, ms=15000):
    for i in range(ms // 50):
        QTest.qWait(50)
        if check():
            return
    raise AssertionError(
        (w.status.text(), e.status.text(), w.viewer.currentIndex(), e.hint.text())
    )


def log(*vals):
    print(*vals, flush=True)


def shot(name):
    QTest.qWait(120)
    assert not w.grab().isNull()


def pos(c, x, y):
    return QPoint(round(x * c.scale), round(y * c.scale))


def coord(c, i, staff, tick, offset):
    m = c.map.measures[i]
    return pos(c, m.point(m.columns[0][0] + tick), m.lines[staff] + 40 - offset * 5)


def head(c, uid):
    h = c.map.by_id[uid][0]
    return pos(c, h.x, h.y)


def drag(c, a, b):
    QTest.mouseMove(c, a)
    QTest.mousePress(c, L, pos=a)
    QTest.mouseMove(c, (a + b) / 2)
    QTest.mouseMove(c, b)
    QTest.qWait(30)
    QTest.mouseRelease(c, L, pos=b)


def find(menu, name):
    return next(a for a in menu.actions() if a.text() == name)


def choose(c, name, sub=None):
    m = c.context
    a = find(m, name)
    if sub:
        a = find(a.menu(), sub)
    a.trigger()
    if c.context is m:
        m.close()
    QTest.qWait(120)


def run():
    wait(lambda: e.canvas and w.player.length)
    QTest.qWait(190)
    c = e.canvas
    d = c.model
    log(
        "loaded",
        w.player.length,
        len(d.notes),
        w.size(),
        c.size(),
        w.viewer.currentIndex(),
        w.status.text(),
    )
    shot("sheet-open")
    w.resize(900, 660)
    QTest.qWait(250)
    shot("sheet-small")
    log("small", w.size(), w.minimumSizeHint(), c.size())
    assert e.export.geometry().right() <= e.width()
    c.setFocus()
    control = Qt.KeyboardModifier.ControlModifier
    QTest.keyClick(c, Qt.Key.Key_Right, control)
    assert len(d.selection) == 1 and "Bar" in c.accessibleDescription()
    QTest.keyClick(c, Qt.Key.Key_Right, control | Qt.KeyboardModifier.ShiftModifier)
    assert len(d.selection) == 2
    QTest.keyClick(c, Qt.Key.Key_Return)
    assert c.context and any(a.text() == "Connect with a slur" for a in c.context.actions())
    c.context.close()
    QTest.keyClick(c, Qt.Key.Key_Escape)
    count = len(d.notes)

    def add_by_keyboard():
        dialog = app.activeModalWidget()
        fields = {v.accessibleName():v for v in dialog.findChildren(QComboBox)}
        fields["Pitch"].setCurrentText("F5")
        dialog.accept()

    QTimer.singleShot(60, add_by_keyboard)
    QTest.keyClick(c, Qt.Key.Key_Insert)
    assert len(d.notes) == count + 1 and sm.note_name(d.events()[0]) == "F5"
    QTest.keyClick(c, Qt.Key.Key_Z, control)
    assert len(d.notes) == count
    QTest.keyClick(c, Qt.Key.Key_Escape)
    e.area.verticalScrollBar().setValue(0)
    w.resize(1214, 850)
    QTest.qWait(250)
    # Right-click at beat 2 and beat 3 on an empty treble staff.
    before = len(d.notes)
    QTest.mouseClick(c, R, pos=coord(c, 0, 0, 960, 2))
    first = next(iter(d.selection))
    log("add", d.notes[first], e.status.text())
    assert d.notes[first]["at"] == 960 and d.notes[first]["step"] == 39
    assert len(d.notes) == before + 1 and e.path.exists()
    assert w.stats.text().startswith(f"{before + 1} notes")
    assert json.loads(e.path.read_text())["notes"][0]["id"] == first
    QTest.mouseClick(c, R, pos=coord(c, 0, 0, 1920, 2))
    second = next(iter(d.selection))
    assert first != second
    QTest.mouseClick(c, L, pos=head(c, first))
    assert d.selection == {first}
    QTest.mouseMove(c, head(c, second))
    log("hover", c.hovered, e.hint.text())
    assert c.hovered == second and "G4" in e.hint.text()
    QTest.keyClick(c, key.Key_Delete)
    assert first in d.notes and second not in d.notes
    QTest.keyClick(c, key.Key_Z, ctrl)
    assert second in d.notes
    QTest.keyClick(c, key.Key_Y, ctrl)
    assert second not in d.notes
    e.undo.click()
    assert second in d.notes
    # A single staff step is smaller than the desktop's drag threshold.
    # Grabbing the edge of a note should keep the cursor offset all the way.
    edge = head(c, first) + QPoint(2, 3)
    drag(c, edge, edge + QPoint(0, -5))
    assert d.notes[first]["at"] == 960 and d.notes[first]["step"] == 40
    e.undo.click()
    assert d.notes[first]["step"] == 39
    drag(c, head(c, first), coord(c, 0, 0, 1430, 5))
    log("dragged", d.notes[first])
    assert d.notes[first]["at"] == 1440 and d.notes[first]["step"] == 42
    QTest.mouseClick(c, R, pos=head(c, first))
    assert c.context
    log("type menu", [x.text() for x in c.context.actions()])
    choose(c, "Note type", "Eighth")
    assert d.notes[first]["dur"] == 480
    QTest.mouseClick(c, R, pos=head(c, first))

    def caption():
        dialog = app.activeModalWidget()
        dialog.setTextValue("Fly")
        dialog.accept()

    QTimer.singleShot(100, caption)
    choose(c, "Edit lyric…")
    assert d.notes[first]["lyric"] == "Fly"
    e.undo.click()
    assert "lyric" not in d.notes[first]
    # marquee, group context menu in an empty spot
    a = head(c, first) - QPoint(16, 16)
    b = head(c, second) + QPoint(19, 15)
    drag(c, a, b)
    log("group", d.selection, c.last_rect)
    assert d.selection == {first, second}
    shot("sheet-group")
    QTest.mouseClick(c, R, pos=a + QPoint(3, 3))
    assert c.context
    choose(c, "Connect with a slur")
    assert [first, second] in d.data["slurs"]
    shot("sheet-slur")
    QTest.mouseClick(c, R, pos=head(c, second))
    choose(c, "Note type", "Eighth")
    QTest.mouseClick(c, R, pos=head(c, first))
    choose(c, "Beam short notes")
    assert [first, second] in d.data["beams"]
    shot("sheet-beam")
    drag(c, head(c, first), coord(c, 0, 0, 900, 2))
    assert d.notes[first]["at"] == 960 and d.notes[second]["at"] == 1440
    QTest.mouseClick(c, L, pos=coord(c, 1, 1, 960, 3))
    wait(lambda: w.player.pos > 0)
    target = sm.seconds(e.base, 4800)
    log("seek", target, w.player.pos, c.section)
    assert abs(w.player.pos - target) < 0.02 and c.section.index == 1
    rows = d.snapshot()
    w.filesBtn.click()
    assert w.viewer.currentIndex() == 1
    assert w.filesBtn.isChecked() and not w.sheetNav.isChecked()
    w.sheetNav.click()
    assert w.sheetNav.isChecked() and not w.filesBtn.isChecked()
    assert w.viewer.currentWidget() == e and c.model.history
    w.sheetBtn.click()
    QTest.qWait(500)
    assert w.viewer.currentIndex() == 0 and w.paper.pixmap() is not None
    w.sheetBtn.click()
    QTest.qWait(100)
    assert w.viewer.currentWidget() == e and c.model.history
    e.bar.setValue(17)
    QTest.qWait(90)
    shot("sheet-lyrics")
    log("bar", e.bar.value(), w.player.pos)
    e.plus.click()
    QTest.qWait(150)
    log("zoom", c.scale, c.size())
    e.fit.click()
    w.player.toggle()
    QTest.qWait(200)
    assert w.player.run
    QTest.mouseClick(c, L, pos=coord(c, 17, 1, 960, 4))
    QTest.qWait(300)
    assert w.player.run
    w.player.pause()
    log("seek active", w.player.pos)
    # A model can disappear between editing the sheet and listening to it.
    # Cancel in all three entry points before any rendering or downloads.
    missing = ui["model_store"].inventory(ui["APP"])
    missing["playback"]["state"] = "missing"
    requested = []
    def cancel_setup():
        window = app.activeModalWidget()
        if window:
            requested.append(getattr(window, "request", None))
            window.reject()
    before_setup = d.snapshot()
    with patch.object(ui["model_store"], "inventory", return_value=missing), \
            patch.object(ui["setup_dialog"].ModelDialog, "run") as download:
        for action in (e.listen.click, e.export.click, lambda:w.openMixer(focus_sheet=True)):
            QTimer.singleShot(60, cancel_setup)
            action()
        assert not download.called
    assert requested == [(name, ("playback",)) for name in
                         ("Preview sheet", "Export sheet", "Play the score in the mixer")], requested
    assert not e.work and d.snapshot() == before_setup and not w.player.run
    e.listen.click()
    wait(lambda: w.player.run and e.last_preview)
    QTest.qWait(450)
    assert w.player.run
    log("audition", w.player.track.currentText(), w.player.pos)
    w.player.pause()
    errors = []

    def mixer_test():
        try:
            m = QApplication.activeModalWidget()
            assert isinstance(m, ui["MixDialog"])
            wait(lambda: m.loaded)
            assert m.mode == "sheet" and not m.playing and m.blend.value() == 100
            assert len(m.parts) == 1
            assert not m.levels.isVisible()
            m.levelsToggle.click()
            assert m.levels.isVisible() and hasattr(m, "compact_position")
            m.levelsToggle.click()
            assert not m.levels.isVisible()
            assert any(
                "Edited bar 1" in m.jump.itemText(i) for i in range(m.jump.count())
            )
            m.parts[0][3].click()
            m.toggle()
            QTest.qWait(240)
            assert m.playing
            m.toggle()
        except Exception:
            errors.append(traceback.format_exc())
        finally:
            if QApplication.activeModalWidget():
                QApplication.activeModalWidget().reject()

    QTimer.singleShot(100, mixer_test)
    w.openMixer(focus_sheet=True)
    assert not errors, errors
    log("sheet mixer ok")
    e.export.click()
    wait(lambda: e.last_export)
    log("export", [q.name for q in e.last_export.iterdir()])
    assert (e.last_export / "Score.pdf").is_file()
    assert (
        len(json.loads((e.last_export / "Events.json").read_text())["notes"])
        == before + 2
    )
    e.discard_view()
    w.restore(root)
    wait(lambda: e.canvas and w.player.length)
    assert e.canvas.model.snapshot() == rows
    assert e.last_preview and w.player.track.findData(str(e.last_preview[1])) >= 0
    log("draft reopen", len(e.canvas.model.notes))
    e.reset()
    assert len(e.canvas.model.notes) == before
    assert e.last_preview is None
    e.undo.click()
    assert len(e.canvas.model.notes) == before + 2
    assert e.last_preview
    assert e.canvas.model.snapshot() == rows
    # A second window saved into the same folder. It must keep its own copy.
    saved_path = e.path
    saved_path.write_text(saved_path.read_text() + "\n")
    e.reset()
    assert (
        e.alternate
        and e.path != saved_path
        and len(json.loads(saved_path.read_text())["notes"]) == before + 2
    )
    alt = e.path
    e.undo.click()
    assert e.path == alt and len(json.loads(alt.read_text())["notes"]) == before + 2
    # The final silent bar changes key an eighth note after its start.
    e.bar.setValue(24)
    e.new_length.setCurrentText("16th")
    QTest.qWait(100)
    c = e.canvas
    for offset, alter in [(0, 0), (480, 1)]:
        QTest.mouseClick(c, R, pos=coord(c, 23, 0, offset, 1))
        note = c.model.events()[0]
        assert note["at"] == c.model.data["bars"][23]["at"] + offset
        assert (note["step"], note["alter"]) == (38, alter)
    w.sheetError("Unable to read notation.")
    assert w.viewer.currentWidget() == w.scroll
    assert w.status.text().startswith("Showing the original PDF.")
    log("success")


try:
    run()
except:
    traceback.print_exc()
    shot("sheet-problem")
    log(w.status.text(), e.status.text(), e.hint.text())
    w.close()
    raise
w.close()
