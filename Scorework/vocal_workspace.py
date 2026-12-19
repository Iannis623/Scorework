"""Line-oriented view of the same timed document used by the vocal workers."""

import re
from PyQt6.QtCore import Qt, QSignalBlocker
from PyQt6.QtGui import QColor, QKeySequence, QShortcut, QTextCursor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import studio_ui as ui
import word_edits


TIMED = re.compile(r"^(\s*\[(\d+:\d{1,2}(?:\.\d+)?)\]\s*)(.*)$")


class LyricLines(QWidget):
    """Keep the original headers, time precision, blank rows and backing markers."""

    def __init__(self, editor, initial):
        super().__init__()
        self.editor = editor
        self.original = initial.split("\n")
        self.updating = False
        self.lines = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        self.table = QTableWidget(0, 3)
        table = self.table
        table.setAccessibleName("Timed lyric lines")
        table.setAccessibleDescription("Choose a line and press Enter to edit its words.")
        table.setHorizontalHeaderLabels(["Time", "Part", "Lyrics"])
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(35)
        table.horizontalHeader().setStretchLastSection(True)
        table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        table.setColumnWidth(0, 108)
        table.setColumnWidth(1, 100)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setMinimumHeight(134)
        table.currentCellChanged.connect(self.choose)
        table.cellActivated.connect(self.focusLine)
        layout.addWidget(table, 1)
        self.entry = QLineEdit()
        self.entry.setAccessibleName("Edit selected lyric line")
        self.entry.setPlaceholderText("Type the new words for this line")
        self.entry.setMaxLength(48000)
        self.marked = None
        self.entry.selectionChanged.connect(self.remember_selection)
        self.entry.textEdited.connect(self.write)
        self.entry.returnPressed.connect(self.advance)
        self.caption = QLabel("Edit line")
        self.caption.setObjectName("purple")
        self.caption.setBuddy(self.entry)
        edit = QHBoxLayout()
        edit.addWidget(self.caption)
        edit.addWidget(self.entry, 1)
        layout.addLayout(edit)
        self.stack = ui.PageStack()
        self.stack.addWidget(self)
        self.stack.addWidget(editor)
        self.stack.setMinimumHeight(192)
        editor.setTabChangesFocus(True)
        editor.setPlaceholderText("[00:01.00]First line\n[00:04.25](Backing vocal)")
        editor.textChanged.connect(self.sync)
        editor.cursorPositionChanged.connect(self.follow_cursor)
        self.toggle = QPushButton("Timed text")
        self.toggle.setObjectName("ghost")
        self.toggle.setAutoDefault(False)
        self.toggle.setToolTip(
            "Switch between line editing and the full LRC text, including timestamps"
        )
        self.toggle.clicked.connect(self.flip)
        self.sync()
        self.show_mode(not self.lines)
        for key, slot in (
            ("Return", self.focusLine),
            ("Enter", self.focusLine),
            ("F2", self.focusLine),
            ("Ctrl+Z", editor.undo),
            ("Ctrl+Shift+Z", editor.redo),
            ("Ctrl+Y", editor.redo),
        ):
            shortcut = QShortcut(QKeySequence(key), table, activated=slot)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)

    def show_mode(self, raw):
        self.stack.setCurrentIndex(int(raw))
        self.toggle.setText("Edit by line" if raw else "Timed text")
        self.toggle.setAccessibleName("Edit by line" if raw else "Edit timestamps and LRC text")
        if not raw:
            self.follow_cursor()

    def flip(self):
        raw = self.stack.currentIndex() == 0
        self.show_mode(raw)
        (self.editor if raw else self.table).setFocus()

    def focusLine(self, *_):
        self.entry.setFocus()
        self.entry.selectAll()

    def advance(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.lines) - 1:
            self.table.setCurrentCell(row + 1, 2)
            self.focusLine()

    def select_time(self, seconds):
        if not self.lines:
            return

        def distance(row):
            minutes, rest = self.lines[row][2].split(":")
            return abs(60 * int(minutes) + float(rest) - seconds)

        row = min(range(len(self.lines)), key=distance)
        self.table.setCurrentCell(row, 2)
        self.table.scrollToItem(self.table.item(row, 2))

    def selected_time(self):
        match = TIMED.match(self.editor.textCursor().block().text())
        if match:
            minutes, rest = match[2].split(":")
            return 60 * int(minutes) + float(rest)

    def remember_selection(self):
        """Keep a deliberate word selection when a toolbar button takes focus."""
        row = self.table.currentRow()
        if self.updating or not 0 <= row < len(self.lines):
            return
        idx, prefix, _, words = self.lines[row]
        start = self.entry.selectionStart()
        if start < 0 and not self.entry.hasFocus():
            return
        self.marked = None
        if start >= 0 and self.entry.selectedText() != words and self.entry.text() == words:
            offset = len(words.encode("utf-16-le")[: start * 2].decode("utf-16-le", "ignore"))
            self.marked = (idx, prefix + words, len(prefix) + offset)

    def selected_column(self):
        cursor = self.editor.textCursor()
        if self.stack.currentIndex() == 0:
            if self.marked and self.marked[:2] == (cursor.blockNumber(), cursor.block().text()):
                return self.marked[2]
        elif cursor.hasSelection():
            offset = cursor.selectionStart() - cursor.block().position()
            if offset >= 0:
                return len(
                    cursor.block()
                    .text()
                    .encode("utf-16-le")[: offset * 2]
                    .decode("utf-16-le", "ignore")
                )

    def change_document(self, text):
        """Keep replacements undoable, including file imports and switching takes."""
        if text != self.editor.toPlainText():
            cursor = self.editor.textCursor()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(text)
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            self.editor.setTextCursor(cursor)
        self.show_mode(not self.lines)

    def sync(self):
        if self.updating:
            return
        text = self.editor.toPlainText().split("\n")
        self.lines = []
        table = self.table
        with QSignalBlocker(table):
            table.setUpdatesEnabled(False)
            for i, line in enumerate(text):
                match = TIMED.match(line)
                if match:
                    self.lines.append((i, *match.groups()))
            table.setRowCount(len(self.lines))
            for row, (idx, _, stamp, words) in enumerate(self.lines):
                part = "Backing" if re.fullmatch(r"\(.*\)\s*", words) else "Lead"
                for col, value in enumerate((stamp, part, words)):
                    item = table.item(row, col)
                    if item is None:
                        item = QTableWidgetItem()
                        table.setItem(row, col, item)
                    item.setText(value)
                    item.setToolTip(value)
                self.mark(row, idx, text[idx])
            table.setUpdatesEnabled(True)
        self.entry.setEnabled(bool(self.lines))
        self.toggle.setEnabled(bool(self.lines))
        self.follow_cursor()
        if not self.lines:
            self.entry.clear()

    def mark(self, row, idx, line):
        changed = idx >= len(self.original) or line != self.original[idx]
        self.table.item(row, 2).setForeground(QColor("#93eace" if changed else "#eff0fa"))
        self.table.item(row, 2).setData(
            Qt.ItemDataRole.AccessibleDescriptionRole, "Changed lyric" if changed else ""
        )
        self.table.item(row, 1).setText(
            ("Backing" if re.fullmatch(r"\(.*\)\s*", self.lines[row][-1]) else "Lead")
            + ("  •" if changed else "")
        )

    def follow_cursor(self):
        if self.updating or not self.lines:
            return
        idx = self.editor.textCursor().blockNumber()
        row = next((r for r, line in enumerate(self.lines) if line[0] >= idx), len(self.lines) - 1)
        with QSignalBlocker(self.table):
            self.table.setCurrentCell(row, 2)
        if self.stack.currentIndex() == 0 and self.lines[row][0] != idx:
            # LRC metadata and blank lines aren't playable. Keep Play line
            # and Pronunciation aligned with the highlighted row in this mode.
            self.choose(row)
        else:
            self.read(row)

    def read(self, row):
        _, _, stamp, words = self.lines[row]
        self.caption.setText("Edit line  ·  " + stamp)
        if self.entry.text() != words:
            self.entry.setText(words)
        self.entry.setAccessibleDescription("Line at " + stamp)

    def choose(self, row, *_):
        if not 0 <= row < len(self.lines):
            return
        self.marked = None
        self.read(row)
        idx = self.lines[row][0]
        cursor = self.editor.textCursor()
        cursor.setPosition(self.editor.document().findBlockByNumber(idx).position())
        self.editor.setTextCursor(cursor)

    def write(self, words):
        row = self.table.currentRow()
        if not 0 <= row < len(self.lines):
            return
        idx, prefix, stamp, former = self.lines[row]
        if words == former:
            return
        self.marked = None
        block = self.editor.document().findBlockByNumber(idx)
        if not block.isValid() or block.text() != prefix + former:
            self.sync()
            return
        self.updating = True
        try:
            cursor = QTextCursor(block)
            cursor.setPosition(block.position() + utf16_length(prefix))
            cursor.movePosition(
                QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
            )
            cursor.insertText(words)
            self.editor.setTextCursor(cursor)
            self.lines[row] = (idx, prefix, stamp, words)
            self.table.item(row, 2).setText(words)
            self.table.item(row, 2).setToolTip(words)
            self.mark(row, idx, prefix + words)
        finally:
            self.updating = False


