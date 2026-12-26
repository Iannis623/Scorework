"""Shared listening volume and local track playback for the Qt desktop."""

import array
import json
import math
import shutil
import sys
import wave
from pathlib import Path

from PyQt6.QtCore import (
    QEventLoop, QFile, QIODevice, QObject, QProcess, QSaveFile, QSettings, QSignalBlocker,
    QTemporaryDir, Qt, QThread, QTimer, pyqtSignal, pyqtSlot,
)
from PyQt6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QProgressDialog, QPushButton, QSlider, QStyle,
    QStyleOptionSlider, QWidget,
)

import platform_support as host
import studio_ui as ui
from audio_output import BLOCK, FRAME, Device


def waveform_key(path):
    """A replaced sheet preview can reuse its filename and duration."""
    decoder = shutil.which(host.media("ffmpeg"))
    if not decoder:
        return None  # The waveform cache must not mask missing playback tools.
    try:
        info = Path(path).stat()
    except OSError:
        return None
    return (path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, decoder)


class WavePeaks:
    """Summarize streaming mono PCM without retaining a recording in GUI memory."""

    rate = 2000
    limit = 6400

    def __init__(self):
        self.bins = []
        self.pending = b""
        self.bytes = 0
        self.span = 2

    def feed(self, chunk):
        self.bytes += len(chunk)
        raw = self.pending + chunk
        offset = 0
        while len(raw) - offset >= self.span:
            if len(self.bins) == self.limit:
                it = iter(self.bins)
                self.bins = [max(a, b) for a, b in zip(it, it)]
                self.span *= 2
            count = min((len(raw) - offset) // self.span, self.limit - len(self.bins))
            stop = offset + count * self.span
            values = array.array("h", raw[offset:stop])
            if sys.byteorder == "big":
                values.byteswap()
            step = self.span // 2
            self.bins.extend(max(map(abs, values[i:i + step])) for i in range(0, len(values), step))
            offset = stop
        self.pending = raw[offset:]

    def result(self):
        if not self.bytes or self.bytes % 2:
            return None
        peaks = self.bins.copy()
        if self.pending:
            tail = array.array("h", self.pending)
            if sys.byteorder == "big":
                tail.byteswap()
            peaks.append(max(map(abs, tail)))
        maximum = max(peaks) or 1
        return self.bytes / (2 * self.rate), tuple((p / maximum) ** 0.65 for p in peaks)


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


def save_excerpt(parent, source, start, end, folder, label):
    """Save one pass at source level and tempo, without modifying a project file."""
    if not source or not Path(source).is_file():
        return "Choose an available audio track first."
    if not (0 <= start < end and math.isfinite(end)):
        return "Choose a passage inside the track."
    source = Path(source).absolute()
    stem = f"{label} - {source.stem[:80]}"
    initial = Path(folder) / (stem + ".wav")
    i = 1
    while initial.exists():
        i += 1
        initial = Path(folder) / f"{stem} ({i}).wav"
    picked, _ = QFileDialog.getSaveFileName(
        parent, "Save audio clip", str(initial), "WAV audio (*.wav)",
        options=QFileDialog.Option.DontConfirmOverwrite,
    )
    if not picked:
        return ""
    target = Path(picked)
    if not target.suffix:
        target = target.with_suffix(".wav")
    if target.suffix.lower() != ".wav":
        return "Choose a WAV filename for the audio clip."
    if target.exists() or target.is_symlink():
        return "Choose a new name to keep the existing audio."
    # Encode on the destination volume. Even a failed or cancelled encode
    # leaves no partial file at the chosen path. QFile refuses clobbering.
    temp = QTemporaryDir(str(target.parent / ".scorework-clip-XXXXXX"))
    if not temp.isValid():
        return "Cannot create a clip in this folder. Choose a writable location."
    output = str(Path(temp.path()) / "clip.wav")
    progress = QProgressDialog("Saving audio clip…", "Cancel", 0, 0, parent)
    progress.setWindowTitle("Scorework")
    progress.setWindowModality(Qt.WindowModality.WindowModal)
    progress.setMinimumDuration(350)
    progress.setValue(0)
    loop = QEventLoop()
    decoder = QProcess()
    limit = QTimer(loop)
    limit.setSingleShot(True)
    limit.timeout.connect(loop.quit)
    progress.canceled.connect(loop.quit)
    decoder.finished.connect(loop.quit)
    decoder.errorOccurred.connect(loop.quit)
    decoder.start(host.media("ffmpeg"), [
        "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file",
        "-ss", str(start), "-i", str(source), "-t", str(end - start), "-vn", "-sn", "-dn",
        "-map_metadata", "-1", "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", "-n", output,
    ])
    if decoder.state() != QProcess.ProcessState.NotRunning:
        limit.start(120000)
        loop.exec()
    cancelled = progress.wasCanceled()
    progress.hide()
    progress.deleteLater()
    if decoder.state() != QProcess.ProcessState.NotRunning:
        decoder.kill()
        decoder.waitForFinished(2000)
        return "" if cancelled else "The selected track took too long to decode."
    if cancelled:
        return ""
    if decoder.error() == QProcess.ProcessError.FailedToStart:
        return "Check FFmpeg in Models → This computer → Run checks."
    if decoder.exitCode() or decoder.exitStatus() != QProcess.ExitStatus.NormalExit:
        return "Could not save this audio clip. Check the recording and the free disk space."
    try:
        with wave.open(output, "rb") as wav:
            length = wav.getnframes() / wav.getframerate()
    except (OSError, EOFError, wave.Error):
        length = 0
    if not length:
        return "No audio at this position. Choose a passage inside the track."
    if not QFile(output).rename(str(target)):
        return "Could not save the audio clip. Choose a different name or folder."
    return f"Saved {length:.2f} s as {target.name}"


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
    completed = pyqtSignal(object)

    def __init__(self, parent, path=None, *, audio=None, start=0, duration=None, speed=1):
        super().__init__(parent)
        self._stopped = False
        self.finished.connect(self._deliver)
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

    @pyqtSlot()
    def _deliver(self):
        # QThread.finished comes from the audio thread. Queue it to a real
        # QObject slot so Qt drops the event when a page closes. A Python
        # callback queued directly to a deleted preview can crash on Windows.
        if not self._stopped:
            self.completed.emit(self)

    def stop(self):
        self._stopped = True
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
