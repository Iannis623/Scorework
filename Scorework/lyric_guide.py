"""One optional line of timed lyrics above the editable sheet."""

from bisect import bisect_right
from dataclasses import dataclass
import json
import math

from PyQt6.QtCore import QPointF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QTextLayout
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy

import studio_ui as ui
import word_edits
from lyric_reference import time_text
from vocal_activity import follow_times
import vocal_delivery


def key(value):
    return "".join(word_edits.TOKEN.findall(value)).casefold().replace("’", "'")


def _details(path):
    try:
        if not path.is_symlink() and path.is_file() and path.stat().st_size <= 8 * 1024 * 1024:
            return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, OverflowError, RecursionError):
        pass
    return None


def timings(cue):
    """The clock for a lyric edit belongs to its own saved performance."""
    folder = cue.parent
    changes = []
    if word_edits.EDIT.fullmatch(cue.stem):
        meta = _details(cue.with_suffix(".json"))
        base = meta.get("base") if isinstance(meta, dict) else None
        if not isinstance(base, str) or not word_edits.BASE.fullmatch(base):
            return [], []
        folder = folder / base
        if folder.is_symlink():
            return [], []
        changes = meta.get("changes")
    rows = _details(folder / "Words.json")
    return rows if isinstance(rows, list) else [], changes if isinstance(changes, list) else []


def interval(row):
    try:
        a, b = float(row["start"]), float(row["end"])
        if 0 <= a < b < 600000:
            return a, b
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    return None


def cuts(changes):
    for change in changes:
        if not isinstance(change, dict) or not all(isinstance(change.get(k), str) for k in ("old", "new")):
            continue
        span = interval(change)
        if not span:
            continue
        old = [key(t) for t in word_edits.TOKEN.findall(change["old"])]
        new = [key(t) for t in word_edits.TOKEN.findall(change["new"])]
        if 1 <= len(old) <= 32 and 1 <= len(new) <= 32:
            yield span[0], span[1], old, new


def cue_words(rows, changes):
    """Match cuts by the old words and time. A backing line can shift line indices."""
    words = []
    for row in rows:
        if not isinstance(row, dict) or row.get("backing"):
            continue
        word = row.get("word")
        span = interval(row)
        if span and isinstance(word, str):
            words.extend((*span, key(t)) for t in word_edits.TOKEN.findall(word))
    words.sort(key=lambda word: word[0])
    if not changes or not words:
        return words
    starts = [w[0] for w in words]
    replaced = {}
    for a, b, old, new in cuts(changes):
        matches = []
        for i in range(bisect_right(starts, a - 1), bisect_right(starts, min(a + 1, b))):
            part = words[i:i + len(old)]
            if [w[2] for w in part] == old and part[-1][1] > a:
                matches.append((abs(a - part[0][0]) + abs(b - part[-1][1]), i))
        matches.sort()
        if not matches or (len(matches) > 1 and matches[1][0] < matches[0][0] + 0.1):
            continue
        replaced[matches[0][1]] = (len(old), [(a, b, t) for t in new])
    result = []
    i = 0
    while i < len(words):
        if i in replaced:
            count, replacement = replaced[i]
            result.extend(replacement)
            i += count
        else:
            result.append(words[i])
            i += 1
    return sorted(result, key=lambda w: w[0])


@dataclass
class Line:
    start: float
    text: str
    marks: tuple = ()

    def align(self, words, starts, until):
        """Use measured word times only if the *whole* displayed line agrees."""
        if not self.text or self.text.startswith("(") or len(self.text) > 4096:
            return
        tokens = list(word_edits.TOKEN.finditer(self.text))
        if not tokens:
            return
        wanted = [key(m[0]) for m in tokens]
        i = bisect_right(starts, self.start - 0.32)
        while i < len(words) and starts[i] < min(until, self.start + 0.45):
            matches = words[i:i + len(tokens)]
            if (len(matches) == len(tokens) and matches[-1][0] < until
                    and all(word == target for (_, _, word), target in zip(matches, wanted))):
                marks = []
                for (a, b, _), m in zip(matches, tokens):
                    # Several words in one rendered cut have one measured
                    # window. Highlight them together without inventing beats.
                    if marks and marks[-1][:2] == (a, b):
                        marks[-1] = (a, b, marks[-1][2], m.end())
                    else:
                        if marks and marks[-1][1] > a:
                            prev, _, left, right = marks[-1]
                            marks[-1] = (prev, a, left, right)
                        marks.append((a, b, m.start(), m.end()))
                self.marks = tuple(m for m in marks if m[1] > m[0])
                return
            i += 1


