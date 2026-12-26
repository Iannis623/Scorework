"""Offscreen lyric controls, playback and A/B mixer on a synthetic recording."""

from pathlib import Path
import tempfile, runpy, os, traceback, json, subprocess, shutil
import io
import wave as wavefile
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy")
from PyQt6.QtWidgets import (
    QApplication,
    QPushButton,
    QLineEdit,
    QCheckBox,
    QComboBox,
    QPlainTextEdit,
    QTableWidget,
    QFileDialog,
)
from PyQt6.QtCore import QTimer, Qt, QPoint
from PyQt6.QtTest import QTest


def wait(test):
    for i in range(430):
        if test():
            return
        QTest.qWait(50)
    raise RuntimeError("The test timed out")


def run(base):
    package = Path(__file__).resolve().parents[1]
    package = package / ("Scorework" if (package / "Scorework").is_dir() else "app")
    ui = runpy.run_path(str(package / "scorework"))
    # This fixture intercepts every generation job. Its UI should behave the
    # same on a fresh machine as on a developer machine with real model packs.
    # test_studio_ui exercises the actual missing-pack and consent workflow.
    packs = ui["model_store"]
    installed = packs.inventory(ui["APP"])
    for data in installed.values():
        data["state"] = "ready"
    with (
        patch.object(packs, "inventory", return_value=installed),
        patch.object(ui["setup_check"], "failures", return_value=[]),
        patch.object(ui["word_dialog"].word_listen, "cache_file", return_value=base / "test-reading.json"),
    ):
        exercise(base, ui)