def utf16_length(text):
    """Qt positions count UTF-16 code units, even on a line with emoji."""
    return len(text.encode("utf-16-le")) // 2


class LyricSearch(QWidget):
    """Find one occurrence of a repeated lead phrase before changing it."""

    def __init__(self, lines, replace):
        super().__init__()
        self.lines = lines
        self.matches = []
        self.index = 0
        self.setObjectName("clear")
        self.find = ui.search_field("Find lead words…", "Find lead words")
        self.find.setToolTip(
            "Whole words only. Press Enter for the next match or Shift+Enter to go back."
        )
        self.replacement = QLineEdit()
        self.replacement.setAccessibleName("Replacement words")
        self.replacement.setPlaceholderText("Replace with")
        self.count = QLabel()
        self.count.setObjectName("sub")
        self.toggle = ui.decorate(QPushButton("Find and replace"), "search")
        self.toggle.setAutoDefault(False)
        self.toggle.setCheckable(True)
        self.toggle.setObjectName("ghost")
        self.toggle.setToolTip("Find and replace lead words   ·   Ctrl+F")
        self.toggle.clicked.connect(self.open_bar)
        bar = QHBoxLayout(self)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(6)
        bar.addWidget(self.find, 1)
        bar.addWidget(self.count)

        def control(text, callback, title, icon=None):
            b = QPushButton(text)
            b.setObjectName("quiet" if icon else "small")
            b.setAutoDefault(False)
            b.setToolTip(title)
            b.setAccessibleName(text or title)
            if icon:
                ui.decorate(b, icon, size=16)
            b.clicked.connect(lambda _: callback())
            bar.addWidget(b)
            return b

        self.previous = control("", lambda: self.step(-1), "Previous match", "up")
        self.next = control("", lambda: self.step(1), "Next match", "down")
        bar.addWidget(self.replacement, 1)
        self.single = control("Replace", lambda: replace(True), "Change the selected match")
        self.every = control(
            "Replace all", lambda: replace(False), "Change every matching lead phrase"
        )
        control("", lambda: self.open_bar(False), "Close find and replace", "close")
        self.find.textChanged.connect(lambda: self.refresh(reset=True, show=True))
        self.find.returnPressed.connect(lambda: self.step(1))
        self.replacement.textChanged.connect(self.update_buttons)
        self.replacement.returnPressed.connect(self.single.click)
        self.lines.editor.textChanged.connect(self.refresh)
        for key, slot in (
            ("Shift+Return", lambda: self.step(-1)),
            ("Shift+Enter", lambda: self.step(-1)),
            ("Esc", lambda: self.open_bar(False)),
        ):
            shortcut = QShortcut(QKeySequence(key), self, activated=slot)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.hide()

    def open_bar(self, visible=True):
        self.setVisible(visible)
        self.toggle.setChecked(visible)
        if visible:
            self.refresh(show=True)
            self.find.setFocus()
            self.find.selectAll()
        else:
            focus = self.lines.table if not self.lines.stack.currentIndex() else self.lines.editor
            focus.setFocus()

    def update_buttons(self):
        self.previous.setEnabled(len(self.matches) > 1)
        self.next.setEnabled(len(self.matches) > 1)
        for action in (self.single, self.every):
            action.setEnabled(bool(self.matches and self.replacement.text().strip()))

    def refresh(self, *, reset=False, show=False):
        if self.isHidden():
            return
        self.matches = word_edits.lead_matches(self.lines.editor.toPlainText(), self.find.text())
        if reset or self.index >= len(self.matches):
            self.index = 0
        self.update_buttons()
        self.step(0, show=show)

    def step(self, direction, *, show=True):
        if not self.matches:
            self.count.setText("No matches" if self.find.text() else "")
            return
        self.index = (self.index + direction) % len(self.matches)
        self.count.setText(f"{self.index + 1} of {len(self.matches)}")
        if not show:
            return
        start, end = self.matches[self.index]
        editor = self.lines.editor
        text = editor.toPlainText()
        cursor = editor.textCursor()
        cursor.setPosition(utf16_length(text[:end]))
        cursor.setPosition(utf16_length(text[:start]), QTextCursor.MoveMode.KeepAnchor)
        editor.setTextCursor(cursor)
        if self.lines.stack.currentIndex():
            editor.centerCursor()
        else:
            self.lines.follow_cursor()
            row = self.lines.table.currentRow()
            if row >= 0:
                self.lines.table.scrollToItem(self.lines.table.item(row, 2))
                offset = cursor.positionInBlock() - utf16_length(self.lines.lines[row][1])
                self.lines.entry.setSelection(offset, utf16_length(text[start:end].splitlines()[0]))
