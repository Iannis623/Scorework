"""Editable supplied lyrics, local text search and the comparison divider."""

from bisect import bisect_left

from PyQt6.QtCore import (
    QEvent, QItemSelection, QItemSelectionModel, QRegularExpression, QSignalBlocker, QSize, Qt, pyqtSignal,
)
from PyQt6.QtGui import QColor, QContextMenuEvent, QIcon, QKeySequence, QPainter, QShortcut, QTextCursor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QSplitterHandle,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QWidget,
)

import lyric_reference
import playback
import studio_ui as ui
from vocal_workspace import search_format, utf16_length


def _shortcut(parent, key, callback):
    action = QShortcut(QKeySequence(key), parent, activated=callback)
    action.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
    return action


def _find(text, phrase):
    """Literal matches. Qt returns UTF-16 offsets ready for QTextCursor."""
    def plain(s):
        return s.replace("’", "'").replace("‘", "'")

    terms = plain(phrase).split()
    if not terms:
        return []
    pattern = r"\s+".join(QRegularExpression.escape(word) for word in terms)
    regex = QRegularExpression(pattern, QRegularExpression.PatternOption.CaseInsensitiveOption)
    matches = regex.globalMatch(plain(text))
    result = []
    while matches.hasNext():
        match = matches.next()
        result.append((match.capturedStart(), match.capturedEnd()))
    return result