def exercise(base, ui):
    st = ui["stem_audio"]
    source = base / "sample.flac"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=250:sample_rate=44100:duration=6",
            "-ac",
            "2",
            str(source),
        ],
        check=True,
    )
    root = base / "test"
    root.mkdir()
    g = root / "Generated"
    g.mkdir()
    (root / "Session.json").write_text(
        json.dumps(
            dict(
                options=dict(source=str(source), mode="Song", output=str(base)),
                summary={},
            )
        )
    )
    (g / "Performance.json").write_text(
        json.dumps(
            dict(
                lead_mode="rvc_stereo",
                lyrics_source="Automatic",
                phrases=2,
                notes={"backing": 5},
            )
        )
    )
    for f in [
        *st.files(root),
        *st.generated_files(g),
        g / st.GENERATED_MIX,
        g / "Backing.flac",
    ]:
        shutil.copyfile(source, f)
    title = "Sing this note"
    words = "".join(f"[00:0{i}.00]{title}\n" for i in (1, 3))
    (g / "Lyrics.lrc").write_text(words)
    review_words = [
        dict(word=word, start=t + i * 0.3, end=t + (i + 1) * 0.3,
             confidence=0.38 if t == 3 and i == 2 else 0.9)
        for t in (1, 3) for i, word in enumerate(title.split())
    ]
    (g / "Lyric review.json").write_text(json.dumps(dict(words=review_words)))
    (g / "Arrangement.json").write_text(
        json.dumps(
            dict(
                phrases=[
                    dict(start=i, units=[["Sing", 30], ["this", 26], ["note", 58]])
                    for i in (1.0, 3.0)
                ]
            )
        )
    )
    text = words.replace("note", "sound")
    edits = root / "Lyric edit 004"
    edits.mkdir()
    shutil.copyfile(source, edits.with_suffix(".flac"))
    for part in ("Singing", "Backing"):
        shutil.copyfile(source, edits / (part + ".flac"))
    edits.with_suffix(".lrc").write_text(text)
    changes = [
        dict(
            phrase=j,
            old="note",
            new="sound",
            start=1.650206 + 2 * j,
            end=2.303810 + 2 * j,
            first=2,
            last=3,
            reviewed=True,
            voice_fit=0.937,
            recognized=dict(vocal=True, mix=j == 0, alone=False),
        )
        for j in (0, 1)
    ]
    edits.with_suffix(".json").write_text(
        json.dumps(
            dict(
                base="Generated",
                original_recording=False,
                lead_mode="word_studio",
                changes=changes,
                editor_text=text,
            )
        )
    )
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(ui["STYLE"])
    w = ui["Studio"]()
    w.resize(1214, 850)
    w.show()
    w.restore(root)
    wait(lambda: w.player.length and w.player.track.count() > 0)
    assert w.player.track.findData(str(edits.with_suffix(".flac"))) >= 0
    calls = []
    chosen_guides = ["auto", "auto"]
    errors = []
    w.begin = calls.append

    def button(win, label):
        return next(v for v in win.findChildren(QPushButton) if v.text() == label)

    def defer(callback, *, expect=None):
        def checked(retries=100):
            dlg = QApplication.activeModalWidget()
            if isinstance(dlg, ui["ui"].Workspace):
                dlg = dlg.currentPage()
            try:
                # A retake opens the lyric editor first. Let its event loop
                # open the nested review before interacting with that dialog.
                if expect is not None and not isinstance(dlg, expect):
                    if retries:
                        QTimer.singleShot(50, lambda: checked(retries - 1))
                        return
                    raise AssertionError(
                        f"Expected {expect.__name__}, got {type(dlg).__name__}"
                    )
                callback(dlg)
            except Exception:
                errors.append(traceback.format_exc())
                if dlg is not None:
                    dlg.reject()

        QTimer.singleShot(100, checked)

    def review(dlg):
        wait(lambda: dlg.doneBtn.isEnabled())
        assert (
            len(dlg.fields) == 2
            and dlg.tracks.currentText() == "Isolated singer"
            and dlg.tracks.count() >= 3
        )
        assert dlg.fields[0][0].value() == 1.650
        assert dlg.fields[0][1].value() == 2.304
        # A long alias on two short notes should light up the fit controls.
        original_times = [(lo.value(), hi.value()) for lo, hi, _ in dlg.fields]
        for lo, hi, alias in dlg.fields:
            hi.setValue(lo.value() + 0.241)
            alias.setText("yes yes")
        dlg.check_fit()
        assert dlg.fit_button.isVisible() and dlg.fit_all.isVisible()
        assert dlg.issue_button.isVisible() and "Tight fit" in dlg.fit_label.text()
        dlg.fit_all.click()
        assert all(delta[1] > 0 for delta in dlg.rhythms)
        dlg.undo_fit.click()
        assert dlg.rhythms == [[0, 0], [0, 0]]
        dlg.fit_button.click()
        assert dlg.rhythms[0][1] > 0 and dlg.rhythms[1] == [0, 0]
        dlg.issue_button.click()
        assert dlg.selected == 1
        dlg.undo_fit.click()
        for (start, end), (lo, hi, alias) in zip(original_times, dlg.fields):
            lo.setValue(start)
            hi.setValue(end)
            alias.clear()
        dlg.grid.setCurrentCell(0, 0)
        dlg.check_fit()
        assert not dlg.undo_fit.isVisible() and not dlg.fit_button.isVisible()
        assert dlg.compare.isEnabled() and not dlg.save_clip.isEnabled()
        assert dlg.nearby.isVisible() and not dlg.nearby.isChecked()
        assert dlg.nearby.text() == "Compare nearby edits 1–2"
        assert dlg.balance.currentData() == "smooth"
        dlg.balance.setCurrentIndex(dlg.balance.findData("music"))
        assert [p["mix_balance"] for p in dlg.read_cuts()] == ["music", "smooth"]
        dlg.balance_all.click()
        assert [p["mix_balance"] for p in dlg.read_cuts()] == ["music", "music"]
        dlg.grid.setCurrentCell(1, 0)
        assert dlg.balance.currentData() == "music"
        dlg.balance.setCurrentIndex(dlg.balance.findData("smooth"))
        dlg.balance_all.click()
        dlg.grid.setCurrentCell(0, 0)
        assert dlg.balance.currentData() == "smooth"

        def fake_wav(sample):
            stream = io.BytesIO()
            with wavefile.open(stream, "wb") as target:
                target.setnchannels(2)
                target.setsampwidth(2)
                target.setframerate(44100)
                target.writeframes(sample * 800)
            return stream.getvalue()

        # Both halves keep the same clock, with no normalization or bleed.
        data = dict(
            before=fake_wav(b"\x01\x00"),
            mix=fake_wav(b"\x0a\x00"),
            recording=fake_wav(b"\x02\x00"),
            before_voice=fake_wav(b"\x03\x00"),
            isolated=fake_wav(b"\x04\x00"),
            voice=fake_wav(b"\x05\x00"),
            start=30,
            stop=200,
            check=dict(recognized=dict(mix=True), voice_fit=0.924),
        )
        target = base / "example.wav"
        with (
            patch.object(dlg, "listen_clip") as player,
            patch.object(
                QFileDialog, "getSaveFileName", return_value=[str(target), None]
            ),
        ):
            dlg.hear_take(0, "compare", data)
            assert player.called and dlg.save_clip.isEnabled()
            dlg.save_clip.click()
            assert target.read_bytes() == player.call_args[0][-1]
            with wavefile.open(str(target), "rb") as saved:
                assert saved.readframes(400) == b"\x01\x00" * 800
                assert not any(saved.readframes(round(0.27 * 44100)))
                assert saved.readframes(400) == b"\x0a\x00" * 800
                assert not saved.readframes(1)
            for mode, first, final in (
                ("recording", 2, 10),
                ("voices", 3, 5),
                ("isolated", 4, 5),
                ("finished", None, 10),
                ("finished_voice", None, 5),
            ):
                dlg.hear_take(0, mode, data)
                assert dlg.last_clip[0] == player.call_args[0][-1]
                with wavefile.open(io.BytesIO(dlg.last_clip[0]), "rb") as audio:
                    if first:
                        assert audio.readframes(400) == bytes([first, 0]) * 800
                        assert not any(audio.readframes(round(0.27 * 44100)))
                    assert audio.readframes(400) == bytes([final, 0]) * 800
                    assert not audio.readframes(1)
            dlg.hear_take(0, "recording", {"mix": data["mix"]})
            assert not dlg.save_clip.isEnabled() and "unavailable" in dlg.msg.text()
            dlg.hear_take(0, "compare", data)
            dlg.context.setChecked(False)
            assert not dlg.save_clip.isEnabled()
            dlg.context.setChecked(True)
            dlg.nearby.setChecked(True)
            dlg.hear_take(0, "compare", dict(data, count=2, focus=0))
            assert dlg.msg.text().startswith("Cuts 1–2")
            dlg.nearby.setChecked(False)
            assert not dlg.save_clip.isEnabled()
        wave = dlg.wave
        wait(lambda: bool(wave.samples))
        assert wave.isVisible() and 0 < max(wave.samples) <= 1
        left = Qt.MouseButton.LeftButton

        def drag(t, dist):
            point = QPoint(wave.pos_at(t), wave.height() // 2)
            dest = point + QPoint(dist, 0)
            QTest.mousePress(wave, left, pos=point)
            QTest.mouseMove(wave, dest)
            QTest.mouseRelease(wave, left, pos=dest)

        drag(1.650, 27)
        assert 1.670 < wave.interval[0] < 1.84 and wave.interval[1] == 2.304
        assert dlg.reset.isEnabled()
        QTest.keyClick(wave, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        assert wave.interval[0] == dlg.fields[0][0].value()
        drag(2.304, -38)
        assert wave.interval[1] < 2.275
        first, second = wave.interval
        drag((first + second) / 2, -25)
        assert (
            wave.interval[0] < first
            and abs(wave.interval[1] - wave.interval[0] - second + first) < 0.00001
        )
        drag(wave.interval[0], 850)
        assert wave.interval[1] - wave.interval[0] >= 0.103
        dlg.reset.click()
        assert wave.interval == (1.650, 2.304) and not dlg.reset.isEnabled()

        def phrasing(dialog):
            assert dialog.values == [0, 0]
            button(dialog, "Give word room").click()
            assert dialog.values == [-53, 160] and "814 ms" in dialog.info.text()
            dialog.shift.setValue(-37)
            dialog.hold.setValue(124)
            assert dialog.save.isEnabled() and "778 ms" in dialog.info.text()
            dialog.save.click()

        defer(phrasing)
        dlg.phrase_button.click()
        assert dlg.rhythms[0] == [-37, 124]
        assert "Start -37 ms" in dlg.phrase_status.text()
        assert dlg.read_cuts()[0]["rhythm_ms"] == [-37, 124]
        assert wave.interval == (1.650, 2.304)

        def cancel(dialog):
            button(dialog, "Reset").click()
            assert dialog.values == [0, 0]
            button(dialog, "Cancel").click()

        defer(cancel)
        dlg.phrase_button.click()
        assert dlg.read_cuts()[0]["rhythm_ms"] == [-37, 124]
        dlg.tracks.setCurrentIndex(1)
        dlg.tracks.setCurrentIndex(0)
        wait(lambda: bool(wave.samples))
        assert wave.track == dlg.isolated
        assert dlg.chooser.currentData() == "auto" and not dlg.audition.isEnabled()
        assert (
            dlg.take.currentData() == 1
            and dlg.try_mix.isEnabled()
            and dlg.try_solo.isEnabled()
        )
        assert not dlg.guide.isVisible()
        dlg.tune.click()
        assert dlg.guide.isVisible() and dlg.guide.currentData() == "auto"
        assert dlg.diction.currentData() == "en"
        dlg.diction.setCurrentIndex(dlg.diction.findData("it"))
        assert dlg.languages == ["it", "en"]
        assert dlg.read_cuts()[0]["diction"] == "it"
        dlg.diction.setCurrentIndex(dlg.diction.findData("en"))
        assert "diction" not in dlg.read_cuts()[0]
        if not dlg.guide.isHidden():
            assert dlg.guide.isEnabled() and dlg.guide.count() == len(
                ui["word_edits"].GUIDES
            )
            assert (
                dlg.guide.findData("contour") >= 0
                and dlg.guide.findData("infill") >= 0
                and dlg.guide.findData("ensemble") >= 0
                and dlg.guide.findData("octaves") >= 0
            )
            dlg.guide.setCurrentIndex(dlg.guide.findData("hold"))
            dlg.check_fit()
            assert dlg.read_cuts()[0]["guide"] == "hold"
            assert "syllable" in dlg.fit_label.text().lower()
            dlg.guide.setCurrentIndex(dlg.guide.findData("word"))
            chosen_guides[0] = "word"
        assert dlg.guides == chosen_guides
        dlg.take.setCurrentIndex(2)
        assert dlg.takes == [3, 1]
        assert dlg.blend.currentData() == "auto"
        assert dlg.blend.findData("grunt") >= 0 and dlg.blend.findData("scream") >= 0
        dlg.blend.setCurrentIndex(dlg.blend.findData("scream"))
        dlg.check_fit()
        assert "Sustained scream" in dlg.fit_label.text()
        assert dlg.read_cuts()[0]["voicing"] == "scream"
        dlg.blend.setCurrentIndex(dlg.blend.findData("harmony"))
        dlg.check_fit()
        assert "scream" not in dlg.fit_label.text()
        assert dlg.blends == ["harmony", "auto"]
        assert dlg.try_mix in dlg.more_clips.menu().actions()
        dlg.try_mix.trigger()
        assert dlg.rehearsal is not None
        assert dlg.preview_clock.timer.isActive() and dlg.preview_clock.text() == "0:00"
        assert dlg.cancel_preview.isVisible() and not dlg.stop_audio.isVisible()
        dlg.cancel_preview.click()
        assert dlg.rehearsal is None and not dlg.short_cache
        assert not dlg.preview_clock.timer.isActive() and not dlg.cancel_preview.isVisible()
        assert dlg.stop_audio.isVisible()
        assert "stopped" in dlg.msg.text()
        dlg.chooser.setCurrentIndex(dlg.chooser.findData(0))
        assert dlg.audition.isEnabled() and dlg.choices[0] == 0
        dlg.audition.click()
        wait(lambda: dlg.clip is None)
        dlg.fields[1][2].setFocus()
        QTest.qWait(70)
        assert (
            dlg.selected == 1
            and dlg.chooser.currentData() == "auto"
            and dlg.take.currentData() == 1
            and dlg.blend.currentData() == "auto"
            and dlg.guide.currentData() == "auto"
        )
        dlg.chooser.setCurrentIndex(dlg.chooser.findData("closest"))
        QTest.keyClicks(dlg.fields[1][2], "sow nd")
        previous = w.player.pos
        dlg.context.setChecked(False)
        dlg.play(0)
        assert dlg.clip and dlg.take.currentData() == 3
        assert dlg.wave.playback is dlg.clip and dlg.wave.cursor_timer.isActive()
        assert dlg.blend.currentData() == "harmony"
        assert dlg.guide.currentData() == chosen_guides[0]
        wait(lambda: dlg.clip is None)
        assert dlg.wave.playback is None and not dlg.wave.cursor_timer.isActive()
        assert (
            w.player.pos == previous
            and not w.player.run
            and "stopped" in dlg.msg.text()
        )
        dlg.doneBtn.click()

    def compare(dlg):
        ref = dlg.findChild(QPlainTextEdit)
        grid = dlg.findChild(QTableWidget)
        listen = button(dlg, "Transcribe vocals")
        if listen.isVisible():
            assert listen.isEnabled()
            listen.click()
            assert grid.rowCount() == 1 and ref.toPlainText().endswith("sound.")
            assert grid.horizontalHeaderItem(2).text() == "Second transcript"
            assert grid.item(0, 3).text() == "Review"
            grid.selectRow(0)
            button(dlg, "Play line").click()
            wait(lambda: button(dlg, "Stop line").isVisible())
            button(dlg, "Stop line").click()
            wait(lambda: button(dlg, "Play line").isVisible())
            assert not listen.isEnabled()
            ref.clear()
            assert grid.rowCount() == 0 and listen.isEnabled()
        ref.setPlainText("[intro]\nSing this line.\nSing this sound.")
        button(dlg, "Compare text").click()
        assert grid.rowCount() == 2 and grid.item(0, 0).text() == "00:01.00"
        assert grid.horizontalHeaderItem(2).text() == "Provided lyrics"
        grid.selectRow(0)
        use = button(dlg, "Use “line”")
        assert use.isEnabled() and use.isVisible()
        ref.appendPlainText("Oh.")
        assert grid.rowCount() == 0 and not use.isEnabled()
        button(dlg, "Compare text").click()
        # Choose just one new word, overriding any automatic choices.
        grid.selectAll()
        button(dlg, "Keep current").click()
        grid.selectRow(1)
        button(dlg, "Use “sound”").click()
        button(dlg, "Apply 1 fix").click()

    def edit(dlg):
        editor = dlg.findChild(QPlainTextEdit)
        flags = dlg.findChild(ui["LyricChecks"])
        wait(lambda: flags.isVisible() and flags.count() == 2)
        assert "note" in flags.itemText(1)
        # Two identical lines, only the last word of the repeat is in doubt.
        QTest.keyClick(editor, Qt.Key.Key_F8)
        wait(lambda: flags.lines.entry.selectedText() == "note" and w.player.run)
        assert flags.lines.selected_time() == 3 and w.player.pos >= 3.2
        line_audio = dlg.findChild(ui["LineAudio"])
        track = w.player.track.currentData()
        assert line_audio.isVisible() and line_audio.currentIndex() == 0
        assert str(root / "vocals.flac") in w.player.run.args
        prior = w.player.run.offset, w.player.run.property("clipEnd")
        # Switching between the singer and mix replays just this cue. Do
        # not change the main player or lose the user's manual selection.
        index = line_audio.findData(str(g / st.GENERATED_MIX))
        assert index > 0
        line_audio.setCurrentIndex(index)
        line_audio.activated.emit(index)
        assert str(g / st.GENERATED_MIX) in w.player.run.args
        assert prior == (w.player.run.offset, w.player.run.property("clipEnd"))
        assert "-t" in w.player.run.args and w.player.track.currentData() == track
        wait(lambda: not w.player.run)
        assert 4.2 < w.player.pos < 5
        flags.lines.flip()
        QTest.keyClick(editor, Qt.Key.Key_F8, Qt.KeyboardModifier.ShiftModifier)
        # The offscreen Qt plugin retains synthetic modifiers after keyClick.
        QTest.keyRelease(editor, Qt.Key.Key_Shift)
        assert editor.textCursor().selectedText() == "note" and flags.lines.selected_time() == 3
        assert str(g / st.GENERATED_MIX) in w.player.run.args
        button(dlg, "Stop line").click()
        flags.lines.flip()
        next(b for b in dlg.findChildren(QPushButton) if b.text().startswith("Voice settings")).click()
        assert button(dlg, "Last edit").isVisible()
        button(dlg, "Last edit").click()
        keep = next(
            b for b in dlg.findChildren(QCheckBox) if b.text() == "Keep prior audio"
        )
        assert keep.isVisible() and keep.isChecked()
        assert editor.toPlainText().strip() == text.strip()
        wait(lambda: not flags.isVisible())
        button(dlg, "Latest take").click()
        wait(lambda: flags.isVisible())
        assert not keep.isVisible() and not keep.isChecked()
        assert editor.toPlainText().strip() == words.strip()
        reader = ui["word_dialog"].word_listen
        cache = reader.cache_file(root / "vocals.flac", ui["APP"])
        assert reader.store(
            cache,
            [dict(start=0.6, end=4.2, text="Sing this note. Sing this sound.")],
        )
        defer(compare)
        tools = button(dlg, "More tools").menu()
        next(a for a in tools.actions() if a.text() == "Match lyrics…").trigger()
        assert not errors, errors
        assert editor.toPlainText().splitlines() == [
            "[00:01.00]Sing this note",
            "[00:03.00]Sing this sound",
        ]
        editor.undo()
        assert editor.toPlainText().strip() == words.strip()
        subs = root / "Singing.srt"
        subs.write_text("1\n00:00:01,020 --> 00:00:04,200\n<i>Sing a verse</i>\n", encoding="utf-16")
        imp = next(a for a in tools.actions() if a.text() == "Import timed lyrics…")
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(subs), "")):
            imp.trigger()
            assert editor.toPlainText() == "[00:01.02]Sing a verse\n[00:04.20]"
            subs.write_text("broken clock", encoding="utf-8")
            imp.trigger()
            assert editor.toPlainText() == "[00:01.02]Sing a verse\n[00:04.20]"
        export = next(a for a in tools.actions() if a.text() == "Export lyrics…")
        dest = root / "Draft"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(dest), "WebVTT subtitles (*.vtt)")):
            export.trigger()
            result = dest.with_suffix(".vtt")
            assert result.read_text().startswith("WEBVTT\n\n1\n00:00:01.020 --> 00:00:04.200\nSing a verse")
            result.write_text("keep this")
            export.trigger()
            assert result.read_text() == "keep this"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(g / "Lyrics.lrc"), "")):
            export.trigger()
            assert (g / "Lyrics.lrc").read_text() == words
        assert editor.document().isModified()
        editor.undo()
        assert editor.toPlainText().strip() == words.strip()
        button(dlg, "Find and replace").click()
        fields = {v.accessibleName(): v for v in dlg.findChildren(QLineEdit)}
        fields["Find lead words"].setText("this note")
        fields["Replacement words"].setText("this sound")
        button(dlg, "Replace").click()
        assert editor.toPlainText().count("sound") == 1
        editor.undo()
        button(dlg, "Replace all").click()
        assert editor.toPlainText().strip() == text.strip()
        choice = next(
            v
            for v in dlg.findChildren(QComboBox)
            if v.accessibleName() == "Singer for lyric edits"
        )
        assert choice.currentData() == "word_studio"
        defer(review)
        button(dlg, "Timing and preview").click()
        assert not errors, errors
        button(dlg, "Render changes").click()
        assert not dlg.isVisible()

    def mixer(dlg):
        wait(lambda: dlg.loaded)
        assert dlg.is_edit and dlg.mode == "Lyric edit 004" and not dlg.playing
        assert "1 of 2" in dlg.hint.text() and len(dlg.parts) == 7
        assert abs(dlg.pos - 0.400206) < 0.001
        assert "Heard in mix" in dlg.jump.itemText(
            2
        ) and "Check by ear" in dlg.jump.itemText(3)
        assert dlg.before.isVisible() and dlg.loop.text() == "Loop edit"
        assert dlg.editReport.isVisible()
        # A local review loads with no further inference and can seek back
        # into the selected cut while leaving playback paused.
        audit = ui["word_report"].word_audit
        key = audit.identity(root, edits.name, ui["APP"])
        report = dict(
            id=key,
            version=audit.VERSION,
            audio=dict(frames=211680, outside=0, maximum_error=0, band_preserved=True),
            speaker=True,
            recognition=True,
            cuts=[
                dict(word=0.32, context=0.81, recognition=p["recognized"])
                for p in changes
            ],
        )
        assert audit.save(root, edits.name, report)

        def verify(child):
            assert child.report == report and child.process is None
            assert (
                child.grid.rowCount() == 2 and child.grid.item(0, 5).text() == "0.320"
            )
            assert child.grid.item(1, 3).text() == "Check"
            assert "Band preserved" in child.status.text()
            assert child.grid.isColumnHidden(5) and not child.analysis.isVisible()
            child.disclosure.click()
            assert not child.grid.isColumnHidden(5) and child.analysis.isVisible()
            child.grid.setCurrentCell(1, 1)
            assert child.grid.item(1, 1).text() in child.overview.text()
            QTest.keyClick(child.grid, Qt.Key.Key_Return)

        defer(verify)
        dlg.editReport.click()
        QTest.qWait(100)
        assert not errors, errors
        assert dlg.edit_mark == 1 and not dlg.playing
        dlg.navigate(2)
        assert (
            len(dlg.wave.marks) == 2
            and dlg.wave.highlight == 0
            and dlg.jump.currentIndex() == 2
        )
        for index in (1, 0):
            a, b, label = dlg.wave.marks[index]
            assert 0 < a < b < 1 and label == dlg.jump.itemText(index + 2)
            point = QPoint(round((a + b) * dlg.wave.width() / 2), 6)
            QTest.mouseClick(dlg.wave, Qt.MouseButton.LeftButton, pos=point)
            assert dlg.wave.highlight == index and dlg.jump.currentIndex() == index + 2
            assert abs(dlg.pos - dlg.edit_marks[index][0]) < 0.001
        dlg.before.click()
        assert dlg.before.isChecked() and dlg.before_edit
        QTest.keyClick(dlg, Qt.Key.Key_L)
        assert (
            abs(dlg.loop_start - 0.400206) < 0.001
            and abs(dlg.loop_seconds - 3.083604) < 0.001
        )
        QTest.keyClick(dlg, Qt.Key.Key_BracketRight)
        assert abs(dlg.pos - 2.400206) < 0.001 and dlg.loop.isChecked()
        QTest.keyClick(dlg, Qt.Key.Key_BracketLeft)
        assert abs(dlg.pos - 0.400206) < 0.001
        dlg.loop.click()
        dlg.navigate(3)
        dlg.mix(100)
        assert not dlg.before_edit
        dlg.toggle()
        QTest.qWait(920)
        assert dlg.playing and dlg.pos > 2.8 and "sound" in dlg.caption.text()
        previous = w.player.volume.slider.value()
        dlg.volume.slider.setValue(29)
        assert w.player.volume.slider.value() == 29
        QTest.mouseClick(dlg.volume.mute, Qt.MouseButton.LeftButton)
        assert w.player.volume.slider.value() == 0 and dlg.playing
        QTest.mouseClick(dlg.volume.mute, Qt.MouseButton.LeftButton)
        assert w.player.volume.slider.value() == 29 and dlg.playing
        w.player.volume.slider.setValue(previous)
        dlg.toggle()
        QTest.keyClick(dlg, Qt.Key.Key_U)
        assert "note" in dlg.caption.text() and dlg.before_edit
        QTest.keyClick(dlg, Qt.Key.Key_B)
        assert "sound" in dlg.caption.text() and not dlg.before_edit
        dlg.mix(0)
        dlg.seek(3.47)
        assert dlg.loop.text() == "Loop 8 s"
        assert dlg.wave.highlight is None and dlg.jump.currentIndex() == 0
        QTest.qWait(120)
        assert "note" in dlg.caption.text()
        dlg.parts[-2][3].click()
        assert dlg.parts[-2][3].isChecked()
        dlg.loop.click()
        dlg.toggle()
        QTest.keyClick(dlg.wave, Qt.Key.Key_End)
        QTest.qWait(160)
        assert not dlg.playing and not dlg.loop.isChecked() and abs(dlg.pos - dlg.duration) < .001
        dlg.reject()

    def select_earlier(dlg):
        versions = next(
            c
            for c in dlg.findChildren(QComboBox)
            if c.accessibleName() == "Load saved lyric edit"
        )
        assert versions.count() == 3
        versions.setCurrentIndex(2)
        versions.activated.emit(2)
        assert (
            dlg.findChild(QPlainTextEdit).toPlainText().strip()
            == text.replace("sound", "light").strip()
        )
        assert next(
            b for b in dlg.findChildren(QCheckBox) if b.text() == "Keep prior audio"
        ).isChecked()
        versions.setCurrentIndex(1)
        versions.activated.emit(1)
        assert dlg.findChild(QPlainTextEdit).toPlainText().strip() == text.strip()
        dlg.reject()

    def from_mixer(dlg):
        wait(lambda: dlg.loaded)
        assert dlg.mode == edits.name

        def choose(report):
            report.grid.setCurrentCell(1, 1)
            assert report.retake.isVisible()
            report.retake.click()
            assert report.retake_requested

        defer(choose)
        dlg.editReport.click()
        if errors:
            dlg.reject()
        else:
            defer(reopen, expect=ui["word_dialog"].CutReview)

    def reopen(dlg):
        wait(lambda: dlg.doneBtn.isEnabled())
        assert dlg.selected == 1 and dlg.takes == [1, 1]
        assert dlg.patches[1]["start"] == changes[1]["start"]
        dlg.take.setCurrentIndex(1)
        dlg.doneBtn.click()
        defer(render_again)

    def render_again(dlg):
        assert dlg.findChild(QPlainTextEdit).toPlainText().strip() == text.strip()
        assert next(
            b for b in dlg.findChildren(QCheckBox) if b.text() == "Keep prior audio"
        ).isChecked()
        button(dlg, "Render changes").click()

    try:
        defer(edit)
        w.editVocals()
        assert not errors, errors
        assert len(calls) == 1 and calls[0]["singer"] == "word_studio"
        assert calls[0]["keep_from"] is None
        assert calls[0]["cuts"][0]["start"] == changes[0]["start"]
        assert calls[0]["cuts"][0]["rhythm_ms"] == [-37, 124]
        assert calls[0]["cuts"][1]["pronounce"] == "sow nd"
        assert [x["guide"] for x in calls[0]["cuts"]] == chosen_guides
        assert [x["take"] for x in calls[0]["cuts"]] == [3, 1]
        assert [x["voicing"] for x in calls[0]["cuts"]] == ["harmony", "auto"]
        assert [p["reference"] for p in calls[0]["cuts"]] == [0, "closest"]
        defer(mixer)
        w.openMixer(focus_edit=True)
        assert not errors, errors
        earlier = root / "Lyric edit 002"
        shutil.copyfile(source, earlier.with_suffix(".flac"))
        earlier.with_suffix(".json").write_text(
            json.dumps(
                dict(
                    base="Generated",
                    lead_mode="word_studio",
                    original_recording=False,
                    editor_text=text.replace("sound", "light"),
                    changes=[
                        dict(p, new="light", start=p["start"] - 0.16) for p in changes
                    ],
                )
            )
        )
        defer(select_earlier)
        w.editVocals()
        assert not errors, errors
        defer(from_mixer)
        w.openMixer(focus_edit=True)
        assert not errors, errors
        assert calls[-1]["keep_from"] == edits.name
        assert [x["take"] for x in calls[-1]["cuts"]] == [1, 2]
        assert calls[-1]["cuts"][0]["start"] == changes[0]["start"]
        defer(lambda dialog: button(dialog, "Close").click())
        w.showHelp()
        assert not errors, errors
    finally:
        w.close()
        QTest.qWait(50)
    print(
        "Lyrics, bounded audition, aliases, exact timings, edit options and comparison mixer passed"
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as name:
        os.environ["XDG_CONFIG_HOME"] = str(Path(name) / "settings")
        run(Path(name))
