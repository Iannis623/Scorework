"""Small shared Qt components used by the desktop and its editors."""

from pathlib import Path

from PyQt6.QtCore import QElapsedTimer, QEvent, QSize, Qt, QTimer
from PyQt6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

# Keep the focus outline visible even when the pointer is over the control.
STYLE = """
QWidget {selection-background-color:#62548c;selection-color:white;}
QFrame#top{background:#181b25;border-bottom:1px solid #343946;}
QFrame#side{background:#171a24;border-right:1px solid #303543;}
QFrame#border{background:#383d4d;}
QFrame#clear,QWidget#clear,QScrollArea#clear,QScrollArea#clear > QWidget > QWidget{background:transparent;}
QLabel#brand{font:bold 21px 'IBM Plex Sans';letter-spacing:-.4px;}
QLabel#hero{font:600 27px 'IBM Plex Sans';color:#f3f2ff;letter-spacing:-.4px;}
QLabel#head{font:600 18px 'IBM Plex Sans';}
QLabel#section{color:#b0b8d0;font:600 12px 'IBM Plex Sans';letter-spacing:1px;}
QLabel#sub{color:#bcc3d8;font:13px 'IBM Plex Sans';}
QLabel#green{color:#93eace;}
QLabel#warning{background:#3a3024;color:#ffe1ad;border-radius:6px;padding:8px;}
QLabel#callout{background:#252b3b;color:#dce1f6;border-radius:6px;padding:9px;}
QPushButton{padding:7px 11px;}
QPushButton#primary{border:1px solid transparent;padding:8px 15px;}
QPushButton#quiet{background:transparent;border:1px solid transparent;padding:7px 8px;color:#d5d9eb;}
QPushButton#quiet:hover{background:#2b3040;color:white;}
QPushButton#link{background:transparent;border:1px solid transparent;color:#cebcff;padding:4px;}
QPushButton#link:hover{background:#39314d;}
QPushButton#nav,QPushButton#mode{text-align:left;padding:10px 11px;background:transparent;
    border:1px solid transparent;color:#dde1f3;font:500 14px 'IBM Plex Sans';}
QPushButton#nav:hover,QPushButton#mode:hover{background:#282e3d;color:white;}
QPushButton#nav:checked,QPushButton#mode:checked{background:#373051;color:#f2ecff;border:1px solid #675789;}
QPushButton#nav:disabled,QPushButton#mode:disabled,QPushButton#quiet:disabled,QPushButton#small:disabled,
QPushButton#ghost:disabled,QPushButton#link:disabled{background:transparent;color:#8991a9;border:1px solid transparent;}
QPushButton#disclosure{background:transparent;text-align:left;color:#cbbaff;border:1px solid transparent;padding:6px 3px;}
QPushButton#disclosure:hover{background:#302c41;}
QPushButton#tab{background:transparent;color:#c2c9dd;border:1px solid transparent;border-radius:6px;padding:7px 12px;}
QPushButton#tab:checked{background:#413759;color:#f4eeff;border-color:#70608e;}
QPushButton#tab:hover{background:#353349;}
QPushButton#small{padding:5px 9px;}
QCheckBox{spacing:8px;padding:4px 2px;border:1px solid transparent;border-radius:4px;}
QCheckBox::indicator{width:16px;height:16px;border:1px solid #788199;}
QLineEdit,QPlainTextEdit,QTextEdit,QTextBrowser,QTableView,QTreeView{
    background:#151924;border:1px solid #444d61;border-radius:7px;
    selection-background-color:#524673;selection-color:white;}
QLineEdit{padding:7px 9px;}
QPlainTextEdit,QTextEdit,QTextBrowser{padding:6px;}
QTableView{alternate-background-color:#1b202c;gridline-color:#303644;outline:none;}
QHeaderView::section,QTableCornerButton::section{background:#292f40;color:#d6dbed;
    border:0;border-bottom:1px solid #42495c;padding:6px 5px;text-align:left;}
QTableView::item{border-bottom:1px solid #2e3444;padding:2px 6px;}
QTableView::item:selected,QListWidget::item:selected{background:#40375f;color:#faf8ff;}
QListWidget::item:hover{background:#2b3040;}
QTableView QLineEdit{padding:1px 5px;border-radius:2px;}
QMenu::item{padding:6px 20px 6px 12px;border-radius:4px;}
QMenu::separator{height:1px;background:#51576d;margin:4px 6px;}
QMenu::item:disabled{color:#919bb2;}
QScrollBar::handle{background:#656d84;}
QScrollBar::handle:hover{background:#868eab;}
QSlider#masterVolume{background:transparent;}
QSlider::groove:horizontal{background:#484f66;height:5px;border-radius:2px;}
QSlider::sub-page:horizontal{background:#bda4ff;border-radius:2px;}
QSlider::handle:horizontal{width:15px;margin:-6px 0;background:#dbcfff;border-radius:8px;border:1px solid #302946;}
QSlider::handle:horizontal:focus{background:#97f2d5;}
QLineEdit:focus,QComboBox:focus,QPushButton:focus,QSpinBox:focus,QDoubleSpinBox:focus,QCheckBox:focus,
QRadioButton:focus,QTableView:focus,QTextEdit:focus,QTextBrowser:focus,QPlainTextEdit:focus,QListWidget:focus,
QPushButton#nav:focus,QPushButton#link:focus,QPushButton#primary:focus,QPushButton#small:focus,
QPushButton#ghost:focus,QPushButton#quiet:focus,QPushButton#tab:focus,QPushButton#disclosure:focus,QPushButton#mode:focus{
    border:1px solid #8cebcf;}
QPushButton#primary:focus{background:#9df2d9;color:#10271f;border-color:#f5fffc;}
QTableView::item:focus{border:1px solid #8cebcf;}
QTreeWidget#projectFiles{alternate-background-color:#1b202c;}
QTreeWidget#projectFiles::item{padding:7px 5px;border-bottom:1px solid #303747;}
QTreeWidget#projectFiles::item:selected{background:#40375f;color:white;}
QTreeWidget#projectFiles::item:hover:!selected{background:#292e40;}
QTreeWidget#projectFiles:focus{border:1px solid #8cebcf;}
"""

