"""Linked, line-aligned current and result editors for Match lyrics."""

from difflib import SequenceMatcher
import re

from PyQt6.QtCore import QEvent, QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QActionGroup, QColor, QFontMetrics, QKeySequence, QPainter, QShortcut, QTextCursor, QTextFormat
from PyQt6.QtWidgets import (
    QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

import playback
import studio_ui as ui
import word_edits
from lyric_editor import ReviewSplitter
from lyric_reference import TimedDraft
from vocal_workspace import utf16_length


_WORD = re.compile(r"\w+(?:['’]\w+)*|[^\w\s]")


class ReviewAudio(QWidget):
    """Audition one line or a continuous selection in the pending result."""

    def __init__(self, dialog, tracks, player, message):
        super().__init__(dialog)
        self.setObjectName("clear")
        self.player = player
        self.message = message
        self.clip = self.span = None
        self.several = False
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.play = QPushButton("Play line")
        self.play.clicked.connect(self.toggle)
        self.options = ui.split_options(row, self.play, "Line playback options")
        fm = self.play.fontMetrics()
        self.play.setMinimumWidth(max(fm.horizontalAdvance(t + " lines") for t in ("Play", "Loop", "Stop")) + 24)
        self.menu = self.options.menu()
        self.loop = self.menu.addAction("Repeat selection")
        self.loop.setCheckable(True)
        self.loop.toggled.connect(self.describe)

        def choices(title, entries):
            self.menu.addSection(title)
            group = QActionGroup(self.menu)
            for i, (name, value) in enumerate(entries):
                action = self.menu.addAction(name)
                action.setData(value)
                action.setCheckable(True)
                group.addAction(action)
                action.setChecked(i == 0)
            group.triggered.connect(self.changed)
            return group

        self.source = choices("Listen to", tracks)
        self.rate = choices("Playback speed", (("1×", 1.0), ("0.85×", 0.85), ("0.7×", 0.7)))
        self.key = QShortcut(QKeySequence("Ctrl+Space"), dialog, activated=self.toggle)
        self.key.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.key.setEnabled(False)
        dialog.finished.connect(self.stop)
        self.hide()

    def offer(self, draft, lines):
        span = None
        if lines and self.source.checkedAction():
            # A disjoint table selection should never silently play a long
            # stretch of unrelated music between the selected lines.
            if len(lines) == 1 or lines == [i for i in draft.cues() if lines[0] <= i <= lines[-1]]:
                span = word_edits.audition_span(
                    draft.result()[0], draft.output_index(lines[0]), draft.output_index(lines[-1])
                )
        if span != self.span:
            self.stop()
        self.span = span
        self.several = len(lines) > 1
        self.setVisible(span is not None)
        self.key.setEnabled(span is not None)
        self.describe()

    def describe(self):
        if not self.source.checkedAction():
            return
        what = "lines" if self.several else "line"
        verb = "Stop" if self.clip is not None else "Loop" if self.loop.isChecked() else "Play"
        self.play.setText(f"{verb} {what}")
        source = self.source.checkedAction().text()
        speed = self.rate.checkedAction().text()
        mode = "Repeat" if self.loop.isChecked() else "Play once"
        info = f"{source}  ·  {speed}  ·  {mode}"
        self.play.setToolTip(info + "\nCtrl+Space plays or stops the selection using the times in Result.")
        self.play.setAccessibleDescription(self.play.toolTip())
        self.options.setToolTip("Change track, speed or repeat\n" + info)
        self.options.setAccessibleDescription(self.options.toolTip())

    def changed(self):
        if self.clip is not None:
            self.stop()
            self.toggle()
        self.describe()

    def toggle(self):
        if self.clip is not None:
            self.stop()
            return
        if self.span is None:
            return
        if self.player is not None:
            self.player.pause()
        start, length = self.span
        self.clip = clip = playback.Playback(
            self, self.source.checkedAction().data(), start=start, duration=length,
            speed=self.rate.checkedAction().data(),
        )
        clip.completed.connect(self.ended)
        self.describe()
        clip.start()

    def ended(self, clip):
        if clip is not self.clip:
            return
        repeat = self.loop.isChecked() and not clip.error and clip.position > clip.offset + 0.05
        error = clip.error
        self.stop()
        if error:
            self.message(error[-190:])
        elif repeat:
            self.toggle()

    def stop(self):
        clip, self.clip = self.clip, None
        if clip is not None:
            clip.stop()
            self.describe()


def _changes(before, after):
    """Word ranges within one cue, including punctuation and repeated words."""
    old, new = (list(_WORD.finditer(s)) for s in (before, after))
    if max(len(old), len(new)) > 512:
        yield (0, len(before)), (0, len(after))
        return
    matcher = SequenceMatcher(None, [m[0] for m in old], [m[0] for m in new], autojunk=False)
    for kind, a, b, i, j in matcher.get_opcodes():
        if kind != "equal":
            yield ((old[a].start(), old[b - 1].end()) if a < b else None,
                   (new[i].start(), new[j - 1].end()) if i < j else None)


class _Times(QWidget):
    """Times live in the margin so editing or copying words never moves them."""

    def mousePressEvent(self, event):
        pane = self.parentWidget()
        if not pane.isReadOnly() and event.button() == Qt.MouseButton.LeftButton:
            point = QPoint(0, event.position().toPoint().y())
            cursor = pane.cursorForPosition(point)
            index = cursor.blockNumber()
            if index < len(pane.times) and pane.cursorRect(cursor).top() <= point.y() <= pane.cursorRect(cursor).bottom():
                if pane.times[index] or index in pane.joined:
                    pane.timeRequested.emit(index)
                    return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        pane = self.parentWidget()
        painter = QPainter(self)
        painter.setFont(pane.time_font())
        block = pane.firstVisibleBlock()
        while block.isValid() and block.blockNumber() < len(pane.times):
            number = block.blockNumber()
            rect = pane.blockBoundingGeometry(block).translated(pane.contentOffset())
            if rect.top() > event.rect().bottom():
                break
            active = number == pane.active
            color = "#dbcaff" if active else "#9aa7bf"
            painter.setPen(QColor("#91f1d0" if number in pane.changed_times else color))
            painter.drawText(0, round(rect.top()), self.width() - 6, pane.fontMetrics().height(),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             "↳" if number in pane.joined else pane.times[number])
            block = block.next()


class ReviewPane(QPlainTextEdit):
    activated = pyqtSignal()
    viewScrolled = pyqtSignal(int)
    linePicked = pyqtSignal(int, int)
    rangePicked = pyqtSignal(int, int)
    timeRequested = pyqtSignal(int)

    def __init__(self, title, times, *, editable):
        super().__init__()
        self.setAccessibleName(title)
        self.setReadOnly(not editable)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setTabChangesFocus(True)
        self.setCenterOnScroll(True)
        self.setAcceptDrops(False)
        self.setMinimumSize(100, 54)
        self.times = times
        self.joined = set()
        self.changed_times = set()
        self.active = None
        self.marks = []
        self.changes = []
        self.pending = []
        self.history_actions = {}
        self.gutter = _Times(self)
        if editable:
            self.gutter.setCursor(Qt.CursorShape.PointingHandCursor)
            self.gutter.setToolTip("Click a start time to edit the line or phrase.")
        self.updateRequest.connect(self.update_margin)
        self.place_times()

    def update_margin(self, _rect, dy):
        self.gutter.update()
        # Qt 6.4 can scroll to a cursor or search hit without emitting the
        # scrollbar's valueChanged. Mirror the actual viewport movement too.
        if dy:
            self.viewScrolled.emit(self.verticalScrollBar().value())

    def time_font(self):
        font = self.font()
        font.setPixelSize(max(10, self.fontMetrics().height() - 7))
        return font

    def place_times(self):
        sample = "0" * max(2, max((len(t.partition(":")[0]) for t in self.times), default=0)) + ":00.000"
        width = QFontMetrics(self.time_font()).horizontalAdvance(sample) + 12
        self.setViewportMargins(width, 0, 0, 0)
        view = self.viewport().geometry()
        self.gutter.setGeometry(view.x() - width, view.y(), width, view.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_times()
        if self.active is not None or self.textCursor().hasSelection():
            self.ensureCursorVisible()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and hasattr(self, "gutter"):
            self.place_times()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.activated.emit()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.pick_line()

    def pick_line(self):
        cursor = self.textCursor()
        if cursor.hasSelection():
            first = self.document().findBlock(cursor.selectionStart()).blockNumber()
            last = self.document().findBlock(cursor.selectionEnd() - 1).blockNumber()
            if first != last:
                self.rangePicked.emit(first, last)
                return
            cursor.setPosition(cursor.selectionStart())
        self.linePicked.emit(cursor.blockNumber(), cursor.positionInBlock())

    def keyPressEvent(self, event):
        # QPlainTextEdit claims these keys before page shortcuts can run.
        for action in self.history_actions.values():
            if QKeySequence(event.keyCombination()) in action.shortcuts():
                if action.isEnabled():
                    action.trigger()
                event.accept()
                return
        key = event.key()
        cursor = self.textCursor()
        if not self.isReadOnly():
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                while cursor.movePosition(QTextCursor.MoveOperation.NextBlock):
                    if cursor.blockNumber() not in self.joined:
                        self.setTextCursor(cursor)
                        self.pick_line()
                        break
                return
            if not cursor.hasSelection() and (
                (key == Qt.Key.Key_Backspace and cursor.atBlockStart())
                or (key == Qt.Key.Key_Delete and cursor.atBlockEnd())
            ):
                return
        super().keyPressEvent(event)
        updated = self.textCursor()
        if (cursor.blockNumber() != updated.blockNumber() or cursor.hasSelection() != updated.hasSelection()
                or (updated.hasSelection() and cursor.position() != updated.position())):
            self.pick_line()

    def contextMenuEvent(self, event):
        if self.isReadOnly() or not self.history_actions:
            return super().contextMenuEvent(event)
        menu = self.createStandardContextMenu()
        for action in menu.actions():
            replacement = self.history_actions.get(action.objectName())
            if replacement is not None:
                menu.insertAction(action, replacement)
                menu.removeAction(action)
        menu.exec(event.globalPos())
        menu.deleteLater()

    def mark(self, line, span, background, foreground):
        block = self.document().findBlockByNumber(line)
        if not block.isValid():
            return
        highlight = QTextEdit.ExtraSelection()
        highlight.cursor = QTextCursor(block)
        if span:
            start, end = span
            highlight.cursor.setPosition(block.position() + utf16_length(block.text()[:start]))
            highlight.cursor.setPosition(block.position() + utf16_length(block.text()[:end]),
                                         QTextCursor.MoveMode.KeepAnchor)
            highlight.format.setForeground(QColor(foreground))
        else:
            highlight.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        highlight.format.setBackground(QColor(background))
        self.marks.append(highlight)

    def show_marks(self, search):
        self.marks = []
        if self.active is not None:
            self.mark(self.active, None, "#332e49", None)
        for line, span in self.pending:
            self.mark(line, span, "#534322", "#ffdf9a")
        for line, span in self.changes:
            if self.isReadOnly():
                self.mark(line, span, "#593443", "#ffcad4")
            else:
                self.mark(line, span, "#19493f", "#9dffda")
        self.setExtraSelections(self.marks + (search.highlights if search.target is self else []))
        self.gutter.update()

    def show_line(self, index, offset):
        block = self.document().findBlockByNumber(index)
        if not block.isValid():
            return
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + min(offset, block.length() - 1))
        self.setTextCursor(cursor)
        self.ensureCursorVisible()


class LyricReview(QWidget):
    """The left pane never changes. Suggestions and typed changes feed the right pane."""

    edited = pyqtSignal(str)
    warning = pyqtSignal(str)
    selected = pyqtSignal(int, int)
    rangePicked = pyqtSignal(int, int)
    timeRequested = pyqtSignal(int)

    def __init__(self, text, search):
        super().__init__()
        self.setObjectName("clear")
        self.draft = TimedDraft(text)
        self.rows = []
        self.search = search
        self.updating = False
        self.current = ReviewPane("Current lyrics", self.draft.times, editable=False)
        self.result = ReviewPane("Result", self.draft.times, editable=True)
        self.current.setAccessibleDescription("Original words. Removed or replaced words are highlighted.")
        self.result.setAccessibleDescription(
            "Type to edit. Click a time or use Edit time. Select several lines and choose Merge lines."
        )
        self.result.timeRequested.connect(self.timeRequested)
        self.current.setPlainText("\n".join(self.draft.current))
        self.result.setPlainText(self.current.toPlainText())
        self.reset = QPushButton("Reset line")
        self.reset.setObjectName("link")
        self.reset.setStyleSheet("QPushButton#link { padding: 0 2px; }")
        self.reset.setAutoDefault(False)
        self.reset.setToolTip("Discard typing on this line and return to the review choices.")
        self.reset.clicked.connect(self.reset_line)
        self.reset.hide()
        self.hint = QLabel("Type to edit")
        self.hint.setObjectName("sub")
        columns = []
        for pane, partner in ((self.current, self.result), (self.result, self.current)):
            column = QWidget()
            column.setObjectName("clear")
            column.setMinimumWidth(178)
            layout = QGridLayout(column)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setVerticalSpacing(3)
            layout.setRowMinimumHeight(0, 23)
            heading = QLabel(pane.accessibleName())
            heading.setObjectName("purple" if pane is self.current else "green")
            heading.setBuddy(pane)
            layout.addWidget(heading, 0, 0, Qt.AlignmentFlag.AlignLeft)
            layout.addWidget(pane, 1, 0)
            if pane is self.result:
                layout.addWidget(self.hint, 0, 0, Qt.AlignmentFlag.AlignRight)
                layout.addWidget(self.reset, 0, 0, Qt.AlignmentFlag.AlignRight)
            columns.append(column)
            pane.activated.connect(lambda active=pane: search.search_in(active))
            pane.linePicked.connect(self.pick_line)
            pane.rangePicked.connect(self.rangePicked)
            pane.verticalScrollBar().valueChanged.connect(partner.verticalScrollBar().setValue)
            pane.viewScrolled.connect(partner.verticalScrollBar().setValue)
        frame = QVBoxLayout(self)
        frame.setContentsMargins(0, 0, 0, 0)
        self.split = ReviewSplitter(*columns)
        frame.addWidget(self.split)
        self.before_edit = None
        self.result.document().contentsChange.connect(self.capture_edit)
        self.result.textChanged.connect(self.typed)

    def capture_edit(self, start, removed, added):
        if not self.updating:
            self.before_edit = start + removed

    def pick_line(self, index, offset):
        if self.sender() is self.result and index in self.result.joined:
            index = self.draft.owners[index]
            self.result.show_line(index, 0)
        self.follow(index, move=False)
        self.selected.emit(index, offset)

    def follow(self, index, *, move=True, offset=0):
        for pane in (self.current, self.result):
            target = self.draft.owners[index] if pane is self.result and index is not None else index
            if move and target is not None:
                pane.show_line(target, offset if target == index else 0)
            if self.search.target is pane and self.search.matches:
                self.search.track(pane.textCursor())
            if pane.active != target:
                pane.active = target
                pane.show_marks(self.search)
        self.show_reset()

    def show_reset(self):
        custom = self.result.active in self.draft.manual
        self.reset.setVisible(custom)
        self.hint.setVisible(not custom)

    def set_preview(self, text, rows):
        self.draft.suggest(text)
        self.rows = rows
        self.display()

    def display(self):
        words = self.draft.words()
        self.result.joined = {i for i, owner in enumerate(self.draft.owners) if owner != i}
        self.result.changed_times = set(self.draft.retimed) | set(self.draft.merges)
        self.result.times = [self.draft.stamp(i) if i not in self.result.joined else ""
                             for i in range(len(words))]
        after = "\n".join(words)
        if self.result.toPlainText() != after:
            self.updating = True
            scroll = self.current.verticalScrollBar().value()
            try:
                self.result.setPlainText(after)
                self.result.verticalScrollBar().setValue(scroll)
            finally:
                self.updating = False
        self.current.changes.clear()
        self.result.changes.clear()
        self.current.pending.clear()
        for row in self.rows:
            if row["choice"] == "review" and row["line"] not in self.draft.manual:
                span = self.draft.span(row)
                if span and span[1] > span[0]:
                    self.current.pending.append((row["line"], span))
        for index, (old, new) in enumerate(zip(self.draft.current, words)):
            if old != new:
                for left, right in _changes(old, new):
                    if left:
                        self.current.changes.append((index, left))
                    if right:
                        self.result.changes.append((index, right))
        if self.search.target is self.result:
            self.search.refresh()
        for pane in (self.current, self.result):
            pane.show_marks(self.search)
        self.show_reset()

    def typed(self):
        if self.updating:
            return
        try:
            self.draft.edit(self.result.toPlainText().split("\n"))
        except ValueError as exc:
            self.updating = True
            try:
                if self.result.document().isUndoAvailable():
                    self.result.undo()
            finally:
                self.updating = False
            self.display()
            self.warning.emit(str(exc))
            return
        self.display()
        self.follow(self.result.textCursor().blockNumber(), move=False)
        self.edited.emit("typing")

    def reset_line(self):
        index = self.result.active
        if index in self.draft.manual:
            self.draft.reset_words(index)
            self.display()
            self.follow(index)
            self.edited.emit("line reset")
