"""Exercise the local waveform, read-only measurement and live lyric guide."""

from dataclasses import replace
import math
import os
from pathlib import Path
import runpy
import struct
import subprocess
import tempfile
import traceback
from unittest.mock import patch
import wave

os.environ.update(QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))

from PyQt6.QtCore import QPoint, QSettings, QTimer, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QCheckBox, QLineEdit, QListWidget


def wait_for(predicate):
    for _ in range(500):
        if predicate():
            return
        QTest.qWait(20)
    raise AssertionError("Vocal timing did not become ready")


def source(folder, start):
    path = folder / "test.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", "NONE"))
        data = bytearray()
        for i in range(80000):
            t = i / 8000
            level = 8000 if start <= t < 6 or 7.8 <= t < 8.15 else 0
            data.extend(struct.pack("<h", round(level * math.sin(2 * math.pi * 320 * t))))
        stream.writeframes(data)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(path), str(folder / "vocals.flac")],
                   check=True)


def exercise(folder):
    ui = runpy.run_path(str(Path(__file__).resolve().parents[1] / "Scorework/scorework"))
    timing, guide = ui["vocal_timing"], ui["lyric_guide"]
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(ui["STYLE"])
    config = QSettings(str(folder / "test.ini"), QSettings.Format.IniFormat)
    with patch.object(ui["playback"], "settings", return_value=config):
        window = ui["Studio"]()
    window.show()
    window.result = folder
    player = window.player
    player.length = 10
    player.pos = 2.
    voice, file = folder / "vocals.flac", folder / "Vocal cues.lrc"
    assert window.playbackVoice() == voice
    with patch.object(player.track, "currentData", return_value=str(folder / "Generated (2)/Bass.flac")):
        assert window.playbackVoice() == folder / "Generated (2)/Singing.flac"
    with patch.object(player.track, "currentData", return_value=str(folder / "Lyric edit 004.flac")):
        assert window.playbackVoice() is None
    original = b"[00:00.00]Intro\n[00:04.26]Ah!\n[00:07.80]Ah!\n[00:09.80]\n"
    file.write_bytes(original)
    failed = []

    def modal(action, check):
        def verify():
            dialog = app.activeModalWidget()
            try:
                check(dialog)
            except Exception:
                failed.append(traceback.format_exc())
            finally:
                if hasattr(dialog, "lines"):
                    dialog.lines.editor.document().setModified(False)
                dialog.reject()
        QTimer.singleShot(40, verify)
        action()
        assert not failed, failed
        assert file.read_bytes() == original

    def missing(d):
        assert d.findChild(timing.VocalTiming).isHidden()
        assert not window.voiceReader.process
        assert d.findChild(QListWidget).count() == 3

    modal(window.showLyrics, missing)
    source(folder, 1)

    def listen(d):
        panel = d.findChild(timing.VocalTiming)
        items = d.findChild(QListWidget)
        search = d.findChild(QLineEdit)
        wait_for(lambda: panel.activity)
        assert panel.isVisible() and items.currentRow() == items.sounding == 1
        assert items.times == [0, 4.26, 7.8, 9.8]
        assert items.next_time(0) == 4.26 and items.selected_time() == 4.26
        assert abs(items.display_times[1] - 1) < .1 and items.matches.holds.keys() == {1}
        assert panel.held and abs(panel.held.duration - 5) < .1
        assert panel.wave.cue == 4.26 and panel.wave.interval == panel.automatic
        panel.select(4.26, backing=True)
        assert panel.held is None and panel.automatic is None
        panel.select(4.26)
        assert panel.held
        d.resize(640, 480)
        d.grab()
        check = next(w for w in d.findChildren(QCheckBox) if w.text().startswith("Held words"))
        assert check.isVisible()
        check.click()
        assert items.hits == [1] and not items.item(1).isHidden()
        search.setText("Intro")
        assert items.selected_time() is None and panel.isHidden()
        search.setText("Ah!")
        assert items.hits == [1] and panel.isVisible()
        check.click()
        assert items.hits == [1, 2]
        QTest.keyClick(search, Qt.Key.Key_F3)
        assert items.currentRow() == 2 and panel.held is None
        a, b = panel.automatic
        assert .28 < b - a < .45
        QTest.keyClick(search, Qt.Key.Key_F3)
        assert panel.held and items.currentRow() == 1
        slots = panel.wave
        left, right = QPoint(slots.pos_at(2.), 50), QPoint(slots.pos_at(3.5), 50)
        QTest.mousePress(slots, Qt.MouseButton.LeftButton, pos=right)
        QTest.mouseMove(slots, left)
        QTest.mouseRelease(slots, Qt.MouseButton.LeftButton, pos=left)
        assert panel.reset.isVisible()
        a, b = slots.interval
        assert abs(a - 2) < .03 and abs(b - 3.5) < .03
        QTest.keyClick(slots, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        assert abs(slots.interval[0] - a - .04) < 1e-5
        QTest.keyClick(slots, Qt.Key.Key_Escape)
        assert d.isVisible() and slots.interval == panel.automatic and panel.reset.isHidden()
        pos = player.pos
        panel.play.click()
        assert panel.clip and panel.clip.offset == panel.automatic[0]
        assert panel.clip.args[panel.clip.args.index("-i") + 1] == str(voice)
        QTest.keyClick(search, Qt.Key.Key_F3)
        assert panel.clip is None and player.pos == pos
        panel.play.click()
        wait_for(lambda: not panel.clip)
        assert panel.play.text() == "Hear voice" and player.pos == pos

    modal(window.showLyrics, listen)
    activity = window.voiceReader.load(voice)
    assert activity and window.voiceReader.process is None
    edit = folder / "Lyric edit 004.flac"
    parts = edit.with_suffix("")
    parts.mkdir()
    (parts / "Singing.flac").write_bytes(voice.read_bytes())
    edit.with_suffix(".lrc").write_bytes(original.replace(b"Ah!", b"Rise!"))

    def edited(d):
        panel = d.findChild(timing.VocalTiming)
        wait_for(lambda: panel.activity)
        assert panel.path == parts / "Singing.flac" and panel.held
        assert panel.source_text.startswith("Edited vocal")
        assert panel.rows[4.26].text == "Rise!"

    with patch.object(player.track, "currentData", return_value=str(edit)):
        assert window.playbackVoice() == parts / "Singing.flac"
        modal(window.showLyrics, edited)
    window.voiceReader.load(voice)
    wait_for(lambda: window.voiceReader.activity)
    # Use the same timing but supply rough resonances at both occurrences.
    # Test the desktop without importing the audio libraries into Qt.
    rough = replace(activity, colour=bytes([7]) * len(activity.levels))
    delivery = timing.vocal_delivery
    rows = [guide.Line(4.26, "Ah!"), guide.Line(7.8, "Ah!")]

    def suggestions():
        return delivery.describe(config, rough, rows, guide.held_words(rows, rough))

    before = config.allKeys()
    long, short = suggestions().values()
    assert long.caption == "Auto · Sustained scream"
    assert short.caption == "Auto · Guttural grunt"
    assert long.automatic and short.automatic and config.allKeys() == before
    long.save(config, "Scream", "False cord")
    marked, other = suggestions().values()
    assert marked.description == "Scream · False cord" and not marked.automatic
    assert marked.detected == long.name and other == short
    dialog = delivery.DeliveryDialog(window, config, marked, rows[0])
    assert dialog.clear.text() == "Use auto label" and not dialog.clear.isHidden()
    dialog.clear.click()
    assert list(suggestions().values()) == [long, short]
    cues = ui["mixer_cues"](file)
    strip = window.sheet.guide
    strip.set_lines(cues, ([], []), voice, activity)
    strip.sync(.5)
    assert strip.caption.text() == "Intro" and strip.hold.isHidden()
    strip.sync(2)
    assert strip.caption.text() == "Ah!" and strip.caption.mark == (0, 2)
    assert not strip.hold.isHidden() and strip.clock.text() == "00:04.26"
    fraction = strip.hold.fraction
    strip.sync(3)
    assert 0 < fraction < strip.hold.fraction < 1
    strip.sync(6.5)
    assert strip.hold.isHidden() and strip.caption.mark is None
    strip.sync(8)
    assert strip.hold.isHidden()

    def label_delivery(d):
        panel = d.findChild(timing.VocalTiming)
        items = d.findChild(QListWidget)
        search = d.findChild(QLineEdit)
        assert not items.matches.deliveries
        assert panel.delivery.isVisible()

        def assign(sound, detail, *, cancel=False, clear=False):
            def choose():
                dialog = app.activeModalWidget()
                try:
                    assert isinstance(dialog, timing.vocal_delivery.DeliveryDialog)
                    if clear:
                        assert dialog.clear.isVisible()
                        dialog.clear.click()
                        return
                    dialog.sound.setCurrentText(sound)
                    dialog.detail.setText(detail)
                    assert dialog.apply.isEnabled()
                    if cancel:
                        dialog.reject()
                    else:
                        dialog.apply.click()
                except Exception:
                    failed.append(traceback.format_exc())
                    dialog.reject()
            QTimer.singleShot(30, choose)
            panel.delivery.click()
            d.activateWindow()
            QTest.qWait(20)

        search.setText("Ah!")
        assign("Sustained scream", "False cord")
        assert items.matches.deliveries.keys() == {1}
        assert panel.delivery.text() == "False cord"
        strip.sync(2)
        assert "Sustained scream" in strip.hold.text() and strip.hold.fraction > 0
        items.setCurrentRow(2)
        assert not panel.held and panel.delivery.text() == "Label…"
        assign("Guttural grunt", "Breakdown callout")
        assert items.matches.deliveries.keys() == {1, 2}
        assert items.matches.holds.keys() == {1}
        assert items.item(1).text().endswith("Ah!") and "scream" not in items.item(1).text()
        strip.sync(8.5)
        assert "Guttural grunt" in strip.hold.text() and strip.hold.fraction is None
        search.setText("false cord")
        assert items.hits == [1] and panel.held
        search.setText("callout")
        assert items.hits == [2] and not panel.held
        assign("Other", "Changed", cancel=True)
        assert items.matches.deliveries[2].name == "Guttural grunt"
        # Labels survive a spelling change and a cue moved within the hold.
        other = QSettings(config.fileName(), QSettings.Format.IniFormat)
        rows = [guide.Line(1.25, "Oh!"), guide.Line(7.84, "Oh!")]
        labels = timing.vocal_delivery.describe(other, activity, rows, guide.held_words(rows, activity))
        assert labels[1.25].name == "Sustained scream" and labels[7.84].name == "Guttural grunt"
        assign("", "", clear=True)
        assert items.hits == [] and panel.isHidden()
        search.clear()
        assert items.matches.deliveries.keys() == {1}

    modal(window.showLyrics, label_delivery)
    strip.reset()
    strip.loaded(voice, activity)
    assert not strip.holds
    # A phrase needs word evidence. Neither a simultaneous backing response
    # nor a continuous run across several words may borrow the lead hold.
    row = guide.Line(.2, "Stay here", ((.2, .95, 0, 4), (1., 5.96, 5, 9)))
    assert guide.held_words([row], activity)[.2][0].mark == (5, 9)
    assert not guide.held_words([guide.Line(1., "Stay here")], activity)
    assert not guide.held_words([guide.Line(1., "(Ah)")], activity)
    assert not guide.held_words([guide.Line(1., "Ah"), guide.Line(3., "Oh")], activity)

    def edit(d):
        panel = d.findChild(timing.VocalTiming)
        assert panel.isVisible() and panel.held
        assert d.lines.table.itemDelegateForColumn(2).holds.keys() == {1}
        d.lines.entry.selectAll()
        QTest.keyClicks(d.lines.entry, "Two words")
        wait_for(lambda: not panel.held)
        assert not d.lines.table.itemDelegateForColumn(2).holds
        while d.lines.editor.document().isUndoAvailable():
            d.lines.editor.undo()
        assert d.lines.entry.text() == "Ah!"
        wait_for(lambda: panel.held)
        d.lines.table.setCurrentCell(2, 2)
        assert not panel.held and panel.selected == 7.8
        panel.play.click()  # Closing the workspace must also stop the preview.

    with patch.object(window, "requestModels", return_value=None):
        modal(lambda: window.editVocals(at=4.26), edit)
    source(folder, 3)
    assert window.voiceReader.load(voice) is None
    wait_for(lambda: window.voiceReader.activity)
    assert window.voiceReader.activity.runs[0][0] >= 2.92
    assert window.voiceReader.activity.identity != activity.identity
    assert all(not e.name for e in timing.vocal_delivery.describe(
        config, window.voiceReader.activity, [guide.Line(1., "Ah!")], {}).values())
    voice.write_bytes(b"bad audio")
    assert window.voiceReader.load(voice) is None
    wait_for(lambda: not window.voiceReader.process)
    assert not window.voiceReader.activity
    source(folder, 2)
    window.voiceReader.load(voice)
    window.close()
    assert window.voiceReader.process is None
    print("Vocal timing, held-word search, preview, editor and sheet guide passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
