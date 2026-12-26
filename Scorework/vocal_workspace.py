"""Line-oriented view of the same timed document used by the vocal workers."""

from bisect import bisect_left, bisect_right
from difflib import SequenceMatcher
from pathlib import Path
import json
import math
import re
from PyQt6.QtCore import QEvent, QIODevice, QPointF, QSaveFile, QSize, Qt, QSignalBlocker, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor, QIcon, QKeySequence, QPalette, QPixmap, QShortcut, QTextCharFormat, QTextCursor, QTextLayout,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import studio_ui as ui
import word_edits
from lyric_reference import export_lyrics
from vocal_activity import follow_times


TIMED = re.compile(r"^(\s*\[(\d+:\d{1,2}(?:\.\d+)?)\]\s*)(.*)$")
SUNG_CHECK = "Check sung words"


def export_copy(parent, text, initial, duration, protected):
    """Write a separate draft without marking the editor as saved."""
    formats = {
        "Timed lyrics (*.lrc)": ".lrc",
        "SubRip subtitles (*.srt)": ".srt",
        "WebVTT subtitles (*.vtt)": ".vtt",
        "Plain lyrics (*.txt)": ".txt",
    }
    raw, selected = QFileDialog.getSaveFileName(
        parent, "Export a copy of the lyrics", str(initial), ";;".join(formats)
    )
    if not raw:
        return ""
    target = Path(raw)
    if not target.suffix:
        target = target.with_suffix(formats.get(selected, ".lrc"))
        if target.exists():
            return f"{target.name} already exists. Choose the file explicitly to replace it."
    try:
        if target.resolve() in {file.resolve() for file in protected if file}:
            return "Choose a separate file. Use Save lyrics to update the project."
        data = export_lyrics(text, target.suffix, duration).encode("utf-8")
        dest = QSaveFile(str(target))
        if (not dest.open(QIODevice.OpenModeFlag.WriteOnly) or dest.write(data) != len(data)
                or not dest.commit()):
            return "Could not export the lyrics. Check the destination folder."
    except (OSError, ValueError, RuntimeError) as exc:
        return str(exc)
    return f"Exported {target.name}. Save lyrics to update the project."


class LineAudio(QComboBox):
    """Choose a vocal or mix for short auditions, independent of the main player."""

    @staticmethod
    def sources(recording, voice, singing, mix, current):
        seen = set()
        for label, path in (
            ("Original vocals", voice), ("Original mix", recording),
            ("Generated vocals", singing), ("Generated mix", mix), ("Current track", current),
        ):
            if path and path.is_file() and str(path) not in seen:
                seen.add(str(path))
                yield label, str(path)

    def __init__(self, recording, voice, singing, mix, current, *, automatic=True):
        super().__init__()
        self.setAccessibleName("Lyric preview audio")
        self.setToolTip(
            "Auto uses the isolated voice for lyric checks and the generated lead for sung-word checks. "
            "Choose a track during playback to hear the same passage again."
        )
        self.setMaximumWidth(228)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(17 if automatic else 13)
        if automatic:
            self.addItem("Auto")
        for label, path in self.sources(recording, voice, singing, mix, current):
            self.addItem(label, path)
        self.original = self.findData(str(voice)) if voice else -1
        self.generated = self.findData(str(singing)) if singing else -1
        self.default = self.findData(str(current)) if current else -1
        if automatic:
            self.automatic()
        else:
            self.setCurrentIndex(self.default)
            self.setToolTip("Change the track to repeat this line with the same timing. The main player keeps its track.")
        if self.count() <= 1 + int(automatic):
            self.hide()

    def automatic(self, *, sung=False, check=False):
        target = self.generated if sung else self.original if check else self.default
        if target <= 0:
            target = 1
        if target < self.count():
            self.setItemText(0, "Auto · " + self.itemText(target))
            self.setItemData(0, self.itemData(target))


class _LineTable(QTableWidget):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.currentItem() and self.currentItem().isSelected():
            self.scrollToItem(self.currentItem())


