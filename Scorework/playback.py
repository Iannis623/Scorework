"""Shared listening volume and local track playback for the Qt desktop."""

import json
from pathlib import Path

from PyQt6.QtCore import (
    QEventLoop, QIODevice, QObject, QProcess, QSaveFile, QSettings, QSignalBlocker, Qt, QThread,
    QTimer, pyqtSignal,
)
from PyQt6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QPushButton, QSlider, QStyle,
    QStyleOptionSlider, QWidget,
)

import platform_support as host
import studio_ui as ui
from audio_output import BLOCK, FRAME, Device


def check_original(path, midi):
    """Check that the chosen original is usable before saving its location."""
    if not path.is_file():
        raise ValueError("Select an existing file.")
    if midi:
        with path.open("rb") as stream:
            header = stream.read(14)
        if (path.suffix.lower() not in (".mid", ".midi") or len(header) != 14
                or not header.startswith(b"MThd") or not int.from_bytes(header[10:12], "big")):
            raise ValueError("Choose the original MIDI file for this project.")
        return
    if path.suffix.lower() in (".mid", ".midi"):
        raise ValueError("Choose the original audio recording for this project.")
    decoder = QProcess()
    # Keep processing Qt's Windows events while FFmpeg opens the file. A
    # blocking wait here can stall the decoder. Defer clicks until we return
    # so another project cannot replace the one being linked.
    loop = QEventLoop()
    limit = QTimer(loop)
    limit.setSingleShot(True)
    limit.timeout.connect(loop.quit)
    decoder.finished.connect(loop.quit)
    decoder.errorOccurred.connect(loop.quit)
    decoder.start(host.media("ffmpeg"), [
        "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-i", str(path),
        "-vn", "-t", "0.05", "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1",
    ])
    if decoder.state() != QProcess.ProcessState.NotRunning:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            limit.start(5000)
            loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        finally:
            QApplication.restoreOverrideCursor()
    if decoder.error() == QProcess.ProcessError.FailedToStart:
        raise ValueError("Check FFmpeg in Models → This computer → Run checks.")
    if decoder.state() != QProcess.ProcessState.NotRunning:
        decoder.kill()
        decoder.waitForFinished(500)
        raise ValueError("The recording took too long to open. Check that the file is available locally.")
    if (decoder.exitCode() or decoder.exitStatus() != QProcess.ExitStatus.NormalExit
            or not decoder.readAllStandardOutput()):
        raise ValueError("Scorework could not read audio from this file. Choose the original recording.")


def link_original(folder, original, replacement):
    """Keep edits made since opening the project. Replace only the stored source."""
    path = folder / "Session.json"
    if path.is_symlink():
        raise ValueError("Open the folder containing the original Session.json file.")
    data = json.loads(path.read_text(encoding="utf-8"))
    options = data.get("options") if isinstance(data, dict) else None
    if (not isinstance(options, dict) or not isinstance(options.get("source"), str)
            or Path(options["source"]) != original):
        raise ValueError("The project source changed. Reopen this project before linking a file.")
    options["source"] = str(replacement)
    if original == replacement:
        return data
    payload = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False).encode("utf-8")
    saved = QSaveFile(str(path))
    if not saved.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(saved.errorString())
    if saved.write(payload) != len(payload) or not saved.commit():
        raise OSError(saved.errorString())
    return data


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