# Monochrome 24-unit paths. Native text labels remain usable without SVG support.
_PATHS = {
    "open": "M3 19V5h7l2 3h8v3 M3 19l3-8h16l-3 8z",
    "new": "M12 5v14 M5 12h14",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M15 15l6 6",
    "models": "M12 2l10 5-10 5L2 7z M2 12l10 5 10-5 M2 17l10 5 10-5",
    "help": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M9 9a3 3 0 1 1 4 3l-1 1v1 M12 17v.1",
    "sheet": "M10 17V6l10-2v11 M10 10l10-2 M10 17a3.5 2.8 0 1 1-7 0 3.5 2.8 0 1 1 7 0 M20 15a3.5 2.8 0 1 1-7 0 3.5 2.8 0 1 1 7 0",
    "files": "M5 3h9l5 5v13H5z M14 3v6h5 M9 13h6 M9 17h4",
    "mic": "M9 5a3 3 0 1 1 6 0v6a3 3 0 1 1-6 0z M5 10v1a7 7 0 0 0 14 0v-1 M12 18v4 M9 22h6",
    "mix": "M5 3v4m0 4v10 M3 7h4v4H3z M12 3v10m0 4v4 M10 13h4v4h-4z M19 3v6m0 4v8 M17 9h4v4h-4z",
    "wave": "M2 10v4 M6 6v12 M10 3v18 M14 7v10 M18 5v14 M22 10v4",
    "again": "M4 10a8 8 0 1 1 0 5 M4 4v6h6",
    "next": "M9 6l6 6-6 6",
    "previous": "M15 6l-6 6 6 6",
    "up": "M6 15l6-6 6 6",
    "down": "M6 9l6 6 6-6",
    "back": "M20 12H4 M10 5l-7 7 7 7",
    "check": "M4 12l5 5L20 6",
    "choice": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0",
    "chosen": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M8 12l3 3 5-6",
    "history": "M3 11a9 9 0 1 1 2 7 M3 5v6h6 M12 7v5l3 2",
    "expand": "M9 4H4v5 M15 4h5v5 M4 15v5h5 M20 15v5h-5",
    "collapse": "M4 9h5V4 M15 4v5h5 M4 15h5v5 M20 15h-5v5",
    "undo": "M9 5l-6 6 6 6 M3 11h11a6 6 0 0 1 6 6v2",
    "redo": "M15 5l6 6-6 6 M21 11H10a6 6 0 0 0-6 6v2",
    "save": "M12 3v12 M7 10l5 5 5-5 M4 15v5h16v-5",
    "play": "M6 4l13 8L6 20z",
    "pause": "M7 5v14h3V5z M14 5v14h3V5z",
    "volume": "M3 9h4l5-4v14l-5-4H3z M15.5 9a4 4 0 0 1 0 6 M18 6a8 8 0 0 1 0 12",
    "quiet": "M3 9h4l5-4v14l-5-4H3z M15.5 9a4 4 0 0 1 0 6",
    "muted": "M3 9h4l5-4v14l-5-4H3z M16 9l6 6m0-6-6 6",
    "edit": "M3 21l5-1L21 7l-4-4L4 16z M14 6l4 4",
    "close": "M6 6l12 12M18 6L6 18",
}