class LyricLines(QWidget):
    """Keep the original headers, time precision, blank rows and backing markers."""

    def __init__(self, editor, initial):
        super().__init__()
        self.editor = editor
        # A merge shifts every later row. Compare each complete timed line
        # with the original so unchanged lyrics are still shown as unchanged.
        self.original = set(initial.splitlines())
        self.updating = False
        self.lines = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        self.table = _LineTable(0, 3)
        table = self.table
        table.setAccessibleName("Timed lyric lines")
        table.setAccessibleDescription(
            "Press Enter to edit the words, double-click a time to change it, or select lines to merge."
        )
        table.setHorizontalHeaderLabels(["Time", "Part", "Lyrics"])
        table.horizontalHeaderItem(0).setToolTip("Double-click the time to change when a line starts.")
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
        table.setSelectionMode(QAbstractItemView.SelectionMode.ContiguousSelection)
        table.setMinimumHeight(112)
        table.currentCellChanged.connect(self.choose)
        table.cellActivated.connect(lambda _, column: self.time_button.click() if column == 0 else self.focusLine())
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
        self.range_caption = QLabel()
        self.range_caption.setObjectName("purple")
        self.range_caption.hide()
        edit.addWidget(self.range_caption, 1)
        edit.addWidget(self.caption)
        edit.addWidget(self.entry, 1)
        self.time_button = QPushButton("Edit time…")
        self.time_button.setToolTip("Change a start time or move selected lines, later lines or all lyrics together.")
        self.merge_button = QPushButton("Merge lines…")
        self.merge_button.setToolTip("Select consecutive lines or choose the first and last lines in the preview.")
        for action in (self.time_button, self.merge_button):
            action.setObjectName("ghost")
            action.setAutoDefault(False)
            action.setCursor(Qt.CursorShape.PointingHandCursor)
            edit.addWidget(action)
        table.itemSelectionChanged.connect(self.update_actions)
        layout.addLayout(edit)
        layout.addWidget(table, 1)
        self.stack = ui.PageStack()
        self.stack.addWidget(self)
        self.stack.addWidget(editor)
        # The table has its own scrollbar. Let it shrink before forcing the
        # entire vocal editor and its actions off a small screen.
        self.stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.stack.setMinimumHeight(164)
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
        if len(self.selected_lines()) > 1:
            self.merge_button.click()
            return
        self.entry.setFocus()
        self.entry.selectAll()

    def selected_lines(self):
        return sorted(self.lines[cell.row()][0] for cell in self.table.selectionModel().selectedRows())

    def update_actions(self):
        rows = self.table.selectionModel().selectedRows()
        count = len(rows)
        if count > 1:
            times = [self.lines[row.row()][2] for row in sorted(rows, key=lambda item: item.row())]
            self.range_caption.setText(f"{count} lines selected   ·   {times[0]} – {times[-1]}")
        self.range_caption.setVisible(count > 1)
        self.caption.setVisible(count <= 1)
        self.entry.setVisible(count <= 1)
        self.time_button.setEnabled(bool(self.lines))
        self.merge_button.setEnabled(len(self.lines) > 1)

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
            if len(minutes) > 4:
                return math.inf
            return abs(60 * int(minutes) + float(rest) - seconds)

        row = min(range(len(self.lines)), key=distance)
        self.table.setCurrentCell(row, 2)
        self.table.scrollToItem(self.table.item(row, 2))

    def selected_time(self):
        match = TIMED.match(self.editor.textCursor().block().text())
        if match:
            minutes, rest = match[2].split(":")
            if len(minutes) <= 4:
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
                self.mark(row, text[idx])
            table.setUpdatesEnabled(True)
        self.entry.setEnabled(bool(self.lines))
        self.toggle.setEnabled(bool(self.lines))
        self.follow_cursor()
        self.update_actions()
        if not self.lines:
            self.entry.clear()

    def mark(self, row, line):
        changed = line not in self.original
        self.table.item(row, 2).setForeground(QColor("#93eace" if changed else "#eff0fa"))
        self.table.item(row, 2).setData(
            Qt.ItemDataRole.AccessibleDescriptionRole, "Changed lyric" if changed else ""
        )
        self.table.item(row, 1).setText(
            ("Backing" if re.fullmatch(r"\(.*\)\s*", self.lines[row][-1]) else "Lead")
            + ("  •" if changed else "")
        )

    def set_holds(self, holds, deliveries):
        labels, named = {}, {}
        for i, (_, _, stamp, words) in enumerate(self.lines):
            minutes, seconds = stamp.split(":")
            if len(minutes) > 4 or words.lstrip().startswith("("):
                continue
            start = 60 * int(minutes) + float(seconds)
            if start in holds:
                labels[i] = max(holds[start], key=lambda h: h.duration)
            delivery = deliveries.get(start)
            if delivery and delivery.name:
                named[i] = delivery
            item = self.table.item(i, 2)
            item.setToolTip(words + ("\n" + delivery.description if i in named else ""))
        delegate = self.table.itemDelegateForColumn(2)
        delegate.holds, delegate.deliveries = labels, named
        self.table.viewport().update()

    def follow_cursor(self):
        if self.updating or not self.lines:
            return
        idx = self.editor.textCursor().blockNumber()
        row = next((r for r, line in enumerate(self.lines) if line[0] >= idx), len(self.lines) - 1)
        with QSignalBlocker(self.table):
            self.table.setCurrentCell(row, 2)
        self.update_actions()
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
            self.entry.setCursorPosition(0)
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
            self.mark(row, prefix + words)
        finally:
            self.updating = False


