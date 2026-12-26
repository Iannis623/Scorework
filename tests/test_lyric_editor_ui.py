"""Exercise the reference text and the comparison in a real nested Qt page."""

import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import traceback
from types import SimpleNamespace
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SDL_AUDIODRIVER"] = "dummy"
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))

from PyQt6.QtCore import QMimeData, QPoint, Qt, QTimer
from PyQt6.QtGui import QContextMenuEvent, QTextCursor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QMenu, QPlainTextEdit, QPushButton, QWidget

CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
LEFT = Qt.MouseButton.LeftButton
KEY = Qt.Key


def button(page, text):
    return next(b for b in page.findChildren(QPushButton) if b.text() == text and b.isVisible())


def history_button(page, name):
    return next(b for b in page.findChildren(QPushButton)
                if b.accessibleName() == name + " review change" and b.isVisible())


def click_cell(grid, row, column):
    point = grid.visualItemRect(grid.item(row, column)).center()
    QTest.mouseClick(grid.viewport(), LEFT, pos=point)


def search(field, page):
    lyrics = ("[Verse]\n☀ 🎵 We’ll sing again.\n" + "A long way home\n" * 24
              + "WE'LL sing again!\nOne more time\nWe'll\nsing again.\n(Coda) a+b")
    field.setPlainText(lyrics)
    field.moveCursor(field.textCursor().MoveOperation.End)
    field.setFocus()
    QTest.keyClick(field, KEY.Key_F, CTRL)
    find = field.find
    assert find.hasFocus()
    QTest.keyClicks(find, "we'll sing")
    assert field.count.text() == "1 of 3" and len(field.extraSelections()) == 3
    assert field.textCursor().selectedText() == "We’ll sing"
    assert field.textCursor().blockNumber() == 1
    assert field.viewport().rect().intersects(field.cursorRect())
    QTest.keyClick(find, KEY.Key_Return)
    assert field.count.text() == "2 of 3" and field.textCursor().selectedText() == "WE'LL sing"
    QTest.keyClick(find, KEY.Key_Return, SHIFT)
    assert field.count.text() == "1 of 3"
    field.previous.click()
    assert field.count.text() == "3 of 3"
    assert field.textCursor().selectedText() == "We'll\u2029sing"
    field.next.click()
    assert field.count.text() == "1 of 3"
    QTest.keyClick(find, KEY.Key_F3, SHIFT)
    assert field.count.text() == "3 of 3"
    QTest.keyClick(find, KEY.Key_F3)
    assert field.count.text() == "1 of 3"
    find.setText("a+b")
    assert field.textCursor().selectedText() == "a+b"
    assert field.count.text() == "1 of 1" and not field.next.isVisible()
    find.setText("xyzzy")
    assert field.count.text() == "No matches" and not field.extraSelections()
    assert not field.textCursor().hasSelection()
    QTest.keyClick(find, KEY.Key_Escape)
    assert not find.text() and field.hasFocus() and page.isVisible()
    assert field.toPlainText() == lyrics and not field.document().isModified()
    find.setText("again")
    field.setFocus()
    QTest.keyClicks(field, "today")
    assert field.textCursor().blockNumber() == 1 and len(field.extraSelections()) == 2
    assert field.toPlainText() == lyrics.replace("again", "today", 1)
    QTest.keyClick(field, KEY.Key_Z, CTRL)
    assert field.toPlainText() == lyrics and len(field.extraSelections()) == 3
    find.clear()
    button(page, "Clear lyrics").click()
    assert not field.toPlainText()
    field.undo()
    assert field.toPlainText() == lyrics


