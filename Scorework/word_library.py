"""Per-occurrence assignments and a reusable library for one vocal performance."""

from pathlib import Path
import setup_dialog
import studio_ui as ui
from PyQt6.QtCore import QEvent, QTimer, Qt, QUrl, QItemSelectionModel
from PyQt6.QtGui import QDesktopServices, QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import word_edits as we
import word_samples as ws
import word_fit
import word_phones
from word_capture import (
    APP,
    FILES,
    Capture,
    ExampleJob,
    Job,
    Player,
    button,
    choice,
    label,
    row,
    stamp,
)


def name_for(item, entries):
    value = ws.assignment(item)
    if not value and item.get("pronounce"):
        return "Sing " + word_phones.display(item["pronounce"])
    return (
        entries.get(value["id"], {}).get("name", "Missing recording")
        if value
        else "Auto"
    )


def fill_values(combo, entries):
    combo.clear()
    combo.addItem("Auto", None)
    combo.addItem("Sing as…", "spelling")
    for uid, entry in entries.items():
        combo.addItem(entry["name"], uid)
        combo.setItemData(
            combo.count() - 1, description(entry), Qt.ItemDataRole.ToolTipRole
        )


def description(entry):
    return "  ·  ".join(
        [
            entry["word"],
            ws.ORIGINS[entry["origin"]],
            ws.STYLES[entry["style"]],
            f"{entry['frames'] / ws.RATE:.3f} s",
        ]
    )


def changed(p):
    return tuple(map(we.clean, we.TOKEN.findall(p["old"]))) != ws.key(p)[3]


def swap_hint(first, second, *, different):
    a, b = (max(0.0, p["end"] - p["start"]) for p in (first, second))
    times = f"{a:.2f} s and {b:.2f} s. "
    if not different:
        return times + "Same word. You can swap the two vocal takes."
    if min(a, b) * 1.5 < max(a, b):
        return times + "To avoid stretching, choose Swap words → Lyrics only · Auto."
    return times + "Swap copies vocals. Use the arrow for Lyrics only · Auto."


def describe_fit(p, entry, mode):
    n = p["end"] - p["start"]
    alerts = []
    if not 0.45 <= n * ws.RATE / entry["frames"] <= 2.25:
        alerts.append("Large stretch. Check the word in the mix.")
    if mode == "voice" or entry.get("phones"):
        words = tuple(map(we.clean, we.TOKEN.findall(entry["word"])))
        if words != ws.key(p)[3]:
            alerts.append("The recording and the lyric have different spellings.")
    if mode == "voice" and entry["origin"] == "isolated":
        alerts.append("Uses the original isolated voice.")
    return " ".join(alerts)