class ReferenceText(QPlainTextEdit):
    """Search the supplied text independently of the timed lyric comparison."""

    def __init__(self, dialog):
        super().__init__()
        self.setPlaceholderText("Paste the lyrics here, including each repeat…")
        self.setAccessibleName("Provided lyrics")
        self.setAccessibleDescription("Press Ctrl+F to find a word or phrase in these lyrics.")
        self.setStyleSheet("QPlainTextEdit {selection-background-color:#9debd3;selection-color:#12261f;}")
        self.setTabChangesFocus(True)
        self.setMinimumHeight(72)
        self.target = self
        self.loaded = False
        self.matches = []
        self.highlights = []
        self.index = 0
        self.search_selection = None
        self.normal_hit = search_format()
        self.active_hit = search_format(True)
        self.search = QWidget()
        self.search.setObjectName("clear")
        bar = QHBoxLayout(self.search)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(4)
        self.find = ui.search_field("Find in lyrics…", "Find in lyrics")
        self.find.setToolTip("Ctrl+F to find a phrase. Enter moves forward, Shift+Enter goes back. Esc clears the search.")
        self.find.setMinimumWidth(132)
        self.find.setMaximumWidth(320)
        self.find.installEventFilter(self)
        bar.addWidget(self.find, 1)
        self.count = QLabel()
        self.count.setObjectName("sub")
        self.count.setToolTip("Current search match and total matches")
        bar.addWidget(self.count)

        def arrow(icon, name, key, direction):
            btn = ui.decorate(QPushButton(), icon, size=17)
            btn.setObjectName("quiet")
            btn.setAutoDefault(False)
            btn.setAccessibleName(name)
            btn.setToolTip(f"{name}   ·   {key}")
            btn.clicked.connect(lambda: self.step(direction))
            bar.addWidget(btn)
            return btn

        self.previous = arrow("up", "Previous match", "Shift+F3", -1)
        self.next = arrow("down", "Next match", "F3", 1)
        self.find.textChanged.connect(lambda: self.refresh(jump=True))
        self.textChanged.connect(lambda: self.refresh() if self.target is self else None)
        _shortcut(dialog, "Ctrl+F", self.focus_find)
        _shortcut(dialog, "F3", lambda: self.step(1))
        _shortcut(dialog, "Shift+F3", lambda: self.step(-1))
        self.escape = _shortcut(dialog, "Esc", self.end_find)
        self.refresh()

    def insertFromMimeData(self, source):
        if source.hasText():
            self.loaded = not self.toPlainText().strip() or self.textCursor().selectionStart() == 0
            try:
                text = lyric_reference.supplied(source.text())
            except ValueError:
                # Leave malformed pasted text editable. Compare explains
                # which timing or size constraint needs attention.
                text = source.text()
            self.insertPlainText(text)
        else:
            super().insertFromMimeData(source)

    def replace_text(self, text):
        """File import and Clear lyrics should both be undoable."""
        self.loaded = bool(text)
        cursor = self.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(text)
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.setTextCursor(cursor)
        self.setFocus()
        if self.find.text():
            self.refresh(jump=True)

    def search_in(self, editor):
        """One find bar and one set of shortcuts for the active lyrics pane."""
        if self.target is editor:
            return
        self.target.setExtraSelections(getattr(self.target, "marks", []))
        self.target = editor
        self.search_selection = None
        self.matches = []
        name = "lyrics" if editor is self else editor.accessibleName().lower()
        self.find.setPlaceholderText(f"Find in {name}…")
        self.find.setAccessibleName(f"Find in {name}")
        self.refresh()

    def focus_find(self):
        cursor = self.target.textCursor()
        if self.target.hasFocus() and cursor.hasSelection():
            self.find.setText(cursor.selectedText().replace("\u2029", " "))
        self.find.setFocus()
        self.find.selectAll()

    def end_find(self):
        self.find.clear()
        self.target.setFocus()

    def reveal(self, location):
        """Show the matching occurrence without stealing focus from the table."""
        if location is None:
            return
        line, start, end = location
        block = self.document().findBlockByNumber(line)
        if not block.isValid():
            return
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + utf16_length(block.text()[:start]))
        cursor.setPosition(block.position() + utf16_length(block.text()[:end]), QTextCursor.MoveMode.KeepAnchor)
        if self.target is self:
            self.track(cursor)
        self.setTextCursor(cursor)
        self.ensureCursorVisible()

    def track(self, cursor):
        """Keep the counter and F3 in sync with the selected occurrence."""
        start = cursor.selectionStart()
        end = max(start + 1, cursor.selectionEnd())
        index = bisect_left(self.matches, (start,))
        for hit in (index, index - 1):
            if 0 <= hit < len(self.matches):
                left, right = self.matches[hit]
                if left < end and right > start:
                    self.highlight(hit)
                    break

    def eventFilter(self, obj, event):
        if obj is self.find and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.step(-1 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1)
                return True
            if event.key() == Qt.Key.Key_Escape:
                self.end_find()
                return True
        return super().eventFilter(obj, event)

    def refresh(self, *, jump=False):
        # Rebuild highlights after edits without moving the user's typing cursor.
        query = self.find.text()
        previous = self.matches[self.index][0] if self.matches and not jump else 0
        self.matches = _find(self.target.toPlainText(), query) if query.strip() else []
        self.index = bisect_left(self.matches, (previous,)) % max(1, len(self.matches))
        self.escape.setEnabled(bool(query))
        self.count.setVisible(bool(query.strip()))
        for btn in (self.previous, self.next):
            btn.setVisible(len(self.matches) > 1)
        self.highlights.clear()
        for start, end in self.matches:
            hit = QTextEdit.ExtraSelection()
            hit.cursor = QTextCursor(self.target.document())
            hit.cursor.setPosition(start)
            hit.cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            hit.format = self.normal_hit
            self.highlights.append(hit)
        self.show_match(jump)

    def step(self, delta):
        if self.matches:
            self.highlight((self.index + delta) % len(self.matches), jump=True)
        elif not self.find.text():
            self.focus_find()

    def highlight(self, index, *, jump=False):
        self.highlights[self.index].format = self.normal_hit
        self.index = index
        self.show_match(jump)

    def show_match(self, jump):
        editor = self.target
        base = getattr(editor, "marks", [])
        if not self.matches:
            cursor = editor.textCursor()
            if self.search_selection == (cursor.selectionStart(), cursor.selectionEnd()):
                cursor.clearSelection()
                editor.setTextCursor(cursor)
            self.search_selection = None
            self.count.setText("No matches" if self.find.text().strip() else "")
            editor.setExtraSelections(base)
            return
        self.count.setText(f"{self.index + 1} of {len(self.matches)}")
        current = self.highlights[self.index]
        current.format = self.active_hit
        editor.setExtraSelections(base + self.highlights)
        if jump:
            self.search_selection = self.matches[self.index]
            editor.setTextCursor(current.cursor)
            editor.centerCursor()
            if editor is not self:
                editor.pick_line()