def icon(key, color="#cdc1f7"):
    data = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 24 24">'
        f'<path d="{_PATHS[key]}" stroke="{color}" stroke-width="1.85" fill="none" '
        'stroke-linecap="round" stroke-linejoin="round"/></svg>'
    )
    pixmap = QPixmap()
    pixmap.loadFromData(data.encode(), "SVG")
    return QIcon(pixmap)


def decorate(btn, key, *, size=18, dark=False):
    btn.setIcon(icon(key, "#27203a" if dark else "#cec4f4"))
    btn.setIconSize(QSize(size, size))
    return btn


def split_options(row, button, label):
    """Keep the one-click action and give its other choices a named arrow."""
    row.setSpacing(0)
    button.setStyleSheet("border-top-right-radius:0;border-bottom-right-radius:0;")
    options = decorate(QPushButton(), "down", size=15)
    options.setAccessibleName(label)
    options.setToolTip(label)
    options.setStyleSheet(
        "QPushButton{border-top-left-radius:0;border-bottom-left-radius:0;padding:2px;}"
        "QPushButton::menu-indicator{image:none;width:0;}"
    )
    options.setFixedWidth(27)
    for item in (button, options):
        item.setObjectName("small")
        item.setAutoDefault(False)
        item.setCursor(Qt.CursorShape.PointingHandCursor)
        row.addWidget(item)
    button.ensurePolished()
    options.setFixedHeight(button.sizeHint().height())
    options.setMenu(QMenu(options))
    return options