def check_new_project(folder):
    """Uncertain words can be reviewed before the first performance is generated."""
    from vocal_workspace import LyricChecks, LyricLines

    text = "[00:02.00]🎵Sing again\n[00:04.00](Echo)\n[00:05.00]Home"
    words = [
        dict(start=2, end=2.6, word="Sing", confidence=.92),
        dict(start=2.6, end=3.1, word="again", confidence=.31),
        dict(start=4, end=4.4, word="Echo", confidence=.3, backing=True),
        dict(start=5, end=6, word="Home", confidence=.2, from_reference=True),
        dict(start=6, end=7, word="Noise", confidence="bogus"),
    ]
    (folder / "Words.json").write_text(json.dumps(words), encoding="utf-8")
    parent = QWidget()
    editor = QPlainTextEdit(text)
    lines = LyricLines(editor, text)
    checks = LyricChecks(parent, lines, folder, None)
    plays = []
    checks.audition.connect(lambda a, b: plays.append((a, b)))
    assert checks.count() == 2 and checks.shortcut.isEnabled()
    checks.advance()
    assert lines.entry.selectedText() == "again" and plays == [(2.6, 3.1)]
    lines.flip()
    checks.advance()
    assert editor.textCursor().selectedText() == "again" and len(plays) == 2
    lines.change_document(text.replace("again", "along"))
    checks.advance()
    assert checks.count() == 1 and not checks.shortcut.isEnabled() and len(plays) == 2
    editor.undo()
    checks.refresh()
    assert checks.count() == 2 and checks.shortcut.isEnabled()

    # Keep nearby doubts together, skip over confident words and resume
    # at the next passage even if the previous fix changed the word count.
    text = "[00:02.00]Fly so high with the wind today"
    words = [dict(start=2+i*.4, end=2.3+i*.4, word=w, confidence=.9 if i in (1, 4, 5) else .3)
             for i, w in enumerate("Fly so high with the wind today".split())]
    words[2].update(reader="qwen3", confidence=.53)
    words[5].update(confidence=.53)
    (folder / "Words.json").write_text(json.dumps(words), encoding="utf-8")
    editor = QPlainTextEdit(text)
    lines = LyricLines(editor, text)
    checks = LyricChecks(parent, lines, folder, None)
    assert checks.count() == 4 and checks.previous.isEnabled()
    checks.advance(-1)
    assert lines.entry.selectedText() == "today"
    checks.advance()
    assert lines.entry.selectedText() == "Fly"
    checks.advance()
    assert lines.entry.selectedText() == "high with"
    lines.change_document(text.replace("high with", "far above us"))
    checks.advance(-1)
    assert lines.entry.selectedText() == "Fly"
    checks.advance()
    assert checks.count() == 3 and lines.entry.selectedText() == "today"
    checks.advance()
    assert lines.entry.selectedText() == "Fly"
    lines.change_document(text.replace("02.00", "12.00"))
    checks.refresh()
    assert not checks.shortcut.isEnabled() and not checks.previous.isEnabled()

    # A generated pronunciation can need review even with confident input.
    latest = folder / "test-generated"
    latest.mkdir()
    data = {"vocal_takes": {"review_ranges": [[12, 14.5], [14, 13], ["bad", 10]]}}
    (latest / "Performance.json").write_text(json.dumps(data))
    checks = LyricChecks(parent, lines, folder, latest)
    assert checks.count() == 2 and "Check sung words" in checks.itemText(1)
    checks.audition.connect(lambda a, b: plays.append((a, b)))
    checks.advance()
    assert plays[-1] == (12, 14.5) and checks.checks_singing()
    from vocal_workspace import LineAudio

    recording, voice, singing = (folder / name for name in ("mix", "voice", "singing"))
    for path in (recording, voice, singing):
        path.touch()
    audio = LineAudio(recording, voice, singing, None, recording)
    assert audio.count() == 4 and audio.currentData() == str(recording)
    audio.automatic(check=True, sung=checks.checks_singing())
    assert audio.currentData() == str(singing)
    audio.automatic(check=True)
    assert audio.currentData() == str(voice)
    assert LineAudio(recording, None, None, None, recording).isHidden()
    manual = LineAudio(recording, voice, singing, None, recording, automatic=False)
    assert manual.count() == 3 and manual.currentData() == str(recording)
    assert manual.itemText(0) == "Original vocals" and manual.itemText(2) == "Generated vocals"
    manual.setCurrentIndex(0)
    assert manual.currentData() == str(voice)