class _Divider(QSplitterHandle):
    """A mouse and keyboard handle with a visible grip on dark backgrounds."""

    def __init__(self, orientation, splitter):
        super().__init__(orientation, splitter)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.horizontal = orientation == Qt.Orientation.Horizontal
        self.setAccessibleName("Resize current and result panes" if self.horizontal else "Resize lyrics")
        arrows = "← and →" if self.horizontal else "↑ and ↓"
        self.setToolTip(f"Drag or use {arrows} to resize the lyrics. Double-click to reset.")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def paintEvent(self, event):
        painter = QPainter(self)
        active = self.hasFocus() or self.underMouse()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#8cebcf" if active else "#777f98"))
        width, height = (4, 38) if self.horizontal else (50, 4)
        painter.drawRoundedRect((self.width() - width) // 2, (self.height() - height) // 2, width, height, 2, 2)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.splitter().reset_split()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        keys = (Qt.Key.Key_Left, Qt.Key.Key_Right) if self.horizontal else (Qt.Key.Key_Up, Qt.Key.Key_Down)
        if event.key() in keys:
            direction = 1 if event.key() == keys[1] else -1
            start = self.x() if self.horizontal else self.y()
            self.moveSplitter(start + direction * self.fontMetrics().lineSpacing())
        elif event.key() in (Qt.Key.Key_Home, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.splitter().reset_split()
        else:
            super().keyPressEvent(event)


class _RememberedSplit(QSplitter):
    """Only store a split requested by the user, never a transient layout size."""

    def __init__(self, orientation, first, second):
        super().__init__(orientation)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(14)
        self.addWidget(first)
        self.addWidget(second)
        self.config = playback.settings()
        self.splitterMoved.connect(self.remember)

    def createHandle(self):
        return _Divider(self.orientation(), self)

    def restore_split(self):
        percent = self.config.value(self.KEY, self.DEFAULT, type=int)
        self.set_fraction(max(5, min(95, percent)))

    def set_fraction(self, percent):
        self.setSizes([10 * percent, 10 * (100 - percent)])

    def remember(self, *_):
        first, second = self.sizes()
        if first and second:
            self.config.setValue(self.KEY, round(100 * first / (first + second)))

    def reset_split(self):
        self.config.remove(self.KEY)
        self.set_fraction(self.DEFAULT)


class LyricSplitter(_RememberedSplit):
    KEY = "lyrics/referencePercent"
    DEFAULT = 42

    def __init__(self, editor, results):
        super().__init__(Qt.Orientation.Vertical, editor, results)
        self.setAccessibleName("Lyrics and differences")
        self.show_results(False)

    def show_results(self, visible):
        results = self.widget(1)
        if results.isHidden() == (not visible):
            return
        results.setVisible(visible)
        if visible:
            self.restore_split()


class ReviewSplitter(_RememberedSplit):
    KEY = "lyrics/currentPercent"
    DEFAULT = 50

    def __init__(self, current, result):
        super().__init__(Qt.Orientation.Horizontal, current, result)
        self.setAccessibleName("Current lyrics and result")
        self.restore_split()


class ChoiceButton(QPushButton):
    """Show the actual word whenever it fits beside the other review actions."""

    def __init__(self, label, action):
        super().__init__(label)
        self.short = label
        self.setAutoDefault(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("ghost")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setMaximumWidth(260)
        self.clicked.connect(lambda _: action())

    def describe(self, title, short, key):
        self.short = short
        self.setText(title)
        self.setAccessibleName(title)
        self.setToolTip(f"{title} and move to the next review. Press {key} in the table.")

    def minimumSizeHint(self):
        size = super().sizeHint()
        width = self.fontMetrics().horizontalAdvance
        size.setWidth(size.width() - max(0, width(self.text()) - width(self.short)))
        return size

    def paintEvent(self, event):
        if self.width() >= self.sizeHint().width():
            return super().paintEvent(event)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = self.short
        QStylePainter(self).drawControl(QStyle.ControlElement.CE_PushButton, option)


class DifferenceTable(QTableWidget):
    """Pick either wording in place, or select several rows for a group decision."""

    pick = pyqtSignal(str, bool)
    locate = pyqtSignal()
    editTime = pyqtSignal(int)

    def __init__(self):
        super().__init__(0, 5)
        self.review = None
        self.manual = set()
        self.setAccessibleName("Lyric differences")
        self.setAccessibleDescription(
            "Click either word to choose it. Press 1 to keep the current words, "
            "2 to use the other words, or Backspace to reset a choice. "
            "Ctrl+D selects matching replacements that have no decision yet."
        )
        self.setHorizontalHeaderLabels(["Start time", "Current lyrics", "Provided lyrics", "Choice", "Result line"])
        self.horizontalHeaderItem(0).setToolTip("Double-click a time to change when this line starts.")
        self.horizontalHeaderItem(1).setToolTip("Timed words already in this project, including your edits.")
        self.horizontalHeaderItem(3).setToolTip("Auto suggests a fix. Review keeps the current words until you choose.")
        self.horizontalHeaderItem(4).setToolTip("The line you will get when you apply your changes.")
        self.setMinimumHeight(110)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(32)
        header = self.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.setColumnWidth(0, 94)
        for column in (1, 2):
            self.setColumnWidth(column, 146)
        self.setColumnWidth(3, 104)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.setWordWrap(False)
        self.setIconSize(QSize(16, 16))
        self.empty = ui.icon("choice", "#999fb5")
        self.checked = ui.icon("chosen", "#91f1d0")
        self.cellClicked.connect(self.click_word)
        self.cellDoubleClicked.connect(self.double_click)

    def double_click(self, row, column):
        if column == 0:
            line = self.review.rows[row]["line"]
            if line is not None:
                self.editTime.emit(line)
        elif column not in (1, 2):
            self.locate.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.currentItem() and self.currentItem().isSelected():
            self.scrollToItem(self.currentItem())

    def populate(self, review):
        self.review = review
        with QSignalBlocker(self):
            self.setRowCount(0)
            if review is None:
                return
            other = "Second transcript" if review.second_reading else "Provided lyrics"
            self.horizontalHeaderItem(2).setText(other)
            self.horizontalHeaderItem(2).setToolTip(
                "Another automatic reading of the isolated vocals." if review.second_reading
                else "Words from the lyrics you pasted or opened."
            )
            self.setRowCount(len(review.rows))
            for i, row in enumerate(review.rows):
                # Only actual lyrics belong in the word columns. A blank is
                # still a selectable choice, with its action available on hover.
                for col, value in enumerate(("", row["current"], row["reference"], "", "")):
                    self.setItem(i, col, QTableWidgetItem(value))
                self.update_choice(row)
            self.scrollToTop()

    def update_choice(self, row):
        i = row["order"]
        pick = "edited" if row["line"] in self.manual else row["choice"]
        if pick in ("previous", "next"):
            pick = "provided"
        self.item(i, 0).setText(row["cue"] or "—")
        other_title = "Use " + self.horizontalHeaderItem(2).text().lower() + " (2)"
        if row.get("places"):
            other_title = "Choose which line gets the missing word (2)"
        elif row["manual"]:
            other_title = "Remove the last word and keep this cue’s timestamp (2)"
        elif row["kind"] == "remove" and self.review.can_use(row):
            other_title = "Remove this word from the current lyrics (2)"
        elif not self.review.can_use(row):
            other_title = "No clear time for this word."
        tip = row["reason"] or "Double-click to go to this line."
        current_title = "Keep current lyrics (1)" if row["current"] else "Skip the added word (1)"
        for col, hint in enumerate((tip, current_title, other_title, tip, tip)):
            if pick == "edited":
                hint = "Typed in Result. Reset this line to use word choices again."
            cell = self.item(i, col)
            cell.setToolTip(hint + "\n" + (row["excerpt"] or "No matching cue"))
            if col in (1, 2) and not cell.text():
                cell.setData(Qt.ItemDataRole.AccessibleTextRole, hint)
        self.item(i, 1).setIcon(self.checked if pick == "current" else self.empty)
        other = self.checked if pick in ("auto", "provided") else self.empty
        self.item(i, 2).setIcon(other if self.review.can_use(row) else QIcon())
        label = "Second" if self.review.second_reading else "Provided"
        name, color = {
            "auto": ("Auto", "#7de5c6"),
            "review": ("Review", "#ffd286"),
            "current": ("Current", "#d4c2ff"),
            "provided": (label, "#9debd3"),
            "edited": ("Edited", "#9debd3"),
        }[pick]
        self.item(i, 3).setText(name)
        self.item(i, 3).setForeground(QColor(color))

    def show_result(self, draft):
        words = draft.words()
        for row in self.review.rows:
            line = row["line"]
            phrase = words[draft.owners[line]].strip() if line is not None else ""
            if line is not None and draft.times[line]:
                time = self.item(row["order"], 0)
                time.setText(draft.stamp(line))
                time.setToolTip("Double-click to edit the start time.\n" + phrase)
                if draft.owners[line] in draft.merges or line in draft.retimed:
                    time.setForeground(QColor("#91f1d0"))
                else:
                    time.setData(Qt.ItemDataRole.ForegroundRole, None)
            cell = self.item(row["order"], 4)
            if cell.text() != phrase:
                cell.setText(phrase)
            cell.setToolTip(phrase)

    def selected(self):
        if self.review is None:
            return []
        return [self.review.rows[i.row()] for i in self.selectionModel().selectedRows()]

    def matching(self, item):
        """Only select the same proposed substitution, never a hand-edited line."""
        if not item or item["kind"] != "replace" or item["line"] in self.manual:
            return []
        key = (item["current"].casefold(), item["reference"].casefold())
        return [
            row for row in self.review.rows
            if row["kind"] == "replace" and row["line"] not in self.manual
            and (row is item or row["choice"] == row["default"])
            and (row["current"].casefold(), row["reference"].casefold()) == key
        ]

    def select_matching(self):
        items = self.selected()
        matches = self.matching(items[0]) if len(items) == 1 else []
        if len(matches) < 2:
            return
        selection = QItemSelection()
        model = self.model()
        for item in matches:
            row = item["order"]
            selection.select(model.index(row, 0), model.index(row, self.columnCount() - 1))
        flags = QItemSelectionModel.SelectionFlag
        self.selectionModel().select(selection, flags.ClearAndSelect | flags.Rows)
        self.setFocus()

    def contextMenuEvent(self, event):
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            at = self.viewport().mapToGlobal(self.visualRect(self.currentIndex()).center())
        else:
            at = event.globalPos()
            index = self.indexAt(self.viewport().mapFromGlobal(at))
            if not index.isValid():
                return
            if not self.selectionModel().isSelected(index):
                self.focus_difference(index.row())
        items = self.selected()
        if not items:
            return
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if any(row["line"] in self.manual for row in items):
            menu.addAction("Reset the edited line in Result first").setEnabled(False)
        else:
            matches = self.matching(items[0]) if len(items) == 1 else []
            if len(matches) > 1:
                menu.addAction(f"Select matching changes ({len(matches)})\tCtrl+D", self.select_matching)
                menu.addSeparator()
            menu.addAction("Keep current\t1", lambda: self.pick.emit("current", False))
            other = "Use second transcript" if self.review.second_reading else "Use provided"
            action = menu.addAction(other + "\t2", lambda: self.pick.emit("provided", False))
            action.setEnabled(self.review.destinations(items) != {} and all(map(self.review.can_use, items)))
            menu.addSeparator()
            menu.addAction("Reset selection\tBackspace", lambda: self.pick.emit("", False))
        menu.popup(at)
        event.accept()

    def select_lines(self, first, last):
        """A dragged text range may cover unchanged lines as well as many differences."""
        selected = QItemSelection()
        model = self.model()
        for item in self.review.rows:
            line = item["line"]
            if line is not None and first <= line <= last:
                row = item["order"]
                selected.select(model.index(row, 0), model.index(row, self.columnCount() - 1))
        flags = QItemSelectionModel.SelectionFlag
        self.selectionModel().select(selected, flags.ClearAndSelect | flags.Rows)
        if selected:
            # Some PyQt builds return a persistent index from topLeft().
            start = model.index(selected[0].top(), 0)
            self.selectionModel().setCurrentIndex(start, flags.NoUpdate)
            self.scrollTo(start)

    def focus_difference(self, index):
        # A programmatic jump always targets one difference. Qt's selectRow
        # also reads held modifiers, which can extend or clear the selection.
        flags = QItemSelectionModel.SelectionFlag
        self.setCurrentCell(index, 0, flags.ClearAndSelect | flags.Rows)

    def review_next(self):
        if not self.rowCount():
            return
        start = self.currentRow() + 1 if self.selected() else 0
        for offset in range(self.rowCount()):
            index = (start + offset) % self.rowCount()
            row = self.review.rows[index]
            if row["choice"] == "review" and row["line"] not in self.manual:
                self.focus_difference(index)
                self.scrollToItem(self.item(index, 0), QAbstractItemView.ScrollHint.PositionAtCenter)
                return

    def click_word(self, index, col):
        from PyQt6.QtWidgets import QApplication

        if QApplication.keyboardModifiers() or len(self.selected()) != 1:
            return
        if col == 1:
            self.pick.emit("current", False)
        elif col == 2 and self.review.can_use(self.review.rows[index]):
            self.pick.emit("provided", False)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_D and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            self.select_matching()
            return
        if self.selected() and not event.modifiers():
            key = event.key()
            if key == Qt.Key.Key_F2 and len(self.selected()) == 1:
                line = self.selected()[0]["line"]
                if line is not None:
                    self.editTime.emit(line)
                return
            if key in (Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_Backspace):
                value = {Qt.Key.Key_1: "current", Qt.Key.Key_2: "provided"}.get(key, "")
                self.pick.emit(value, bool(value))
                return
        super().keyPressEvent(event)