class Waveform(QWidget):
    """Keep arrow-key seeking after a click. Show the outline for keyboard use."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.keyboard_focus = False

    def event(self, event):
        kind = event.type()
        if kind == QEvent.Type.FocusIn:
            self.keyboard_focus = event.reason() in (
                Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason,
                Qt.FocusReason.ShortcutFocusReason,
            )
        elif kind in (QEvent.Type.MouseButtonPress, QEvent.Type.FocusOut):
            self.keyboard_focus = False
        elif kind == QEvent.Type.KeyPress and self.hasFocus():
            self.keyboard_focus = True
        else:
            return super().event(event)
        self.update()
        return super().event(event)


def rule():
    line = QFrame()
    line.setObjectName("border")
    line.setFixedHeight(1)
    return line


def scroll(widget):
    area = QScrollArea()
    area.setObjectName("clear")
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(widget)
    return area


class Elapsed(QLabel):
    """Local model jobs can pause between stages for a long time."""

    def __init__(self, task):
        super().__init__()
        self.setObjectName("time")
        self.setAccessibleName(task + " elapsed time")
        self.setToolTip("Elapsed time for this " + task.lower())
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.hide()

    def begin(self):
        self.clock.start()
        self.timer.start(1000)
        self.tick()
        self.show()

    def tick(self):
        minutes, seconds = divmod(self.clock.elapsed() // 1000, 60)
        self.setText(f"{minutes}:{seconds:02}")

    def end(self):
        self.timer.stop()
        self.hide()


class PageStack(QStackedWidget):
    """Inactive, larger pages should not force the entire window off screen."""

    def minimumSizeHint(self):
        return QSize(0, 0)

    def sizeHint(self):
        page = self.currentWidget()
        return page.sizeHint() if page else QSize()


class Disclosure(QPushButton):
    """A keyboard-accessible control for an optional group of settings."""

    def __init__(self, title, target):
        super().__init__(title)
        self.setObjectName("disclosure")
        self.setAutoDefault(False)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(title)
        self.target = target
        self.settle = QTimer(self)
        self.settle.setSingleShot(True)
        self.settle.timeout.connect(self.scrollToSettings)
        self.toggled.connect(self.reveal)
        self.reveal(False)

    def reveal(self, visible):
        decorate(self, "down" if visible else "next")
        self.target.setVisible(visible)
        self.setAccessibleDescription("Expanded" if visible else "Collapsed")
        if visible:
            self.settle.start(1)

    def scrollToSettings(self):
        area = self.target.parentWidget()
        while area and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area and self.isChecked() and area.isVisible():
            area.ensureWidgetVisible(self.target, 4, 8)


def search_field(hint, name=None):
    text = QLineEdit()
    text.setPlaceholderText(hint)
    text.setAccessibleName(name or hint.strip("…"))
    text.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
    text.setClearButtonEnabled(True)
    return text


def search_navigation(search, items):
    """Arrow through visible matches while the user is still typing."""
    def move(step):
        i = items.currentRow() + step
        while 0 <= i < items.count():
            if not items.item(i).isHidden():
                items.setCurrentRow(i)
                break
            i += step

    for key, step in (("Down", 1), ("Up", -1)):
        shortcut = QShortcut(QKeySequence(key), search, activated=lambda n=step: move(n))
        shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)


def filter_list(items, text, *, include_path=False):
    words = text.casefold().split()
    first = -1
    for i in range(items.count()):
        item = items.item(i)
        name = item.text() + (" " + item.toolTip() if include_path else "")
        hidden = not all(word in name.casefold() for word in words)
        item.setHidden(hidden)
        if not hidden and first < 0:
            first = i
    items.setCurrentRow(first)
    return first >= 0


class RecordingQueue(QDialog):
    """Keep waiting recordings editable while a transcription can finish in the background."""

    def __init__(self, studio):
        super().__init__(studio)
        self.studio = studio
        self.setWindowTitle("Recording queue")
        self.resize(600, 390)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        self.title = QLabel()
        self.title.setObjectName("head")
        layout.addWidget(self.title)
        layout.addWidget(QLabel("Files run from top to bottom. Removing a file leaves it on disk."))
        self.items = QListWidget()
        self.items.setAccessibleName("Waiting recordings")
        self.items.currentRowChanged.connect(self.update_selection)
        layout.addWidget(self.items, 1)
        self.path = QLabel()
        self.path.setTextFormat(Qt.TextFormat.PlainText)
        self.path.setObjectName("sub")
        self.path.setWordWrap(True)
        layout.addWidget(self.path)
        actions = QHBoxLayout()
        layout.addLayout(actions)

        def action(name, callback, key=None):
            control = QPushButton(name)
            control.setAutoDefault(False)
            control.clicked.connect(callback)
            actions.addWidget(control)
            if key:
                control.setToolTip(f"{name}   ·   {key}")
                QShortcut(QKeySequence(key), self, activated=callback)
            return control

        self.up = action("Move up", lambda: self.move_item(-1), "Alt+Up")
        self.down = action("Move down", lambda: self.move_item(1), "Alt+Down")
        self.take_out = action("Remove", self.remove_item, "Delete")
        self.clear = action("Clear queue", self.clear_queue)
        actions.addStretch()
        action("Done", self.accept).setObjectName("primary")
        self.refresh()
        self.items.setFocus()

    def refresh(self):
        previous = self.selected()
        index = max(0, self.items.currentRow())
        self.items.clear()
        files = self.studio.queue
        for i, path in enumerate(files):
            item = QListWidgetItem(f"{i + 1}   ·   {path.name}")
            item.setToolTip(str(path))
            item.recording = path
            self.items.addItem(item)
            if path is previous:
                index = i
        self.items.setCurrentRow(min(index, len(files) - 1))
        self.title.setText(f"{len(files)} waiting" if files else "No waiting files")
        self.update_selection()

    def selected(self):
        item = self.items.currentItem()
        return item.recording if item else None

    def index(self):
        path = self.selected()
        return next((i for i, p in enumerate(self.studio.queue) if p is path), -1)

    def update_selection(self):
        i, count = self.index(), len(self.studio.queue)
        self.up.setEnabled(i > 0)
        self.down.setEnabled(0 <= i < count - 1)
        self.take_out.setEnabled(i >= 0)
        self.clear.setEnabled(count > 0)
        self.path.setText(str(self.selected()) if i >= 0 else "")

    def move_item(self, step):
        files, i = self.studio.queue, self.index()
        if i >= 0 and 0 <= i + step < len(files):
            files.insert(i + step, files.pop(i))
            self.refresh()
            self.items.setFocus()

    def remove_item(self):
        i = self.index()
        if i >= 0:
            self.studio.queue.pop(i)
            self.studio.countQueue()
            self.items.setFocus()

    def clear_queue(self):
        self.studio.queue.clear()
        self.studio.countQueue()


def file_details(path, generated):
    """Order outputs by what someone can use. Keep the actual names searchable."""
    name = path.name
    ext = path.suffix.lower()
    if ext in (".flac", ".mp3", ".wav"):
        if name.startswith("Lyric edit "):
            return 0, "Audio", "Edited mix"
        if path.stem == "Generated performance":
            return 1, "Audio", "Generated mix"
        if path.stem == "Stem mix":
            return 2, "Audio", "Combined tracks"
        if generated:
            return (
                6,
                "Audio",
                {"Singing": "Generated lead vocal", "Backing": "Generated backing vocals"}.get(
                    path.stem, "Generated track"
                ),
            )
        if path.stem in ("bass", "drums", "guitar", "other", "piano", "vocals"):
            return 7, "Audio", "Isolated track"
        return 5, "Audio", "Listening copy"
    if ext in (".pdf", ".mid", ".midi", ".abc", ".musicxml"):
        kind = {
            ".pdf": "Printable score",
            ".abc": "ABC notation",
            ".musicxml": "Editable notation",
        }.get(ext, "MIDI notes")
        return 3, "Sheet music", kind
    if ext == ".lrc":
        return 4, "Lyrics", "Generated lyrics" if generated else "Timed lyrics"
    if ext in (".txt", ".csv"):
        return 8, "Reports", "Mix report" if name == "Stereo review.txt" else "Text and details"
    if ext == ".json":
        details = {
            "Arrangement.json": "Band arrangement",
            "Performance.json": "Performance details",
            "Words.json": "Word timing",
            "Refinements.json": "Score corrections",
        }
        return 9, "Project data", details.get(name, "Project data")
    return 10, "Other", "Other file"


class ProjectFiles(QTreeWidget):
    """A flat, keyboard-accessible file browser with descriptive columns."""

    kinds = {
        "Audio": "wave",
        "Sheet music": "sheet",
        "Lyrics": "mic",
        "Reports": "files",
        "Project data": "models",
        "Other": "files",
    }

    def __init__(self):
        super().__init__()
        self.setObjectName("projectFiles")
        self.setAccessibleName("Project files")
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setAlternatingRowColors(True)
        self.setHeaderLabels(["File", "Contents", "Size"])
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i in (1, 2):
            self.header().setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        self.headerItem().setTextAlignment(
            2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setIconSize(QSize(18, 18))

    def load(self, folder, generated, selector):
        self.clear()
        rows = []
        found = set()
        icons = {}
        for directory in (folder, generated):
            if not directory:
                continue
            for path in directory.iterdir():
                if path.name.startswith(".") or path.name == "Session.json" or not path.is_file():
                    continue
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                priority, kind, description = file_details(path, directory == generated)
                found.add(kind)
                if kind not in icons:
                    icons[kind] = icon(self.kinds[kind])
                relative = str(path.relative_to(folder))
                if size >= 1024**3:
                    amount = f"{size / 1024**3:.2f} GiB"
                elif size >= 1024**2:
                    amount = f"{size / 1024**2:.1f} MiB"
                elif size >= 1024:
                    amount = f"{size / 1024:.0f} KiB"
                else:
                    amount = f"{size} B"
                duplicate = directory == generated and (folder / path.name).is_file()
                item = QTreeWidgetItem([relative if duplicate else path.name, description, amount])
                item.setIcon(0, icons[kind])
                item.setData(0, Qt.ItemDataRole.UserRole, str(path))
                item.setData(1, Qt.ItemDataRole.UserRole, kind)
                item.setTextAlignment(
                    2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )
                item.setData(
                    0,
                    Qt.ItemDataRole.AccessibleDescriptionRole,
                    f"{kind} · {description} · {relative}",
                )
                item.setToolTip(0, relative)
                # Newer numbered vocal edits belong first, even after 999 edits.
                number = path.stem.split()[-1] if priority == 0 else ""
                order = -int(number) if number.isdecimal() else 0
                rows.append(((priority, order, relative.casefold()), item))
        self.addTopLevelItems([item for _, item in sorted(rows, key=lambda row: row[0])])
        selector.blockSignals(True)
        selector.clear()
        selector.addItem("All files")
        selector.addItems([key for key in self.kinds if key in found])
        selector.setVisible(len(found) > 1)
        selector.blockSignals(False)

    def filter_files(self, text, kind):
        words = text.casefold().split()
        first = None
        visible = 0
        for i in range(self.topLevelItemCount()):
            item = self.topLevelItem(i)
            group = item.data(1, Qt.ItemDataRole.UserRole)
            description = " ".join((item.toolTip(0), item.text(1), group)).casefold()
            hidden = (kind is not None and group != kind) or not all(
                word in description for word in words
            )
            item.setHidden(hidden)
            if not hidden:
                visible += 1
                if first is None:
                    first = item
        self.setCurrentItem(first)
        if first is not None:
            self.scrollToItem(first)
        return visible

    def selected_path(self):
        item = self.currentItem()
        if item and not item.isHidden():
            return Path(item.data(0, Qt.ItemDataRole.UserRole))
        return None


class Finder(QDialog):
    """Keyboard and pointer access to the same actions as the main window."""

    def __init__(self, parent, actions):
        super().__init__(parent)
        self.setWindowTitle("Find a tool")
        self.resize(550, 460)
        self.actions = actions
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        self.search = search_field("Search tools, e.g. pronunciation or export…")
        self.search.installEventFilter(self)
        layout.addWidget(self.search)
        self.items = QListWidget()
        self.items.setAccessibleName("Matching tools")
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items.setTextElideMode(Qt.TextElideMode.ElideRight)
        layout.addWidget(self.items, 1)
        self.status = QLabel()
        self.status.setObjectName("sub")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.search.textChanged.connect(self.filter)
        self.search.returnPressed.connect(self.choose)
        self.items.currentRowChanged.connect(self.hint)
        self.items.itemActivated.connect(self.choose)
        self.items.itemClicked.connect(self.choose)
        self.filter("")
        self.search.setFocus()

    def filter(self, text):
        self.items.clear()
        words = text.casefold().split()
        phrase = " ".join(words)
        matches = []
        for i, (name, aliases, _, _, reason) in enumerate(self.actions):
            title = name.casefold()
            keys = title + " " + aliases.casefold()
            if all(word in keys for word in words):
                # Let Enter open a named tool even when a different tool
                # mentions it in its aliases. Keep the usual order on ties.
                rank = (title != phrase, not title.startswith(phrase),
                        sum(word not in title for word in words), bool(reason)) if words else ()
                matches.append((rank, i))
        for _, i in sorted(matches):
            name, _, icon_key, _, reason = self.actions[i]
            item = QListWidgetItem(icon(icon_key), name)
            item.setData(Qt.ItemDataRole.UserRole, i)
            if reason:
                item.setForeground(
                    self.palette().color(
                        self.palette().ColorGroup.Disabled, self.palette().ColorRole.Text
                    )
                )
                item.setToolTip(reason)
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, reason)
            self.items.addItem(item)
        self.items.setCurrentRow(0)
        self.hint()

    def current(self):
        item = self.items.currentItem()
        return self.actions[item.data(Qt.ItemDataRole.UserRole)] if item else None

    def hint(self):
        action = self.current()
        tip = "Use ↑ and ↓ to choose, Enter to open or Esc to close."
        self.status.setText(
            (action[4] or tip) if action else "No matching tools. Try a shorter search."
        )

    def choose(self):
        if self.current() and not self.current()[4]:
            self.accept()

    def eventFilter(self, obj, event):
        if obj is self.search and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                delta = 1 if key == Qt.Key.Key_Down else -1
                row = self.items.currentRow() + delta
                if 0 <= row < self.items.count():
                    self.items.setCurrentRow(row)
                return True
        return super().eventFilter(obj, event)


class StepDialog(QDialog):
    """Keep the workspace Back button and a focused child dialog's Esc in sync."""

    back_label = ""
    back_action = None

    def set_back_step(self, label="", action=None):
        self.back_label = label
        self.back_action = action
        if isinstance(self.window(), Workspace):
            self.window().refreshPath()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.back_action:
            self.back_action()
            return
        super().keyPressEvent(event)