def exercise(folder):
    os.environ.update(HOME=str(folder), USERPROFILE=str(folder), LOCALAPPDATA=str(folder / "local"),
                      APPDATA=str(folder / "roaming"), XDG_CONFIG_HOME=str(folder / "config"))
    root = Path(__file__).resolve().parents[1] / "Scorework"
    sys.path.insert(0, str(root))
    gui = runpy.run_path(str(root / "scorework"))
    from lyric_editor import DifferenceTable, LyricSplitter, ReferenceText
    from lyric_review import LyricReview, ReviewAudio
    from phrase_editor import PhraseEditor

    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(gui["STYLE"])
    check_new_project(folder)
    workspace = gui["ui"].Workspace(None, "Edit vocals")
    workspace.resize(980, 740)
    workspace.show()
    workspace.activateWindow()
    QTest.qWait(60)
    problems = []

    def run(callback, **kwargs):
        def drive():
            page = workspace.currentPage()
            try:
                assert workspace.isActiveWindow()
                callback(page, page.findChild(ReferenceText))
            except Exception:
                problems.append(traceback.format_exc())
                page.reject()

        workspace.activateWindow()
        QTimer.singleShot(60, drive)
        value = gui["word_dialog"].compare(workspace, current, **kwargs)
        assert not problems, problems
        return value

    supplied = "[Verse]\nWe hear the sea tonight\n[Chorus]\nWe hear the sea tonight\nAnd I know you"
    current = ("[00:01.00]We see the sea tonight.\n[00:03.00]We see the sea tonight.\n"
               "[00:05.00]And I know you.\n[00:08.00]Right!\n")

    def editor(page, field):
        search(field, page)
        field.setPlainText(supplied)
        QTest.qWait(440)
        grid = page.findChild(DifferenceTable)
        assert grid.rowCount() == 3
        assert [grid.horizontalHeaderItem(i).text() for i in (1, 2)] == ["Current lyrics", "Provided lyrics"]
        split = page.findChild(LyricSplitter)
        pair = page.findChild(LyricReview)
        assert pair.isVisible() and pair.current.isReadOnly() and not pair.result.isReadOnly()
        assert pair.current.toPlainText().count("see") == 2 and pair.result.toPlainText().count("hear") == 2
        assert pair.current.mapTo(pair, QPoint()).x() < pair.result.mapTo(pair, QPoint()).x()
        assert pair.result.width() > 200 and abs(pair.current.width() - pair.result.width()) <= 2
        width = pair.result.width()
        handle = pair.split.handle(1)
        center = handle.rect().center()
        QTest.mousePress(handle, LEFT, pos=center)
        QTest.mouseMove(handle, center + QPoint(56, 0), delay=24)
        QTest.mouseRelease(handle, LEFT, pos=center)
        assert pair.result.width() < width - 30 and pair.current.width() > width + 30
        narrower = pair.result.width()
        handle.setFocus()
        QTest.keyClick(handle, KEY.Key_Right)
        assert pair.result.width() < narrower
        assert pair.current.times == pair.result.times == ["00:01.00", "00:03.00", "00:05.00", "00:08.00"]
        grip = split.handle(1)
        assert grip.isVisible() and grid.isVisible()
        height = pair.current.height()
        middle = grip.rect().center()
        QTest.mousePress(grip, LEFT, pos=middle)
        QTest.mouseMove(grip, middle + QPoint(0, 76), delay=24)
        QTest.mouseRelease(grip, LEFT, pos=middle)
        QTest.qWait(40)
        assert pair.result.height() == pair.current.height() > height + 40 and grid.height() >= 110
        grip.setFocus()
        larger = pair.result.height()
        QTest.keyClick(grip, KEY.Key_Up)
        assert pair.result.height() < larger
        button(page, "Provided lyrics").click()
        assert field.isVisible() and not pair.isVisible()
        field.find.setText("sea")
        QTest.keyClick(field.find, KEY.Key_Return)
        assert field.count.text() == "2 of 2" and grid.rowCount() == 3
        field.find.setText("hear")
        click_cell(grid, 1, 1)
        assert grid.item(1, 3).text() == "Current"
        assert field.textCursor().selectedText() == "hear" and field.textCursor().blockNumber() == 3
        assert field.count.text() == "2 of 2"
        QTest.keyClick(grid, KEY.Key_F3)
        assert field.count.text() == "1 of 2" and field.textCursor().blockNumber() == 1
        field.find.clear()
        button(page, "Review").click()
        assert pair.isVisible() and pair.result.toPlainText().count("hear") == 1
        assert pair.current.active == 1 and pair.result.active == 1
        assert button(page, "Apply 1 fix").isEnabled()
        click_cell(grid, 1, 2)
        assert pair.current.toPlainText().count("see") == 2 and pair.result.toPlainText().count("hear") == 2
        assert grid.item(1, 3).text() == "Provided"
        assert button(page, "Apply 2 fixes").isEnabled()
        # A previous explicit choice on another line is never swept up.
        grid.focus_difference(0)
        QTest.keyClick(grid, KEY.Key_D, CTRL)
        assert len(grid.selected()) == 1
        button(page, "Reset choices").click()
        assert grid.item(1, 3).text() == "Auto"
        grid.focus_difference(0)
        QTest.keyClick(grid, KEY.Key_D, CTRL)
        assert [r["order"] for r in grid.selected()] == [0, 1]
        assert pair.result.toPlainText().count("hear") == 2
        QTest.keyClick(grid, KEY.Key_1)
        assert pair.result.toPlainText().count("see") == 2
        history_button(page, "Undo").click()
        assert pair.result.toPlainText().count("hear") == 2
        grid.focus_difference(0)
        grid.setFocus()
        from PyQt6.QtGui import QContextMenuEvent
        at = grid.visualItemRect(grid.item(0, 1)).center()
        app.sendEvent(grid.viewport(), QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, at, grid.viewport().mapToGlobal(at)
        ))
        QTest.qWait(26)
        pop = app.activePopupWidget()
        assert pop and pop.actions()[0].text().startswith("Select matching changes (2)")
        pop.actions()[0].trigger()
        pop.close()
        assert len(grid.selected()) == 2
        click_cell(grid, 0, 0)
        button(page, "Keep “see”").click()
        button(page, "Review next (1)").click()
        assert grid.currentRow() == 2 and button(page, "Leave blank").isEnabled()
        blank = grid.item(2, 2)
        assert blank.text() == "" and not blank.icon().isNull()
        assert "timestamp" in blank.data(Qt.ItemDataRole.AccessibleTextRole)
        assert grid.item(2, 4).text() == "Right!"
        click_cell(grid, 2, 2)
        assert grid.item(2, 3).text() == "Provided" and page.isVisible()
        assert grid.item(2, 4).text() == "" and grid.item(2, 0).text() == "00:08.00"
        assert pair.result.toPlainText().endswith("\n") and pair.current.toPlainText().endswith("Right!")
        click_cell(grid, 2, 1)
        assert grid.item(2, 4).text() == "Right!"
        button(page, "Leave blank").click()
        assert grid.item(2, 4).text() == ""
        button(page, "Apply 2 fixes").click()

    updated, count, line = run(editor)
    assert updated == current.replace("[00:03.00]We see", "[00:03.00]We hear").replace("Right!", "")
    assert (count, line) == (2, 1)
    current = updated

    def reopened(page, field):
        pair = page.findChild(LyricReview)
        assert pair.result.width() < pair.current.width()
        QTest.mouseDClick(pair.split.handle(1), LEFT)
        assert abs(pair.result.width() - pair.current.width()) <= 2
        split = page.findChild(LyricSplitter)
        assert split.sizes()[0] > sum(split.sizes()) * .46
        QTest.mouseDClick(split.handle(1), LEFT)
        assert abs(split.sizes()[0] / sum(split.sizes()) - .42) < .02
        grid = page.findChild(DifferenceTable)
        assert grid.rowCount() == 1 and grid.item(0, 3).text() == "Current"
        assert button(page, "Done").isEnabled()
        grid.selectRow(0)
        QTest.keyClick(grid, KEY.Key_Backspace)
        assert grid.item(0, 3).text() == "Auto"
        QTest.keyClick(grid, KEY.Key_1)
        assert grid.item(0, 3).text() == "Current" and field.find.text() == ""
        QTest.keyClick(grid, KEY.Key_2)
        assert grid.item(0, 3).text() == "Provided"
        button(page, "Cancel").click()

    assert run(reopened) is None

    def revisit(page, field):
        grid = page.findChild(DifferenceTable)
        assert grid.item(0, 3).text() == "Current"
        button(page, "Reset choices").click()
        assert grid.item(0, 3).text() == "Auto"
        button(page, "Apply 1 fix").click()

    assert run(revisit)[0] == updated.replace("see", "hear")

    current = "[00:01.00]Keep holding.\n[00:03.00]Watch the sun rise.\n"
    workspace.lyricReference = "Keep holding on watch the sun rise"

    def placement(page, field):
        grid = page.findChild(DifferenceTable)
        assert grid.rowCount() == 1
        grid.selectRow(0)
        assert grid.item(0, 0).text() == "—"
        assert grid.item(0, 1).text() == "" and grid.item(0, 4).text() == ""
        assert "Skip" in grid.item(0, 1).data(Qt.ItemDataRole.AccessibleTextRole)
        assert field.textCursor().selectedText() == "on"

        def place(side):
            def choose_line():
                menu = QApplication.activePopupWidget()
                try:
                    assert isinstance(menu, QMenu)
                    options = {a.data(): a for a in menu.actions() if a.data()}
                    assert "End of 00:01.00" in options["previous"].text()
                    assert "Start of 00:03.00" in options["next"].text()
                    if side:
                        menu.setActiveAction(options[side])
                        QTest.keyClick(menu, KEY.Key_Return)
                    else:
                        QTest.keyClick(menu, KEY.Key_Escape)
                except Exception:
                    problems.append(traceback.format_exc())
                    if menu:
                        menu.close()

            QTimer.singleShot(40, choose_line)
            button(page, "Place “on”…").click()

        place(None)
        assert grid.item(0, 3).text() == "Review"
        assert not history_button(page, "Undo").isEnabled()
        place("next")
        assert grid.item(0, 0).text() == "00:03.00" and grid.item(0, 3).text() == "Provided"
        button(page, "Reset choices").click()
        assert grid.item(0, 0).text() == "—"
        grid.setFocus()
        QTest.keyClick(grid, KEY.Key_Z, CTRL)
        assert grid.item(0, 0).text() == "00:03.00" and grid.item(0, 3).text() == "Provided"
        QTest.keyClick(grid, KEY.Key_Z, CTRL | SHIFT)
        assert grid.item(0, 0).text() == "—" and grid.item(0, 4).text() == ""
        history_button(page, "Undo").click()
        history_button(page, "Undo").click()
        assert not history_button(page, "Undo").isEnabled() and grid.item(0, 3).text() == "Review"
        place("previous")
        assert not history_button(page, "Redo").isEnabled()
        assert grid.item(0, 0).text() == "00:01.00"
        button(page, "Apply 1 fix").click()

    assert run(placement) == (current.replace("holding.", "holding on."), 1, 0)

    current = ("[00:01]A slow wind blows in.\n[00:04]Time for dark.\n"
               "[00:05]Long ago this dream.\n[00:08]We will be home soon.")
    workspace.lyricReference = "A slow wind blows in the night\nHow can we sing again\nWe will be home soon"

    def review(page, field):
        grid = page.findChild(DifferenceTable)
        button(page, "Review next (7)").click()
        button(page, "Keep “Time”").click()
        assert grid.currentRow() == 1 and grid.item(0, 3).text() == "Current"
        button(page, "Use “night”").click()
        assert grid.currentRow() == 2 and grid.item(1, 3).text() == "Provided"
        QTest.keyClick(grid, KEY.Key_1)
        assert grid.currentRow() == 3 and grid.item(2, 3).text() == "Current"
        QTest.keyClick(grid, KEY.Key_A, CTRL)
        assert len(grid.selected()) == 7
        button(page, "Keep current").click()
        assert all(r["choice"] == "current" for r in grid.selected())
        history_button(page, "Undo").click()
        assert [r["choice"] for r in grid.review.rows[:4]] == ["current", "provided", "current", "review"]
        history_button(page, "Redo").click()
        assert all(r["choice"] == "current" for r in grid.review.rows)
        grid.selectAll()
        button(page, "Use provided").click()
        assert all(r["choice"] == "provided" for r in grid.selected())
        button(page, "Reset choices").click()
        assert button(page, "Review next (7)").isEnabled()
        button(page, "Close").click()

    assert run(review) is None

    tail = "".join(f"[01:{i:02}.00]The last light fades.\n" for i in range(45))
    current = ("[ar:Someone]\n[00:01.20]  We see the sea tonight.\n[00:03.10]We see the sea tonight.\n"
               "[00:05.00](Right!)\n" + tail)
    workspace.lyricReference = "We hear the sea tonight\n" * 2 + "The last light fades\n" * 45

    def linked(page, field):
        pair = page.findChild(LyricReview)
        grid = page.findChild(DifferenceTable)
        left, right = pair.current, pair.result
        expected = left.toPlainText()
        assert grid.rowCount() == 2 and left.horizontalScrollBar().value() == 0
        left.verticalScrollBar().setValue(12)
        assert right.verticalScrollBar().value() == 12
        right.verticalScrollBar().setValue(26)
        assert left.verticalScrollBar().value() == 26
        for pane, term in ((left, "see"), (right, "hear")):
            pane.setFocus()
            # Start far from the hits on each side. Older Qt can move the
            # viewport without sending the scrollbar's valueChanged signal.
            pane.verticalScrollBar().setValue(26)
            QTest.keyClick(pane, KEY.Key_F, CTRL)
            assert field.find.hasFocus() and field.target is pane
            QTest.keyClicks(field.find, term)
            assert field.count.text() == "1 of 2" and pane.textCursor().blockNumber() == 1
            assert left.firstVisibleBlock().blockNumber() == right.firstVisibleBlock().blockNumber() <= 1
            QTest.keyClick(field.find, KEY.Key_F3)
            assert pane.textCursor().blockNumber() == 2
            assert left.verticalScrollBar().value() == right.verticalScrollBar().value()
            click_cell(grid, 0, 0)
            assert field.count.text() == "1 of 2"
            click_cell(grid, 1, 0)
            assert field.count.text() == "2 of 2"
            field.find.setFocus()
            QTest.keyClick(field.find, KEY.Key_Escape)
            assert pane.hasFocus() and left.toPlainText() == expected
            pane.moveCursor(QTextCursor.MoveOperation.End)
            assert left.firstVisibleBlock().blockNumber() == right.firstVisibleBlock().blockNumber() > 2
            pane.moveCursor(QTextCursor.MoveOperation.Start)
            assert left.firstVisibleBlock().blockNumber() == right.firstVisibleBlock().blockNumber() == 0

        def reword():
            right.setFocus()
            cursor = right.document().find("hear")
            assert not cursor.isNull()
            right.setTextCursor(cursor)
            QTest.keyClicks(right, "sail")

        grid.selectRow(0)
        reword()
        assert pair.draft.manual == {1: "We sail the sea tonight."}
        assert grid.item(0, 4).text() == "We sail the sea tonight."
        assert grid.item(0, 3).text() == "Edited"
        assert button(page, "Reset line").isEnabled()
        QTest.keyClick(right, KEY.Key_Z, CTRL)
        assert not pair.draft.manual and grid.item(0, 3).text() == "Auto"
        assert right.textCursor().positionInBlock() == len("We hear")
        assert history_button(page, "Redo").isEnabled()
        QTest.keyClick(right, KEY.Key_Y, CTRL)
        assert pair.draft.manual == {1: "We sail the sea tonight."}
        assert right.textCursor().positionInBlock() == len("We sail")
        # The context menu and keyboard must point at the same history even
        # after restoring a document has cleared Qt's private text undo stack.
        def menu_undo():
            menu = app.activePopupWidget()
            try:
                actions = [a for a in menu.actions() if a.text() == "Undo typing"]
                assert len(actions) == 1 and actions[0].isEnabled()
                actions[0].trigger()
            except Exception:
                problems.append(traceback.format_exc())
            finally:
                if menu:
                    menu.close()

        QTimer.singleShot(40, menu_undo)
        point = right.cursorRect().center()
        right.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point,
                                                 right.viewport().mapToGlobal(point)))
        assert not pair.draft.manual and history_button(page, "Redo").isEnabled()
        reword()
        button(page, "Reset line").click()
        assert not pair.draft.manual and "sail" not in right.toPlainText()
        history_button(page, "Undo").click()
        assert "sail" in right.toPlainText() and grid.item(0, 3).text() == "Edited"
        history_button(page, "Redo").click()
        assert not pair.draft.manual and "sail" not in right.toPlainText()
        reword()
        click_cell(grid, 0, 1)
        assert "sail" in right.toPlainText()  # A conflicting choice cannot erase a hand edit.
        grid.locate.emit()
        assert page.isVisible()
        button(page, "Provided lyrics").click()
        assert field.toPlainText() == workspace.lyricReference
        button(page, "Review").click()
        click_cell(grid, 1, 1)
        assert right.toPlainText().count("see") == 1 and "sail" in right.toPlainText()
        assert left.toPlainText() == expected
        assert left.active == right.active == 2
        right.setFocus()
        right.moveCursor(QTextCursor.MoveOperation.StartOfBlock)
        before = right.toPlainText()
        QTest.keyClick(right, KEY.Key_Backspace)
        assert right.toPlainText() == before
        QTest.keyClick(right, KEY.Key_Return)
        assert right.textCursor().blockNumber() == 3 and right.toPlainText() == before
        data = QMimeData()
        data.setText("Wrong\nnumber of lines")
        right.insertFromMimeData(data)
        assert right.toPlainText() == before
        button(page, "Apply changes").click()

    edited = run(linked)
    assert edited == (current.replace("see", "sail", 1), 1, 1)
    current = edited[0]

    def protect(page, field):
        grid = page.findChild(DifferenceTable)
        assert grid.item(0, 3).text() == "Current" and grid.item(0, 4).text() == "We sail the sea tonight."
        button(page, "Reset choices").click()
        assert grid.item(0, 3).text() == "Auto" and grid.item(0, 4).text() == "We hear the sea tonight."
        button(page, "Close").click()

    assert run(protect) is None

    def open_tool(action, check):
        complete = []

        def verify():
            dialog = QApplication.activeModalWidget()
            try:
                assert isinstance(dialog, PhraseEditor)
                check(dialog)
                complete.append(True)
            except Exception:
                problems.append(traceback.format_exc())
            finally:
                if isinstance(dialog, PhraseEditor) and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(40, verify)
        action()
        assert complete and not problems, problems
        workspace.activateWindow()
        QTest.qWait(20)

    current = ("[00:01.00]A slow wind blows in.\n[00:04.00]Time for dark.\n"
               "[00:05.00]Long ago this dream.\n[00:08.00]We will be home soon.")
    workspace.lyricReference = "A slow wind blows in the night\nHow can we sing again\nWe will be home soon"

    def audition(page, field):
        pair = page.findChild(LyricReview)
        sound = page.findChild(ReviewAudio)
        pair.rangePicked.emit(1, 2)
        app.processEvents()
        assert sound.isVisible() and sound.play.text() == "Play lines"
        assert abs(sound.span[0] - 3.66) < 0.001 and abs(sum(sound.span) - 8.29) < 0.001
        key = sound.play
        with patch.object(gui["playback"].Playback, "start"):
            sound.loop.trigger()
            assert key.text() == "Loop lines"
            key.click()
            first = sound.clip
            assert first and "test-voice.flac" in first.args
            first.position += 0.4
            first.finished.emit()
            assert sound.clip is not first and sound.clip.offset == first.offset
            sound.source.actions()[1].trigger()
            replacement = sound.clip
            assert "test-mix.flac" in replacement.args and "test-voice.flac" not in replacement.args
            sound.ended(first)
            assert sound.clip is replacement
            sound.rate.actions()[-1].trigger()
            assert sound.clip.speed == 0.7 and sound.clip.offset == first.offset
            QTest.keyClick(pair.result, KEY.Key_Space, CTRL)
            assert sound.clip is None and key.text() == "Loop lines"
            key.click()
            sound.clip.finished.emit()
            assert sound.clip is None  # an empty file cannot start an infinite loop
            key.click()
            sound.offer(pair.draft, [0, 2])
            assert sound.clip is None and not sound.isVisible()
            sound.offer(pair.draft, [0])
            key.click()
            assert key.text() == "Stop line"
            button(page, "Close").click()
        assert sound.clip is None

    assert run(audition, tracks=[("Original vocals", "test-voice.flac"), ("Original mix", "test-mix.flac")]) is None

    def phrases(page, field):
        pair = page.findChild(LyricReview)
        grid = page.findChild(DifferenceTable)
        left, right = pair.current, pair.result
        expected = left.toPlainText()
        assert grid.rowCount() == 7
        start = QTextCursor(left.document().findBlockByNumber(1))
        end = QTextCursor(left.document().findBlockByNumber(2))
        end.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        QTest.mousePress(left.viewport(), LEFT, pos=left.cursorRect(start).center())
        QTest.mouseMove(left.viewport(), left.cursorRect(end).center(), delay=26)
        QTest.mouseRelease(left.viewport(), LEFT, pos=left.cursorRect(end).center())
        assert len(grid.selected()) == 7 and left.textCursor().hasSelection()
        assert button(page, "Edit time…").isEnabled()
        button(page, "Use provided").click()
        words = pair.draft.words()
        together = words[1] + " " + words[2]

        def merge(dialog):
            assert dialog.count == 2 and dialog.text() == together
            assert dialog.start.text() == "00:04.00"
            assert dialog.first.currentData() == 1 and dialog.last.currentData() == 2
            dialog.words.setPlainText("Temporary wording")
            dialog.last.setCurrentIndex(1)
            assert dialog.count == 1 and dialog.text() == words[1]
            dialog.last.setCurrentIndex(2)
            assert dialog.text() == "Temporary wording"
            dialog.words.setPlainText(together)
            dialog.start.setText("0.4")
            assert not dialog.apply.isEnabled() and "previous" in dialog.help.text()
            dialog.start.setText("9")
            assert not dialog.apply.isEnabled() and "next" in dialog.help.text()
            dialog.start.setText("!?!")
            assert not dialog.apply.isEnabled()
            button(dialog, "Reset time").click()
            button(dialog, "−0.1 s").click()
            assert dialog.start.text() == "00:03.90"
            button(dialog, "+0.1 s").click()
            assert dialog.start.text() == "00:04.00"
            button(dialog, "Use playback time").click()
            assert dialog.start.text() == "00:04.125"
            assert dialog.apply.text() == "Merge 2 lines"
            dialog.apply.click()

        open_tool(button(page, "Merge lines…").click, merge)
        assert right.times == ["00:01.00", "00:04.125", "", "00:08.00"]
        assert left.toPlainText() == expected and left.times[1:3] == ["00:04.00", "00:05.00"]
        assert all(grid.item(i, 0).text() == "00:04.125" for i in range(7))
        assert all(grid.item(i, 4).text() == together for i in range(7))
        assert right.toPlainText().split("\n")[1:3] == [together, ""]
        grid.selectRow(6)
        assert left.active == 2 and right.active == 1
        right.setFocus()
        QTest.keyClick(right, KEY.Key_Return)
        assert right.textCursor().blockNumber() == 3
        grid.selectRow(6)
        button(page, "Split phrase").click()
        assert not pair.draft.changed and right.times == left.times and pair.draft.words() == words
        grid.selectAll()
        open_tool(button(page, "Merge lines…").click, merge)
        click_cell(grid, 1, 1)
        assert grid.item(0, 4).text() != together
        click_cell(grid, 1, 2)
        assert grid.item(0, 4).text() == together
        grid.setFocus()

        def cancel(dialog):
            assert dialog.start.text() == "00:04.125"
            dialog.start.setText("4.5")
            dialog.words.setPlainText("Discard this")
            button(dialog, "Cancel").click()

        open_tool(lambda: QTest.keyClick(grid, KEY.Key_F2), cancel)
        assert right.times[1] == "00:04.125" and grid.item(0, 4).text() == together
        button(page, "Apply changes").click()

    after, count, line = run(phrases, player=SimpleNamespace(length=12, pos=4.125))
    assert (count, line) == (1, 1)
    assert len(after.splitlines()) == 3 and after.splitlines()[1].startswith("[00:04.125]")
    assert "[00:05.00]" not in after
    current = "[00:01.00]Sing along\n[00:03.00]with me\n[00:06.00]one more time."
    workspace.lyricReference = "Sing along with me one more time"

    def no_differences(page, field):
        pair = page.findChild(LyricReview)
        grid = page.findChild(DifferenceTable)
        assert pair.isVisible() and grid.rowCount() == 0 and not grid.isVisible()
        left, right = pair.current, pair.result

        def adjust(dialog):
            assert dialog.index == 1
            dialog.start.setFocus()
            QTest.keyClick(dialog.start, KEY.Key_Up)
            assert dialog.start.text() == "00:03.10"
            dialog.start.setText("3,225")
            QTest.keyClick(dialog.start, KEY.Key_Return)

        line = QTextCursor(right.document().findBlockByNumber(1))
        pos = QPoint(12, right.cursorRect(line).center().y())
        open_tool(lambda: QTest.mouseClick(right.gutter, LEFT, pos=pos), adjust)
        assert right.times[1] == "00:03.225" and left.times[1] == "00:03.00"
        assert button(page, "Apply changes").isEnabled()
        right.setFocus()
        right.moveCursor(QTextCursor.MoveOperation.Start)
        QTest.keyClick(right, KEY.Key_Down, SHIFT)
        QTest.keyClick(right, KEY.Key_End, SHIFT)
        assert button(page, "Edit time…").isEnabled()

        def move(dialog):
            assert dialog.moving == (0, 1)
            dialog.nudge(100)
            assert "0.1 s later" in dialog.help.text()
            dialog.apply.click()

        open_tool(button(page, "Edit time…").click, move)
        assert right.times[1] == "00:03.325" and left.times[1] == "00:03.00"
        history_button(page, "Undo").click()
        assert right.times[1] == "00:03.225"
        right.setFocus()
        right.moveCursor(QTextCursor.MoveOperation.Start)
        QTest.keyClick(right, KEY.Key_Down, SHIFT)
        QTest.keyClick(right, KEY.Key_End, SHIFT)

        def join(dialog):
            assert (dialog.index, dialog.end) == (0, 1)
            assert dialog.text() == "Sing along with me"
            dialog.words.setPlainText("[00:01.05]Sing along with me")
            assert not dialog.apply.isEnabled()
            dialog.words.setPlainText("Sing along\nwith me!")
            dialog.apply.click()

        open_tool(button(page, "Merge lines…").click, join)
        assert right.toPlainText() == "Sing along with me!\n\none more time."
        QTimer.singleShot(40, lambda: button(app.activeModalWidget(), "Keep phrase").click())
        button(page, "Split phrase").click()
        assert right.toPlainText() == "Sing along with me!\n\none more time."
        button(page, "Reset line").click()
        assert right.toPlainText() == "Sing along with me\n\none more time."
        button(page, "Split phrase").click()
        assert right.times[1] == "00:03.225" and right.toPlainText() == left.toPlainText()
        undo, redo = history_button(page, "Undo"), history_button(page, "Redo")
        undo.click()
        assert right.times[1] == "" and right.toPlainText() == "Sing along with me\n\none more time."
        undo.click()
        assert right.toPlainText() == "Sing along with me!\n\none more time."
        undo.click()
        assert right.times[1] == "00:03.225" and right.toPlainText() == left.toPlainText()
        undo.click()
        assert right.times == left.times and not pair.draft.changed and not undo.isEnabled()
        redo.click()
        assert right.times[1] == "00:03.225" and pair.draft.changed
        button(page, "Apply changes").click()

    assert run(no_differences) == (current.replace("00:03.00", "00:03.225"), 1, 1)

    current = "[00:01.00]We see the sea tonight.\n[00:03.00]We see the sea tonight.\n[00:05.00]Sing again."
    previous = workspace.lyricReference = "We hear the sea tonight\nWe hear the sea tonight\nSing again"

    def back_to_input(page, field):
        pair = page.findChild(LyricReview)
        grid = page.findChild(DifferenceTable)
        assert pair.isVisible() and grid.rowCount() == 2
        assert "provide new lyrics" in workspace.back.accessibleName()
        click_cell(grid, 0, 1)
        assert grid.item(0, 3).text() == "Current"
        grid.selectRow(1)

        def custom_phrase(dialog):
            dialog.start.setText("2.80")
            dialog.words.setPlainText("A hand-edited phrase")
            dialog.apply.click()

        open_tool(button(page, "Merge lines…").click, custom_phrase)
        pending = pair.draft.result()
        assert "A hand-edited phrase" in pending[0]
        field.find.setText("phrase")
        QTest.mouseClick(workspace.back, LEFT)
        QTest.qWait(50)
        assert workspace.currentPage() is page and field.isVisible() and field.hasFocus()
        assert not field.toPlainText() and not field.find.text()
        assert not grid.isVisible() and not grid.rowCount() and not pair.isVisible()
        assert button(page, "Open lyrics…").isEnabled()
        assert "Edit vocals" in workspace.back.accessibleName()
        assert not any(b.isVisible() and b.text().startswith("Apply") for b in page.findChildren(QPushButton))
        button(page, "Resume review").click()
        assert grid.item(0, 3).text() == "Current"
        assert pair.isVisible() and pair.draft.result() == pending and field.toPlainText() == previous
        field.find.setFocus()
        QTest.keyClicks(field.find, "phrase")
        QTest.keyClick(field.find, KEY.Key_Z, CTRL)
        assert field.find.text() == "" and pair.draft.result() == pending
        pair.result.setFocus()
        QTest.keyClick(pair.result, KEY.Key_Z, CTRL)
        assert not pair.draft.changed and grid.item(0, 3).text() == "Current"
        QTest.keyClick(pair.result, KEY.Key_Z, CTRL)
        assert grid.item(0, 3).text() == "Auto"
        QTest.keyClick(pair.result, KEY.Key_Y, CTRL)
        QTest.keyClick(pair.result, KEY.Key_Y, CTRL)
        assert pair.draft.result() == pending
        button(page, "Provided lyrics").click()
        assert field.isVisible()
        workspace.back.click()
        assert field.hasFocus() and field.toPlainText() == ""
        replacement = QMimeData()
        replacement.setText("We hear the sea tonight\nWe see the sea tonight\nSing again")
        field.insertFromMimeData(replacement)
        QTest.qWait(450)
        assert pair.isVisible() and grid.rowCount() == 1 and grid.item(0, 3).text() == "Auto"
        assert not any(history_button(page, name).isEnabled() for name in ("Undo", "Redo"))
        assert not pair.draft.changed and pair.result.times == pair.current.times
        assert "hand-edited" not in pair.result.toPlainText()
        button(page, "Apply 1 fix").click()

    assert run(back_to_input) == (current.replace("see", "hear", 1), 1, 0)

    def back_twice(page, field):
        pair = page.findChild(LyricReview)
        assert pair.isVisible()
        field.find.setText("tonight")
        QTest.keyClick(pair.result, KEY.Key_Escape)
        assert pair.isVisible() and not field.find.text()
        QTest.keyClick(pair.result, KEY.Key_Escape)
        assert field.isVisible() and field.hasFocus() and not field.toPlainText(), (
            field.isVisible(), app.focusWidget(), pair.isVisible(), page.isVisible(), workspace.back.accessibleName()
        )
        QTest.qWait(395)
        assert field.isVisible() and not pair.isVisible()
        workspace.back.click()

    assert run(back_twice) is None
    assert workspace.currentPage() is workspace and workspace.lyricReference == ""

    def replace_transcript(page, field):
        pair = page.findChild(LyricReview)
        grid = page.findChild(DifferenceTable)
        button(page, "Transcribe vocals").click()
        assert pair.isVisible() and grid.horizontalHeaderItem(2).text() == "Second transcript"
        workspace.back.click()
        QTest.qWait(30)
        assert field.hasFocus() and field.accessibleName() == "Provided lyrics"
        assert button(page, "Transcribe vocals").isEnabled()
        button(page, "Resume review").click()
        assert pair.isVisible() and grid.horizontalHeaderItem(2).text() == "Second transcript"
        workspace.back.click()
        exact = folder / "Matching.txt"
        exact.write_text("We see the sea tonight\nWe see the sea tonight\nSing again", encoding="utf-8")
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(exact), "")):
            button(page, "Open lyrics…").click()
        QTest.qWait(450)
        assert pair.isVisible() and not grid.rowCount() and not grid.review.second_reading
        workspace.back.click()
        assert field.hasFocus() and not field.toPlainText() and not pair.isVisible()
        button(page, "Close").click()

    voice = folder / "voice.flac"
    voice.touch()
    with (
        patch.object(gui["word_dialog"].setup_dialog, "require", return_value=True),
        patch.object(gui["word_dialog"].word_listen, "load", return_value=[{"text": previous}]) as reader,
    ):
        assert run(replace_transcript, voice=voice, interpreter=sys.executable, app=folder) is None
        reader.assert_called_once()
    assert workspace.lyricReference == ""
    workspace.close()

    # Exercise the same search controls before transcription in a normal
    # modal dialog, including an undoable import from disk.
    document = folder / "Words.txt"
    document.write_text("Sing a verse\nSing a chorus", encoding="utf-16")

    def provide():
        page = app.activeModalWidget()
        try:
            field = page.findChild(ReferenceText)
            assert field.toPlainText() == supplied
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(document), "")):
                button(page, "Open lyrics…").click()
            assert field.toPlainText() == document.read_text(encoding="utf-16")
            QTest.keyClick(field, KEY.Key_F, CTRL)
            assert field.find.hasFocus()
            QTest.keyClicks(field.find, "sing")
            assert field.count.text() == "1 of 2"
            QTest.keyClick(field.find, KEY.Key_Return)
            assert field.count.text() == "2 of 2" and field.textCursor().blockNumber() == 1
            QTest.keyClick(field.find, KEY.Key_Escape)
            QTest.keyClick(field, KEY.Key_Z, CTRL)
            assert field.toPlainText() == supplied
            data = QMimeData()
            data.setText("WEBVTT\n\n00:01.200 --> 00:02.600 align:left\n<i>Look up</i>\n")
            field.selectAll()
            field.insertFromMimeData(data)
            assert field.toPlainText() == "[00:01.20]Look up\n[00:02.60]"
            field.undo()
            assert field.toPlainText() == supplied
            button(page, "Use these lyrics").click()
        except Exception:
            problems.append(traceback.format_exc())
            if page:
                page.reject()

    QTimer.singleShot(60, provide)
    chosen = gui["word_dialog"].provide(None, supplied)
    assert not problems, problems
    assert chosen == supplied


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
    print("Lyrics search, split views, word choices, timing, merging, undo, Back and resume passed")
