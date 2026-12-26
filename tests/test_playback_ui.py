"""The desktop player, waveform and previews using a silent SDL output."""

from array import array
import os
from pathlib import Path
import runpy
import sys
import tempfile
from unittest.mock import patch
import wave

os.environ.update(QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy")
from PyQt6.QtCore import QPoint, QSettings, QTimer, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLineEdit, QPushButton

src = Path(__file__).resolve().parents[1] / "Scorework"
sys.path.insert(0, str(src))
import audio_output
import playback


def wait(condition):
    for _ in range(500):
        if condition():
            return
        QTest.qWait(20)
    raise AssertionError("Playback did not reach the expected state.")


def exercise(folder):
    gui = runpy.run_path(str(src / "scorework"))
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(gui["STYLE"])
    # Odd-sized reads and successive compactions retain every transient and
    # the exact duration, without an unbounded PCM array in the player.
    peaks = playback.WavePeaks()
    pcm = array("h", ([0, 123, 1234, -32768] + [0] * 33) * 4300 + [16384])
    raw = pcm.tobytes()
    for offset in range(0, len(raw), 991):
        peaks.feed(raw[offset:offset + 991])
        assert len(peaks.bins) <= peaks.limit and len(peaks.pending) < peaks.span
    length, bins = peaks.result()
    assert length == len(pcm) / peaks.rate
    step = peaks.span // 2
    assert bins == tuple((max(map(abs, pcm[i:i+step])) / 32768) ** 0.65
                         for i in range(0, len(pcm), step))

    def settings():
        return QSettings(str(folder / "volume.ini"), QSettings.Format.IniFormat)

    volume = app.master_volume = playback.MasterVolume(settings(), app)
    assert volume.level == 100
    pair = array("f", [0.5, -0.25] * 512).tobytes()
    fade = array("f", audio_output.attenuate(pair, 100, 0))
    assert 0.49 < fade[0] < 0.5 and fade[-2] == 0
    assert all(a > b for a, b in zip(fade[::2], fade[2::2]))
    assert all(left == -2 * right for left, right in zip(fade[::2], fade[1::2]))
    player = gui["Player"]()
    player.resize(960, 105)
    player.show()
    player.activateWindow()
    second = playback.VolumeControl()
    second.show()
    control = player.volume
    slider = control.slider
    # A level stereo signal makes exact gain and channel balance observable.
    song = folder / "A song with spaces.wav"
    with wave.open(str(song), "wb") as track:
        track.setnchannels(2)
        track.setsampwidth(2)
        track.setframerate(48000)
        track.writeframes(array("h", [16384, -8192] * (48000 * 6)).tobytes())
    original = song.read_bytes()
    # A practice export takes one pass from the requested file, independent
    # of the master fader, with no overwrite or output on an empty range.
    clip = folder / "Practice 01.wav"
    with patch.object(playback.QFileDialog, "getSaveFileName") as pick:
        pick.return_value = ("", "")
        assert not playback.save_excerpt(player, song, 1, 2, folder, "Bars 1-2")
        pick.return_value = (str(song), "")
        assert "new name" in playback.save_excerpt(player, song, 1, 2, folder, "Bar 1")
        pick.return_value = (str(clip.with_suffix("")), "")
        volume.set_level(0)
        saved = playback.save_excerpt(player, song, 1.25, 2.0, folder, "Line")
        assert "0.75 s" in saved and clip.is_file(), saved
        volume.set_level(100)
        with wave.open(str(clip), "rb") as track:
            assert track.getparams()[:4] == (2, 2, 44100, 33075)
            track.setpos(16000)
            assert all(abs(n - expected) < 3 for n, expected in zip(
                array("h", track.readframes(1)), (16384, -8192)))
        pick.return_value = (str(folder / "Absent.wav"), "")
        assert not playback.save_excerpt(player, song, 20, 21, folder, "Line").startswith("Saved")
        assert not (folder / "Absent.wav").exists()
        assert not list(folder.glob(".scorework-clip-*")) and song.read_bytes() == original
    player.setTracks(song.name, [("Original", song), ("Another track", song)])
    wait(lambda: player.length > 0)
    player.activateWindow()
    QTest.qWait(50)
    wavebar = player.wave
    wavebar.setFocus(Qt.FocusReason.TabFocusReason)
    assert wavebar.keyboard_focus
    where = QPoint(wavebar.width() // 4, wavebar.height() // 2)
    QTest.mouseClick(wavebar, Qt.MouseButton.LeftButton, pos=where)
    assert not wavebar.keyboard_focus and 1.45 < player.pos < 1.55
    QTest.keyClick(wavebar, Qt.Key.Key_Right)
    assert wavebar.keyboard_focus and player.pos > 1.52
    QTest.mouseClick(wavebar, Qt.MouseButton.LeftButton, pos=where)
    assert not wavebar.keyboard_focus
    seeks = []
    wavebar.moved.connect(seeks.append)
    target = QPoint(wavebar.width() * 3 // 4, where.y())
    QTest.mouseMove(wavebar, target)
    assert not seeks and .74 < wavebar.preview < .76
    QTest.mousePress(wavebar, Qt.MouseButton.LeftButton, pos=where)
    QTest.mouseMove(wavebar, target)
    assert wavebar.dragging and not seeks and 1.45 < player.pos < 1.55
    QTest.keyClick(wavebar, Qt.Key.Key_Escape)
    QTest.mouseRelease(wavebar, Qt.MouseButton.LeftButton, pos=target)
    assert not seeks and not wavebar.dragging
    QTest.mousePress(wavebar, Qt.MouseButton.LeftButton, pos=where)
    QTest.mouseMove(wavebar, target)
    QTest.mouseRelease(wavebar, Qt.MouseButton.LeftButton, pos=target)
    assert len(seeks) == 1 and 4.45 < player.pos < 4.55
    QTest.mousePress(wavebar, Qt.MouseButton.LeftButton, pos=where)
    QTest.mouseRelease(wavebar, Qt.MouseButton.LeftButton, pos=QPoint(-30, where.y()))
    assert len(seeks) == 2 and player.pos == 0

    states = []
    def time_dialog():
        dialog = app.activeModalWidget()
        if dialog is None:
            return
        field = dialog.findChild(QLineEdit)
        accept = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Go")
        for value in ("0:78", "-1", "6.001", "0:01,525"):
            field.setText(value)
            states.append(accept.isEnabled())
        QTest.keyClick(field, Qt.Key.Key_Return)
        if dialog.isVisible():
            dialog.reject()

    QTimer.singleShot(20, time_dialog)
    QTest.keyClick(wavebar, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
    QTest.qWait(40)
    assert states == [False, False, False, True]
    assert len(seeks) == 3 and abs(player.pos - 1.525) < 1e-6
    QTimer.singleShot(20, lambda: app.activeModalWidget().reject())
    player.time.click()
    assert len(seeks) == 3
    # No contrasting rectangle around the slider track.
    shot = player.grab().toImage()
    corner = slider.mapTo(player, QPoint(3, 2)) * shot.devicePixelRatio()
    assert shot.pixelColor(corner) == shot.pixelColor(corner - QPoint(9, 0))
    QTest.mouseClick(slider, Qt.MouseButton.LeftButton, pos=slider.rect().center())
    assert 48 <= volume.level <= 51
    QTest.mousePress(slider, Qt.MouseButton.LeftButton, pos=slider.rect().center())
    target = QPoint(26, slider.height() // 2)
    QTest.mouseMove(slider, target)
    QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=target)
    assert 15 <= volume.level <= 25
    slider.setValue(24)
    QTest.keyClick(slider, Qt.Key.Key_Right)
    assert volume.level == second.slider.value() == 25
    assert control.percent.text() == "25%"

    emitted = []
    attenuate = audio_output.attenuate

    def observe(data, before, level):
        out = attenuate(data, before, level)
        if before == level:
            emitted.append((level, tuple(array("f", out[:8]))))
        return out

    with patch.object(audio_output, "attenuate", observe):
        try:
            player.toggle()
            session = player.run
            wait(lambda: (25, (0.125, -0.0625)) in emitted)
            start = player.pos
            QTest.mouseClick(control.mute, Qt.MouseButton.LeftButton)
            assert slider.value() == second.slider.value() == volume.level == 0
            assert "Unmute" in control.mute.accessibleName()
            volume.config.sync()
            restored = playback.MasterVolume(settings())
            assert restored.level == 0 and restored.restore == 25
            wait(lambda: (0, (0, 0)) in emitted and player.pos > start)
            emitted.clear()
            QTest.mouseClick(control.mute, Qt.MouseButton.LeftButton)
            assert slider.value() == second.slider.value() == volume.level == 25
            wait(lambda: (25, (0.125, -0.0625)) in emitted)
            assert session is player.run and not session.error
            QTest.mouseClick(second.mute, Qt.MouseButton.LeftButton)
            assert control.percent.text() == "0%"
            second.slider.setValue(50)
            wait(lambda: (50, (0.25, -0.125)) in emitted)
            assert session is player.run and volume.level == slider.value() == 50
            # Switch again before the first waveform has completed. Preserve
            # both play state and the unrounded position through the reload.
            player.track.setCurrentIndex(1)
            player.track.setCurrentIndex(0)
            wait(lambda: player.run and player.run is not session and player.run.position > start)
            assert volume.level == 50 and player.run.offset >= start
            player.track.setCurrentIndex(1)
            assert player.resumeAfterLoad
            player.play.click()
            wait(lambda: player.length)
            assert not player.run and player.pos >= start
            player.toggle()
            QTest.keyClick(wavebar, Qt.Key.Key_End)
            assert not player.run and player.pos == player.length
            player.toggle()
            assert player.run and player.run.offset == 0
            assert player.playRange(song, 1, 1.32, repeat=True, owner="sheet")
            first = player.run
            wait(lambda: player.run is not None and player.run is not first)
            assert player.run.offset == 1 and player.run.property("clipEnd") == 1.32
            assert player.run.property("repeatRange") == [str(song), 1]
            assert player.run.property("rangeOwner") == "sheet"
            player.speed.setCurrentIndex(1)
            slowed = player.run
            assert slowed.speed == 0.75
            assert slowed.property("repeatRange") == [str(song), 1]
            wait(lambda: player.run is not None and player.run is not slowed)
            assert player.run.offset == 1 and player.run.property("rangeOwner") == "sheet"
            player.track.setCurrentIndex(0)
            assert player.probe and player.barRange() == (1, 1.32)
            player.track.setCurrentIndex(1)
            wait(lambda: player.run is not None)
            assert player.barRange() == (1, 1.32) and player.run.speed == 0.75
            player.track.setCurrentIndex(0)
            player.play.click()
            wait(lambda: player.probe is None)
            assert player.run is None and player.barRange() is None
            player.pause()
            QTest.qWait(400)
            assert player.run is None
            assert player.playRange(song, 1, 1.32)
            player.speed.setCurrentIndex(2)
            assert player.run.property("clipEnd") == 1.32
            assert player.run.property("clipSource") == str(song)
            wait(lambda: player.run is None)
            assert player.pos == 1.32
            assert not player.playRange(song, player.length, player.length + 2, repeat=True)
            assert player.run is None
        finally:
            player.pause()

        emitted.clear()
        clip = playback.Playback(player, audio=original, duration=0.25)
        completed = []
        clip.completed.connect(completed.append)
        clip.start()
        try:
            wait(lambda: clip.isFinished() and completed)
            assert completed == [clip]
            assert not clip.error and abs(clip.position - 0.25) < 0.01, clip.error
            assert (50, (0.25, -0.125)) in emitted
        finally:
            clip.stop()
        # The worker may finish while another page is opening. Stopping a
        # preview before processing that event must cancel its UI callback.
        late = playback.Playback(player, audio=original, duration=0.06)
        late.completed.connect(completed.append)
        late.start()
        assert late.wait(5000)
        late.stop()
        QTest.qWait(20)
        assert completed == [clip]
    player.seek(.5)
    invalid = folder / "broken.wav"
    invalid.write_bytes(b"not audio")
    midi = folder / "notes.mid"
    midi.write_bytes(bytes.fromhex("4d546864 00000006 0000 0001 0060 4d54726b 00000004 00ff2f00"))
    playback.check_original(song, False)
    playback.check_original(midi, True)
    for path, is_midi in ((song, True), (midi, False), (invalid, False)):
        try:
            playback.check_original(path, is_midi)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Accepted wrong or invalid source {path}")
    player.track.addItem("Unreadable", str(invalid))
    player.track.addItem("Missing", str(folder / "missing.wav"))
    for index, reason in ((2, "Cannot read"), (3, "missing")):
        player.track.setCurrentIndex(index)
        wait(lambda: player.probe is None)
        assert reason in wavebar.message and wavebar.toolTip()
        assert not player.play.isEnabled() and not player.time.isEnabled()
    with patch.object(gui["host"], "media", return_value=str(folder / "missing-ffmpeg")):
        player.track.setCurrentIndex(0)
        wait(lambda: player.probe is None)
        assert "FFmpeg" in wavebar.toolTip()
    player.track.setCurrentIndex(1)
    wait(lambda: player.length)
    assert player.pos == 3 and not wavebar.message and not wavebar.toolTip()
    assert player.time.isEnabled() and player.play.isEnabled()
    player.track.setCurrentIndex(0)
    player.play.click()
    player.setTracks("New project", [("Original", song)])
    wait(lambda: player.length)
    assert player.pos == 0 and not player.run
    assert len(player.waveforms) == 1
    player.load()
    assert isinstance(player.probe, QTimer)
    wait(lambda: player.length)
    rebuilt = folder / "Preview.wav"
    rebuilt.write_bytes(original)
    player.setTracks("Updated preview", [("Sheet", rebuilt)])
    wait(lambda: player.length)
    assert player.length == 6
    with wave.open(str(rebuilt), "wb") as track:
        track.setnchannels(1)
        track.setsampwidth(2)
        track.setframerate(48000)
        track.writeframes(b"\0" * (2 * 48000))
    player.load()
    assert not isinstance(player.probe, QTimer)
    wait(lambda: player.length)
    assert player.length == 1 and not any(player.wave.samples)
    volume.config.sync()
    assert playback.MasterVolume(settings()).level == 50
    assert song.read_bytes() == original
    player.close()
    second.close()
    QTest.qWait(40)


with tempfile.TemporaryDirectory() as temp:
    exercise(Path(temp))
print("Waveform scrubbing, exact time, track switching, recovery, volume and live stereo output passed.")