def timed_lines(cues, words, changes=(), *, align_attacks=True):
    by_time = {}
    for start, text in cues:
        text = text.strip()
        if not math.isfinite(start) or not 0 <= start < 600000:
            continue
        # A simultaneous lead takes precedence over a backing response.
        if not by_time.get(start) or text and not text.startswith("("):
            by_time[start] = text
    lines = [Line(t, by_time[t]) for t in sorted(by_time)]
    if words:
        starts = [w[0] for w in words]
        for i, line in enumerate(lines):
            line.align(words, starts, lines[i + 1].start if i + 1 < len(lines) else math.inf)
    if changes:
        # A reviewed cut may cross the old phrase boundary. If the rest
        # of its line no longer lines up, only the cut has a known time.
        times = [line.start for line in lines]
        partial = {}
        rendered = set()
        for a, b, _, new in cuts(changes):
            rendered.add(a)
            i = bisect_right(times, a) - 1
            if i < 0 or lines[i].marks or lines[i].text.startswith("("):
                continue
            if i + 1 < len(lines) and b > times[i + 1]:
                continue
            tokens = list(word_edits.TOKEN.finditer(lines[i].text))
            keys = [key(t[0]) for t in tokens]
            where = [n for n in range(len(keys)) if keys[n:n + len(new)] == new]
            if len(where) == 1:
                n = where[0]
                partial.setdefault(i, []).append((a, b, tokens[n].start(), tokens[n + len(new) - 1].end()))
        for i, marks in partial.items():
            marks.sort()
            if all(x[1] <= y[0] and x[3] <= y[2] for x, y in zip(marks, marks[1:])):
                lines[i].marks = tuple(marks)
        # A rendered cut can begin just before the written cue. Keep its
        # leading consonant when jumping to the first word. Only adjust the
        # guide for this particular take, never the saved lyric timestamps.
        if not align_attacks:
            return lines
        for i, line in enumerate(lines):
            if not line.marks:
                continue
            a, b, *_ = line.marks[0]
            if a in rendered and a < line.start < b:
                if i and (lines[i - 1].start >= a or any(m[1] > a for m in lines[i - 1].marks)):
                    continue
                line.start = a
    return lines


@dataclass(frozen=True)
class HeldWord:
    start: float
    end: float
    mark: tuple

    @property
    def duration(self):
        return self.end - self.start


def held_words(rows, activity):
    """Associate steady vocal sounds with unambiguous lead words, read-only.

    A late one-word cue can land well inside a growl. For a phrase, require
    aligned word times so a run across several syllables never labels one
    arbitrary word. A blank lyric remains an explicit stop.
    """
    result = {}
    if not activity or not activity.runs:
        return result
    for i, row in enumerate(rows):
        if not row.text or row.text.startswith("(") or len(row.text) > 4096:
            continue
        words = list(word_edits.TOKEN.finditer(row.text))
        single = len(words) == 1
        marks = ((row.start, row.start, *words[0].span()),) if single else row.marks
        following = rows[i + 1] if i + 1 < len(rows) else None
        until = following.start if following else activity.duration
        for j, (stamp, stop, lo, hi) in enumerate(marks):
            if not single and len(word_edits.TOKEN.findall(row.text[lo:hi])) != 1:
                continue
            prior = prior_end = None
            if i:
                previous = rows[i - 1]
                prior = max([previous.start] + [m[0] for m in previous.marks])
                prior_end = previous.marks[-1][1] if previous.marks else None
            limit = min(until, marks[j + 1][0]) if j + 1 < len(marks) else until
            held = activity.held(stamp, stop, limit, single=single,
                                 previous=prior, previous_end=prior_end)
            if held:
                result.setdefault(row.start, []).append(HeldWord(*held, (lo, hi)))
    return result


