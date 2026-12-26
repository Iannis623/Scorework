"""A shared, read-only view of the voice behind a lyric line."""

import math
from pathlib import Path

from PyQt6.QtCore import QObject, QProcess, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

import lyric_guide
from lyric_reference import time_text
import platform_support as host
import playback
import studio_ui as ui
from vocal_activity import Activity
import vocal_delivery


def stamp(seconds):
    return time_text(round(seconds * 1000))


class VoiceReader(QObject):
    """Share one analysis between the lyric list, line editor and sheet."""

    ready = pyqtSignal(object, object)

    def __init__(self, parent):
        super().__init__(parent)
        self.config = parent.config
        self.key = self.activity = self.process = None

    def load(self, path):
        key = playback.waveform_key(path) if path and path.is_file() and not path.is_symlink() else None
        if not key:
            return None
        if key == self.key:
            return self.activity
        self.stop()
        self.key = key
        self.process = task = QProcess(self)

        def finish(*_):
            if self.process is not task:
                return
            self.process = None
            task.deleteLater()
            if playback.waveform_key(path) != key:
                return
            try:
                self.activity = Activity.decode(bytes(task.readAllStandardOutput()))
            except (TypeError, ValueError):
                self.key = None  # The worker may not be installed yet.
                return
            self.ready.emit(path, self.activity)

        task.finished.connect(finish)
        task.errorOccurred.connect(finish)
        worker = Path(__file__).with_name("vocal_activity.py")
        task.start(str(host.interpreter(host.app_dir())), ["-I", "-B", str(worker), str(path)])

    def stop(self):
        task, self.process = self.process, None
        self.key = self.activity = None
        if task:
            task.kill()
            task.waitForFinished(500)
            task.deleteLater()


