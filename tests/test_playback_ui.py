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
from PyQt6.QtCore import QPoint, QSettings, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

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
            player.track.setCurrentIndex(1)
            wait(lambda: player.run and player.run is not session and player.run.position > start)
            assert volume.level == 50
        finally:
            player.pause()

        emitted.clear()
        clip = playback.Playback(player, audio=original, duration=0.25)
        clip.start()
        try:
            wait(clip.isFinished)
            assert not clip.error and abs(clip.position - 0.25) < 0.01, clip.error
            assert (50, (0.25, -0.125)) in emitted
        finally:
            clip.stop()
    volume.config.sync()
    assert playback.MasterVolume(settings()).level == 50
    assert song.read_bytes() == original
    player.close()
    second.close()
    QTest.qWait(40)


with tempfile.TemporaryDirectory() as temp:
    exercise(Path(temp))
print("Waveform focus, shared master volume, mute, restore and live stereo output passed.")