def utf16_length(text):
    """Qt positions count UTF-16 code units, even on a line with emoji."""
    return len(text.encode("utf-16-le")) // 2


def _read_checks(session, latest):
    """Keep general playback suggestions separate from automatic word guesses."""
    def load(path, fallback):
        try:
            if not path.is_symlink() and path.is_file() and path.stat().st_size <= 12_000_000:
                return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            pass
        return fallback

    intervals = []
    info = load(latest / "Performance.json", {}) if latest else {}
    stats = info.get("cue_recovery") if isinstance(info, dict) else None
    takes = info.get("vocal_takes") if isinstance(info, dict) else None
    for source, field, reason in (
        (stats, "review_ranges", "Possible gap"),
        (stats, "estimated_ranges", "Recovered words"),
        (stats, "second_reader_ranges", "Second transcript"),
        (stats, "sustained_ranges", "Possible held note"),
        (takes, "review_ranges", SUNG_CHECK),
    ):
        rows = source.get(field) if isinstance(source, dict) else None
        for pair in rows if isinstance(rows, list) else ():
            if (isinstance(pair, list) and len(pair) == 2
                    and all(type(t) in (float, int) for t in pair)
                    and 0 <= pair[0] < pair[1] < 86400):
                intervals.append((*pair, reason, None))
    review = load(latest / "Lyric review.json", {}) if latest else {}
    words = review.get("words") if isinstance(review, dict) else None
    if not isinstance(words, list):
        words = load(session / "Words.json", [])
    entries = []
    for w in words if isinstance(words, list) else ():
        if not isinstance(w, dict) or w.get("backing") or not isinstance(w.get("word"), str):
            continue
        a, b, confidence = w.get("start"), w.get("end"), w.get("confidence", 1)
        if (all(type(v) in (int, float) for v in (a, b, confidence))
                and 0 <= a < b < 86400 and 0 <= confidence <= 1):
            # With two readers an isolated word match can be misleading.
            # Bring borderline letter matches to the listener as well.
            limit = 0.55 if w.get("reader") == "qwen3" else 0.5
            uncertain = confidence < limit and not (w.get("from_reference") or w.get("reviewed"))
            entries.append((a, b, word_edits.clean(w["word"]), uncertain))
    return intervals, sorted(entries, key=lambda x: x[0])


