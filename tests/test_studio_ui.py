"""Desktop navigation, lyric editing and install-on-demand without downloading models."""

import json
import os
from pathlib import Path
import runpy
import tempfile
import traceback
from unittest.mock import patch
import wave

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SDL_AUDIODRIVER"] = "dummy"
if os.name == "nt":
    # Offscreen Qt needs the installed fonts to measure real button widths.
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
from PyQt6.QtCore import QMimeData, QPoint, QTimer, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QLineEdit,
    QMessageBox,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
)


def button(window, caption):
    return next(b for b in window.findChildren(QPushButton) if b.text().startswith(caption))


def exercise(base):
    os.environ.update(
        HOME=str(base),
        USERPROFILE=str(base),
        LOCALAPPDATA=str(base / "local"),
        APPDATA=str(base / "roaming"),
        XDG_CONFIG_HOME=str(base / "config"),
    )
    source = Path(__file__).resolve().parents[1] / "Scorework"
    gui = runpy.run_path(str(source / "scorework"))
    ui = gui["ui"]
    packs = gui["model_store"]
    models = gui["setup_dialog"].ModelDialog
    audio = gui["stem_audio"]
    worker = gui["PY"]
    assert worker.is_relative_to(base)
    worker.parent.mkdir(parents=True)
    worker.write_text("#!/bin/sh\nexit 1\n")
    worker.chmod(0o700)
    song = base / "test song.wav"
    with wave.open(str(song), "wb") as track:
        track.setnchannels(1)
        track.setsampwidth(2)
        track.setframerate(8000)
        track.writeframes(bytes(80000))
    folder = base / "Test project"
    generated = folder / "Generated"
    generated.mkdir(parents=True)
    (folder / "Session.json").write_text(
        json.dumps({"options": {"mode": "Song", "source": str(song)}})
    )
    (generated / "Performance.json").write_text('{"lead_mode":"rvc_stereo"}')
    words = "[00:01.00]Sing a note\n[00:03.00]Sing a note\n"
    (generated / "Lyrics.lrc").write_text(words)
    for f in [
        *audio.files(folder),
        *audio.generated_files(generated),
        generated / audio.GENERATED_MIX,
    ]:
        f.touch()
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(gui["STYLE"])
    w = gui["Studio"]()
    w.resize(900, 660)
    w.show()
    w.activateWindow()
    QTest.qWait(70)
    assert w.openBtn.isVisible() and not w.rail.isVisible() and not w.sidebar.isVisible()
    failures = []
    observed = []

    def next_page(callback, *, nested=False):
        def run(retries=80):
            d = app.activeModalWidget()
            try:
                # The shortcut opens a workspace, then posts its nested page
                # on the event loop. On a cold start the outer window can
                # take longer to construct than the initial timer delay.
                if nested and retries and (d is None or d.currentPage() is d):
                    QTimer.singleShot(40, lambda: run(retries - 1))
                    return
                assert d is not None, (callback.__name__, app.activeWindow())
                callback(d)
            except Exception:
                failures.append(traceback.format_exc())
                if d:
                    d.reject()

        QTimer.singleShot(60, run)

    def preferences(d):
        for option in d.findChildren(QCheckBox)[:2]:
            option.setChecked(True)
        processor = next(c for c in d.findChildren(QComboBox) if c.accessibleName() == "Run models on")
        processor.setCurrentIndex(processor.findData("cpu"))
        button(d, "Apply settings").click()

    next_page(preferences)
    w.preferences()
    assert w.options()["backend"] == w.config.value("compute/backend") == "cpu"
    w.resetOptions()
    assert w.backend.currentData() == "cpu"
    assert not w.options()["clean_vocals"]

    def separator_option(d):
        return next(c for c in d.findChildren(QCheckBox) if c.text() == packs.CATALOG["separator"]["title"])

    def decline_separator(d):
        assert isinstance(d, models) and d.request[1] == ("separator",)
        assert "Clean vocals for lyrics" in d.terms.text() and "Song lead sheets" in d.terms.text()
        d.reject()

    def try_separator(d):
        clean = separator_option(d)
        assert not clean.isEnabled() and not clean.isChecked()
        processor = next(c for c in d.findChildren(QComboBox) if c.accessibleName() == "Run models on")
        processor.setCurrentIndex(processor.findData("auto"))
        assert clean.isEnabled()
        clean.click()
        next_page(decline_separator)
        button(d, "Apply settings").click()
        assert d.isVisible() and not clean.isChecked()
        button(d, "Cancel").click()

    with patch.object(models, "run") as download:
        next_page(try_separator)
        w.preferences()
        assert not download.called and not w.cleanVocals() and w.backend.currentData() == "cpu"
    # A user can disable an installed pack without giving up GPU recognition.
    with patch.dict(w.setupInfo["models"]["separator"], state="ready"):
        w.backend.setCurrentIndex(w.backend.findData("vulkan"))
        assert w.options()["clean_vocals"]

        def disable_separator(d):
            separator_option(d).click()
            button(d, "Apply settings").click()

        next_page(disable_separator)
        w.preferences()
        assert w.backend.currentData() == "vulkan" and not w.options()["clean_vocals"]
        w.backend.setCurrentIndex(w.backend.findData("cpu"))
    assert not failures, failures
    # No GPU probe on a CPU-only launch. An integrated card is eligible for
    # explicit GPU lyrics, even though Auto does not pick it.
    with patch.dict(w.setupInfo["models"]["song"], state="ready"):
        with patch.object(gui["gpu_audio"], "runtime", side_effect=AssertionError):
            w.updateCard()
        w.cardReport = json.dumps(dict(devices=[
            dict(backend="vulkan", type="igpu", index=0, description="Shared")
        ]))
        w.backend.setCurrentIndex(w.backend.findData("auto"))
        assert not w.setupInfo["gpu"]
        w.backend.setCurrentIndex(w.backend.findData("vulkan"))
        assert w.setupInfo["gpu"] == "Shared"
        w.backend.setCurrentIndex(w.backend.findData("cpu"))
        assert not w.setupInfo["gpu"]
    assert w.largeText and w.highContrast and w.width() == 900
    w.ready(song)
    w.backProject.click()
    assert w.openBtn.isVisible() and w.source is None and not w.player.isVisible()
    w.ready(song)
    w.select("Song")
    assert w.sidebar.isVisible() and not w.moreSettings.isChecked()
    assert w.song_options["lyrics"].isVisible() and not w.backend.isVisible()
    supplied = "[Verse 1]\nSing this note\n[Chorus]\nSing this word"
    lyrics = base / "Café lyrics.txt"
    lyrics.write_text(supplied, encoding="utf-8-sig")

    def provide(d):
        target = d.findChild(QPlainTextEdit)
        assert not button(d, "Use these lyrics").isEnabled()
        target.setPlainText("https://genius.com/A-song-lyrics")
        web = button(d, "Open Genius")
        assert web.isVisible() and not button(d, "Use these lyrics").isEnabled()
        with patch.object(gui["word_dialog"].QDesktopServices, "openUrl", return_value=True) as launch:
            web.click()
            assert launch.called and target.textCursor().hasSelection()
        with patch.object(gui["word_dialog"].QFileDialog, "getOpenFileName", return_value=(str(lyrics), "")):
            button(d, "Open lyrics").click()
        assert not web.isVisible() and target.toPlainText() == supplied
        button(d, "Use these lyrics").click()

    next_page(provide)
    w.provideLyrics.click()
    assert not failures and w.options()["lyric_reference"] == supplied, failures
    assert "lyrics" in gui["setup_check"].needs(w.options(), w.setupInfo)
    w.song_options["lyrics"].click()
    assert not w.provideLyrics.isVisible() and "lyric_reference" not in w.options()
    w.song_options["lyrics"].click()
    assert w.options()["lyric_reference"] == supplied
    queued = base / "second song.wav"
    queued.write_bytes(song.read_bytes())
    w.queue = [queued]
    w.batch = w.options()
    w.pendingReference = supplied
    w.job = gui["QProcess"](w)
    w.aborted = False
    w.reply = {"result": str(folder)}
    with patch.object(w, "read"), patch.object(w, "restore"), patch.object(w, "startChecked") as start:
        w.finished(0)
    next_job = start.call_args.args[0]
    assert next_job["source"] == str(queued) and next_job["lyrics"]
    assert "lyric_reference" not in next_job and "lyric_reference" not in w.batch
    assert not (w.lastReference or w.pendingReference or w.lyricReference)
    w.ready(song)
    assert "lyric_reference" not in w.options()
    w.moreSettings.click()
    assert w.backend.isVisible()
    assert w.start.isEnabled() and w.modelHint.isVisible()
    word_check = packs.CATALOG["turbo"]["title"]
    assert word_check in w.modelHint.text() and "Optional" in w.modelHint.text()
    w.song_options["double_check"].click()
    assert word_check not in w.modelHint.text()
    w.song_options["double_check"].click()
    assert word_check in w.modelHint.text()
    w.resize(800, 530)
    QTest.qWait(70)
    assert w.width() == 800 and w.height() == 530 and not w.taskHeading.isVisible()
    assert all(b.height() >= b.fontMetrics().height() + 6 for b in w.modes.values())
    w.resize(900, 660)
    w.restore(folder)
    QTest.qWait(90)
    assert w.rail.isVisible() and w.filesBtn.isChecked() and w.editCues.isVisible()
    assert not w.sheetNav.isEnabled() and not w.sidebar.isVisible()

    def volume_search(d):
        assert isinstance(d, ui.Finder)
        d.search.setText("volume")
        assert d.current()[0] == "Master volume"
        d.choose()

    next_page(volume_search)
    w.searchTools()
    assert w.focusWidget() is w.player.volume.slider
    assert w.listing.selected_path() == generated / audio.GENERATED_MIX
    assert w.openFile.text() == "Load in player"
    w.fileKind.setCurrentText("Lyrics")
    assert w.fileCount.text() == "1" and w.listing.selected_path() == generated / "Lyrics.lrc"
    assert not w.useFile.isVisible() and w.openFile.text() == "Open file"
    w.fileFilter.setText("unavailable name")
    assert not w.openFile.isEnabled()
    assert w.listing.selected_path() is None
    with patch.object(w.player, "pause") as pause:
        QTest.keyClick(w.fileFilter, Qt.Key.Key_Return)
        assert not pause.called
    w.fileKind.setCurrentText("Audio")
    w.fileFilter.setText("generated lead vocal")
    assert w.listing.selected_path() == generated / "Singing.flac"
    w.fileKind.setCurrentIndex(0)
    w.fileFilter.setText("vocals.flac")
    assert w.listing.selected_path() == folder / "vocals.flac" and w.useFile.isVisible()
    QTest.keyClick(w.fileFilter, Qt.Key.Key_Return)
    assert w.player.track.currentData() == str(folder / "vocals.flac")
    assert ui.file_details(generated / "Lyrics.lrc", True)[1] == "Lyrics"
    assert ui.file_details(folder / "Vocal lead sheet.pdf", False)[1] == "Sheet music"
    assert ui.file_details(folder / "Lyric edit 123.flac", False)[2] == "Edited mix"
    # Earlier takes can contain a same-named transcript, and edits reach four digits.
    output = base / "File browser"
    take = output / "Generated"
    take.mkdir(parents=True)
    for path in (
        output / "Lyric edit 999.flac",
        output / "Lyric edit 1000.flac",
        output / "Words.json",
        take / "Words.json",
    ):
        path.touch()
    files = ui.ProjectFiles()
    files.load(output, take, QComboBox())
    assert files.filter_files("", None) == 4
    assert files.selected_path() == output / "Lyric edit 1000.flac"
    assert files.filter_files("generated words", "Project data") == 1
    assert files.selected_path() == take / "Words.json"
    assert files.currentItem().text(0) == str(Path("Generated") / "Words.json")
    w.viewer.setCurrentWidget(w.sheet)
    w.doc = str(generated / "Arrangement.json")
    w.sheetError("This arrangement has no instrument notes to edit.")
    assert w.filesBtn.isChecked() and "PDF" not in w.status.text()
    w.again.click()
    assert w.sidebar.isVisible() and w.backProject.isVisible() and not w.rail.isVisible()
    w.backProject.click()
    assert w.filesBtn.isChecked() and w.result == folder
    with patch.object(w, "startChecked") as start:
        w.transcribeShortcut()
        assert w.sidebar.isVisible() and not start.called
        w.backProject.click()

    (generated / "Arrangement.json").write_text(
        json.dumps(
            {
                "phrases": [
                    dict(start=i, units=[["Sing", 22], ["a", 19], ["note", 45]]) for i in [1, 3]
                ]
            }
        )
    )

    def choose_edit(d):
        assert isinstance(d, ui.Finder)
        QTest.keyClicks(d.search, "lyrics")
        assert d.items.count() >= 1
        d.search.setText("edit vocals")
        assert d.current()[0] == "Edit vocals"
        next_page(cancel_models)
        QTest.keyClick(d.search, Qt.Key.Key_Return)

    def cancel_models(d):
        assert isinstance(d, models) and d.request[0] == "Edit vocals"
        assert d.action.text() == "Install and continue" and d.action.isEnabled()
        assert "Studio words" in d.terms.text() and "Voice conversion" not in d.terms.text()
        assert d.alternative.text() == "Edit text only"
        assert d.done_btn.isDefault() and d.proc is None
        observed.append("cancelled")
        d.done_btn.click()

    with patch.object(models, "run") as download:
        w.activateWindow()
        w.findTool.setFocus()
        QTest.qWait(120)
        next_page(choose_edit)
        QTest.keyClick(w.findTool, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
        QTest.qWait(90)
        assert not download.called and observed == ["cancelled"], failures
        assert not app.activeModalWidget()

    def text_only(d):
        assert d.request[0] == "Edit vocals"
        next_page(edit)
        d.alternative.click()

    def no_install(d):
        assert isinstance(d, models) and d.request[0] == "Choose pronunciation sources"
        observed.append("no install")
        d.reject()

    def edit(d):
        assert isinstance(d, ui.Workspace)
        controls = [c for c in d.findChildren(gui["playback"].VolumeControl) if c.isVisible()]
        assert len(controls) == 1
        controls[0].slider.setValue(36)
        assert w.player.volume.slider.value() == 36
        lines = d.lines
        assert lines.table.isVisible() and lines.table.rowCount() == 2
        d.activateWindow()
        lines.table.setFocus()
        QTest.qWait(70)
        lines.table.setCurrentCell(1, 2)
        QTest.keyClick(lines.table, Qt.Key.Key_Return)
        assert lines.entry.hasFocus(), app.focusWidget()
        QTest.keyClicks(lines.entry, "Sing a word")
        assert lines.editor.toPlainText() == words.replace("03.00]Sing a note", "03.00]Sing a word")
        initial = lines.editor.toPlainText()
        next_page(no_install)
        button(d, "Pronunciation").click()
        assert lines.editor.toPlainText() == initial and d.currentPage() is d
        d.activateWindow()
        lines.entry.setFocus()
        QTest.qWait(70)
        QTest.keyClick(lines.entry, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        find = next(v for v in d.findChildren(QLineEdit) if v.accessibleName() == "Find lead words")
        assert find.isVisible()
        QTest.keyClicks(find, "Sing")
        assert lines.table.currentRow() == 0
        QTest.keyClick(find, Qt.Key.Key_Return)
        assert lines.table.currentRow() == 1
        QTest.keyClick(find, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        assert lines.table.currentRow() == 0
        QTest.keyClick(find, Qt.Key.Key_Return)
        other = next(
            v for v in d.findChildren(QLineEdit) if v.accessibleName() == "Replacement words"
        )
        other.setText("Try")
        button(d, "Replace").click()
        assert lines.editor.toPlainText() == initial.replace("03.00]Sing", "03.00]Try")
        lines.editor.undo()
        assert lines.editor.toPlainText() == initial
        find.setFocus()
        QTest.keyClick(find, Qt.Key.Key_Escape)
        assert d.isVisible() and not find.isVisible()
        search = d.findChild(gui["LyricSearch"])
        repeated = (
            "[ar:Example]\n[00:01.00]Sing a note\n[00:02.00]Sing it again\n"
            "[00:03.00](Sing a note)\n[00:04.00]🎵 Sing a note, sing it again\n"
        )
        lines.change_document(repeated)
        lines.table.setFocus()
        QTest.keyClick(lines.table, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        find.setText("sing")
        QTest.qWait(20)
        assert search.count.text() == "1 of 4"
        assert len(lines.editor.extraSelections()) == 4
        assert set(search.delegate.rows) == {0, 1, 3}
        lines.table.setCurrentCell(2, 2)
        assert not search.single.isEnabled() and search.every.isEnabled()
        lines.table.setFocus()
        QTest.keyClick(lines.table, Qt.Key.Key_F3)
        assert search.count.text() == "3 of 4" and lines.table.currentRow() == 3
        assert lines.entry.selectedText() == "Sing"
        QTest.keyClick(lines.table, Qt.Key.Key_F3, Qt.KeyboardModifier.ShiftModifier)
        assert lines.table.currentRow() == 1
        # A manual row or word selection must override the last F3 result.
        rect = lines.table.visualItemRect(lines.table.item(3, 2))
        QTest.mouseClick(lines.table.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        assert search.count.text() == "3 of 4"
        lines.table.viewport().repaint()
        left, right, number = search.delegate.targets[3][1]
        assert right > left and number == 3
        point = QPoint(rect.left() + round((left + right) / 2), rect.center().y())
        QTest.mouseClick(lines.table.viewport(), Qt.MouseButton.LeftButton, pos=point)
        assert lines.entry.selectedText() == "sing" and search.count.text() == "4 of 4"
        lines.entry.setFocus()
        lines.entry.setSelection(3, 4)
        assert search.count.text() == "3 of 4"
        lines.entry.setSelection(16, 4)
        assert lines.entry.selectedText() == "sing" and search.count.text() == "4 of 4"
        QTest.keyClick(lines.entry, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        assert find.text() == "sing" and search.count.text() == "4 of 4"
        other.setText("sing slowly")
        search.single.click()
        assert lines.editor.toPlainText() == repeated.replace(", sing", ", sing slowly")
        assert search.count.text() == "1 of 4"
        search.single.click()
        assert search.count.text() == "2 of 4"
        lines.editor.undo()
        lines.editor.undo()
        assert lines.editor.toPlainText() == repeated
        lines.toggle.click()
        find.setText("note sing")
        assert len(search.matches) == 2 and len(lines.editor.extraSelections()) == 3
        assert all("[" not in hit.cursor.selectedText() for hit in lines.editor.extraSelections())
        lines.editor.setFocus()
        lines.editor.setTextCursor(lines.editor.document().find("note, sing"))
        assert search.count.text() == "2 of 2"
        QTest.keyClick(lines.editor, Qt.Key.Key_F3)
        assert search.count.text() == "1 of 2"
        other.setText("song hum")
        search.single.click()
        assert lines.editor.toPlainText() == repeated.replace("note\n[00:02.00]Sing", "song\n[00:02.00]hum")
        lines.editor.undo()
        lines.editor.setFocus()
        QTest.keyClick(lines.editor, Qt.Key.Key_Escape)
        assert not search.isVisible() and not lines.editor.extraSelections() and not search.delegate.rows
        lines.change_document(initial)
        lines.table.setCurrentCell(1, 2)
        lines.toggle.click()
        assert lines.editor.isVisible() and "Sing a word" in lines.editor.toPlainText()
        lines.toggle.click()
        assert lines.table.currentRow() == 1
        next_page(lambda prompt: button(prompt, "Keep editing").click())
        QTest.keyClick(d, Qt.Key.Key_Escape)
        assert d.isVisible() and lines.editor.toPlainText() == initial
        next_page(lambda prompt: button(prompt, "Save lyrics").click())
        QTest.keyClick(d, Qt.Key.Key_Escape)

    with patch.object(models, "run") as download:
        next_page(text_only)
        w.editCues.click()
        assert not failures and not download.called and "no install" in observed, failures
        assert "Sing a word" in (folder / "Vocal cues.lrc").read_text()
        assert (generated / "Lyrics.lrc").read_text() == words
    installed = packs.inventory(gui["APP"])
    required = packs.plan(["studio"])

    def install(d):
        assert isinstance(d, models)
        next_page(retry)
        d.action.click()

    def fake_download(d, params):
        assert params == ["--models", ",".join(required)]
        for pack in required:
            installed[pack]["state"] = "ready"
        observed.append("installed")
        d.accept()

    def retry(d):
        assert isinstance(d, ui.Workspace)
        assert "Sing a word" in d.lines.editor.toPlainText()
        d.lines.table.setCurrentCell(1, 2)
        d.activateWindow()
        d.lines.table.setFocus()
        QTest.qWait(50)
        next_page(map_sources)
        QTest.keyClick(
            d.lines.table,
            Qt.Key.Key_R,
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
        )
        assert d.currentPage() is d and d.lines.entry.isVisible()
        d.lines.entry.setFocus()
        d.lines.entry.setSelection(0, 4)
        next_page(map_selected)
        QTest.mouseClick(button(d, "Pronunciation"), Qt.MouseButton.LeftButton)
        assert d.currentPage() is d and d.lines.table.currentRow() == 1
        d.reject()

    def map_selected(d):
        page = d.currentPage()
        selected = page.rows[page.grid.currentRow()]
        assert selected["row"] == 1 and selected["new"] == "Sing", selected
        d.back.click()

    def map_sources(d):
        page = d.currentPage()
        assert isinstance(page, gui["word_library"].WordMap)
        assert page.rows[page.grid.currentRow()]["new"] == "word"
        assert page.create["tts"].isVisible() and page.value.currentText() == "Auto"
        next_page(speech)
        page.create["tts"].click()
        assert d.currentPage() is page and page.isVisible()
        next_page(capture)
        page.create["mic"].click()
        assert d.currentPage() is page
        d.back.click()

    def speech(d):
        assert isinstance(d, models) and d.request[1] == ("speech",)
        assert "Pronunciation checks" in d.terms.text()
        observed.append("speech")
        d.reject()

    def capture(d):
        assert isinstance(d, ui.Workspace) and d.currentPage().op == "mic"
        assert d.stack.currentWidget() is d.currentPage()
        assert not d.currentPage().mic.proc
        controls = [c for c in d.findChildren(gui["playback"].VolumeControl) if c.isVisible()]
        assert len(controls) == 1 and controls[0].slider.value() == 36
        QTest.mouseClick(controls[0].mute, Qt.MouseButton.LeftButton)
        assert w.player.volume.slider.value() == 0 and not d.currentPage().mic.proc
        QTest.mouseClick(controls[0].mute, Qt.MouseButton.LeftButton)
        assert w.player.volume.slider.value() == 36
        observed.append("capture")
        QTest.keyClick(d, Qt.Key.Key_Escape)

    with (
        patch.object(packs, "inventory", return_value=installed),
        patch.object(models, "run", fake_download),
    ):
        next_page(install)
        w.editCues.click()
    assert not failures, failures
    assert observed == ["cancelled", "no install", "installed", "speech", "capture"], observed

    def play_lyrics(d):
        search = d.findChild(QLineEdit)
        search.setText("unavailable")
        assert not button(d, "Play from line").isEnabled()
        # A saved correction takes precedence over the old generated lyric.
        search.setText("sing a word")
        assert d.findChild(QListWidget).currentRow() == 1
        next_page(selected_line)
        button(d, "Edit vocals").click()

    def selected_line(d):
        assert d.lines.table.currentRow() == 1 and d.lines.entry.text() == "Sing a word"
        observed.append("jump")
        d.reject()

    with patch.object(packs, "inventory", return_value=installed):
        next_page(play_lyrics)
        w.showLyrics()
    assert not failures and observed[-1] == "jump", failures

    def match_page(d):
        page = d.currentPage()
        assert page is not d and d.names[-1] == "Match lyrics"
        assert d.lines.editor.toPlainText() == (folder / "Vocal cues.lrc").read_text()
        d.resize(700, 508)
        field = page.findChild(QPlainTextEdit)
        data = QMimeData()
        data.setText("Sign up\n5 Contributors\nExample Lyrics\n" + supplied + "\nEmbed\nCredits")
        field.insertFromMimeData(data)
        assert field.toPlainText() == supplied
        QTest.qWait(465)
        grid = page.findChild(QTableWidget)
        assert grid.rowCount() == 2 and grid.item(0, 3).text() == "Auto"
        apply = button(page, "Apply 2 fixes")
        assert apply.isEnabled() and apply.isVisible() and apply.mapTo(d, apply.rect().center()).y() < d.height()
        field.setPlainText("A different song with nothing in common")
        assert not apply.isEnabled() and not grid.rowCount()
        button(page, "Compare text").click()
        assert not apply.isEnabled() and all(grid.item(i, 3).text() == "Review" for i in range(grid.rowCount()))
        field.setPlainText("Sing a note\nSing this word\nLa la")
        button(page, "Compare text").click()
        review = button(page, "Review next (2)")
        assert review.isVisible() and grid.item(0, 3).text() == "Auto"
        for i in (1, 2, 1):
            review.click()
            assert grid.currentRow() == i and grid.item(i, 3).text() == "Review"
        field.setPlainText(supplied)
        button(page, "Compare text").click()
        assert not review.isVisible()
        next_page(after_match)
        apply.click()

    def after_match(d):
        assert d.currentPage() is d
        saved = (folder / "Vocal cues.lrc").read_text()
        assert d.lines.editor.toPlainText() == saved.replace("Sing a", "Sing this")
        assert (generated / "Lyrics.lrc").read_text() == words
        d.lines.editor.undo()
        assert d.lines.editor.toPlainText() == saved
        assert not d.lines.editor.document().isModified()
        # A late blank cue clears a caption. Reject an out-of-range word
        # while allowing the blank cue from the original LRC exporter.
        with patch.object(w.player, "length", 5):
            d.lines.editor.setPlainText(saved + "[00:05.87]Too late\n")
            button(d, "Save lyrics").click()
            assert d.isVisible() and (folder / "Vocal cues.lrc").read_text() == saved
            d.lines.editor.setPlainText(saved + "[00:05.87]\n")
            observed.append("match")
            button(d, "Save lyrics").click()
        assert (folder / "Vocal cues.lrc").read_text() == saved + "[00:05.87]\n"

    with patch.object(w, "requestModels", side_effect=AssertionError("Text matching needs no model")):
        next_page(match_page, nested=True)
        w.editVocals(match=True)
    assert not failures and observed[-1] == "match", failures

    def adjust_time(d):
        assert isinstance(d, gui["PhraseEditor"]) and d.index == 1
        volume = d.findChild(gui["playback"].VolumeControl)
        assert d.hear.isVisible() and volume.isVisible()
        old = w.player.volume.slider.value()
        volume.slider.setValue(28)
        assert w.player.volume.slider.value() == 28
        volume.slider.setValue(old)
        d.start.setText("05.50")
        assert not d.apply.isEnabled() and "ends" in d.help.text()
        d.start.setText("2.90")
        d.apply.click()

    def move_section(d):
        assert d.scope.currentText() == "Selected lines (2)"
        assert d.text() == "Sing a note" and not d.apply.isEnabled()
        d.start.setText("3.01")
        assert not d.apply.isEnabled() and "03.00" in d.help.text()
        d.start.setText("0.785")
        assert d.apply.isEnabled() and "0.215 s earlier" in d.help.text()
        assert "00:02.785" in d.help.text()
        d.apply.click()

    def join_lines(d):
        assert isinstance(d, gui["PhraseEditor"]) and d.count == 2
        assert d.text() == "Sing a note Sing a word"
        assert "Ctrl+Z" in d.help.text()
        d.start.setText("1.125")
        d.words.setPlainText("Sing a note, sing a word")
        d.apply.click()

    def use_new_timing(d):
        page = d.currentPage()
        assert page is not d and d.names[-1] == "Generate music"
        fields = {v.accessibleName(): v.currentData() for v in page.findChildren(QComboBox)}
        assert fields["English lyrics"] == "saved" and fields["What to generate"] == "notes"
        observed.append("new timing")
        d.back.click()

    def edit_time_and_merge(d):
        lines = d.lines
        before = lines.editor.toPlainText()
        assert lines.table.rowCount() == 2
        d.resize(680, 460)
        QTest.qWait(70)
        for action in (lines.time_button, lines.merge_button, button(d, "Pronunciation"), button(d, "Timing and preview")):
            corner = action.mapTo(d, action.rect().bottomRight())
            assert 0 < corner.x() < d.width() and 0 < corner.y() < d.height() - 55, (action.text(), corner)
        lines.table.setCurrentCell(1, 2)
        next_page(adjust_time)
        lines.time_button.click()
        assert lines.editor.toPlainText() == before.replace("03.00", "02.90")
        assert not button(d, "Pronunciation").isEnabled() and button(d, "Save and generate").isEnabled()
        lines.editor.undo()
        assert lines.editor.toPlainText() == before
        assert button(d, "Pronunciation").isEnabled() and button(d, "Render changes").isEnabled()
        lines.table.setCurrentCell(0, 2)
        QTest.keyClick(lines.table, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
        assert lines.selected_lines() == [0, 1] and lines.time_button.isEnabled()
        assert lines.range_caption.isVisible() and not lines.entry.isVisible()
        assert "2 lines selected" in lines.range_caption.text()
        next_page(move_section)
        lines.time_button.click()
        assert lines.editor.toPlainText() == before.replace("01.00", "00.785").replace("03.00", "02.785")
        lines.editor.undo()
        assert lines.editor.toPlainText() == before
        lines.table.setCurrentCell(0, 2)
        QTest.keyClick(lines.table, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
        next_page(join_lines)
        lines.merge_button.click()
        assert lines.table.rowCount() == 1 and lines.table.currentRow() == 0
        assert lines.editor.toPlainText() == "[00:01.125]Sing a note, sing a word\n"
        assert (folder / "Vocal cues.lrc").read_text() == before
        next_page(use_new_timing)
        button(d, "Save and generate").click()
        assert d.currentPage() is d
        assert (folder / "Vocal cues.lrc").read_text() == lines.editor.toPlainText()
        assert (generated / "Lyrics.lrc").read_text() == words
        d.reject()

    # Begin with the take's two original times so Undo can return to word editing.
    (folder / "Vocal cues.lrc").write_text(words.replace("03.00]Sing a note", "03.00]Sing a word"))
    with (
        patch.object(w, "requestModels", return_value=None),
        patch.object(w.player, "length", 5),
        patch.object(w, "begin") as begin,
    ):
        next_page(edit_time_and_merge)
        w.editVocals()
        assert not failures and not begin.called and observed[-1] == "new timing", failures

    # A stale success signal must never authorize a missing pack.
    with patch.object(models, "exec", return_value=QDialog.DialogCode.Accepted):
        assert not w.requestModels(w, "Test missing model", ["studio"])

    # A previous project can contain a valid take but no retained vocal tracks.
    # The setup should resume that take, without synthesizing it a second time.
    partial = base / "Partial project"
    partial.mkdir()
    (partial / "Session.json").write_text((folder / "Session.json").read_text())
    w.restore(partial)
    calls = []

    def missing_first_take(d):
        assert isinstance(d, models) and d.request == ("Edit vocals", ("studio", "lyrics"))
        assert "English lyrics" in d.terms.text() and "Studio words" in d.terms.text()
        observed.append("new project setup")
        d.reject()

    with patch.object(models, "run") as download:
        next_page(missing_first_take)
        w.editCues.click()
        assert observed[-1] == "new project setup" and not failures and not download.called, (
            failures
        )

    def before_generation(d):
        assert not d.lines.editor.isVisible() and button(d, "Enter timed text").isVisible()
        QTest.keyClick(d.lines.toggle, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        assert not d.findChild(gui["LyricSearch"]).isVisible()
        next_page(generation)
        button(d, "Generate music").click()
        assert d.currentPage() is d
        button(d, "Enter timed text").click()
        assert d.lines.editor.isVisible()
        d.reject()

    def generation(d):
        page = d.currentPage()
        assert page is not d and d.back.isVisible()
        choice = next(
            c for c in page.findChildren(QComboBox) if c.accessibleName() == "English lyrics"
        )
        assert choice.currentData() == "fresh" and choice.findData("off") < 0
        keep = next(c for c in page.findChildren(QCheckBox) if "six separated" in c.text())
        assert keep.isChecked() and not keep.isEnabled()
        observed.append("new project")
        d.back.click()

    def existing_take(d):
        assert d.lines.table.isVisible()
        button(d, "Prepare tracks").click()

    ready = {k: {"state": "ready"} for k in installed}
    with (
        patch.object(packs, "inventory", return_value=ready),
        patch.object(
            gui["setup_check"], "report", return_value=dict(system={}, worker=[], models=ready)
        ),
        patch.object(w, "begin", calls.append),
    ):
        next_page(before_generation)
        w.editCues.click()
        assert observed[-1] == "new project" and not failures and not calls, failures
        take = partial / "Generated"
        take.mkdir()
        for path in generated.iterdir():
            (take / path.name).write_bytes(path.read_bytes())
        with (
            patch.object(packs, "inventory", return_value=installed),
            patch.object(
                gui["setup_check"],
                "report",
                return_value=dict(system={}, worker=[], models=installed),
            ),
        ):

            def missing_stems(d):
                assert d.request == ("Edit vocals", ("studio", "stems"))
                assert (
                    "Separate instruments" in d.terms.text()
                    and "Studio words" not in d.terms.text()
                )
                observed.append("missing stems")
                d.reject()

            next_page(missing_stems)
            w.editVocals(open_map=True)
            assert not failures and observed[-1] == "missing stems" and not calls, failures
        next_page(existing_take)
        w.editVocals(open_map=True)
        assert not failures and len(calls) == 1, failures
        assert calls[0]["mode"] == "PrepareVocals" and calls[0]["open_map"]
        assert calls[0]["take"] == "Generated" and calls[0]["session"] == str(partial)
    editor = QPlainTextEdit()
    original = "[ar:Example]\n\n [01:20.050]  (answer)\n[01:23.0]🎶 Test\n"
    editor.setPlainText(original)
    lines = gui["LyricLines"](editor, original)
    assert lines.table.rowCount() == 2 and lines.table.item(0, 1).text() == "Backing"
    assert editor.textCursor().blockNumber() == 2
    lines.toggle.click()
    cursor = editor.textCursor()
    cursor.setPosition(0)
    editor.setTextCursor(cursor)
    assert editor.textCursor().blockNumber() == 0
    lines.toggle.click()
    assert editor.textCursor().blockNumber() == 2
    lines.table.setCurrentCell(1, 2)
    lines.entry.setSelection(3, 4)
    assert lines.selected_column() == len("[01:23.0]🎶 ")
    lines.write("Café")
    assert lines.selected_column() is None
    assert editor.toPlainText() == original.replace("🎶 Test", "Café")
    editor.undo()
    assert editor.toPlainText() == original
    # Relinking a moved original must preserve the open project and user edits.
    missing = base / "old location" / song.name
    relocated = base / "Relink project"
    relocated.mkdir()
    session = relocated / "Session.json"
    metadata = dict(options=dict(mode="Song", source=str(missing)), warnings=["keep"])
    session.write_text(json.dumps(metadata))
    cues = relocated / "Vocal cues.lrc"
    cues.write_text(words)
    w.restore(relocated)
    assert w.player.locate.isVisible() and not w.player.track.count()
    pick = gui["playback"]
    with patch.object(QFileDialog, "getOpenFileName", return_value=("", "")):
        w.player.locate.click()
    assert w.source == missing
    with (
        patch.object(QFileDialog, "getOpenFileName", return_value=(str(song), "")),
        patch.object(pick, "check_original") as check,
    ):
        check.side_effect = ValueError("Unreadable")
        with patch.object(QMessageBox, "warning") as warn:
            w.player.locate.click()
            assert warn.called and w.source == missing
        check.side_effect = None
        next_page(lambda dialog: button(dialog, "Use once").click())
        assert w.locateOriginal(comparison=True) == song and not failures
        assert w.source == missing and json.loads(session.read_text()) == metadata
        # A concurrent source change must never be overwritten.
        conflict = dict(options=dict(mode="Song", source="other.wav"))
        session.write_text(json.dumps(conflict))
        with patch.object(QMessageBox, "warning") as warn:
            w.player.locate.click()
            assert warn.called and json.loads(session.read_text()) == conflict
        metadata["extra"] = "new field"
        session.write_text(json.dumps(metadata))
        w.player.locate.click()
        check.assert_called_with(song, False)
    assert w.source == song and w.player.locate.isHidden()
    assert w.player.track.currentData() == str(song)
    metadata["options"]["source"] = str(song)
    assert w.last == json.loads(session.read_text()) == metadata
    w.restore(relocated)
    assert w.source == song and cues.read_text() == words and w.player.track.count() == 1
    # Keep an already-selected take active when the original is added back.
    metadata["options"]["source"] = str(missing)
    session.write_text(json.dumps(metadata))
    take = relocated / "Performance.flac"
    take.touch()
    w.restore(relocated)
    assert w.player.track.currentData() == str(take)
    with (
        patch.object(QFileDialog, "getOpenFileName", return_value=(str(song), "")),
        patch.object(pick, "check_original"),
    ):
        w.player.locate.click()
    assert w.player.track.currentData() == str(take) and w.player.track.itemData(0) == str(song)
    w.close()


with tempfile.TemporaryDirectory() as directory:
    exercise(Path(directory))
print("Navigation, keyboard, model consent, retry, cancellation and nested vocal pages passed")