class Workspace(QDialog):
    """One modal window with a back path for a sequence of related editors.

    Each page still owns its validation, workers and cleanup via QDialog.done.
    QDialog.exec would promote an embedded child back to a floating window.
    """

    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(680, 460)
        size = self.screen().availableGeometry().size()
        self.resize(min(1020, size.width() - 50), min(748, size.height() - 72))
        self.pages = []
        self.allow_close = None
        self.names = [title]
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.header = QFrame()
        self.header.setObjectName("top")
        header = QHBoxLayout(self.header)
        header.setContentsMargins(14, 8, 18, 8)
        self.back = decorate(QPushButton("Back"), "back")
        self.back.setAutoDefault(False)
        self.back.clicked.connect(self.reject)
        header.addWidget(self.back)
        self.path = QLabel()
        self.path.setObjectName("sub")
        self.path.setTextFormat(Qt.TextFormat.PlainText)
        header.addWidget(self.path)
        self.heading = QLabel()
        self.heading.setObjectName("head")
        header.addWidget(self.heading)
        header.addStretch()
        outer.addWidget(self.header)
        self.stack = PageStack()
        outer.addWidget(self.stack, 1)
        self.main = QWidget()
        self.editorPage = QWidget()
        page = QVBoxLayout(self.editorPage)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        page.addWidget(scroll(self.main), 1)
        self.footer = QHBoxLayout()
        self.footer.setContentsMargins(18, 12, 18, 14)
        self.footer.setSpacing(8)
        page.addWidget(rule())
        page.addLayout(self.footer)
        self.stack.addWidget(self.editorPage)
        self.refreshPath()

    def refreshPath(self):
        self.header.setVisible(bool(self.pages))
        self.heading.setText(self.names[-1])
        prefix = "   /   ".join(self.names[:-1])
        self.path.setToolTip(prefix)
        self.path.setText(
            self.path.fontMetrics().elidedText(
                prefix, Qt.TextElideMode.ElideLeft,
                max(60, self.width() - self.heading.sizeHint().width() - self.back.sizeHint().width() - 280)
            )
            + "   /"
        )
        self.setWindowTitle("  ·  ".join(self.names))
        if self.pages:
            label = getattr(self.currentPage(), "back_label", "") or "Back to " + self.names[-2] + " without applying changes"
            self.back.setAccessibleName(label)
            self.back.setToolTip(label + "   ·   Esc")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.pages:
            self.refreshPath()

    def currentPage(self):
        return self.pages[-1] if self.pages else self

    def reject(self):
        if self.pages:
            # A page with an internal step can handle Back and Esc locally.
            action = getattr(self.currentPage(), "back_action", None)
            if action:
                action()
            else:
                self.currentPage().reject()
        elif self.allow_close is None or self.allow_close():
            super().reject()

    def closeEvent(self, event):
        if self.pages:
            event.ignore()
            self.currentPage().reject()
        else:
            super().closeEvent(event)

    def visit(self, child, name):
        from PyQt6.QtCore import QEventLoop
        from PyQt6.QtWidgets import QApplication

        previous = self.stack.currentWidget()
        original_parent = child.parentWidget()
        focus = QApplication.focusWidget()
        self.pages.append(child)
        self.names.append(name)
        child.setParent(self.stack, Qt.WindowType.Widget)
        child.setWindowModality(Qt.WindowModality.NonModal)
        # Pages with a scrollable body already keep their actions fixed at
        # the bottom. Wrapping the whole dialog would scroll those away too.
        page = child if child.property("scrollableBody") else scroll(child)
        self.stack.addWidget(page)
        loop = QEventLoop(self)
        child.finished.connect(loop.quit)
        self.stack.setCurrentWidget(page)
        self.refreshPath()
        # Choose the page's first focusable control, never a hidden previous action.
        for widget in child.findChildren(QWidget):
            if (
                widget.isVisibleTo(child)
                and widget.isEnabled()
                and widget.focusPolicy() & Qt.FocusPolicy.TabFocus
            ):
                widget.setFocus()
                break
        try:
            if child.isVisibleTo(self):
                loop.exec()
            return QDialog.result(child)
        finally:
            child.finished.disconnect(loop.quit)
            loop.deleteLater()
            self.stack.setCurrentWidget(previous)
            self.stack.removeWidget(page)
            child.hide()
            if page is not child:
                page.takeWidget()
                page.deleteLater()
            child.setParent(original_parent, Qt.WindowType.Dialog)
            self.pages.pop()
            self.names.pop()
            self.refreshPath()
            if focus is not None and focus.isVisibleTo(self):
                focus.setFocus()