class LyricChecks(QComboBox):
    """Listen to short review intervals and select their matching words."""

    audition = pyqtSignal(float, float)

    def __init__(self, parent, lines, session, latest):
        super().__init__(parent)
        self.lines = lines
        self.fixed, self.words = _read_checks(session, latest)
        self.starts = [w[0] for w in self.words]
        self.confirmed = {}
        self.resume_after = None
        self.setAccessibleName("Review suggested lyric intervals")
        self.setToolTip("Listen to flagged words or passages. F8 goes forward, Shift+F8 goes back.")
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(15)
        self.setMaximumWidth(260)
        self.activated.connect(self.go)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        lines.editor.textChanged.connect(lambda: self.timer.start(140))
        self.shortcut = QShortcut(QKeySequence("F8"), parent, activated=self.advance)
        self.shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.previous = QShortcut(QKeySequence("Shift+F8"), parent, activated=lambda: self.advance(-1))
        self.previous.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.refresh()

    def uncertain(self):
        for row, (_, _, stamp, text) in enumerate(self.lines.lines):
            if text.strip().startswith("("):
                continue
            minutes, seconds = stamp.split(":")
            t = 60 * float(minutes) + float(seconds)
            if not math.isfinite(t):
                continue
            i = bisect_left(self.starts, t - 0.025)
            if i == len(self.words) or abs(self.starts[i] - t) > 0.025:
                continue
            tokens = list(re.finditer(r"\S+", text))
            if not 0 < len(tokens) <= 400:
                continue
            keys = [word_edits.clean(m[0]) for m in tokens]
            line = self.words[i : i + len(tokens)]
            if keys == [p[2] for p in line]:
                self.confirmed[i] = line
                pairs = enumerate(line)
            elif i in self.confirmed:
                # Only carry suggestions across an edit after the exact
                # line was seen. Keep the unedited words at either end,
                # even if a correction changed the length of the line.
                known = self.confirmed[i]
                old = [p[2] for p in known]
                blocks = SequenceMatcher(None, old, keys, autojunk=False).get_matching_blocks()
                if sum(n for _, _, n in blocks) * 2 < max(len(old), len(keys)):
                    continue
                pairs = ((b + k, known[a + k]) for a, b, n in blocks
                         if n > 1 or a == b or a + n == len(old) and b + n == len(keys)
                         for k in range(n))
            else:
                continue
            groups = []
            for k, (a, b, name, weak) in pairs:
                if not weak or not name:
                    continue
                if (groups and k == groups[-1][1] + 1 and a - groups[-1][3] < 0.45
                        and b - groups[-1][2] <= 2.8):
                    groups[-1][1], groups[-1][3] = k, b
                else:
                    groups.append([k, k, a, b])
            for first, last, a, b in groups:
                start, stop = tokens[first].start(), tokens[last].end()
                phrase = text[start:stop]
                location = row, utf16_length(text[:start]), utf16_length(phrase)
                yield a, b, "Check “" + phrase + "”", location

    def refresh(self):
        self.timer.stop()
        previous = self.currentData()
        self.clear()
        checks = sorted([*self.fixed, *self.uncertain()], key=lambda v: v[0])
        self.setVisible(bool(checks))
        self.shortcut.setEnabled(bool(checks))
        self.previous.setEnabled(bool(checks))
        if previous:
            self.resume_after = previous[0]
        if not checks:
            self.resume_after = None
        self.addItem(f"Check flagged lines ({len(checks)})", None)
        for i, item in enumerate(checks, 1):
            t, _, label, _ = item
            stamp = f"{int(t) // 60}:{int(t) % 60:02}"
            self.addItem(f"{stamp}  ·  {label}", item)
            if previous and item[:3] == previous[:3]:
                self.setCurrentIndex(i)
                self.resume_after = None

    def advance(self, step=1):
        if self.timer.isActive():
            self.refresh()
        if self.count() > 1:
            last = self.count() - 1
            if self.currentIndex():
                index = 1 + (self.currentIndex() - 1 + step) % last
            else:
                index = 1 if step > 0 else last
                if self.resume_after is not None:
                    order = range(1, self.count()) if step > 0 else range(last, 0, -1)
                    index = next((i for i in order if
                                  (self.itemData(i)[0] - self.resume_after) * step > 0), index)
            self.setCurrentIndex(index)
            self.go()

    def checks_singing(self):
        item = self.currentData()
        return bool(item and item[2] == SUNG_CHECK)

    def go(self):
        if self.timer.isActive():
            self.refresh()
        item = self.currentData()
        if not item:
            return
        self.resume_after = None
        start, end, _, location = item
        lines = self.lines
        if location is None:
            lines.select_time(start)
        else:
            row, offset, length = location
            lines.table.setCurrentCell(row, 2)
            lines.table.scrollToItem(lines.table.item(row, 2))
            if lines.stack.currentIndex() == 0:
                lines.entry.setFocus()
                lines.entry.setSelection(offset, length)
            else:
                index, prefix, _, _ = lines.lines[row]
                block = lines.editor.document().findBlockByNumber(index)
                cursor = QTextCursor(block)
                at = block.position() + utf16_length(prefix) + offset
                cursor.setPosition(at)
                cursor.setPosition(at + length, QTextCursor.MoveMode.KeepAnchor)
                lines.editor.setTextCursor(cursor)
                lines.editor.setFocus()
        self.audition.emit(start, end)


def search_format(active=False):
    fmt = QTextCharFormat()
    fmt.setBackground(QColor("#9debd3" if active else "#634a19"))
    fmt.setForeground(QColor("#12261f" if active else "#fff2c9"))
    fmt.setFontUnderline(active)
    return fmt


