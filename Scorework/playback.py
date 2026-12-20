"""Shared listening volume and local track playback for the Qt desktop."""

from PyQt6.QtCore import QObject, QProcess, QSettings, QSignalBlocker, Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QPushButton, QSlider, QStyle,
    QStyleOptionSlider, QWidget,
)

import platform_support as host
import studio_ui as ui
from audio_output import BLOCK, FRAME, Device


def settings():
    if host.WINDOWS:
        return QSettings(str(host.app_dir() / "settings.ini"), QSettings.Format.IniFormat)
    return QSettings("Scorework", "Studio")


class MasterVolume(QObject):
    """One listening level across tracks, projects and modal editors."""

    changed = pyqtSignal(int)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = config
        self.level = self._read("playback/volume", 100)
        self.restore = self.level or self._read("playback/restoreVolume", 100) or 100

    def _read(self, key, default):
        try:
            return max(0, min(100, int(self.config.value(key, default))))
        except (ValueError, TypeError):
            return default

    def set_level(self, value):
        value = max(0, min(100, int(value)))
        if self.level == value:
            return
        if value == 0:
            self.restore = self.level
            self.config.setValue("playback/restoreVolume", self.restore)
        self.level = value
        self.config.setValue("playback/volume", value)
        self.changed.emit(value)

    def toggle(self):
        self.set_level(0 if self.level else self.restore)


def master():
    app = QApplication.instance()
    if not hasattr(app, "master_volume"):
        app.master_volume = MasterVolume(settings(), app)
    return app.master_volume


class VolumeSlider(QSlider):
    def mousePressEvent(self, event):
        # A click on the track should set the level directly and start a drag.
        if event.button() == Qt.MouseButton.LeftButton:
            option = QStyleOptionSlider()
            self.initStyleOption(option)
            handle = self.style().subControlRect(
                QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, self
            )
            if not handle.contains(event.pos()):
                self.setValue(QStyle.sliderValueFromPosition(
                    self.minimum(), self.maximum(), event.pos().x() - handle.width() // 2,
                    self.width() - handle.width(), option.upsideDown,
                ))
        super().mousePressEvent(event)


class VolumeControl(QWidget):
    def __init__(self):
        super().__init__()
        self.master = master()
        self.speaker_icon = None
        self.setObjectName("clear")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        self.mute = QPushButton()
        self.mute.setObjectName("quiet")
        self.mute.setAutoDefault(False)
        self.mute.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.mute.setFixedSize(28, 26)
        self.mute.setStyleSheet("QPushButton#quiet {padding: 0;}")
        self.mute.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mute.clicked.connect(self.master.toggle)
        layout.addWidget(self.mute)
        self.slider = VolumeSlider(Qt.Orientation.Horizontal)
        self.slider.setObjectName("masterVolume")
        self.slider.setRange(0, 100)
        self.slider.setFixedSize(110, 26)
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.slider.setAccessibleName("Master volume")
        self.slider.setToolTip("Master volume for all Scorework playback and previews. Saved audio stays unchanged.")
        self.slider.setAccessibleDescription(self.slider.toolTip())
        self.slider.valueChanged.connect(self.master.set_level)
        layout.addWidget(self.slider)
        self.percent = QLabel()
        self.percent.setObjectName("time")
        self.percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.percent.setFixedWidth(36)
        self.percent.setBuddy(self.slider)
        layout.addWidget(self.percent)
        self.master.changed.connect(self.refresh)
        self.refresh(self.master.level)

    def refresh(self, level):
        with QSignalBlocker(self.slider):
            self.slider.setValue(level)
        self.percent.setText(f"{level}%")
        icon = "muted" if not level else "quiet" if level < 50 else "volume"
        if self.speaker_icon == icon:
            return
        self.speaker_icon = icon
        text = "Mute playback" if level else f"Unmute playback at {self.master.restore}%"
        self.mute.setToolTip(text)
        self.mute.setAccessibleName(text)
        ui.decorate(self.mute, icon, size=19)


class Playback(QThread):
    """Decode locally, pacing the decoder from SDL instead of buffering a whole song."""

    RATE = 48000

    def __init__(self, parent, path=None, *, audio=None, start=0, duration=None, speed=1):
        super().__init__(parent)
        self.audio = audio
        self.position = self.offset = start
        self.speed = speed
        self.error = ""
        self.volume = master()
        self.args = [
            "-nostdin", "-v", "error",
            "-protocol_whitelist", "pipe" if audio is not None else "file",
            *(["-ss", str(start)] if start else []),
            *(["-t", str(duration)] if duration is not None else []),
            "-i", "pipe:0" if audio is not None else str(path),
            "-vn", "-sn", "-dn",
            *(["-af", f"atempo={speed}"] if speed != 1 else []),
            "-ac", "2", "-ar", str(self.RATE), "-f", "f32le", "pipe:1",
        ]

    def stop(self):
        self.requestInterruption()
        self.wait()
        self.deleteLater()

    def run(self):
        # All blocking calls run off the UI thread. Only this thread touches
        # the decoder and device. The GUI publishes the level as an integer.
        decoder = QProcess()
        device = None
        try:
            decoder.start(host.media("ffmpeg"), self.args)
            if not decoder.waitForStarted(2000):
                raise RuntimeError(decoder.errorString())
            if self.audio is not None:
                decoder.write(self.audio)
            decoder.closeWriteChannel()
            sent = 0
            pending = b""
            while not self.isInterruptionRequested():
                queued = device.queued() if device else 0
                self.position = self.offset + (sent - queued) * self.speed / self.RATE
                if queued >= 3 * BLOCK:
                    self.msleep(4)
                    continue
                if not decoder.bytesAvailable():
                    if decoder.state() == QProcess.ProcessState.NotRunning:
                        if queued:
                            self.msleep(4)
                            continue
                        if decoder.exitCode() or decoder.exitStatus() == QProcess.ExitStatus.CrashExit:
                            self.error = host.playback_error(decoder.readAllStandardError()) or "Audio decoding failed."
                        break
                    decoder.waitForReadyRead(40)
                    continue
                pending += bytes(decoder.read(BLOCK * FRAME - len(pending)))
                frames = len(pending) // FRAME
                if frames:
                    if device is None:
                        device = Device(self.RATE)
                    device.write(pending[:frames * FRAME], self.volume.level)
                    pending = pending[frames * FRAME:]
                    sent += frames
        except Exception as exc:
            self.error = str(exc) or "Could not play this audio."
        finally:
            if decoder.state() != QProcess.ProcessState.NotRunning:
                decoder.kill()
                decoder.waitForFinished(800)
            if device:
                device.close()