class WordMap(QDialog):
    def __init__(
        self, parent, root, base, original, text, phrases, assigned, *, focus=-1, column=None
    ):
        super().__init__(parent)
        self.root = Path(root)
        self.base = base
        self.original = original
        self.text = text
        self.phrases = phrases
        self.sources = ws.slots(original, original, phrases)
        self.job = Job(self, self.root, base)
        self.exampleJob = ExampleJob(self, self.root, base)
        self.player = Player(self, self.message, self.playing)
        self.assignments = list(assigned)
        self.review = False
        self.suppress = False
        self.history = []
        self.entries = {}
        self.auto_example = ""
        self.rows = []
        self.focus = None
        self.resultText = text
        self.last_path = self.root
        self.setWindowTitle("Pronunciation")
        self.resize(1020, 666)
        # The word list and recording sources scroll independently. Keep
        # the actions at the bottom visible even on short laptop displays.
        self.setProperty("scrollableBody", True)
        self.setMinimumSize(655, 365)
        self.setStyleSheet(
            "QLineEdit{background:#202431;border:1px solid #3b4156;border-radius:6px;padding:5px 8px;} QLineEdit:focus{border-color:#bba2ff;} QLineEdit:disabled{color:#8f96af;}"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(17, 16, 17, 14)
        outer.setSpacing(10)
        head = label("Choose a word", "head")
        self.stats = label("", "time", False)
        self.undoBtn = button("Undo", self.undo)
        self.restoreBtn = button("Restore draft", self.restore)
        self.restoreBtn.setToolTip(
            "Load the last words and assignments saved here for this performance."
        )
        try:
            self.restoreBtn.setEnabled(ws.read_draft(self.root, base) is not None)
        except (ValueError, OSError, KeyError, TypeError):
            self.restoreBtn.setEnabled(False)
        outer.addLayout(row(head, self.stats, None, self.undoBtn, self.restoreBtn))
        self.main = QWidget()
        self.main.setObjectName("clear")
        content = QHBoxLayout(self.main)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(13)
        outer.addWidget(self.main, 1)
        left = QVBoxLayout()
        content.addLayout(left, 1)
        self.search = ui.search_field("Find a word or recording…")
        self.filter = choice(
            {
                "all": "All words",
                "changed": "Changed",
                "assigned": "Assigned",
                "auto": "Auto",
            },
            "Filter word list",
        )
        self.allMatching = button("Select matches", self.matches)
        self.allMatching.setToolTip(
            "Select all occurrences of the same new lyric, including other lines."
        )
        left.addLayout(row(self.search, self.filter))
        self.grid = QTableWidget(0, 4)
        self.grid.setAccessibleName("Lead words with recording assignments")
        self.grid.setHorizontalHeaderLabels(["Time", "Original", "New lyric", "Source"])
        self.grid.setStyleSheet("""QHeaderView::section{background:#252936;color:#c0c6d6;padding:6px;border:0;}
        QTableWidget{background:#191c25;alternate-background-color:#1c202b;gridline-color:#272c39;
        border:1px solid #343846;selection-background-color:#483c6a;selection-color:white;}
        QTableWidget::item{padding:1px 5px;} QLineEdit{padding:1px 4px;}""")
        self.grid.setAlternatingRowColors(True)
        self.grid.setShowGrid(False)
        self.centerWord = QTimer(self)
        self.centerWord.setSingleShot(True)
        self.centerWord.timeout.connect(self.center_current)
        self.grid.viewport().installEventFilter(self)
        self.grid.verticalHeader().hide()
        self.grid.verticalHeader().setDefaultSectionSize(32)
        h = self.grid.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.grid.setColumnWidth(0, 85)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.grid.setColumnWidth(1, 94)
        self.grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        left.addWidget(self.grid, 1)
        self.context = label("", "purple")
        self.context.setMinimumHeight(24)
        left.addWidget(self.context)
        self.editBtn = button("Edit word", self.edit_selected)
        self.swapBtn = button("Swap words", self.swap)
        self.swapBtn.setToolTip("Ctrl-click two unchanged words to exchange their lyrics and generated vocals.")
        swap_group = QWidget()
        swap_row = QHBoxLayout(swap_group)
        swap_row.setContentsMargins(0, 0, 0, 0)
        self.swapOptions = ui.split_options(swap_row, self.swapBtn, "Choose how to swap words")
        menu = self.swapOptions.menu()
        menu.addSection("Swap using")
        menu.addAction("Generated vocals").triggered.connect(lambda: self.swap())
        self.isolatedSwap = menu.addAction("Isolated singer")
        self.isolatedSwap.triggered.connect(lambda: self.swap("isolated"))
        self.isolatedSwap.setEnabled((self.root / "vocals.flac").is_file())
        menu.addSeparator()
        self.textSwap = menu.addAction("Lyrics only · Auto")
        self.textSwap.triggered.connect(lambda: self.swap("auto"))
        left.addLayout(row(self.editBtn, self.allMatching, swap_group, None))
        instructions = "Ctrl-click two words to swap. Shift-click selects a range."
        self.grid.setAccessibleDescription(instructions)
        self.selectionHelp = label(instructions)
        left.addWidget(self.selectionHelp)
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setMinimumWidth(252)
        panel.setMaximumWidth(314)
        right = QVBoxLayout(panel)
        right.setContentsMargins(14, 12, 14, 13)
        right.setSpacing(7)
        self.sourcePanel = ui.scroll(panel)
        self.sourcePanel.setMinimumWidth(285)
        self.sourcePanel.setMaximumWidth(326)
        content.addWidget(self.sourcePanel, 0)
        right.addWidget(label("Pronunciation source", "head"))
        self.selected = label("Select a word", "purple")
        right.addWidget(self.selected)
        self.value = QComboBox()
        self.value.setAccessibleName("Pronunciation source")
        self.value.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.value.setMinimumContentsLength(12)
        right.addWidget(self.value)
        self.spelling = QLineEdit()
        self.spelling.setMaxLength(120)
        self.spelling.setAccessibleName("Sing as, without changing the lyric")
        self.spelling.setPlaceholderText("Type how it sounds")
        self.spelling.setClearButtonEnabled(True)
        self.spelling.returnPressed.connect(self.assign)
        right.addWidget(self.spelling)
        self.mode = choice(ws.MODES, "Use recording as")
        self.preview = button("Hear spoken example", self.listen)
        right.addLayout(row(self.mode, self.preview))
        self.detail = label()
        self.detail.setMinimumHeight(32)
        right.addWidget(self.detail)
        self.useWord = QCheckBox("Also replace lyric text")
        self.useWord.setToolTip(
            "Use the word saved with this recording at every selected position. Leave clear to keep the current spelling."
        )
        self.useWord.setVisible(False)
        right.addWidget(self.useWord)
        self.assignBtn = button("Use for selection", self.assign)
        self.autoBtn = button("Reset to Auto", self.clear_selected)
        right.addWidget(self.assignBtn)
        right.addWidget(self.autoBtn)
        self.assignAll = button(
            "Assign to all matching lyrics", lambda: self.assign(True)
        )
        right.addWidget(self.assignAll)
        right.addSpacing(5)
        right.addWidget(ui.rule())
        right.addWidget(label("ADD A SOURCE", "section"))
        self.create = {}
        for op, caption, key in (
            ("mic", "Record my voice", "mic"),
            ("file", "Import audio file", "open"),
            ("song", "Choose from this song", "wave"),
            ("tts", "Generate speech", "models"),
        ):
            item = self.create[op] = ui.decorate(button(caption, lambda k=op: self.capture(k), "nav"), key)
            right.addWidget(item)
        self.create["tts"].setToolTip(
            "Try local speech using an isolated vocal line as the reference."
        )
        right.addStretch()
        self.folderBtn = button("Open recordings folder", self.open_folder, "ghost")
        right.addWidget(self.folderBtn)
        self.status = label()
        self.status.setMinimumHeight(20)
        outer.addWidget(self.status)
        self.applyBtn = button("Keep changes", self.apply)
        self.reviewBtn = button("Keep and review timing", lambda: self.apply(True), "primary")
        self.reviewBtn.setToolTip(
            "Save the draft, then review the changed words and compare a short clip."
        )
        outer.addLayout(
            row(
                button("Cancel", self.reject, "ghost"),
                None,
                self.applyBtn,
                self.reviewBtn,
            )
        )
        self.search.textChanged.connect(self.filter_rows)
        self.filter.currentIndexChanged.connect(self.filter_rows)
        self.grid.itemChanged.connect(self.edit_word)
        self.grid.itemSelectionChanged.connect(self.selection_changed)
        self.grid.cellDoubleClicked.connect(self.double_click)
        self.value.currentIndexChanged.connect(self.pick)
        self.value.activated.connect(self.choose_source)
        self.spelling.textEdited.connect(self.pending_sound)
        self.mode.currentIndexChanged.connect(self.describe)
        self.refresh_entries()
        self.reset(text, assigned, focus, column)
        if not self.issue:
            self.message("Choose Sing as to change the sound while keeping the written lyric.")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "selectionHelp"):
            self.selectionHelp.setVisible(self.height() >= 490)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize and obj is self.grid.viewport():
            # The table is populated before its page is shown. Keep the
            # selected word in view once the actual page size is known.
            self.centerWord.start(0)
        return super().eventFilter(obj, event)

    def center_current(self):
        item = self.grid.currentItem()
        if item and self.isVisible() and not self.grid.isRowHidden(item.row()):
            self.grid.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)

    def message(self, s):
        self.status.setText(s)

    def refresh_entries(self):
        self.entries = {p["id"]: p for p in ws.library(self.root)}
        self.value.blockSignals(True)
        fill_values(self.value, self.entries)
        self.value.blockSignals(False)
        self.folderBtn.setVisible(ws.folder(self.root).is_dir())

    def reset(self, text, links, focus=-1, column=None):
        rows = ws.slots(self.original, text, self.phrases)
        if not rows:
            raise ValueError("This performance has no timed lead words.")
        saved = {ws.key(p): ws.sources(p) for p in links if ws.assigned(p)}
        self.text = text
        self.rows = rows
        self.issue = False
        self.suppress = True
        self.grid.setRowCount(0)
        self.grid.setRowCount(len(rows))
        self.grid.setUpdatesEnabled(False)
        for i, p in enumerate(rows):
            if ws.key(p) in saved:
                p.update(saved.pop(ws.key(p)))
            for col in range(4):
                item = QTableWidgetItem()
                if col != 2:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.grid.setItem(i, col, item)
            self.paint_row(i)
        self.grid.setUpdatesEnabled(True)
        self.filter.setCurrentIndex(0)
        self.search.clear()
        self.suppress = False
        self.filter_rows()
        line = [i for i, p in enumerate(rows) if p["row"] == focus]
        i = next((i for i in line if column is not None
                  and rows[i]["left"] <= column < rows[i]["right"]), None)
        if i is None:
            i = next((i for i in line if changed(rows[i]) or ws.assigned(rows[i])),
                     line[0] if line else None)
        if i is None:
            i = next(
                (i for i, p in enumerate(rows) if changed(p) or ws.assigned(p)), 0
            )
        self.select([i])
        if saved:
            self.issue = True
            self.message(
                f"{len(saved)} assignments no longer fit the edited words. Check the highlighted lyrics or restore the draft."
            )

    def paint_row(self, i):
        p = self.rows[i]
        entry = self.entries.get((p.get("sample") or {}).get("id"))
        link = ws.assignment(p)
        hint = (
            ws.MODES[link["mode"]]
            if link
            else "Auto generates changed lyrics and keeps unchanged audio."
        )
        if entry:
            hint += "  ·  " + description(entry)
        elif link:
            hint = "Recording missing. Assign another one or use Auto."
        elif p.get("pronounce"):
            hint = "Sing " + word_phones.display(p["pronounce"]) + "  ·  Written lyric stays the same."
        for col, text in enumerate(
            (
                stamp(p["start"]),
                ws.spelling(p),
                p.get("replacement", p["initial"]),
                name_for(p, self.entries),
            )
        ):
            item = self.grid.item(i, col)
            item.setText(text)
            item.setToolTip(hint if col == 3 else p["line"])
            color = [
                "#aeb4cc",
                "#c3cbe3",
                "#d0baff" if changed(p) else "#eef0fb",
                ("#ffb8a0" if link and not entry else "#83e3c9") if ws.assigned(p) else "#a5adc4",
            ][col]
            item.setForeground(QColor(color))

    def indices(self):
        return sorted(
            idx.row()
            for idx in self.grid.selectionModel().selectedRows()
            if not self.grid.isRowHidden(idx.row())
        )

    def select(self, indices, *, reveal=False):
        self.suppress = True
        if reveal:
            self.filter.setCurrentIndex(0)
            self.search.clear()
            for i in range(len(self.rows)):
                self.grid.setRowHidden(i, False)
        self.grid.clearSelection()
        model = self.grid.selectionModel()
        flags = QItemSelectionModel.SelectionFlag
        for i in indices:
            if not self.grid.isRowHidden(i):
                model.select(self.grid.model().index(i, 0), flags.Select | flags.Rows)
        if indices:
            i = indices[0]
            self.grid.setCurrentCell(i, 2, flags.NoUpdate)
            self.grid.scrollToItem(
                self.grid.item(i, 0), QAbstractItemView.ScrollHint.PositionAtCenter
            )
        self.suppress = False
        self.selection_changed()

    def matching(self):
        chosen = self.indices()
        if not chosen:
            return []
        words = {ws.key(self.rows[i])[3] for i in chosen}
        return (
            [i for i, p in enumerate(self.rows) if ws.key(p)[3] in words]
            if len(words) == 1
            else []
        )

    def matches(self):
        ids = self.matching()
        if ids:
            self.select(ids, reveal=True)

    def filter_rows(self, *args):
        if self.suppress:
            return
        what = self.filter.currentData()
        key = self.search.text().strip().casefold()
        ids = self.indices()
        visible = []
        self.suppress = True
        for i, p in enumerate(self.rows):
            visible_now = (
                what == "all"
                or (what == "changed" and changed(p))
                or (what == "assigned" and ws.assigned(p))
                or (what == "auto" and not ws.assigned(p))
            )
            if key and visible_now:
                visible_now = any(
                    key in self.grid.item(i, c).text().casefold() for c in range(4)
                )
            self.grid.setRowHidden(i, not visible_now)
            if visible_now:
                visible.append(i)
        self.suppress = False
        self.select([i for i in ids if i in visible] or visible[:1])

    def edit_selected(self):
        ids = self.indices()
        if len(ids) == 1:
            self.grid.setCurrentCell(ids[0], 2)
            self.grid.editItem(self.grid.item(ids[0], 2))

    def selection_changed(self):
        if self.suppress:
            return
        self.stop_example()
        ids = self.indices()
        self.editBtn.setEnabled(len(ids) == 1)
        self.undoBtn.setEnabled(bool(self.history))
        n = sum(ws.assigned(p) for p in self.rows)
        self.stats.setText(f"{len(self.rows)} words  ·  {n} assigned")
        dirty = bool(n or any(changed(p) for p in self.rows))
        self.reviewBtn.setEnabled(dirty)
        for obj in [self.autoBtn, self.value, self.assignBtn, *self.create.values()]:
            obj.setEnabled(bool(ids))
        self.swapBtn.setEnabled(
            len(ids) == 2
            and all(
                self.rows[i]["last"] == self.rows[i]["first"] + 1
                and not changed(self.rows[i])
                and not ws.assigned(self.rows[i])
                for i in ids
            )
        )
        self.swapOptions.setEnabled(self.swapBtn.isEnabled())
        self.textSwap.setEnabled(len(ids) == 2 and ws.key(self.rows[ids[0]])[3] != ws.key(self.rows[ids[1]])[3])
        self.allMatching.setEnabled(bool(self.matching()))
        self.assignAll.setEnabled(bool(self.matching()))
        self.assignAll.setText(
            f"Use for all matches ({len(self.matching())})"
            if self.matching()
            else "Assign to all matching lyrics"
        )
        if not ids:
            self.context.setText("Clear the search or select a visible word.")
            self.selected.setText("Select a word")
            self.value.setCurrentIndex(0)
            self.pick()
            return
        p = self.rows[ids[0]]
        text = ws.label(p)
        if len(ids) == 1:
            self.selected.setText(text[:38] + "  ·  " + stamp(p["start"]))
            self.context.setText(p["line"][:160])
        else:
            self.selected.setText(f"{len(ids)} words selected")
            self.context.setText(
                "  ·  ".join([ws.label(self.rows[i]) for i in ids[:9]])
                + ("  …" if len(ids) > 9 else "")
            )
        link = ws.assignment(p)
        same = all(ws.sources(self.rows[i]) == ws.sources(p) for i in ids)
        self.auto_example = ""
        self.value.blockSignals(True)
        # A dictionary choice belongs to the selected spelling. Keep the
        # recorded sources available when moving between different words.
        while self.value.count() > len(self.entries) + 2:
            self.value.removeItem(2)
        if len(ws.key(p)[3]) == 1 and self.matching():
            lex = word_fit.dictionary(APP / "models/performance/cmudict.dict")
            word = ws.key(p)[3][0]
            choices = list(word_phones.readings(word, lex))
            if len(choices) > 1:
                if len(ids) == 1:
                    normal = word_phones.resolve(word, lex, *self.neighbors(ids[0]))
                    self.auto_example = word_phones.describe(normal) if normal else ""
                for j, seq in enumerate(choices):
                    code = "[" + " ".join(seq) + "]"
                    self.value.insertItem(j + 2, word_phones.describe(seq), code)
                    self.value.setItemData(j + 2, code, Qt.ItemDataRole.ToolTipRole)
        alias = p.get("pronounce", "") if same and not link else ""
        option = self.value.findData(alias) if alias else -1
        self.spelling.setText(alias if option < 0 else "")
        self.value.setPlaceholderText(
            "Several assignments" if not same else "Missing recording"
        )
        index = self.value.findData(link["id"]) if link else (
            option if option >= 0 else int(bool(alias))
        )
        self.value.setCurrentIndex(index if same else -1)
        self.value.blockSignals(False)
        self.pick()
        if same and link:
            self.mode.setCurrentIndex(self.mode.findData(link["mode"]))
        self.describe()

    def choose_source(self, *_):
        choice = self.value.currentData() or ""
        if choice == "spelling":
            self.spelling.setFocus()
            self.spelling.selectAll()
        elif choice.startswith("["):
            self.assign()
        elif not choice and any(ws.assigned(self.rows[i]) for i in self.indices()):
            self.clear_selected()

    def pending_sound(self, text):
        # Keep a typed hint with the selected word even if the user goes
        # straight to the next row or to Keep changes. One undo per edit.
        if self.value.currentData() != "spelling":
            return
        self.stop_example()
        ids = self.indices()
        if not ids:
            return
        alias = text.strip()
        self.assignAll.setEnabled(False)
        self.preview.setEnabled(False)
        try:
            word_phones.manual(alias)
        except ValueError as exc:
            self.message(str(exc))
            return
        self.assignAll.setEnabled(bool(alias and self.matching()))
        self.preview.setEnabled(bool(alias and len(ids) == 1))
        if not self.typing:
            self.remember()
            self.typing = True
        self.suppress = True
        for i in ids:
            p = self.rows[i]
            p.pop("sample", None)
            if alias:
                p["pronounce"] = alias
            else:
                p.pop("pronounce", None)
                p.pop("diction", None)
            self.paint_row(i)
        self.suppress = False
        n = sum(ws.assigned(p) for p in self.rows)
        self.stats.setText(f"{len(self.rows)} words  ·  {n} assigned")
        self.autoBtn.setVisible(bool(alias))
        self.reviewBtn.setEnabled(bool(n or any(changed(p) for p in self.rows)))
        self.message("Keep changes to save this pronunciation." if alias else "Reset to Auto.")

    def pick(self, *_):
        self.typing = False
        self.stop_example()
        self.useWord.setChecked(False)
        entry = self.entries.get(self.value.currentData())
        if entry:
            self.mode.setCurrentIndex(self.mode.findData(entry["mode"]))
        self.describe()

    def describe(self, *_):
        ids = self.indices()
        choice = self.value.currentData() or ""
        entry = self.entries.get(choice)
        written = choice == "spelling" or choice.startswith("[")
        self.spelling.setVisible(choice == "spelling")
        self.detail.setToolTip("")
        self.mode.setVisible(bool(entry))
        self.preview.setVisible(bool(entry or (len(ids) == 1 and self.value.currentIndex() >= 0)))
        self.preview.setToolTip(
            "Play this recording." if entry else
            "Hear the selected sounds in a spoken example. Use Keep and review timing to hear the singer."
        )
        self.playing(self.player.proc is not None)
        self.assignBtn.setVisible(bool(entry))
        self.autoBtn.setVisible(any(ws.assigned(self.rows[i]) for i in ids))
        self.assignAll.setVisible(bool((entry or written) and len(self.matching()) > 1))
        filled = choice != "spelling" or bool(self.spelling.text().strip())
        self.preview.setEnabled(bool(entry or (len(ids) == 1 and filled)))
        self.mode.setEnabled(bool(entry))
        self.useWord.setVisible(
            bool(
                entry
                and any(
                    ws.key(self.rows[i])[3]
                    != tuple(map(we.clean, we.TOKEN.findall(entry["word"])))
                    for i in ids
                )
            )
        )
        permitted = bool(ids and self.value.currentIndex() >= 0)
        self.assignBtn.setEnabled(permitted)
        self.assignAll.setEnabled(permitted and filled and bool(self.matching()))
        if written:
            self.detail.setText(
                "Try “reed” or “red” for “read”. The lyric stays the same."
                if choice == "spelling" else "Dictionary sound. The lyric stays the same."
            )
        elif not entry:
            self.detail.setText(
                "Choose a recording or set Auto."
                if self.value.currentIndex() < 0
                else "Auto · " + self.auto_example if len(ids) == 1 and self.auto_example
                else "Auto sings changed words. Choose Sing as to change just the pronunciation."
            )
        else:
            self.detail.setText(description(entry))
            self.detail.setToolTip(
                "Pronunciation follows the timing and stress. Use voice puts this recording in the song."
            )
        if not ids:
            return
        alerts = []
        for i in ids:
            p = self.rows[i]
            if entry:
                alert = describe_fit(p, entry, self.mode.currentData())
                if alert and alert not in alerts:
                    alerts.append(alert)
            if changed(p) and len(ids) < 25:
                fit = word_fit.assess(
                    p, lex=word_fit.dictionary(APP / "models/performance/cmudict.dict")
                )
                if fit["level"] >= 2:
                    alerts.append(fit["label"] + "  ·  " + fit["reason"])
            if len(alerts) >= 2:
                break
        if alerts:
            self.message(" ".join(dict.fromkeys(alerts))[:260])
        elif not entry and self.swapBtn.isEnabled() and len(ids) == 2:
            self.message(swap_hint(self.rows[ids[0]], self.rows[ids[1]], different=self.textSwap.isEnabled()))
        elif len(ids) == 1:
            p = self.rows[ids[0]]
            self.message(
                f"{(p['end'] - p['start']):.2f} s in this line. "
                + (
                    "Choose Use for selection to apply this recording."
                    if entry
                    and ws.assignment(p) != ws.recording(entry, self.mode.currentData())
                    else "Choose Keep and review timing to hear the singer."
                    if changed(p) or ws.assigned(p)
                    else "Choose a sound or edit the word to hear it in the song."
                )
            )
        else:
            self.message(
                "Assign a recording to these words or choose Auto to clear their assignments."
            )

    def double_click(self, i, col):
        if col == 3 and self.value.isEnabled():
            self.value.setFocus()
            self.value.showPopup()

    def remember(self):
        self.history.append((self.text, [p.copy() for p in self.rows], self.indices()))
        self.history = self.history[-30:]
        self.undoBtn.setEnabled(True)

    def undo(self):
        if not self.history or self.job.proc:
            return
        self.text, self.rows, selected = self.history.pop()
        self.suppress = True
        self.grid.setRowCount(len(self.rows))
        for i in range(len(self.rows)):
            for c in range(4):
                if not self.grid.item(i, c):
                    cell = QTableWidgetItem()
                    if c != 2:
                        cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.grid.setItem(i, c, cell)
            self.paint_row(i)
        self.suppress = False
        self.select(selected, reveal=True)
        self.message("Undid the last change. Saved recordings are still available.")

    def refresh(self, indices, *, reveal=False):
        self.suppress = True
        for i in indices:
            self.paint_row(i)
        self.suppress = False
        if reveal:
            self.select(indices, reveal=True)
        elif self.search.text() or self.filter.currentData() != "all":
            self.filter_rows()
        else:
            self.selection_changed()

    def edit_word(self, item):
        if self.suppress or item.column() != 2:
            return
        i = item.row()
        p = self.rows[i]
        value = item.text().strip()
        try:
            if (
                len(value) > 120
                or not we.TOKEN.search(value)
                or any(c in value for c in "[]\n\r")
            ):
                raise ValueError(
                    "Enter a word or short phrase. Use the main lyric editor for larger changes."
                )
        except ValueError as exc:
            self.refresh([i])
            self.message(str(exc))
            return
        if value == p.get("replacement", p["initial"]):
            return
        self.remember()
        had = ws.assignment(p)
        p.pop("pronounce", None)
        p.pop("diction", None)
        p.update(new=value, replacement=value)
        self.refresh([i])
        if had:
            self.message(
                "Kept the recording for this position. Choose Reset to Auto to sing the new spelling."
            )

    def neighbors(self, i):
        p = self.rows[i]
        units = self.phrases[p["phrase"]]["units"]
        return word_phones.edited_neighbors(units, p, self.rows[max(0, i - 1):i + 2])

    def playing(self, on):
        name = "Preview" if self.value.currentData() in self.entries else "Hear spoken example"
        self.preview.setText("Stop" if on else name)

    def stop_example(self):
        self.exampleJob.stop()
        self.player.stop()
        self.playing(False)

    def listen(self):
        if self.exampleJob.proc or self.player.proc:
            self.stop_example()
            return
        uid = self.value.currentData()
        if uid in self.entries:
            try:
                self.player.toggle(ws.load(self.root, uid, full=True)[1])
            except (OSError, ValueError, TypeError) as err:
                self.message(str(err))
            return
        ids = self.indices()
        if len(ids) != 1 or self.value.currentIndex() < 0:
            return
        i = ids[0]
        if not setup_dialog.require(self, "Hear a spoken example", ["dictionary"]):
            return
        p = self.rows[i]
        cut = dict(new=p["new"], diction=we.diction(p))
        if uid == "spelling":
            cut["pronounce"] = self.spelling.text().strip()
        elif uid:
            cut.update(pronounce=uid, diction="en")
        neighbors = self.neighbors(i)
        self.preview.setText("Cancel preview")

        def failed(message):
            self.playing(False)
            self.message(message)

        self.exampleJob.hear(cut, neighbors, self.player, failed)

    def assign_value(self, indices, entry, mode, replace=False, *, reveal=False):
        if not indices:
            return
        self.remember()
        for i in indices:
            self.rows[i].pop("pronounce", None)
            self.rows[i].pop("diction", None)
            if entry:
                self.rows[i]["sample"] = ws.recording(entry, mode)
                if replace:
                    self.rows[i].update(new=entry["word"], replacement=entry["word"])
            else:
                self.rows[i].pop("sample", None)
        self.refresh(indices, reveal=reveal)
        word = entry["name"] if entry else "Auto"
        alert = next(
            (
                describe_fit(self.rows[i], entry, mode)
                for i in indices
                if entry and describe_fit(self.rows[i], entry, mode)
            ),
            "",
        )
        self.message(
            f"{word}  ·  {len(indices)} assigned. "
            + (alert or "Keep changes to save this draft.")
        )

    def clear_selected(self):
        ids = self.indices()
        self.assign_value(ids, None, None)
        if ids:
            self.message("Reset to Auto. Your lyrics and the recordings in your library are unchanged.")

    def assign(self, all_matches=False):
        if self.value.currentIndex() < 0:
            return
        ids = self.matching() if all_matches else self.indices()
        choice = self.value.currentData() or ""
        if choice == "spelling" or choice.startswith("["):
            alias = self.spelling.text().strip() if choice == "spelling" else choice
            try:
                if not alias:
                    raise ValueError("Type how the word should sound or choose Reset to Auto.")
                word_phones.manual(alias)
            except ValueError as exc:
                self.message(str(exc))
                self.spelling.setFocus()
                return
            if all(self.rows[i].get("pronounce") == alias and not self.rows[i].get("sample") for i in ids):
                self.message("Pronunciation set. Keep changes to save this draft.")
                return
            self.remember()
            for i in ids:
                p = self.rows[i]
                p.pop("sample", None)
                if choice != "spelling":
                    p.pop("diction", None)
                p["pronounce"] = alias
            self.refresh(ids, reveal=all_matches)
            self.message(f"Pronunciation set for {len(ids)}. The written lyric is unchanged.")
            return
        self.assign_value(
            ids,
            self.entries.get(self.value.currentData()),
            self.mode.currentData(),
            self.useWord.isVisible() and self.useWord.isChecked(),
            reveal=all_matches,
        )

    def capture(self, op):
        indices = self.indices()
        if not indices or self.job.proc:
            return
        self.stop_example()
        file = None
        if op == "file":
            file = QFileDialog.getOpenFileName(
                self, "Choose audio file", str(self.last_path), FILES
            )[0]
            if not file:
                return
            self.last_path = Path(file).parent
        if op == "tts" and not setup_dialog.require(self, "Generate a spoken pronunciation", ["speech"]):
            return
        keys = [self.rows[i] for i in indices]
        d = Capture(self, self.root, self.base, op, keys, self.sources, file)
        title = {"mic":"Record voice","file":"Import audio","song":"Choose from song","tts":"Generate speech"}[op]
        if ui.present(d, title) and d.entry:
            self.refresh_entries()
            self.assign_value(
                indices, d.entry, d.entry["mode"], d.replace.isChecked(), reveal=True
            )
        d.deleteLater()

    def set_busy(self, flag):
        self.main.setEnabled(not flag)
        self.restoreBtn.setEnabled(not flag and self.can_restore)
        self.undoBtn.setEnabled(not flag and bool(self.history))
        self.applyBtn.setEnabled(not flag)
        self.reviewBtn.setEnabled(
            not flag and any(changed(p) or ws.assigned(p) for p in self.rows)
        )

    def swap(self, origin="generated"):
        indices = self.indices()
        if not self.swapBtn.isEnabled() or self.job.proc or len(indices) != 2:
            return
        self.stop_example()
        if origin == "auto":
            if not self.textSwap.isEnabled():
                return
            words = [ws.label(self.rows[i]) for i in reversed(indices)]
            self.remember()
            for i, word in zip(indices, words):
                self.rows[i].update(new=word, replacement=word)
            self.refresh(indices, reveal=True)
            self.message("Swapped the lyrics. Auto will sing them at their new positions.")
            return
        different = self.textSwap.isEnabled()
        self.can_restore = self.restoreBtn.isEnabled()
        self.set_busy(True)
        source = "isolated singer" if origin == "isolated" else "generated vocals"
        self.message(f"Copying both words from the {source}…")

        def success(data):
            self.remember()
            self.refresh_entries()
            for i, entry, original in zip(
                indices, reversed(data["entries"]), data["entries"]
            ):
                self.rows[i].update(
                    new=entry["word"],
                    replacement=entry["word"],
                    sample=ws.swapped(entry, original),
                )
            self.set_busy(False)
            self.refresh(indices, reveal=True)
            note = " Some background audio may be audible." if origin == "isolated" else ""
            if not different:
                self.message(f"Swapped the two vocal takes using the {source}.{note} Review both cuts.")
            else:
                self.message(f"Swapped both words using the {source}.{note} Reset to Auto keeps the new lyrics and removes the assignments.")

        def fail(msg):
            self.set_busy(False)
            self.message(msg)

        self.job.start(
            dict(op="swap", origin=origin, rows=[self.rows[i] for i in indices]),
            success,
            fail,
        )

    def restore(self):
        if self.job.proc:
            return
        try:
            saved = ws.read_draft(self.root, self.base)
            if not saved:
                raise ValueError("No matching word draft.")
            self.remember()
            self.reset(*saved)
            if not self.issue:
                self.message(
                    "Restored the saved words and recordings. Undo goes back to your current version."
                )
        except (ValueError, OSError, KeyError, TypeError) as err:
            self.message(str(err))

    def open_folder(self):
        folder = ws.folder(self.root)
        if folder.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def apply(self, review=False):
        if self.job.proc:
            return
        if self.value.currentData() == "spelling":
            try:
                word_phones.manual(self.spelling.text().strip())
            except ValueError as exc:
                self.message(str(exc))
                self.spelling.setFocus()
                return
        try:
            text = ws.revise(self.text, self.rows)
            links = ws.mappings(self.rows)
            patches = we.plans(
                self.original,
                text,
                self.phrases,
                True,
                samples=links,
                allow_empty=not review,
            )
            attached = {ws.key(p) for p in patches if ws.assigned(p)}
            for i, p in enumerate(self.rows):
                if ws.assigned(p):
                    if ws.key(p) not in attached:
                        self.select([i], reveal=True)
                        raise ValueError(
                            "These edits merged two positions. Set Auto here, apply your text, then assign to the resulting group."
                        )
                if p.get("sample"):
                    try:
                        ws.load(self.root, p["sample"]["id"], full=True)
                    except (ValueError, OSError, KeyError, TypeError):
                        self.select([i], reveal=True)
                        raise ValueError(
                            "That recording is unavailable. Reassign the selected word or set Auto."
                        )
            ws.draft(self.root, self.base, text, links)
        except (ValueError, OSError, KeyError, TypeError) as err:
            self.message(str(err))
            return
        self.review = review
        self.assignments = links
        self.resultText = text
        ids = self.indices()
        self.focus = next(
            (
                ws.index(self.rows[i])
                for i in ids
                if changed(self.rows[i]) or ws.assigned(self.rows[i])
            ),
            None,
        )
        self.accept()

    def done(self, result):
        self.job.stop()
        self.stop_example()
        self.exampleJob.cache.clear()
        super().done(result)
