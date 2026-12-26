"""Small, asynchronous, local waveform for the selected lyric cut."""

from array import array
import math
from pathlib import Path
import platform_support as host
import studio_ui as ui
import sys

from PyQt6.QtCore import QProcess, QTimer, Qt, QRectF, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen


def peaks(data, count=1700):
    """Both channels contribute, including out-of-phase backing voices."""
    y = array("h")
    y.frombytes(data[: len(data) - len(data) % 4])
    if sys.byteorder != "little":
        y.byteswap()
    frames = len(y) // 2
    if not frames:
        return []
    size = min(count, frames)
    values = []
    for i in range(size):
        block = y[2 * (i * frames // size) : 2 * ((i + 1) * frames // size)]
        values.append(max(abs(min(block)), max(block)))
    scale = max(120, max(values))
    return [(v / scale) ** 0.64 for v in values]


def time_text(t):
    ms = round(1000 * t)
    return f"{ms // 60000}:{ms // 1000 % 60:02}.{ms % 1000:03}"


class CutWave(ui.Waveform):
    moved = pyqtSignal(float, float)
    audition = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setMinimumHeight(98)
        self.setMaximumHeight(128)
        self.setMouseTracking(True)
        self.setAccessibleName("Vocal cut waveform")
        self.setToolTip(
            "Drag either edge to trim. Drag the middle to move the cut. "
            "Left and Right nudge the active edge by 10 ms. Hold Shift for 1 ms. "
            "Press Space to listen."
        )
        self.setAccessibleDescription(self.toolTip())
        self.interval = None
        self.span = (0.0, 1.0)
        self.track = None
        self.duration = 0.0
        self.limits = (0.0, 1.0, 0.1)
        self.edge = 0
        self.drag = None
        self.samples = []
        self.status = "Choose a cut"
        self.process = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.read)
        self.playback = None
        self.cursor_timer = QTimer(self)
        self.cursor_timer.setInterval(30)
        self.cursor_timer.timeout.connect(self.update)

    def follow(self, playback=None, offset=0.0):
        """A trimmed in-memory clip starts at zero on its own playback clock."""
        self.playback = playback
        self.clip_offset = offset
        if playback is None:
            self.cursor_timer.stop()
        else:
            self.cursor_timer.start()
        self.update()

    def bind(self, path, a, b, duration):
        self.follow()
        self.drag = None
        self.track = path
        self.duration = duration
        self.interval = (a, b)
        self.edge = 0
        self.refresh()

    def refresh(self):
        if not self.interval:
            return
        a, b = sorted(self.interval)
        pad = max(0.78, min(1.7, 0.58 * (b - a)))
        # Restrict decoding to a local excerpt even for invalid typed fields.
        if b - a > 35:
            self.stop()
            self.samples = []
            self.status = "Choose a shorter cut to view its waveform"
            self.span = (max(0.0, a - pad), b + pad)
            self.update()
            return
        left = max(0.0, a - pad)
        right = min(self.duration, b + pad) if self.duration > 0 else b + pad
        right = max(right, left + 0.01)
        self.span = (left, right)
        self.stop()
        self.samples = []
        self.status = "Reading audio…"
        self.timer.start(65)
        self.update()

    def stop(self):
        self.timer.stop()
        p, self.process = self.process, None
        if p:
            if p.state() != QProcess.ProcessState.NotRunning:
                p.kill()
                p.waitForFinished(450)
            p.deleteLater()

    def read(self):
        if not self.track or not Path(self.track).is_file():
            self.status = "No audio available for this cut"
            self.update()
            return
        lo, hi = self.span
        self.process = p = QProcess(self)

        def done(*_):
            if self.process is not p:
                return
            self.process = None
            self.samples = peaks(bytes(p.readAllStandardOutput()))
            self.status = (
                "" if self.samples else "No waveform available. Enter the times above."
            )
            p.deleteLater()
            self.update()

        p.finished.connect(done)
        p.errorOccurred.connect(done)
        p.start(
            host.media("ffmpeg"),
            [
                "-nostdin",
                "-loglevel",
                "error",
                "-ss",
                str(lo),
                "-i",
                str(self.track),
                "-t",
                str(hi - lo),
                "-vn",
                "-ac",
                "2",
                "-ar",
                "12000",
                "-f",
                "s16le",
                "pipe:1",
            ],
        )

    def set_cut(self, a, b, earliest, latest, minimum):
        self.interval = (a, b)
        self.limits = (earliest, latest, minimum)
        lo, hi = self.span
        if not self.drag and (
            a < lo
            or b > hi
            or (self.status.startswith("Choose a shorter") and b - a <= 35)
        ):
            self.refresh()
        self.update()

    def pos_at(self, t):
        lo, hi = self.span
        return round(8 + (self.width() - 16) * (t - lo) / (hi - lo))

    def handle(self, x):
        if not self.interval:
            return None
        a, b = map(self.pos_at, self.interval)
        if min(abs(a - x), abs(b - x)) <= 12:
            return 0 if abs(a - x) <= abs(b - x) else 1
        if a < x < b:
            return 2
        return None

    def change(self, edge, a, b, delta):
        low, high, minimum = self.limits
        low = math.ceil(low * 1000 - 1e-6) / 1000
        high = math.floor(high * 1000 + 1e-6) / 1000
        if high - low < minimum:
            return
        if edge == 0:
            a = max(low, min(b - minimum, a + delta))
        elif edge == 1:
            b = min(high, max(a + minimum, b + delta))
        elif b - a <= high - low and b > a:
            delta = max(low - a, min(high - b, delta))
            a += delta
            b += delta
        self.moved.emit(round(a, 3), round(b, 3))

    def mousePressEvent(self, event):
        x = event.position().x()
        which = self.handle(x)
        if event.button() == Qt.MouseButton.LeftButton and which is not None:
            self.drag = (which, x, *self.interval)
            if which < 2:
                self.edge = which
            self.setFocus()
            self.update()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        x = event.position().x()
        if self.drag:
            which, origin, a, b = self.drag
            delta = (
                (x - origin) * (self.span[1] - self.span[0]) / max(1, self.width() - 16)
            )
            self.change(which, a, b, delta)
        else:
            which = self.handle(x)
            self.setCursor(
                Qt.CursorShape.SizeHorCursor
                if which in (0, 1)
                else Qt.CursorShape.OpenHandCursor
                if which == 2
                else Qt.CursorShape.ArrowCursor
            )

    def mouseReleaseEvent(self, event):
        if self.drag and event.button() == Qt.MouseButton.LeftButton:
            self.mouseMoveEvent(event)
            self.drag = None
            a, b = self.interval
            lo, hi = self.span
            if (a - lo < 0.08 and lo > 0) or (hi - b < 0.08 and hi < self.duration):
                self.refresh()
            self.update()
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, e):
        if self.interval and e.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            step = 0.001 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0.010
            self.change(
                self.edge,
                *self.interval,
                step * (-1 if e.key() == Qt.Key.Key_Left else 1),
            )
            self.update()
            return
        if self.interval and e.key() == Qt.Key.Key_Space:
            self.audition.emit()
            return
        super().keyPressEvent(e)

    def paintEvent(self, event):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.setPen(QPen(QColor("#9b82df" if self.keyboard_focus else "#34394b"), 1))
        p.setBrush(QColor("#13161f"))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 7, 7)
        if self.interval:
            a, b = self.interval
            left, right = map(self.pos_at, (a, b))
        else:
            left, right = -1, -1
        mid = h // 2 + 5
        if right > left:
            p.fillRect(
                max(1, left),
                23,
                max(0, min(right, w - 1) - max(1, left)),
                h - 37,
                QColor("#213938"),
            )
        p.setPen(QColor("#394151"))
        p.drawLine(8, mid, w - 8, mid)
        n = len(self.samples)
        if n:
            for x in range(8, w - 8, 2):
                start = (x - 8) * n // (w - 16)
                end = max(start + 1, (x - 6) * n // (w - 16))
                height = round(
                    max(self.samples[start:end], default=0) * (h - 41) * 0.46
                )
                p.setPen(QColor("#76e6c6" if left <= x <= right else "#8170ad"))
                p.drawLine(x, mid - height, x, mid + height)
        else:
            p.setPen(QColor("#c8cfe1"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.status)
        if not self.interval:
            return
        lo, hi = self.span
        if self.playback is not None:
            t = self.clip_offset + self.playback.position
            if lo <= t <= hi:
                x = self.pos_at(t)
                p.setPen(QPen(QColor("#ffffff"), 2))
                p.drawLine(x, 23, x, h - 14)
        p.setPen(QColor("#aaaec3"))
        span = hi - lo
        step = next(
            (
                v
                for v in (0.10, 0.20, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0)
                if v * w / span > 65
            ),
            10.0,
        )
        if span < 40:
            mark = math.ceil(lo / step) * step
            while mark <= hi:
                x = self.pos_at(mark)
                if 30 < x < w - 30:
                    p.drawLine(x, h - 16, x, h - 14)
                    p.drawText(
                        QRectF(x - 31, h - 14, 62, 14),
                        Qt.AlignmentFlag.AlignCenter,
                        f"{mark:.2f}".rstrip("0").rstrip("."),
                    )
                mark += step
        if b <= a or left < 0 or right > w:
            return
        for i, x in enumerate((left, right)):
            color = QColor(
                "#e2fff7" if self.hasFocus() and self.edge == i else "#73e3c2"
            )
            p.setPen(QPen(color, 2))
            p.drawLine(x, 23, x, h - 14)
            p.setBrush(color)
            p.drawRoundedRect(x - 4, mid - 10, 8, 20, 3, 3)
            p.setPen(QColor("#28394a"))
            p.drawLine(x, mid - 5, x, mid + 5)
        p.setPen(QColor("#a1dfca"))
        p.drawText(10, 16, "In  " + time_text(a))
        p.drawText(
            QRectF(w - 151, 0, 141, 23),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            "Out  " + time_text(b),
        )
        room = w - 260
        length = f"{b - a:.3f} s"
        hint = length + "   ·   Drag either edge to trim"
        metrics = p.fontMetrics()
        if metrics.horizontalAdvance(length) + 6 <= room:
            p.setPen(QColor("#e3e7f6"))
            p.drawText(
                QRectF(130, 0, room, 23),
                Qt.AlignmentFlag.AlignCenter,
                hint if metrics.horizontalAdvance(hint) + 6 <= room else length,
            )