class _LyricMatches(QStyledItemDelegate):
    """Draw the same word highlights in line view without changing item text."""

    picked = pyqtSignal(int)

    def __init__(self, table):
        super().__init__(table)
        self.rows = {}
        self.targets = {}
        self.holds = {}
        self.deliveries = {}

    def clear(self):
        self.rows.clear()
        self.targets.clear()

    def spans(self, index, selected, text):
        return [
            (number, offset, hit.cursor.selectionEnd() - hit.cursor.selectionStart(), hit.format)
            for number, offset, hit in self.rows.get(index.row(), ())
        ]

    def visible_text(self, opt, width):
        return opt.fontMetrics.elidedText(opt.text, opt.textElideMode, width)

    def editorEvent(self, event, model, option, index):
        if (event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton
                and not event.modifiers()):
            x = event.position().x() - option.rect.left()
            for left, right, number in self.targets.get(index.row(), ()):
                if left <= x < right:
                    self.picked.emit(number)
                    break
        return super().editorEvent(event, model, option, index)

    def paint(self, painter, option, index):
        held = self.holds.get(index.row())
        delivery = self.deliveries.get(index.row())
        if not held and not delivery:
            return self.paint_words(painter, option, index)
        # Reserve a separate area, so badges never cover a word or become
        # searchable text, even when the query matches a timestamp.
        if delivery:
            available = max(60, option.rect.width() - 230 - option.fontMetrics.horizontalAdvance(delivery.duration))
            sound = option.fontMetrics.elidedText(delivery.caption, Qt.TextElideMode.ElideRight, available)
            text = (sound + "   " + delivery.duration).rstrip()
        else:
            text = f"Hold ≈ {held.duration:.1f} s"
        size = option.fontMetrics.horizontalAdvance(text) + 32
        if option.rect.width() < size + 180:
            return self.paint_words(painter, option, index)
        words = QStyleOptionViewItem(option)
        words.rect = option.rect.adjusted(0, 0, -size, 0)
        self.paint_words(painter, words, index, full=option)
        painter.save()
        painter.setPen(QColor("#9af2d6" if held else "#f5d399"))
        area = option.rect.adjusted(option.rect.width() - size, 0, -12, 0)
        painter.drawText(area, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
        painter.restore()

    def paint_words(self, painter, option, index, full=None):
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style()
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
        text = self.visible_text(opt, rect.width())
        original = opt.text
        spans = self.spans(index, selected, text)
        if not spans and full is None:
            return super().paint(painter, option, index)
        opt.text = ""
        if full is not None:
            opt.rect = full.rect
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        if not text:
            return
        layout = QTextLayout(text, opt.font)
        formats = []
        for _, offset, length, fmt in spans:
            span = QTextLayout.FormatRange()
            span.start = offset
            span.length = length
            span.format = fmt
            formats.append(span)
        if full is not None and index.row() in self.holds:
            # The time column is part of the list string, but separate in the
            # table. Never apply the underline to search text elided on the left.
            lead = original.partition("     ")[2] if isinstance(opt.widget, QListWidget) else original
            offset = len(original) - len(lead.lstrip())
            lo, hi = self.holds[index.row()].mark
            if text.startswith(original[:offset + hi]):
                mark = QTextLayout.FormatRange()
                mark.start = utf16_length(original[:offset + lo])
                mark.length = utf16_length(original[offset + lo:offset + hi])
                mark.format.setFontUnderline(True)
                mark.format.setUnderlineColor(QColor("#8cebcf"))
                formats.append(mark)
        layout.setFormats(formats)
        layout.beginLayout()
        line = layout.createLine()
        line.setNumColumns(utf16_length(text))
        layout.endLayout()
        # Hit-test the actual glyphs, including proportional fonts and emoji.
        targets = self.targets[index.row()] = []
        origin = rect.left() - option.rect.left()
        for (number, *_), span in zip(spans, formats):
            x, _ = line.cursorToX(span.start)
            end, _ = line.cursorToX(span.start + span.length)
            targets.append((origin + min(x, end), origin + max(x, end), number))
        painter.save()
        painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
        selected = opt.state & QStyle.StateFlag.State_Selected
        painter.setPen(opt.palette.color(QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text))
        layout.draw(painter, QPointF(rect.left(), rect.top() + (rect.height() - line.height()) / 2))
        painter.restore()


class _ListeningMatches(_LyricMatches):
    """Highlight the query in visible lines, including a timestamp search."""

    pattern = None

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setWidth(1)  # Keep the lyric inside the viewport, including while searching.
        return size

    def visible_text(self, opt, width):
        text = super().visible_text(opt, width)
        if self.pattern and text != opt.text and not self.pattern.search(text):
            hit = self.pattern.search(opt.text)
            if hit:
                # Keep the timestamp and a little context when the match would
                # otherwise be beyond the right edge of a long lyric.
                stamp, _, _ = opt.text.partition("     ")
                prefix = stamp + "     …"
                start = max(len(prefix) - 1, hit.start() - 12)
                space = opt.text.find(" ", start, hit.start())
                if space >= 0:
                    start = space + 1
                if opt.fontMetrics.horizontalAdvance(prefix + opt.text[start:hit.end()]) > width:
                    start = hit.start()
                text = opt.fontMetrics.elidedText(prefix + opt.text[start:], opt.textElideMode, width)
        return text

    def spans(self, index, selected, text):
        if self.pattern is None:
            return ()
        result = []
        end = offset = 0
        fmt = search_format(selected)
        for number, hit in enumerate(self.pattern.finditer(text)):
            offset += utf16_length(text[end:hit.start()])
            length = utf16_length(hit[0])
            result.append((number, offset, length, fmt))
            offset += length
            end = hit.end()
        return result


class ListeningLines(QListWidget):
    """Keep the live playhead independent of a listener's search or selection."""

    def __init__(self, cues, clock):
        super().__init__()
        self.setAccessibleName("Lyrics by playback time")
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setIconSize(QSize(16, 16))
        self.setUniformItemSizes(True)
        self.matches = _ListeningMatches(self)
        self.setItemDelegate(self.matches)
        self.times, self.at = [], []
        self.backing = set()
        self.sounding = None
        self.play_icon = ui.icon("play", "#80e2c2")
        # Reserve the play marker's space so time and words never jump sideways.
        blank = QPixmap(self.iconSize())
        blank.fill(Qt.GlobalColor.transparent)
        self.idle_icon = QIcon(blank)
        self.hits = []
        self.query = ""
        self.held_only = False
        for seconds, words in cues:
            if not self.times or self.times[-1] != seconds:
                # Empty timestamps end a caption during an instrumental break.
                self.times.append(seconds)
                self.at.append(None)
            if not words.strip():
                continue
            item = QListWidgetItem(self.idle_icon, clock(seconds) + "     " + words)
            item.setData(Qt.ItemDataRole.UserRole, seconds)
            item.setToolTip(words)
            if words.lstrip().startswith("("):
                self.backing.add(self.count())
            if self.at[-1] is None or self.count() not in self.backing:
                self.at[-1] = self.count()
            self.addItem(item)
        self.display_times = self.times

    def set_holds(self, holds, deliveries):
        self.display_times = follow_times(self.times, holds)
        labels, named = {}, {}
        for i in range(self.count()):
            item = self.item(i)
            start = item.data(Qt.ItemDataRole.UserRole)
            if i in self.backing:
                continue
            description = ""
            if start in holds:
                labels[i] = max(holds[start], key=lambda h: h.duration)
                description = f"Vocal held for approximately {labels[i].duration:.1f} seconds"
            delivery = deliveries.get(start)
            if delivery and delivery.name:
                named[i] = delivery
                description = (delivery.description + "   " + delivery.duration).rstrip()
            words = item.text().partition("     ")[2]
            item.setToolTip(words + ("\n" + description if description else ""))
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, description)
        self.matches.holds, self.matches.deliveries = labels, named
        self.viewport().update()

    def selected_time(self):
        item = self.currentItem()
        if item and not item.isHidden():
            return item.data(Qt.ItemDataRole.UserRole)

    def next_time(self, start):
        idx = bisect_right(self.times, start)
        # A parenthesized response can begin while the lead is still singing.
        # Blank cues still end the line, even with no following lyric.
        if self.currentRow() not in self.backing:
            while idx < len(self.times) and self.at[idx] in self.backing:
                idx += 1
        return self.times[idx] if idx < len(self.times) else None

    def center(self, index):
        with QSignalBlocker(self):
            self.setCurrentRow(index)
        if self.currentItem():
            self.scrollToItem(self.currentItem(), QAbstractItemView.ScrollHint.PositionAtCenter)

    def sync(self, seconds, follow, *, force=False):
        i = bisect_right(self.display_times, seconds) - 1
        row = self.at[i] if i >= 0 else None
        if not force and row == self.sounding:
            return False
        if self.sounding is not None:
            self.item(self.sounding).setIcon(self.idle_icon)
        self.sounding = row
        if row is not None:
            self.item(row).setIcon(self.play_icon)
        if follow and not self.query and not self.held_only:
            if row is None and force:
                row = next((r for r in reversed(self.at[:i + 1]) if r is not None), 0)
            if row is not None and row < self.count():
                self.center(row)
        return True

    def find(self, query, seconds, *, held_only=False):
        self.query = query.strip()
        self.held_only = held_only
        words = sorted(set(query.split()), key=len, reverse=True)
        self.matches.pattern = re.compile("|".join(map(re.escape, words)), re.I) if words else None
        self.matches.clear()
        with QSignalBlocker(self):
            ui.filter_list(self, query)
            if words:
                # Only the actual label and detail join the lyric search.
                # Explanatory tooltip text must not create spurious matches.
                terms = [word.casefold() for word in words]
                for i, delivery in self.matches.deliveries.items():
                    item = self.item(i)
                    text = (item.text() + " " + delivery.description).casefold()
                    if all(term in text for term in terms):
                        item.setHidden(False)
            if held_only:
                for i in range(self.count()):
                    if i not in self.matches.holds:
                        self.item(i).setHidden(True)
        self.hits = [i for i in range(self.count()) if not self.item(i).isHidden()]
        self.sync(seconds, True, force=True)
        if (words or held_only) and self.hits:
            self.center(self.hits[0])
        self.viewport().update()

    def advance(self, step):
        if self.hits:
            i = bisect_left(self.hits, self.currentRow())
            self.setCurrentRow(self.hits[(i + step) % len(self.hits)])