class Caption(QLabel):
    """Keep long lines on one row, scrolling only when a word would be cut."""

    mark = None
    upcoming = False
    offset = 0
    jump = pyqtSignal(float)

    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setAccessibleName("Sheet lyric line")
        self.line = None
        self.position = 0.0
        self.targets = []

    def display(self, text, mark, upcoming, line=None):
        if self.text() != text or self.line is not line:
            self.offset = 0
            self.line = line
            self.targets = []
            self.setText(text)
            self.setFocusPolicy(Qt.FocusPolicy.TabFocus if line else Qt.FocusPolicy.NoFocus)
            self.setCursor(Qt.CursorShape.PointingHandCursor if line else Qt.CursorShape.ArrowCursor)
            action = "Click or press Enter to jump to this line." if line else ""
            if line and line.marks:
                action = "Click a timed word to jump to it. Use Left and Right for words or Enter for the line."
            self.setToolTip((text + "\n" + action).strip())
            self.setAccessibleDescription(self.toolTip())
        self.mark = mark
        self.upcoming = upcoming
        self.update()

    def mousePressEvent(self, event):
        if self.line and event.button() == Qt.MouseButton.LeftButton:
            x = event.position().x()
            self.jump.emit(next((t for left, right, t in self.targets if left <= x < right), self.line.start))
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if self.line:
            if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Home):
                self.jump.emit(self.line.start)
                return
            if self.line.marks and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                times = [max(self.line.start, a) for a, *_ in self.line.marks]
                i = bisect_right(times, self.position + 0.001)
                if event.key() == Qt.Key.Key_Left:
                    # In a gap the last word has already ended.
                    on_word = self.mark is not None or (i > 0 and times[i - 1] > self.position)
                    i -= 2 if on_word else 1
                self.jump.emit(times[max(0, min(i, len(times) - 1))])
                return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        text = self.text()
        if not text:
            return
        layout = QTextLayout(text, self.font())
        if self.mark:
            start, end = self.mark
            color = QTextLayout.FormatRange()
            color.start = len(text[:start].encode("utf-16-le")) // 2
            color.length = len(text[start:end].encode("utf-16-le")) // 2
            color.format.setForeground(QColor("#91f1d0"))
            color.format.setBackground(QColor("#24463e"))
            layout.setFormats([color])
        layout.beginLayout()
        line = layout.createLine()
        line.setLineWidth(1e7)
        layout.endLayout()
        width = self.width()
        size = line.naturalTextWidth()
        x = (width - size) / 2
        if size > width:
            if self.mark:
                left, _ = line.cursorToX(color.start)
                right, _ = line.cursorToX(color.start + color.length)
                left, right = sorted((left, right))
                if left < self.offset or right > self.offset + width - 8:
                    self.offset = max(0, left - width * 0.18)
            self.offset = min(self.offset, size - width)
            x = -self.offset
        self.targets = []
        if self.line:
            for a, _, lo, hi in self.line.marks:
                left, _ = line.cursorToX(len(text[:lo].encode("utf-16-le")) // 2)
                right, _ = line.cursorToX(len(text[:hi].encode("utf-16-le")) // 2)
                self.targets.append((x + min(left, right), x + max(left, right), max(self.line.start, a)))
        painter = QPainter(self)
        painter.setPen(QColor("#afb9ce" if self.upcoming else "#eef0fa"))
        layout.draw(painter, QPointF(x, (self.height() - line.height()) / 2))
        if self.hasFocus():
            painter.setPen(QColor("#bba2ff"))
            painter.drawLine(1, self.height() - 1, self.width() - 2, self.height() - 1)
        painter.end()


class HoldProgress(QLabel):
    """Keep the original cue clock. Only the sound's progress is estimated."""

    def __init__(self):
        super().__init__()
        self.setObjectName("green")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setContentsMargins(0, 0, 0, 5)
        self.setAccessibleName("Vocal delivery and timing")
        self.fraction = 0.
        self.hide()

    def display(self, word, hold, seconds, delivery=None):
        if delivery and delivery.name:
            short = self.fontMetrics().elidedText(delivery.name, Qt.TextElideMode.ElideRight, 156)
            self.setText((short + "  " + delivery.duration).rstrip())
            description = (delivery.description + "  " + delivery.duration).rstrip()
        else:
            self.setText(f"Hold ≈ {hold.duration:.1f} s")
            description = f"{word} held for approximately {hold.duration:.1f} seconds"
        self.fraction = (seconds - hold.start) / hold.duration if hold else None
        self.setAccessibleDescription(description)
        self.setToolTip(description + "\nOpen Lyrics to hear the vocal or edit the label.")
        self.show()
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.fraction is None:
            return
        p = QPainter(self)
        p.fillRect(0, self.height() - 3, self.width(), 3, QColor("#42495d"))
        p.fillRect(0, self.height() - 3, round(self.width() * self.fraction), 3, QColor("#88ebcd"))
        p.end()


class LyricGuide(QFrame):
    jump = pyqtSignal(float)
    closeRequested = pyqtSignal()

    def __init__(self, config=None):
        super().__init__()
        self.config = config
        self.setObjectName("lyricGuide")
        self.setStyleSheet("QFrame#lyricGuide { background:#1b202c; border-radius:6px; }")
        row = QHBoxLayout(self)
        row.setContentsMargins(5, 2, 5, 2)
        row.setSpacing(7)

        def control(icon, label, slot):
            btn = ui.decorate(QPushButton(), icon)
            btn.setObjectName("quiet")
            btn.setAccessibleName(label)
            btn.setToolTip(label)
            btn.setStyleSheet("padding: 2px;")
            btn.setFixedSize(28, 27)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(slot)
            return btn

        self.previous = control("previous", "Previous lyric line", lambda: self.step(-1))
        self.next = control("next", "Next lyric line", lambda: self.step(1))
        self.clock = QLabel()
        self.clock.setObjectName("time")
        self.clock.setMinimumWidth(94)
        self.caption = Caption()
        self.caption.jump.connect(self.jump)
        self.hold = HoldProgress()
        self.dismiss = control("close", "Hide lyrics above the sheet", self.closeRequested.emit)
        row.addWidget(self.previous)
        row.addWidget(self.clock)
        row.addWidget(self.caption, 1)
        row.addWidget(self.hold)
        row.addWidget(self.next)
        row.addWidget(self.dismiss)
        self.reset()

    def reset(self):
        self.hide()
        self.times = []
        self.rows = []
        self.voiced = []
        self.voice = None
        self.holds = {}
        self.deliveries = {}
        self.hold.hide()
        self.state = None
        self.position = 0.0
        self.caption.display("", None, False)

    def set_lines(self, cues, details, voice=None, activity=None):
        self.reset()
        self.rows = timed_lines(cues, cue_words(*details), details[1])
        self.voice = voice
        self.times = [row.start for row in self.rows]
        self.voiced = [row.start for row in self.rows if row.text]
        self.set_activity(activity)
        if self.voiced:
            self.show()
            self.sync(0)

    def loaded(self, path, activity):
        if self.voice == path:
            self.set_activity(activity)
            self.sync(self.position)

    def set_activity(self, activity):
        self.holds = held_words(self.rows, activity)
        self.deliveries = vocal_delivery.describe(self.config, activity, self.rows, self.holds)
        self.display_times = follow_times(self.times, self.holds)
        self.display_voiced = [t for t, row in zip(self.display_times, self.rows) if row.text]
        self.state = None

    def step(self, direction):
        target = self.before if direction < 0 else self.after
        if target is not None:
            self.jump.emit(target)

    def sync(self, seconds):
        if not self.voiced:
            return
        self.position = seconds
        self.caption.position = seconds
        i = bisect_right(self.display_times, seconds + 0.0001) - 1
        current = self.rows[i] if i >= 0 else None
        active = current is not None and bool(current.text)
        n = bisect_right(self.display_voiced, seconds + 0.0001)
        before = n - 2 if active else n - 1
        self.before = self.voiced[before] if before >= 0 else None
        self.after = self.voiced[n] if n < len(self.voiced) else None
        mark = None
        if active:
            mark = next(((lo, hi) for a, b, lo, hi in current.marks if a <= seconds < b), None)
        # Keep the meter moving even when the highlighted word is unchanged.
        holds = self.holds.get(current.start, ()) if active else ()
        held = next((h for h in holds if h.start <= seconds < h.end), None)
        delivery = self.deliveries.get(current.start) if active else None
        if held:
            mark = held.mark
            tagged = delivery if delivery and delivery.interval == (held.start, held.end) else None
            self.hold.display(current.text[slice(*mark)], held, seconds, tagged)
        else:
            if delivery and delivery.name and not holds:
                # A short callout may last just a few frames. Leave its label
                # readable for the line without implying that it is sustained.
                self.hold.display(current.text, None, seconds, delivery)
            else:
                self.hold.hide()
            if any(h.mark == mark for h in holds):
                mark = None
        state = (i, mark)
        if self.state == state:
            return
        self.state = state
        self.previous.setEnabled(self.before is not None)
        self.next.setEnabled(self.after is not None)
        if not active and self.after is None:
            self.clock.setText("")
            self.caption.display("End of lyrics", None, True)
            return
        shown = current if active else self.rows[bisect_right(self.times, self.after) - 1]
        stamp = time_text(round(shown.start * 1000))
        self.clock.setText(stamp if active else "Next  " + stamp)
        self.caption.display(shown.text, mark, not active, shown)