def present(child, title):
    parent = child.parentWidget()
    window = parent.window() if parent else None
    if isinstance(window, Workspace):
        return window.visit(child, title)
    return child.exec()


def appearance(stylesheet, large, contrast):
    """Apply the saved desktop preferences, without scaling notation or audio."""
    if large:
        import re

        stylesheet = re.sub(
            r"(font(?:-size)?:\s*(?:(?:bold|[1-9]00)\s+)?)(\d+)px",
            lambda m: m[1] + str(int(m[2]) + 2) + "px",
            stylesheet,
        )
        stylesheet += """
        QPushButton,QPushButton#quiet,QPushButton#ghost{padding:6px 8px;}
        QPushButton#nav,QPushButton#mode{padding:9px 7px;}
        QComboBox,QSpinBox,QDoubleSpinBox{padding:5px 7px;}
        QTableView::item{padding:1px 5px;}
        """
    if contrast:
        stylesheet += """
        QLabel#sub,QLabel#section,QLabel#time,QLabel#green,QLabel#purple,
        QLabel#category,QLabel#head,QLabel#brand{color:#fff;}
        QLineEdit,QComboBox,QTableView,QListWidget,QTreeView,QTextEdit,QPlainTextEdit,
        QDoubleSpinBox,QSpinBox,QPushButton,QPushButton#ghost,QPushButton#small{
            background:#11131a;color:#fff;border-color:#a1aec9;}
        QPushButton#primary{background:#d6c6ff;color:#151126;border-color:#fff;}
        QPushButton#primary:hover{background:#efe8ff;}
        QPushButton:disabled,QPushButton#primary:disabled,QComboBox:disabled,QCheckBox:disabled{
            background:#272833;color:#a6acbb;border-color:#515466;}
        QPushButton#nav:checked,QPushButton#mode:checked,QTableView::item:selected,QListWidget::item:selected{
            background:#524373;color:#fff;border-color:#d6c6ff;}
        QCheckBox::indicator{border-color:white;}
        QLineEdit:focus,QComboBox:focus,QTableView:focus,QListWidget:focus,QTreeView:focus,QTextEdit:focus,
        QPlainTextEdit:focus,QSpinBox:focus,QDoubleSpinBox:focus,QCheckBox:focus,QPushButton:focus,
        QPushButton#quiet:focus,QPushButton#nav:focus,QPushButton#mode:focus,QPushButton#ghost:focus,
        QPushButton#small:focus,QPushButton#primary:focus,QPushButton#disclosure:focus,QPushButton#link:focus{
            border:2px solid #68ffda;}
        QScrollBar::handle{background:#96a3bb;}
        """
    return stylesheet