class LyricSearch(QWidget):
    """Find one occurrence of a repeated lead phrase before changing it."""

    def __init__(self, lines, replace, page):
        super().__init__()
        self.lines = lines
        self.matches = []
        self.index = None
        self.anchor = 0
        self.moving = False
        self.search_selection = None
        self.highlights = []
        self.delegate = _LyricMatches(lines.table)
        self.delegate.picked.connect(self.go_to)
        lines.table.setItemDelegateForColumn(2, self.delegate)
        self.normal_hit = search_format()
        self.active_hit = search_format(True)
        self.setObjectName("clear")
        self.find = ui.search_field("Find lead words…", "Find lead words")
        self.find.setToolTip(
            "Whole lead words only. Use Enter or F3 to go forward, Shift+Enter or Shift+F3 to go back."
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
        self.previous.setToolTip("Previous match   ·   Shift+F3")
        self.next.setToolTip("Next match   ·   F3")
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
        self.lines.table.currentCellChanged.connect(self.track_row)
        self.lines.entry.textEdited.connect(self.track_cursor)
        self.lines.entry.cursorPositionChanged.connect(self.track_cursor)
        self.lines.entry.selectionChanged.connect(self.track_cursor)
        self.lines.editor.cursorPositionChanged.connect(self.track_cursor)
        self.lines.editor.selectionChanged.connect(self.track_cursor)
        for key, slot in (
            ("Ctrl+F", self.open_bar),
            ("F3", lambda: self.step(1)),
            ("Shift+F3", lambda: self.step(-1)),
            ("Shift+Return", lambda: self.step(-1)),
            ("Shift+Enter", lambda: self.step(-1)),
            ("Esc", lambda: self.open_bar(False)),
        ):
            parent = self if key in ("Shift+Return", "Shift+Enter") else page
            shortcut = QShortcut(QKeySequence(key), parent, activated=slot)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            if key == "Esc":
                self.escape = shortcut
                shortcut.setEnabled(False)
        self.hide()

    def open_bar(self, visible=True):
        if not self.isEnabled():
            return
        editor, entry = self.lines.editor, self.lines.entry
        selected = ""
        if visible and entry.hasFocus():
            selected = entry.selectedText()
        elif visible and editor.hasFocus():
            selected = editor.textCursor().selectedText().replace("\u2029", " ")
            selected = re.sub(r"\[\d+:\d+(?:\.\d+)?\]", " ", selected)
        self.setVisible(visible)
        self.toggle.setChecked(visible)
        self.escape.setEnabled(visible)
        if visible:
            if selected.strip():
                with QSignalBlocker(self.find):
                    self.find.setText(" ".join(selected.split()))
                self.refresh(reset=True)
                self.track_cursor()
            else:
                self.refresh()
            self.find.setFocus()
            if self.matches:
                self.step(0)
            self.find.selectAll()
        else:
            self.delegate.clear()
            self.lines.table.viewport().update()
            editor.setExtraSelections([])
            self.clear_selection()
            focus = self.lines.table if not self.lines.stack.currentIndex() else editor
            focus.setFocus()

    def update_buttons(self):
        available = len(self.matches) > 1 or (bool(self.matches) and self.index is None)
        self.previous.setEnabled(available)
        self.next.setEnabled(available)
        replace = bool(self.matches and self.replacement.text().strip())
        self.single.setEnabled(replace and self.index is not None)
        self.every.setEnabled(replace)

    def track_row(self, row, *_):
        if self.isHidden() or self.moving or not self.matches or not 0 <= row < len(self.lines.lines):
            return
        block = self.lines.editor.document().findBlockByNumber(self.lines.lines[row][0])
        self.anchor = block.position()
        index = bisect_left(self.matches, (self.anchor,))
        if index and self.matches[index - 1][1] > self.anchor:
            index -= 1
        found = index < len(self.matches) and self.matches[index][0] < self.anchor + block.length()
        self.highlight(index if found else None)

    def track_cursor(self, *_):
        if self.isHidden() or self.moving or self.lines.updating or not self.matches:
            return
        editor, entry = self.lines.editor, self.lines.entry
        if editor.hasFocus():
            cursor = editor.textCursor()
            start, end = cursor.selectionStart(), cursor.selectionEnd()
        elif entry.hasFocus() and 0 <= self.lines.table.currentRow() < len(self.lines.lines):
            block, prefix, _, words = self.lines.lines[self.lines.table.currentRow()]
            if words != entry.text():
                return
            base = editor.document().findBlockByNumber(block).position() + utf16_length(prefix)
            start = end = base + entry.cursorPosition()
            if entry.hasSelectedText():
                start = base + entry.selectionStart()
                end = start + utf16_length(entry.selectedText())
        else:
            return
        self.anchor = start
        index = bisect_left(self.matches, (start,))
        for hit in (index, index - 1):
            if 0 <= hit < len(self.matches):
                a, b = self.matches[hit]
                if (start == end and a <= start <= b) or (a < end and b > start):
                    self.highlight(hit)
                    return
        self.highlight(None)

    def refresh(self, *, reset=False, show=False):
        if self.isHidden():
            return
        editor = self.lines.editor
        text = editor.toPlainText()
        rows = {line[0]: row for row, line in enumerate(self.lines.lines)}
        self.matches.clear()
        self.highlights.clear()
        self.delegate.clear()
        # Convert Python character offsets once, in order. A lyric can span
        # multiple lines, but timestamps are never part of a word highlight.
        last = position = 0
        for start, end in word_edits.lead_matches(text, self.find.text()):
            left = position + utf16_length(text[last:start])
            position = left + utf16_length(text[start:end])
            last = end
            block = editor.document().findBlock(left)
            while block.isValid() and block.position() < position:
                row = rows.get(block.blockNumber())
                prefix = utf16_length(self.lines.lines[row][1]) if row is not None else 0
                a = max(left, block.position() + prefix)
                b = min(position, block.position() + block.length() - 1)
                if a < b:
                    hit = QTextEdit.ExtraSelection()
                    hit.cursor = QTextCursor(block)
                    hit.cursor.setPosition(b)
                    hit.cursor.setPosition(a, QTextCursor.MoveMode.KeepAnchor)
                    self.highlights.append((len(self.matches), hit))
                    if row is not None:
                        offset = a - block.position() - prefix
                        self.delegate.rows.setdefault(row, []).append((len(self.matches), offset, hit))
                block = block.next()
            self.matches.append((left, position))
        index = self.index
        if reset or index is None or index >= len(self.matches):
            index = 0
        self.highlight(index if self.matches else None, rebuild=True)
        if not self.matches:
            self.clear_selection()
        elif show:
            self.step(0)
        elif not reset and editor.hasFocus():
            self.track_cursor()

    def clear_selection(self):
        cursor = self.lines.editor.textCursor()
        if self.search_selection == (cursor.selectionStart(), cursor.selectionEnd()):
            cursor.clearSelection()
            self.lines.editor.setTextCursor(cursor)
            if not self.lines.entry.hasFocus():
                self.lines.entry.deselect()
        self.search_selection = None

    def highlight(self, index, *, rebuild=False):
        if not rebuild and self.index == index:
            return
        self.index = index
        if index is not None:
            self.count.setText(f"{index + 1} of {len(self.matches)}")
        elif self.matches:
            self.count.setText("1 match" if len(self.matches) == 1 else f"{len(self.matches)} matches")
        else:
            self.count.setText("No matches" if self.find.text().strip() else "")
        for number, hit in self.highlights:
            hit.format = self.active_hit if number == index else self.normal_hit
        self.lines.editor.setExtraSelections([hit for _, hit in self.highlights])
        self.lines.table.viewport().update()
        self.update_buttons()

    def step(self, direction):
        if self.isHidden():
            self.open_bar()
            return
        if not self.matches:
            return
        if self.index is None:
            index = bisect_left(self.matches, (self.anchor,)) - int(direction < 0)
        else:
            index = self.index + direction
        self.go_to(index % len(self.matches))

    def go_to(self, index):
        self.highlight(index)
        self.moving = True
        try:
            self.reveal()
        finally:
            self.moving = False

    def after_replacement(self, end, before, after):
        # A replacement may itself contain the search phrase. Skip the new
        # words so repeated presses of Replace advance through the song.
        self.anchor = end + utf16_length(after) - utf16_length(before)
        self.index = None
        self.step(0)

    def reveal(self):
        editor = self.lines.editor
        cursor = next(hit.cursor for index, hit in self.highlights if index == self.index)
        self.search_selection = (cursor.selectionStart(), cursor.selectionEnd())
        editor.setTextCursor(cursor)
        if self.lines.stack.currentIndex():
            editor.centerCursor()
        else:
            self.lines.follow_cursor()
            row = self.lines.table.currentRow()
            if row >= 0:
                self.lines.table.scrollToItem(self.lines.table.item(row, 2))
                offset = cursor.positionInBlock() - utf16_length(self.lines.lines[row][1])
                if offset >= 0:
                    self.lines.entry.setSelection(offset, cursor.selectionEnd() - cursor.selectionStart())