class VocalWave(ui.Waveform):
    measured = pyqtSignal(object)
    audition = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Isolated vocal waveform")
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFixedHeight(90)
        self.setObjectName("time")
        self.setToolTip(
            "The purple line marks the lyric cue. The shaded region is the listening range.\n"
            "Drag to measure a different stretch of the original vocal. Esc resets the range.\n"
            "Left and Right adjust the end by 0.04 s. Hold Shift to adjust the start. Space plays."
        )
        self.span = (0., 1.)
        self.interval = self.drag = self.position = None
        self.peaks = b""
        self.cue = 0.

    def bind(self, activity, cue, span, interval):
        self.span = span
        self.cue = cue
        self.interval = interval
        a, b = span
        self.peaks = activity.peaks[round(100 * a):round(100 * b)]
        self.drag = None
        self.update()

    def pos_at(self, t):
        a, b = self.span
        return round(8 + (t - a) * (self.width() - 16) / (b - a))

    def at(self, event):
        a, b = self.span
        fraction = (event.position().x() - 8) / max(1, self.width() - 16)
        return min(b, max(a, round(a + fraction * (b - a), 2)))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag = self.at(event)

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            a, b = sorted((self.drag, self.at(event)))
            if b - a >= .04:
                self.measured.emit((a, b))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.mouseMoveEvent(event)
            self.drag = None

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.drag = None
            self.measured.emit(None)
        elif key in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.audition.emit()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            a, b = self.interval or self.span
            step = .04 if key == Qt.Key.Key_Right else -.04
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                a = min(b - .04, max(self.span[0], a + step))
            else:
                b = max(a + .04, min(self.span[1], b + step))
            self.measured.emit((a, b))
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setPen(QColor("#bba2ff" if self.keyboard_focus else "#353c50"))
        p.setBrush(QColor("#161923"))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 7, 7)
        font = self.font()
        font.setPixelSize(12)
        p.setFont(font)
        a, b = self.span
        width = self.width()
        left, right = map(self.pos_at, self.interval) if self.interval else (-2, -2)
        top, bottom = 22, self.height() - 22
        if self.interval:
            p.fillRect(left, top, max(1, right - left), bottom - top, QColor("#203d3b"))
        # Ruler in recording time, with labels sparse enough for a narrow window.
        step = next(s for s in (.5, 1, 2, 5, 10, 20, 30, 60, 120, 600, 7200)
                    if (width - 16) * s / (b - a) >= 66 or s == 7200)
        for i in range(math.ceil(a / step), math.ceil(b / step)):
            t = i * step
            x = self.pos_at(t)
            p.setPen(QColor("#465060"))
            p.drawLine(x, top, x, bottom + 3)
            text = f"{int(t // 60)}:{int(t % 60):02d}" + (".5" if t % 1 else "")
            offset = p.fontMetrics().horizontalAdvance(text) // 2
            p.setPen(QColor("#afb9ce"))
            p.drawText(max(5, min(width - 5 - offset * 2, x - offset)), bottom + 16, text)
        mid = (top + bottom) // 2
        count = max(1, (width - 16) // 3)
        total, peak = len(self.peaks), max(24, max(self.peaks, default=0))
        for i in range(count):
            begin = i * total // count
            level = max(self.peaks[begin:max(begin + 1, (i + 1) * total // count)], default=0)
            size = round(level * (mid - top - 2) / peak)
            x = 9 + 3 * i
            selected = left <= x <= right
            p.setPen(QPen(QColor("#88ebcd" if selected else "#79859e"), 2))
            p.drawLine(x, mid - size, x, mid + size)
        if self.interval:
            p.setPen(QColor("#88ebcd"))
            for x in (left, right):
                p.drawLine(x, top, x, bottom)
            p.drawLine(left, top, right, top)
        cue = self.pos_at(self.cue)
        p.setPen(QPen(QColor("#c8b3ff"), 2))
        p.drawLine(cue, top - 3, cue, bottom)
        tag = "Cue " + stamp(self.cue)
        w = p.fontMetrics().horizontalAdvance(tag)
        tag_x = max(6, min(width - w - 6, cue - w // 2))
        p.drawText(tag_x, top - 6, tag)
        if self.interval:
            p.setPen(QColor("#afb9ce"))
            hint = "Drag to measure"
            hint_x = width - p.fontMetrics().horizontalAdvance(hint) - 9
            if tag_x + w + 12 < hint_x:
                p.drawText(hint_x, top - 6, hint)
            delta = self.cue - self.interval[0]
            early = f"Starts ≈ {delta:.1f} s before cue"
            if delta >= .3 and p.fontMetrics().horizontalAdvance(early) + 22 < tag_x:
                p.setPen(QColor("#88ebcd"))
                p.drawText(9, top - 6, early)
        if self.position is not None and a <= self.position <= b:
            x = self.pos_at(self.position)
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.drawLine(x, top - 2, x, bottom + 2)
        p.end()


class VocalTiming(QWidget):
    """A preview of the source voice, independent of the selected mix."""

    holdsChanged = pyqtSignal()

    def __init__(self, reader, path, player, playhead):
        super().__init__()
        self.hide()
        self.path, self.player, self.playhead = path, player, playhead
        self.clip = self.selected = self.held = self.automatic = None
        self.backing = False
        self.rows, self.holds, self.deliveries = {}, {}, {}
        self.reader, self.activity = reader, None
        reader.ready.connect(self.loaded)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        bar = QHBoxLayout()
        self.bar = bar
        bar.setSpacing(10)
        layout.addLayout(bar)
        generated = path and path.name == "Singing.flac"
        edited = generated and path.parent.name.startswith("Lyric edit ")
        self.source_text = ("Edited vocal   ·" if edited else
                            "Generated vocal   ·" if generated else "Isolated vocal   ·")
        self.source = QLabel(self.source_text)
        self.source.setToolTip("Separate singing from this take" if generated else "Voice isolated from the original recording")
        self.source.setObjectName("sub")
        bar.addWidget(self.source)
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setObjectName("green")
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(self.label, 1)
        self.delivery = ui.decorate(QPushButton("Label…"), "edit", size=14)
        self.delivery.clicked.connect(self.edit_delivery)
        self.delivery.setObjectName("small")
        self.delivery.setAutoDefault(False)
        self.delivery.setCursor(Qt.CursorShape.PointingHandCursor)
        bar.addWidget(self.delivery)
        self.clock = QLabel()
        self.clock.setObjectName("time")
        bar.addWidget(self.clock)
        self.reset = ui.decorate(QPushButton(), "undo", size=15)
        self.reset.setAccessibleName("Reset vocal selection")
        self.reset.setToolTip("Reset the selection to the automatic range")
        self.reset.clicked.connect(lambda: self.measure(None))
        self.play = QPushButton()
        self.play.clicked.connect(self.listen)
        for button in (self.reset, self.play):
            button.setAutoDefault(False)
            button.setObjectName("small")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            bar.addWidget(button)
        self.wave = VocalWave()
        self.wave.measured.connect(self.measure)
        self.wave.audition.connect(self.listen)
        layout.addWidget(self.wave)
        self.timer = QTimer(self)
        self.timer.setInterval(45)
        self.timer.timeout.connect(self.sync)

    def loaded(self, path, activity):
        if path == self.path:
            self.activity = activity
            self.refresh()

    def set_lines(self, cues, details):
        if self.activity is None and cues:
            self.activity = self.reader.load(self.path)
        if not self.path or (not self.activity and not self.reader.process):
            return
        lines = lyric_guide.timed_lines(cues, lyric_guide.cue_words(*details), details[1], align_attacks=False)
        self.rows = {line.start: line for line in lines}
        self.ends = {line.start: following.start for line, following in zip(lines, lines[1:])}
        self.refresh()

    def refresh(self):
        rows = list(self.rows.values())
        self.holds = lyric_guide.held_words(rows, self.activity)
        self.deliveries = vocal_delivery.describe(self.reader.config, self.activity, rows, self.holds)
        self.holdsChanged.emit()
        self.select(self.selected, backing=self.backing, force=True)

    def edit_delivery(self):
        event = self.deliveries.get(self.selected)
        if not event or self.backing:
            return
        self.stop()
        self.player.pause()
        dialog = vocal_delivery.DeliveryDialog(self, self.reader.config, event, self.rows[self.selected])
        try:
            if ui.present(dialog, "Vocal delivery"):
                self.reader.ready.emit(self.path, self.activity)
        finally:
            dialog.deleteLater()

    def delivery_text(self):
        event = self.deliveries.get(self.selected)
        if not event or self.backing or not self.reset.isHidden():
            self.source.setText(self.source_text)
            return
        name = event.detail or event.caption or "Label…"
        # Leave space for the duration and both times, even with large text.
        metrics = self.delivery.fontMetrics()
        space = (self.width() - 40 - self.label.sizeHint().width()
                 - self.clock.sizeHint().width() - self.play.sizeHint().width() - 46)
        full = self.source.fontMetrics().horizontalAdvance(self.source_text)
        compact = space < full + metrics.horizontalAdvance(name)
        self.bar.setSpacing(6 if compact else 10)
        if compact:
            space += 16
        self.source.setText("Vocal  ·" if compact and self.path.name != "Singing.flac" else self.source_text)
        limit = min(265, max(44, space - self.source.sizeHint().width()))
        short = metrics.elidedText(name, Qt.TextElideMode.ElideRight, limit)
        self.delivery.setText(short.replace("&", "&&"))
        tip = ("Edit vocal delivery · " + event.description if event.name
               else "Label how this vocal sounds, such as a scream or grunt")
        self.delivery.setToolTip(tip)
        self.delivery.setAccessibleName(tip)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.delivery_text()

    def select(self, seconds, *, backing=False, force=False):
        if seconds == self.selected and backing == self.backing and not force:
            return
        self.stop()
        self.selected, self.backing = seconds, backing
        self.held = self.automatic = None
        row, audio = self.rows.get(seconds), self.activity
        if not row or not row.text or not audio or seconds >= audio.duration - .04:
            self.hide()
            return
        until = min(self.ends.get(seconds, audio.duration), audio.duration)
        event = self.deliveries.get(seconds) if not backing else None
        if event:
            self.held = max(self.holds.get(seconds, ()), key=lambda h: h.duration, default=None)
            self.automatic = event.interval
        start, end = self.automatic or (seconds, min(until, seconds + 10))
        pad = max(.85, min(2, (end - start) * .22))
        if not self.automatic and row.marks:
            end = min(end, row.marks[-1][1])
        span = max(0., min(start, seconds) - pad), min(audio.duration, max(seconds + .5, end) + pad)
        self.wave.bind(audio, seconds, span, self.automatic)
        self.measure(None)
        self.sync()
        self.show()

    def measure(self, interval):
        self.stop()
        self.wave.interval = interval or self.automatic
        self.reset.setVisible(interval is not None)
        event = self.deliveries.get(self.selected) if not self.backing else None
        self.delivery.setVisible(event is not None and interval is None)
        self.action = "Hear range" if interval else "Hear hold" if self.held else "Hear voice"
        self.play.setText(self.action)
        self.play.setToolTip("Listen to the vocal in this range, without the band")
        ui.decorate(self.play, "play", size=14)
        if self.wave.interval:
            a, b = self.wave.interval
            if interval:
                text = f"{b - a:.2f} s selected"
            elif event and event.name:
                text = event.duration
            elif self.held:
                text = f"Held for ≈ {b - a:.1f} s"
            else:
                text = f"Duration ≈ {b - a:.2f} s"
            self.clock.setText(f"{stamp(a)} – {stamp(b)}")
        else:
            text = "Drag to measure"
            self.clock.clear()
        self.label.setText(text)
        self.delivery_text()
        self.label.setToolTip("An estimate from the isolated voice. Drag the waveform to measure. "
                              "Listening and measuring leave lyric times unchanged.")
        description = event.description if event else ""
        self.wave.setAccessibleDescription(" ".join((description, text, self.clock.text(), self.wave.toolTip())))
        self.wave.update()

    def listen(self):
        if self.clip:
            self.stop()
            return
        self.player.pause()
        a, b = self.wave.interval or self.wave.span
        self.clip = playback.Playback(self, self.path, start=a, duration=b - a,
                                      speed=self.player.speed.currentData())
        self.clip.completed.connect(self.heard)
        self.clip.start()
        self.play.setText("Stop")
        ui.decorate(self.play, "pause", size=14)

    def heard(self, clip):
        if self.clip is clip:
            self.stop()
            if clip.error:
                self.label.setText("Could not play vocal")
                self.label.setToolTip(clip.error[-200:])

    def stop(self):
        if self.clip:
            clip, self.clip = self.clip, None
            clip.stop()
            self.play.setText(self.action)
            ui.decorate(self.play, "play", size=14)
            self.sync()

    def sync(self):
        pos = self.clip.position if self.clip else self.playhead() if self.player.run else None
        if pos != self.wave.position:
            self.wave.position = pos
            self.wave.update()

    def showEvent(self, event):
        self.timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self.stop()
        self.timer.stop()
        super().hideEvent(event)
