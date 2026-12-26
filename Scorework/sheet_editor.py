"""Non-destructive sheet editor embedded in Scorework's score viewer."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import playback
import setup_dialog
import studio_ui as ui
import platform_support as host

from PyQt6.QtCore import QEvent, QProcess, QProcessEnvironment, QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

import sheet_model as sm
import band_reading
import sheet_band
import sheet_lyrics
from lyric_guide import LyricGuide
import sheet_words
from sheet_canvas import Canvas
from sheet_paint import Glyphs


def text(value, role="sub"):
    w = QLabel(value)
    w.setObjectName(role)
    w.setTextFormat(Qt.TextFormat.PlainText)
    return w


def row():
    line = QHBoxLayout()
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(6)
    return line


def button(label, tip, handler):
    w = QPushButton(label)
    w.setObjectName("small")
    w.setToolTip(tip)
    w.setAccessibleName(tip)
    w.setCursor(Qt.CursorShape.PointingHandCursor)
    w.clicked.connect(lambda _: handler())
    return w


def choices(items, default, tip):
    widget = QComboBox()
    widget.setObjectName("sheetChoices")
    widget.setStyleSheet("QComboBox#sheetChoices{font-size:13px;padding:4px 6px;}")
    for label, value in items.items():
        widget.addItem(label, value)
    widget.setCurrentText(default)
    widget.setToolTip(tip)
    widget.setAccessibleName(tip)
    return widget


def available(doc):
    return sm.origin(doc) is not None


class SheetEditor(QWidget):
    failed = pyqtSignal(str)
    message = pyqtSignal(str)
    statsChanged = pyqtSignal()
    compare = pyqtSignal()
    sendWords = pyqtSignal()
    sendMelody = pyqtSignal()
    sendPhrasing = pyqtSignal()
    comparePerformance = pyqtSignal()
    review = pyqtSignal()
    guideRequested = pyqtSignal()
    openFolder = pyqtSignal(str)

    def __init__(self, home, player, config):
        super().__init__()
        self.home = Path(home)
        self.player = player
        self.config = config
        self.source = self.session = self.base = self.path = self.canvas = (
            self.fonts
        ) = None
        self.saved = None
        self.alternate = False
        self.unreadable = False
        self.revision = None
        self.work = {}
        self.serial = 0
        self.last_row = None
        self.want_seek = None
        self.pending_lyric = None
        self.band_vocals = None
        self.last_export = None
        self.unsaved = False
        self.save_error = ""
        self.last_preview = None
        self.loading = False
        self.tweak = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(7)
        header = row()
        self.snap = choices(sm.GRIDS, "1/16", "Snap to a beat division")
        self.new_length = choices(
            sm.LENGTHS, "Quarter", "Duration for right-click insertion"
        )
        self.snap.currentIndexChanged.connect(self.parameters)
        self.new_length.currentIndexChanged.connect(self.parameters)
        self.snapName = text("Snap")
        self.newName = text("Note length")
        self.undo = ui.decorate(button("", "Undo  ·  Ctrl+Z", lambda: self.canvas.undo()), "undo")
        self.redo = ui.decorate(button("", "Redo  ·  Ctrl+Shift+Z", lambda: self.canvas.redo()), "redo")
        for control in (self.undo, self.redo):
            control.setFixedSize(32, 31)
            control.setStyleSheet("padding:2px;")
        self.listen = button(
            "Preview",
            "Audition the edited score with local instruments",
            lambda: self.start("preview"),
        )
        self.export = button(
            "Export",
            "Save a new PDF, MusicXML, MIDI, audio preview and timed note data",
            self.export_sheet,
        )
        self.export.setObjectName("primary")
        self.export.setStyleSheet("QPushButton#primary{padding:5px 11px;font-size:14px;}")
        self.more = button("Sheet tools", "Sheet tools and keyboard shortcuts", self.menu)
        for w in (
            self.snapName,
            self.snap,
            self.newName,
            self.new_length,
            self.undo,
            self.redo,
            None,
            self.more,
            self.listen,
            self.export,
        ):
            if w:
                header.addWidget(w)
            else:
                header.addStretch()
        root.addLayout(header)
        self.guide = LyricGuide(self.config)
        self.guide.jump.connect(self.jump_to_lyric)
        self.guide.closeRequested.connect(lambda: self.enable_guide(False))
        root.addWidget(self.guide)
        self.area = QScrollArea()
        self.area.setWidgetResizable(False)
        self.area.setFrameShape(QFrame.Shape.NoFrame)
        self.area.setAlignment(
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop
        )
        self.area.viewport().installEventFilter(self)
        self.area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.area.verticalScrollBar().valueChanged.connect(self.scroll_bar)
        root.addWidget(self.area, 1)
        self.hint = text("")
        self.hint.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.status = text("", "green")
        self.state = row()
        self.stop_loop = button("Stop loop", "Stop repeating these bars  ·  L", self.end_loop)
        self.stop_loop.hide()
        self.state.addWidget(self.stop_loop)
        self.state.addWidget(self.hint, 1)
        self.state.addWidget(self.status)
        self.retry_save = button("Retry save", "Try saving this draft again", self.ensure_saved)
        self.retry_save.hide()
        self.state.addWidget(self.retry_save)
        root.addLayout(self.state)
        bottom = row()
        self.bottom = bottom
        self.bar = QSpinBox()
        self.bar.setPrefix("Bar ")
        self.bar.setKeyboardTracking(False)
        self.bar.setMinimumWidth(94)
        self.bar.setStyleSheet("padding:4px 7px;font-size:13px;")
        self.bar.setToolTip("Go to a measure and seek the selected track")
        self.bar.setAccessibleName("Go to bar")
        self.bar.valueChanged.connect(self.goto_bar)
        self.follow = QCheckBox("Follow playback")
        self.follow.setToolTip("Scroll with playback")
        self.follow.setChecked(self.config.value("sheet/follow", True, type=bool))
        self.follow.toggled.connect(
            lambda value: self.config.setValue("sheet/follow", value)
        )
        self.review_btn = button("Lyrics", "Review the transcription", self.review.emit)
        self.band_controls = QWidget()
        controls = row()
        self.band_controls.setLayout(controls)
        self.part = choices(
            {"All parts": None, **{label: key for key, label in sheet_band.NAMES.items()},
             "Choose parts…": "pick"},
            "All parts", "Show one instrument or choose several parts to read and print together.",
        )
        self.part.setAccessibleName("Visible band parts")
        previous = self.config.value("sheet/mainNotes", True, type=bool)
        default = band_reading.MAIN if previous else band_reading.ALL
        detail = self.config.value("sheet/bandDetail", default, type=int)
        names = band_reading.DETAIL_NAMES
        self.detail = choices(
            {name: key for key, name in names.items()}, names.get(detail, names[default]),
            "All notes shows every detail. Main notes hides quiet notes in busy bars. "
            "Essentials follows one line per instrument and simplifies repeated hits. "
            "Click a bar number to see just that bar in full. Your draft and playback keep every note.",
        )
        self.detail.setAccessibleName("Band sheet detail")
        self.detail.setAccessibleDescription(self.detail.toolTip())
        self.part.currentIndexChanged.connect(self.part_changed)
        self.part.activated.connect(self.choose_parts)
        self.detail.currentIndexChanged.connect(self.change_band_view)
        controls.addWidget(self.part)
        controls.addWidget(self.detail)
        self.band_controls.hide()
        self.minus = button("−", "Zoom out", lambda: self.zoom(0.86))
        self.fit = button("Fit width", "Fit to width", lambda: self.zoom(0))
        self.plus = button("+", "Zoom in", lambda: self.zoom(1 / 0.86))
        for w in (
            self.bar,
            self.follow,
            self.review_btn,
            self.band_controls,
            None,
            self.minus,
            self.fit,
            self.plus,
        ):
            if w:
                bottom.addWidget(w)
            else:
                bottom.addStretch()
        root.addLayout(bottom)
        self.resizeDelay = QTimer(self)
        self.resizeDelay.setInterval(62)
        self.resizeDelay.setSingleShot(True)
        self.resizeDelay.timeout.connect(self.resize_score)
        self.watch = QTimer(self)
        self.watch.setInterval(85)
        self.watch.timeout.connect(self.play_tick)
        self.player.track.currentIndexChanged.connect(self.track_changed)
        self.player.mapPosition = self.position_on_track
        self.active_buttons()

    def set_hint(self, label):
        self.hint.setToolTip(label)
        self.hint.setAccessibleName(label)
        self.fit_hint()

    def fit_hint(self):
        message = self.hint.toolTip()
        if self.width() < 640 and message == Canvas.HOTKEYS:
            message = "Right-click to add   ·   Drag notes to move"
        self.hint.setText(self.hint.fontMetrics().elidedText(
            message, Qt.TextElideMode.ElideRight, max(120, self.hint.width() - 5)
        ))

    def active_buttons(self):
        canvas = self.canvas
        is_band = bool(canvas and canvas.band)
        self.band_controls.setVisible(is_band)
        self.export.setText("Export…" if is_band else "Export")
        self.export.setToolTip(
            "Save the visible parts as sheet music or export the whole band" if is_band
            else "Save a new PDF, MusicXML, MIDI, audio preview and timed note data"
        )
        self.export.setAccessibleName(self.export.toolTip())
        rendering = any(
            v["serial"] == self.serial and v["action"] != "read"
            for v in self.work.values()
        )
        for w in (
            self.snap,
            self.new_length,
            self.more,
            self.bar,
            self.fit,
            self.minus,
            self.plus,
            self.follow,
        ):
            w.setEnabled(canvas is not None)
        for w in (self.listen, self.export):
            w.setEnabled(canvas is not None and not rendering)
        self.undo.setEnabled(bool(canvas and canvas.model.history))
        self.redo.setEnabled(bool(canvas and canvas.model.future))

    def showEvent(self, event):
        super().showEvent(event)
        self.watch.start()
        self.resizeDelay.start()

    def hideEvent(self, event):
        self.watch.stop()
        self.end_loop()
        super().hideEvent(event)

    def eventFilter(self, obj, event):
        if (
            event.type() == QEvent.Type.Resize
            and obj is self.area.viewport()
            and hasattr(self, "resizeDelay")
        ):
            self.resizeDelay.start()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "newName"):
            self.newName.setText("Note length" if self.width() >= 714 else "Length")
            self.newName.setVisible(self.width() >= 592)
            self.more.setText("Sheet tools" if self.width() >= 674 else "Tools")
            self.follow.setText("Follow playback" if self.width() >= 595 else "Follow")
            if hasattr(self, "hint"):
                self.fit_hint()
            if hasattr(self, "band_controls"):
                compact = self.width() < 815
                if compact != (self.state.indexOf(self.band_controls) >= 0):
                    target = self.state if compact else self.bottom
                    target.insertWidget(0 if compact else 3, self.band_controls)

    def show_parts(self, parts):
        """Reflect a selection without interpreting it as another menu action."""
        multiple = isinstance(parts, tuple)
        self.part.blockSignals(True)
        pick = self.part.findData("pick")
        self.part.setItemText(pick, f"{len(parts)} parts…" if multiple else "Choose parts…")
        self.part.setCurrentIndex(pick if multiple else 0 if parts is None else self.part.findData(parts))
        self.part.blockSignals(False)
        tip = (" + ".join(sheet_band.NAMES[key] for key in parts) + "\n" if multiple else "")
        self.part.setToolTip(tip + "Choose the parts to read and print. Playback keeps the full band.")
        self.part.setAccessibleDescription(self.part.toolTip())

    def part_changed(self):
        c = self.canvas
        part = self.part.currentData()
        if not c or not c.band or part == "pick":
            return
        c.part, c.return_parts = part, None
        self.show_parts(part)
        self.change_band_view()

    def choose_parts(self, index):
        c = self.canvas
        if not c or not c.band or self.part.itemData(index) != "pick":
            return
        self.show_parts(c.part)
        dialog = QDialog(self)
        dialog.setWindowTitle("Choose band parts")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        layout.addWidget(text("Parts to show and print", "head"))
        layout.addWidget(text("Playback keeps the full band."))
        options = {}
        visible = {c.model.data["staffs"][i]["part"] for i in c.map.staffs}
        for key, label in sheet_band.NAMES.items():
            check = QCheckBox(label)
            check.setChecked(key in visible)
            options[key] = check
            layout.addWidget(check)
        actions = row()
        actions.addStretch()
        actions.addWidget(button("Cancel", "Keep the current view", dialog.reject))
        apply = button("Show parts", "Show selected instruments", dialog.accept)
        apply.setObjectName("primary")
        apply.setDefault(True)
        actions.addWidget(apply)
        layout.addLayout(actions)
        for check in options.values():
            check.toggled.connect(lambda: apply.setEnabled(any(w.isChecked() for w in options.values())))
        accepted = dialog.exec()
        chosen = tuple(key for key, w in options.items() if w.isChecked())
        dialog.deleteLater()
        if accepted and self.canvas == c and chosen:
            c.part = None if len(chosen) == len(options) else chosen[0] if len(chosen) == 1 else chosen
            c.return_parts = None
            self.show_parts(c.part)
            self.change_band_view()

    def focus_part(self, first, staff):
        """Toggle an instrument from its label without seeking the player."""
        c = self.canvas
        if not c or not c.band:
            return
        row = c.map.measures[first].row
        if c.map.measures[self.bar.value() - 1].row != row:
            self.show_bar(first)
        key = c.model.data["staffs"][staff]["part"]
        if c.part == key:
            c.part, c.return_parts = c.return_parts, None
        else:
            c.return_parts, c.part = c.part, key
        self.show_parts(c.part)
        self.change_band_view()

    def change_band_view(self):
        c = self.canvas
        if not c or not c.band:
            return
        anchor = self.bar.value() - 1
        c.clear_press()
        c.hover_timer.stop()
        c.hovered = c.pointer = c.last_rect = c.section = None
        c.keyboard_note = c.keyboard_anchor = None
        if c.detail != self.detail.currentData():
            c.expanded = None
        c.detail = self.detail.currentData()
        c.split_keys = self.config.value("sheet/splitKeys", False, type=bool)
        self.config.setValue("sheet/bandDetail", c.detail)
        c.dimensions(True, anchor if anchor else None)
        if not anchor:
            self.area.verticalScrollBar().setValue(0)
        self.show_bar(anchor)
        self.last_row = None
        c.setAccessibleDescription(c.selection_info())
        c.show_hint()
        c.update()
        c.setFocus()

    def split_keys(self, checked):
        self.config.setValue("sheet/splitKeys", checked)
        self.change_band_view()

    def show_bar_detail(self, index):
        """Expand one bar in the reading view without seeking or editing."""
        c = self.canvas
        if not c or not c.band or c.detail == band_reading.ALL:
            return
        if index < 0:
            index = c.expanded if c.expanded is not None else self.bar.value() - 1
        if not 0 <= index < len(c.model.data["bars"]):
            return
        c.expanded = index if c.expanded != index else None
        self.show_bar(index)
        self.change_band_view()
        self.go_to(c.model.data["bars"][index]["at"])
        self.show_bar(index)
        c.hint.emit(c.selection_info())

    def view_name(self):
        if not self.canvas.band:
            return "All staves"
        parts = self.canvas.part
        name = (" + ".join(sheet_band.NAMES[key] for key in parts)
                if isinstance(parts, tuple) else self.part.currentText())
        return name + " · " + self.detail.currentText() + (" · Two staves" if self.canvas.map.split else "")

    def practice_from_number(self, index, extend):
        anchor = self.bar.value() - 1 if extend else index
        self.practice(bounds=(min(anchor, index), max(anchor, index)))

    def practice(self, *, exporting=False, bounds=None):
        """Pick complete bars even when a rest or a quiet part is selected."""
        c = self.canvas
        if not c:
            return
        bars = self.base["bars"]
        if bounds is None:
            bounds = self.loop_range if self.looping() else self.loop_bounds()
        first, last = bounds
        dialog = QDialog(self)
        dialog.setWindowTitle("Practice bars")
        dialog.resize(436, 210)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        layout.addWidget(text("Choose a passage", "head"))
        detail = text(self.view_name())
        detail.setWordWrap(True)
        layout.addWidget(detail)
        picks = row()

        def field(name, value):
            spin = QSpinBox()
            spin.setAccessibleName(name)
            spin.setRange(1, len(bars))
            spin.setValue(value + 1)
            spin.setKeyboardTracking(False)
            caption = text(name)
            caption.setBuddy(spin)
            picks.addWidget(caption)
            picks.addWidget(spin, 1)
            return spin

        start = field("First bar", first)
        picks.addSpacing(12)
        finish = field("Last bar", last)
        layout.addLayout(picks)
        tracks = self.player.track
        listen = QComboBox(dialog)
        listen.setAccessibleName("Practice audio track")
        listen.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        listen.setMinimumContentsLength(12)
        for i in range(tracks.count()):
            if tracks.itemData(i):
                listen.addItem(tracks.itemText(i), tracks.itemData(i))
        listen.setCurrentIndex(max(0, listen.findData(tracks.currentData())))
        if listen.count():
            sources = row()
            caption = text("Listen to")
            caption.setBuddy(listen)
            sources.addWidget(caption)
            sources.addWidget(listen, 1)
            listen.setEnabled(listen.count() > 1)
            clip = button("Save clip…", "Save these bars from the selected track as a WAV file at normal speed.",
                          lambda: save_audio())
            sources.addWidget(clip)
            layout.addLayout(sources)
        else:
            listen.hide()
        summary = text("")
        layout.addWidget(summary)

        def save_audio():
            path = listen.currentData()
            i, j = start.value() - 1, finish.value() - 1
            a, b = self.bar_times(i, j, path)
            name = f"Bar {i + 1}" if i == j else f"Bars {i + 1}-{j + 1}"
            saved = playback.save_excerpt(dialog, path, a, b, self.session, name)
            if saved:
                hint.setText(saved)

        def update(changed):
            if start.value() > finish.value():
                other = finish if changed == start else start
                other.setValue(changed.value())
            i, j = start.value() - 1, finish.value() - 1
            a, b = self.bar_times(i, j, listen.currentData())
            span = "1 bar" if i == j else f"{j - i + 1} bars"
            if bars[i]["number"] != str(i + 1) or bars[j]["number"] != str(j + 1):
                span += "  ·  Printed " + bars[i]["number"]
                if i != j:
                    span += "–" + bars[j]["number"]
            summary.setText(f"{span}  ·  {b - a:.1f} s")
            hint.setText(tip)

        start.valueChanged.connect(lambda: update(start))
        finish.valueChanged.connect(lambda: update(finish))
        listen.currentIndexChanged.connect(lambda: update(None))
        self.track_changed()
        tip = "Change the player track to compare the same bars on repeat. " if listen.count() > 1 else ""
        tip += "Export bars saves the visible sheet as a new PDF and MusicXML."
        hint = text(tip)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        update(start)
        actions = row()
        actions.addStretch()
        cancel = button("Cancel", "Return to the sheet", dialog.reject)
        play = button("Loop", "Play these bars on repeat", lambda: dialog.done(2))
        play.setEnabled(bool(listen.count()))
        if not play.isEnabled():
            play.setToolTip("Choose a playback track to repeat these bars.")
        save = button("Export bars", "Save these bars as PDF and MusicXML", dialog.accept)
        primary, alternate = (save, play) if exporting or not play.isEnabled() else (play, save)
        primary.setObjectName("primary")
        primary.setDefault(True)
        for action in (cancel, alternate, primary):
            actions.addWidget(action)
        layout.addLayout(actions)
        start.setFocus()
        start.selectAll()
        answer = dialog.exec()
        bounds = start.value() - 1, finish.value() - 1
        source = listen.currentData()
        dialog.deleteLater()
        if self.canvas == c:
            if answer == 2:
                selected = tracks.findData(source)
                if selected < 0:
                    self.set_hint("Choose an available track to repeat these bars.")
                    return
                if selected != tracks.currentIndex():
                    self.end_loop()
                    self.player.pause()
                    tracks.setCurrentIndex(selected)
                self.play_bars(*bounds)
            elif answer:
                self.start("notation", bars=bounds)

    def export_sheet(self):
        if not self.canvas or not self.canvas.band:
            self.start("export")
            return
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.addSection(self.view_name())
        menu.addAction("Visible sheet   ·   PDF and MusicXML").triggered.connect(
            lambda: self.start("notation")
        )
        menu.addAction("Choose bars…   ·   PDF and MusicXML").triggered.connect(
            lambda: self.practice(exporting=True)
        )
        menu.addSeparator()
        menu.addAction("Full band   ·   All notes, audio and MIDI").triggered.connect(
            lambda: self.start("export")
        )
        menu.popup(self.export.mapToGlobal(self.export.rect().bottomLeft()))

    def resize_score(self):
        if self.canvas and self.isVisible():
            self.canvas.dimensions()

    def zoom(self, amount):
        if not self.canvas:
            return
        c = self.canvas
        bar = c.map.rows[
            c.map.row_at(self.area.verticalScrollBar().value() / c.scale + 27)
        ].start
        c.zoom_level = sm.limit(c.zoom_level * amount, 0.65, 2.15) if amount else 1.0
        c.dimensions(True, bar if bar else None)
        self.fit.setText(f"{round(c.zoom_level * 100)}%" if c.zoom_level != 1.0 else "Fit width")

    def parameters(self):
        if self.canvas:
            self.canvas.grid = self.snap.currentData()
            self.canvas.duration = self.new_length.currentData()
            self.canvas.setFocus()
            self.canvas.update()

    def scroll_bar(self, _):
        if not self.canvas or not self.canvas.map or self.tweak:
            return
        y = self.area.verticalScrollBar().value() / self.canvas.scale
        layout = self.canvas.map
        self.show_bar(layout.rows[layout.row_at(y + 35)].start)

    def show_bar(self, index):
        self.bar.blockSignals(True)
        self.bar.setValue(index + 1)
        self.bar.blockSignals(False)

    def goto_bar(self, number):
        if not self.canvas:
            return
        bar = self.base["bars"][number - 1]
        self.canvas.lyric_cues.clear()
        self.canvas.section = None
        self.canvas.hovered = None
        self.canvas.pointer = None
        self.canvas.show_hint()
        self.go_to(bar["at"])
        self.seek(bar["at"])
        self.canvas.setFocus()

    def go_to(self, tick):
        c = self.canvas
        if not c:
            return
        measure, x = c.map.anchor(tick)
        row = c.map.rows[measure.row]
        self.tweak = True
        self.area.verticalScrollBar().setValue(round(max(0, row.top - 12) * c.scale))
        if self.area.horizontalScrollBar().maximum() > 0:
            self.area.horizontalScrollBar().setValue(
                round(x * c.scale - self.area.viewport().width() * 0.35)
            )
        self.tweak = False
        self.show_bar(measure.index)

    def show_lyric(self, start, end):
        """Focus the selected occurrence using recording time, including unpitched cues."""
        if self.loading:
            self.pending_lyric = (start, end)
            return
        c = self.canvas
        if not c:
            return
        # A quantized attack can fall just before its LRC timestamp. Use
        # matching boundaries on adjacent lines to avoid selecting it twice.
        left = sm.ticks(self.base, max(0, start - 0.075))
        right = sm.ticks(self.base, end - 0.075) if end is not None else sm.end_time(self.base)
        c.section = c.pointer = c.hovered = None
        c.keyboard_note = c.keyboard_anchor = None
        c.lyric_cues = {
            (m["staff"], m["at"]) for m in c.model.data["marks"]
            if m["kind"] == "lyric" and left <= m["at"] < right
        }
        c.model.selection = {
            n["id"] for n in c.model.notes.values()
            if n.get("lyric") and left <= n["at"] < right
        }
        tick = sm.ticks(self.base, start)
        self.go_to(tick)
        self.seek(tick)
        c.setAccessibleDescription(c.selection_info())
        c.show_hint()
        c.update()
        c.setFocus()

    def seek(self, tick):
        if not self.canvas:
            return
        self.track_changed()
        target = sm.seconds(self.base, tick, self.canvas.clock)
        if self.player.length:
            self.player.seek(sm.limit(target / self.player.length, 0.0, 1.0))
        else:
            self.want_seek = tick
        self.show_bar(sm.bar_index(self.base, tick))
        self.set_head(tick)

    def clock_for_track(self, source=None):
        name = Path(source or self.player.track.currentData() or "").name
        return "score" if name in ("Lead sheet.flac", "Score.flac") else "audio"

    def reclock(self, position, before, after):
        if not self.base or before == after or position <= 0:
            return position
        return sm.seconds(self.base, sm.ticks(self.base, position, before), after)

    def position_on_track(self, position):
        if not self.canvas:
            return position
        return self.reclock(position, self.canvas.clock, self.clock_for_track())

    def enable_guide(self, checked):
        self.config.setValue("sheet/lyricGuide", checked)
        if checked:
            self.guideRequested.emit()
        else:
            self.guide.reset()

    def jump_to_lyric(self, seconds):
        if not self.canvas:
            return
        self.end_loop()
        tick = sm.ticks(self.base, seconds, "audio")
        self.go_to(tick)
        if self.player.length:
            target = self.reclock(seconds, "audio", self.canvas.clock)
            self.player.seek(sm.limit(target / self.player.length, 0.0, 1.0))
            self.play_tick()
        else:
            self.seek(tick)
            self.guide.sync(seconds)

    def track_changed(self):
        if self.canvas:
            self.canvas.clock = self.clock_for_track()
            if self.canvas.loop_active and self.player.pendingBars:
                # The score preview and the recording can have different
                # tempo maps. Recompute from the selected measures each time.
                self.player.pendingBars = self.bar_times(*self.loop_range)
        self.last_row = None

    def bar_times(self, first, last, source=None):
        bars = self.base["bars"]
        clock = self.clock_for_track(source)
        a = sm.seconds(self.base, bars[first]["at"], clock)
        b = sm.seconds(self.base, bars[last]["at"] + bars[last]["dur"], clock)
        return a, b

    def loop_bounds(self):
        events = self.canvas.model.events()
        if not events:
            return (self.bar.value() - 1,) * 2
        first = min(n["at"] for n in events)
        last = max(n["at"] + max(1, n["dur"]) for n in events) - 1
        return sm.bar_index(self.base, first), sm.bar_index(self.base, last)

    @property
    def loop_range(self):
        return self.canvas.loop_range if self.canvas else None

    def looping(self):
        return bool(self.canvas and self.canvas.loop_active and self.player.barRange())

    def end_loop(self):
        if self.looping():
            self.player.pause()
        if self.canvas and self.canvas.loop_active:
            self.canvas.loop_range = None
            self.canvas.update()
        self.stop_loop.hide()

    def loop_bars(self):
        if not self.canvas:
            return
        if self.looping():
            self.end_loop()
            return
        self.play_bars(*self.loop_bounds())

    def play_bars(self, first, last):
        c = self.canvas
        self.end_loop()
        self.track_changed()
        a, b = self.bar_times(first, last)
        if not self.player.track.currentData() or not (self.player.length or self.player.probe):
            self.set_hint("Choose a playback track to repeat these bars.")
            return
        if not self.player.playBars(a, b):
            self.set_hint("These bars fall outside the selected track.")
            return
        c.loop_range = first, last
        c.update()
        self.want_seek = None
        label = f"{first + 1}" if first == last else f"{first + 1}–{last + 1}"
        self.stop_loop.setText("Stop loop  ·  " + label)
        self.stop_loop.setAccessibleName("Stop repeating bars " + label)
        self.stop_loop.show()
        self.play_tick()
        c.setFocus()

    def set_head(self, tick):
        c = self.canvas
        if not c:
            return
        if tick != c.playhead:
            c.playhead = tick
            c.update()

    def play_tick(self):
        c = self.canvas
        if c and c.loop_active and not self.looping():
            self.end_loop()
        if not c or not self.player.length:
            return
        if self.want_seek is not None:
            at = self.want_seek
            self.want_seek = None
            self.seek(at)
        pos = self.player.pos
        if self.guide.voiced:
            self.guide.sync(self.reclock(pos, c.clock, "audio"))
        if pos == 0 and not self.player.run:
            self.set_head(None)
            return
        tick = sm.ticks(self.base, pos, c.clock)
        changed = c.playhead != tick
        self.set_head(tick)
        if changed and not c.moving:
            m, x = c.map.anchor(tick)
            follow = self.follow.isChecked()
            if follow and self.last_row != m.row:
                row = c.map.rows[m.row]
                y = self.area.verticalScrollBar().value()
                if (
                    row.top * c.scale < y
                    or row.bottom * c.scale > y + self.area.viewport().height()
                ):
                    self.go_to(tick)
            # At high zoom a single bar can extend beyond the viewport.
            # Pan in steps so the reader has room to look ahead. Keep the
            # vertical position when following one staff in a tall system.
            horizontal = self.area.horizontalScrollBar()
            if follow and horizontal.maximum():
                width = self.area.viewport().width()
                position = round(x * c.scale)
                if not 30 <= position - horizontal.value() <= width - 36:
                    horizontal.setValue(round(position - 0.25 * width))
            self.last_row = m.row
            if self.player.run:
                self.show_bar(m.index)

    def ensure_saved(self, *, closing=False):
        """A project change must not silently clear the last copy of an edit."""
        while self.unsaved:
            self.save("Save edits")
            if not self.unsaved:
                break
            prompt = QMessageBox(self.window())
            prompt.setIcon(QMessageBox.Icon.Warning)
            prompt.setWindowTitle("Unsaved sheet changes")
            prompt.setTextFormat(Qt.TextFormat.PlainText)
            prompt.setText("Scorework couldn’t save this sheet in the project folder.")
            prompt.setInformativeText(
                "Keep editing, retry after fixing the problem, or save a separate copy. "
                "You can reopen the copy from Sheet tools → Drafts.\n\n" + self.save_error
            )
            retry = prompt.addButton("Retry", QMessageBox.ButtonRole.ActionRole)
            copy = prompt.addButton("Save a copy…", QMessageBox.ButtonRole.ActionRole)
            if closing:
                discard = prompt.addButton("Discard edits", QMessageBox.ButtonRole.DestructiveRole)
            stay = prompt.addButton("Keep editing", QMessageBox.ButtonRole.RejectRole)
            prompt.setDefaultButton(stay)
            prompt.setEscapeButton(stay)
            prompt.exec()
            if prompt.clickedButton() is retry:
                continue
            if closing and prompt.clickedButton() is discard:
                self.unsaved = False
                break
            if prompt.clickedButton() is copy and self.save_copy():
                self.unsaved = False
                self.retry_save.hide()
                self.status.setText("Copy saved")
                break
            return False
        return True

    def discard_view(self):
        if not self.ensure_saved():
            return False
        self.end_loop()
        self.guide.reset()
        self.serial += 1
        self.band_vocals = None
        self.last_preview = None
        self.last_export = None
        self.save_error = ""
        self.retry_save.hide()
        self.saved = None
        self.alternate = False
        self.unreadable = False
        self.last_row = None
        self.want_seek = None
        self.pending_lyric = None
        self.path = None
        self.base = None
        self.source = None
        self.revision = None
        self.loading = False
        previous = self.area.takeWidget()
        self.canvas = None
        if previous:
            previous.edge_timer.stop()
            previous.hover_timer.stop()
            QApplication.instance().removeEventFilter(previous)
            previous.hide()
            previous.deleteLater()
        self.active_buttons()
        self.statsChanged.emit()
        return True

    def load(self, session, doc, review_label=None):
        source = sm.origin(doc)
        self.review_btn.setVisible(bool(review_label))
        self.review_btn.setText(review_label or "Lyrics")
        if (
            source
            and source == self.source
            and self.session == Path(session)
            and (self.canvas or self.loading)
        ):
            try:
                current = self.loading or self.base["hash"] == sm.fingerprint(source)
            except OSError as exc:
                self.message.emit("Could not check the original sheet. " + str(exc))
                return
            if current:
                self.track_changed()
                self.refresh_preview()
                self.resizeDelay.start()
                return
        if not self.discard_view():
            return
        self.session = Path(session)
        self.source = source
        if not source:
            self.failed.emit("Could not locate editable notation for this PDF.")
            return
        self.fit.setText("Fit width")
        self.set_hint("Opening the notation and matching the music…")
        self.status.clear()
        self.loading = True
        self.start("read")

    def start(self, action, *, bars=None):
        if not self.source:
            return
        job = dict(action=action, source=str(self.source), session=str(self.session))
        current = None
        tick = None
        if action != "read":
            c = self.canvas
            if c is None or any(
                x["action"] != "read" and x["serial"] == self.serial
                for x in self.work.values()
            ):
                return
            current = c.model.version
            notes = c.model.events()
            if notes:
                tick = notes[0]["at"]
            elif c.section:
                tick = c.section.tick
            else:
                position = self.player.pos
                tick = (
                    sm.ticks(self.base, position, c.clock)
                    if position
                    else self.base["bars"][self.bar.value() - 1]["at"]
                )
            if action == "preview" and self.refresh_preview():
                self.audition(self.last_preview[1], tick)
                return
            packs = ["playback"]
            if self.base.get("band") and action == "export":
                packs.append("band")
            if action != "notation" and not setup_dialog.require(
                self, "Preview sheet" if action=="preview" else "Export sheet", packs
            ):
                self.message.emit("Setup cancelled. Your sheet edits are still here.")
                return
            job["score"] = c.model.snapshot()
            if action == "notation" and bars is not None:
                job["bars"] = bars
            if self.base.get("band"):
                job["vocals"] = self.band_vocals
                if action == "notation":
                    expanded = c.expanded
                    if bars is not None and expanded is not None and not bars[0] <= expanded <= bars[1]:
                        expanded = None
                    job.update(part=c.part, detail=c.detail, expanded=expanded, split_keys=c.map.split)
            self.status.setText("Rendering…" if action == "preview" else "Exporting…")
            self.message.emit(
                "Making an instrument preview…"
                if action == "preview"
                else "Saving selected bars as PDF and MusicXML…"
                if bars is not None
                else "Saving the visible parts as PDF and MusicXML…"
                if action == "notation"
                else "Saving a new score and listening copy…"
            )
        process = QProcess(self)
        self.work[process] = dict(
            serial=self.serial, action=action, version=current, tick=tick
        )
        self.active_buttons()
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONDONTWRITEBYTECODE", "1")
        env.remove("PYTHONPATH")
        process.setProcessEnvironment(env)
        process.finished.connect(lambda *args: self.finished(process))
        process.errorOccurred.connect(
            lambda err: (
                self.finished(process)
                if err == QProcess.ProcessError.FailedToStart
                else None
            )
        )
        process.start(
            str(host.interpreter(self.home)),
            ["-u", str(Path(__file__).with_name("sheet_worker.py"))],
        )
        process.write(json.dumps(job, ensure_ascii=False).encode())
        process.closeWriteChannel()

    def finished(self, process):
        entry = self.work.pop(process, None)
        if entry is None:
            return
        raw = bytes(process.readAllStandardOutput()).decode(errors="replace").strip()
        errors = bytes(process.readAllStandardError()).decode(errors="replace").strip()
        process.deleteLater()
        if self.serial != entry["serial"]:
            return
        action = entry["action"]
        if action == "read":
            self.loading = False
        self.active_buttons()
        try:
            if not raw:
                raise ValueError(
                    errors[-260:] or "The offline sheet worker could not start."
                )
            response = json.loads(raw.splitlines()[-1])
            if "error" in response:
                raise ValueError(response["error"])
            if action == "read":
                self.open_score(response["source"])
            elif action == "preview":
                file = Path(response["preview"])
                if (
                    self.refresh_preview()
                    and self.canvas.model.version == entry["version"]
                    and self.isVisible()
                ):
                    self.status.setText("Preview ready")
                    self.audition(file, entry["tick"])
                else:
                    self.status.setText("Preview saved")
                    self.message.emit(
                        "Preview saved for an earlier revision. Choose Preview to update it."
                    )
            else:
                self.last_export = Path(response["export"])
                self.status.setText("Exported")
                played = response.get("performance")
                if action == "notation":
                    self.message.emit("Saved the visible sheet as PDF and MusicXML in "
                                      + str(self.last_export))
                elif played and "error" in played:
                    self.message.emit(
                        "Score exported. Performance skipped. " + played["error"]
                    )
                elif played and played.get("band"):
                    result = (
                        "Saved band mix and score"
                        if played["edits"]
                        else "Saved score and arrangement. There were no instrument changes"
                    )
                    self.message.emit(result + "   ·   " + str(self.last_export))
                elif played:
                    self.message.emit(
                        "Saved the score and edited performance in "
                        + str(self.last_export)
                    )
                else:
                    self.message.emit(
                        "Saved PDF, MusicXML, MIDI, audio and events in "
                        + str(self.last_export)
                    )
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            OSError,
            RuntimeError,
            IndexError,
        ) as err:
            if action == "read":
                self.failed.emit(str(err))
            else:
                self.status.setText("Try again")
                self.message.emit("Sheet editor  ·  " + str(err))
        self.active_buttons()

    def open_score(self, base):
        self.base = base
        self.path = sm.edit_file(self.session, self.source, base["hash"])
        model = None
        if self.path.is_file():
            try:
                raw = self.path.read_bytes()
                self.saved = hashlib.sha256(raw).digest()
                draft = json.loads(raw)
                if not isinstance(draft, dict):
                    raise ValueError("Invalid draft.")
                model = sm.Score(sm.draft_data(base, draft))
                if base.get("band") and draft.get("band_vocals") in sheet_band.vocals(
                    self.session, self.source
                ):
                    self.band_vocals = draft["band_vocals"]
            except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError,
                    OverflowError, RecursionError):
                self.unreadable = True
        state = "Draft saved" if model else "Editable"
        if model is None:
            model = sm.Score(sm.draft_data(base))
            try:
                if sheet_lyrics.saved_view(self.session, self.source, base, model):
                    state = "Saved lyrics"
            except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError):
                # The original notation is still usable even without word timing.
                state = "Check lyrics"
        data = model.data
        if self.unreadable:
            state = "Unreadable draft"
            self.message.emit("Opened the original sheet. Your next edit will keep a copy of "
                              "the unreadable draft. Use Sheet tools → Drafts to restore another copy.")
        if self.fonts is None:
            self.fonts = Glyphs(self.home)
        c = Canvas(self.area, model, self.fonts, base)
        if c.band:
            self.show_parts(None)
            c.detail = self.detail.currentData()
        self.canvas = c
        self.area.setWidget(c)
        c.changed.connect(self.save)
        c.hint.connect(self.set_hint)
        c.seek.connect(self.seek)
        c.focusBar.connect(self.show_bar)
        c.focusPart.connect(self.focus_part)
        c.detailBar.connect(self.show_bar_detail)
        c.practiceRequested.connect(self.practice_from_number)
        c.zoomRequested.connect(self.zoom)
        c.exportRequested.connect(self.export_sheet)
        c.playRequested.connect(self.player.toggle)
        c.loopRequested.connect(self.loop_bars)
        c.insertRequested.connect(self.add_note)
        self.bar.blockSignals(True)
        self.bar.setRange(1, len(data["bars"]))
        self.bar.setValue(1)
        self.bar.blockSignals(False)
        self.track_changed()
        c.dimensions(True)
        c.grid = self.snap.currentData()
        c.duration = self.new_length.currentData()
        self.status.setText(state)
        self.refresh_preview()
        self.statsChanged.emit()
        self.set_hint(c.selection_info())
        self.resizeDelay.start()
        self.active_buttons()
        self.guideRequested.emit()
        self.play_tick()
        if self.pending_lyric is not None:
            pending, self.pending_lyric = self.pending_lyric, None
            self.show_lyric(*pending)

    def document(self):
        document = self.canvas.model.snapshot()
        if self.base.get("band") and self.band_vocals:
            document["band_vocals"] = self.band_vocals
        return document

    def save_copy(self):
        if not self.canvas:
            return False
        filename, _ = QFileDialog.getSaveFileName(
            self.window(), "Save a separate sheet draft",
            str(Path.home() / (self.source.stem + " draft.json")), "Sheet draft (*.json)"
        )
        if not filename:
            return False
        try:
            path = Path(filename)
            if not path.suffix:
                path = path.with_suffix(".json")
                if path.exists():
                    raise ValueError("This filename already exists. Choose a new name.")
            if (path.suffix.lower() != ".json" or path.is_symlink()
                    or path in (self.path, self.source, self.session / "Session.json")):
                raise ValueError("Choose a separate .json file for this copy.")
            sm.atomic(path, self.document())
        except (ValueError, TypeError, OSError) as exc:
            QMessageBox.warning(self, "Could not save this copy", str(exc))
            return False
        self.message.emit("Sheet draft saved to " + str(path))
        return True

    def restore_copy(self):
        if not self.canvas:
            return
        filename, _ = QFileDialog.getOpenFileName(
            self.window(), "Restore sheet notes and lyrics", str(self.path.parent),
            "Sheet draft (*.json)"
        )
        if not filename:
            return
        try:
            draft = json.loads(Path(filename).read_bytes())
            if not isinstance(draft, dict):
                raise ValueError("Choose a Scorework sheet draft.")
            data = sm.validate(sm.draft_data(self.base, draft))
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError,
                OverflowError, RecursionError) as exc:
            QMessageBox.warning(self, "Could not open this draft", str(exc))
            return
        self.canvas.do("Restore draft", lambda: self.canvas.model.reset(data, "Restore draft"))

    def save(self, label):
        if not self.canvas or not self.path:
            return
        self.statsChanged.emit()
        self.refresh_preview()
        self.unsaved = True
        try:
            backup = None
            with sm.locked(self.path.parent):
                raw = self.path.read_bytes() if self.path.exists() else None
                disk = hashlib.sha256(raw).digest() if raw is not None else None
                if disk != self.saved:
                    # Preserve both revisions. Subsequent changes stay in
                    # this window's copy, including Undo and Redo.
                    target = self.path.parent
                    i = 1
                    while (target / f"Alternate {i:03d}.json").exists():
                        i += 1
                    self.path = target / f"Alternate {i:03d}.json"
                    self.saved = None
                    self.alternate = True
                elif self.unreadable and raw is not None:
                    backup = sm.keep_unreadable(self.path.parent, raw)
                self.unreadable = False
                sm.atomic(self.path, self.document())
                self.saved = hashlib.sha256(self.path.read_bytes()).digest()
            self.unsaved = False
            self.save_error = ""
            self.retry_save.hide()
            if self.alternate:
                self.status.setText("Separate copy")
                self.message.emit(
                    "A newer draft exists. This window is saving to " + str(self.path)
                )
                return
            self.status.setText("Draft saved")
            if backup:
                self.message.emit("New draft saved. Kept the unreadable file at " + str(backup))
                return
            self.message.emit(
                label
                + "   ·   "
                + self.source.stem
                + ("   ·   Ctrl+Z to undo" if label not in ("Vocal choice saved", "Save edits") else "")
            )
        except (OSError, ValueError, TypeError) as exc:
            self.save_error = str(exc)
            self.status.setText("Unsaved edits")
            self.retry_save.setToolTip(self.save_error)
            self.retry_save.show()
            self.message.emit("Draft could not be saved. " + self.save_error)
        finally:
            self.active_buttons()

    def refresh_preview(self):
        if self.canvas is None or self.path is None:
            return False
        self.last_preview = None
        folder = self.path.parent
        file = sm.saved_preview(folder, self.canvas.model.snapshot())
        tracks = self.player.track
        index = tracks.findData(str(folder / "Listen.flac"))
        if file:
            self.last_preview = (self.canvas.model.version, file)
            label = "Edited score · " + self.source.stem
            if index < 0:
                tracks.addItem(label, str(file))
            else:
                tracks.setItemText(index, label)
        elif index >= 0:
            tracks.setItemText(index, "Earlier preview · " + self.source.stem)
        return bool(file)

    def audition(self, file, tick):
        self.player.pause()
        tracks = self.player.track
        index = tracks.findData(str(file))
        self.player.startAt = max(0.0, sm.seconds(self.base, tick) - 0.22)
        if index == tracks.currentIndex():
            self.player.load()
        else:
            tracks.setCurrentIndex(index)
        self.player.resumeAfterLoad = True
        self.message.emit(
            "Playing the edited notes with local instruments. The song and original score are unchanged."
        )

    def sync_lyrics(self, session, source, text):
        if not self.canvas or self.session != session or self.source != source:
            return sheet_lyrics.update_draft(session, source, text)
        if self.base["hash"] != sm.fingerprint(source):
            raise ValueError("The score changed on disk. Reopen it and save lyrics again.")
        c = self.canvas
        changed, skipped = sheet_lyrics.apply(self.base, c.model, source.parent, text)
        if changed:
            c.after_change("Update sheet lyrics")
        elif self.saved is None and c.model.history:
            self.save("Update sheet lyrics")
        if self.unsaved:
            raise ValueError("The sheet draft could not be saved.")
        if self.alternate:
            raise ValueError("A newer draft exists. Updated the separate copy.")
        return changed, skipped

    def import_words(self, label, changes):
        if not self.canvas:
            return
        c = self.canvas
        edits, count = sheet_words.map_changes(self.base, c.model.notes, changes)
        if not count:
            self.message.emit(
                "No matching words to change. Check the original syllables and timing in this draft."
            )
            return
        c.do("Bring in lyrics", lambda: c.model.lyrics(edits))
        if not all(
            c.model.notes[i].get("lyric", "") == text for i, text in edits.items()
        ):
            return
        c.hovered = c.pointer = None
        self.go_to(c.model.events()[0]["at"])
        c.setFocus()
        self.message.emit(
            f"{label}  ·  Applied {count} matched word{'s' if count != 1 else ''} to the sheet. Ctrl+Z to undo."
        )

    def choose_band_vocals(self, name):
        if not self.canvas or not self.base.get("band"):
            return
        if name != self.band_vocals:
            self.band_vocals = name
            self.save("Vocal choice saved")
            if not self.unsaved and not self.alternate:
                self.message.emit(
                    (name or "Generated vocals")
                    + " will play with the band in Compare band edits and Export."
                )

    def add_note(self):
        """Keyboard equivalent of right-click insertion, using the same grid and limits."""
        canvas = self.canvas
        if not canvas:
            return
        d = QDialog(self)
        d.setWindowTitle("Add a note")
        d.setMinimumWidth(345)
        layout = QVBoxLayout(d)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        layout.addWidget(text("Add a note", "head"))
        form = QFormLayout()
        form.setSpacing(10)
        layout.addLayout(form)
        data = canvas.model.data
        bars = data["bars"]
        anchor = canvas.model.events()
        chosen = anchor[0] if anchor else None
        section = canvas.section
        at = section.tick if section else chosen["at"] if chosen else bars[self.bar.value()-1]["at"]
        preferred = canvas.map.instrument(section.staff) if section else chosen["staff"] if chosen else canvas.map.staffs[0]
        track = QComboBox()
        for i, staff in enumerate(data["staffs"]):
            track.addItem(str(i+1) + "  ·  " + staff["name"], i)
        track.setCurrentIndex(preferred)
        if canvas.part is not None:
            for i in range(track.count()):
                track.model().item(i).setEnabled(i in canvas.map.staffs)
        if len(canvas.map.staffs) == 1:
            track.setEnabled(False)
        bar = QSpinBox()
        bar.setRange(1, len(bars))
        bar.setValue(sm.bar_index(data, at) + 1)
        start = QComboBox()
        pitch = QComboBox()
        length = choices(sm.LENGTHS, self.new_length.currentText(), "Note length")
        for caption, widget in (("Staff", track), ("Bar", bar), ("Start", start),
                                ("Pitch", pitch), ("Length", length)):
            form.addRow(caption, widget)
            widget.setAccessibleName(caption)
        note = text("Start positions follow the current snap grid.", "sub")
        note.setWordWrap(True)
        layout.addWidget(note)

        def pitches():
            staff = data["staffs"][track.currentIndex()]
            previous = pitch.currentData()
            pitch.clear()
            if staff.get("kit"):
                for step, (_, name) in sm.KIT.items():
                    pitch.addItem(name, (step, 0))
            else:
                key = sm.key_at(data, start.currentData())
                for midi in range(128):
                    if 0 <= midi + staff.get("transpose", 0) <= 127:
                        step, alter = sm.spelling(midi, key)
                        pitch.addItem(sm.note_name({"step":step,"alter":alter}), (step, alter))
            target = previous or ((chosen["step"],chosen["alter"]) if chosen else (35,0))
            idx = next((i for i in range(pitch.count()) if pitch.itemData(i) == target), 0)
            pitch.setCurrentIndex(idx)

        def positions():
            measure = bars[bar.value()-1]
            start.clear()
            for offset in range(0, measure["dur"], canvas.grid):
                beat = 1 + offset * measure["meter"][1] / (4*sm.PPQ)
                start.addItem(f"Beat {beat:.3f}".rstrip("0").rstrip("."), measure["at"]+offset)
            if measure["at"] <= at < measure["at"] + measure["dur"]:
                start.setCurrentIndex(min(start.count()-1, round((at-measure["at"])/canvas.grid)))
            pitches()

        bar.valueChanged.connect(positions)
        track.currentIndexChanged.connect(pitches)
        positions()
        actions = row()
        actions.addStretch()
        actions.addWidget(button("Cancel", "Cancel", d.reject))
        add = button("Add note", "Insert this note", d.accept)
        add.setObjectName("primary")
        add.setDefault(True)
        actions.addWidget(add)
        layout.addLayout(actions)
        if d.exec() and self.canvas == canvas:
            time = start.currentData()
            canvas.do("Add note", lambda: canvas.model.add(
                time, length.currentData(), pitch.currentData()[0], track.currentIndex(), pitch.currentData()[1]))
            self.go_to(time)
            canvas.setFocus()
        d.deleteLater()

    def menu(self):
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.addAction("Add a note…\tInsert").triggered.connect(self.add_note)
        if self.canvas.model.selection:
            menu.addAction("Edit selected notes…\tEnter").triggered.connect(
                lambda: self.canvas.open_menu(self.more.mapToGlobal(self.more.rect().bottomLeft()))
            )
        if self.canvas.band and self.canvas.detail != band_reading.ALL:
            index = self.canvas.expanded
            if index is None:
                index = self.bar.value() - 1
            menu.addAction(self.canvas.bar_action(index)).triggered.connect(
                lambda: self.show_bar_detail(index)
            )
        menu.addSeparator()
        first, last = self.loop_bounds()
        loop_label = f"Loop bar {first + 1}" if first == last else f"Loop bars {first + 1}–{last + 1}"
        menu.addAction(("Stop loop" if self.looping() else loop_label) + "\tL").triggered.connect(self.loop_bars)
        menu.addAction("Practice bars…").triggered.connect(self.practice)
        if self.canvas.band and self.canvas.part in ("piano", "other"):
            option = menu.addAction("Show on two staves")
            option.setCheckable(True)
            option.setChecked(self.canvas.map.split)
            option.setToolTip("Show the keyboard on treble and bass staves. Both edit the same instrument.")
            option.triggered.connect(self.split_keys)
        if self.review_btn.text() == "Lyrics" and not self.review_btn.isHidden():
            action = menu.addAction("Show lyrics above the sheet")
            action.setCheckable(True)
            action.setChecked(not self.guide.isHidden())
            action.setToolTip("Follow the current line without adding words to the staves or printout.")
            action.triggered.connect(self.enable_guide)
        menu.addAction("Go to current playback").triggered.connect(
            lambda: self.go_to(sm.ticks(self.base, self.player.pos, self.canvas.clock))
        )
        for caption, lyrics in (("First note", False), ("First lyric", True)):
            note = min(
                (
                    n
                    for n in self.canvas.model.notes.values()
                    if n["id"] in self.canvas.map.visible and (not lyrics or n.get("lyric"))
                ),
                key=sm.note_order,
                default=None,
            )
            cue = min(
                (m["at"] for m in self.canvas.model.data["marks"] if m["kind"] == "lyric"),
                default=None,
            ) if lyrics else None
            if cue is not None and (not note or cue < note["at"]):
                menu.addAction(caption).triggered.connect(
                    lambda checked=False, t=cue: self.go_to(t)
                )
            elif note:
                menu.addAction(caption).triggered.connect(
                    lambda checked=False, n=note: self.jump_to_note(n)
                )
        menu.addSeparator()
        if not self.player.mixer.isHidden():
            menu.addAction("Compare with recording").triggered.connect(
                lambda: self.compare.emit()
            )
            if sm.has_performance(self.session, self.source):
                menu.addAction("Compare performance edits").triggered.connect(
                    lambda: self.comparePerformance.emit()
                )
            if self.base.get("band"):
                menu.addAction("Compare band edits").triggered.connect(
                    lambda: self.comparePerformance.emit()
                )
        if self.base.get("band"):
            choices = list(sheet_band.vocals(self.session, self.source))
            if choices or self.band_vocals:
                sub = menu.addMenu("Band vocals")
                for name in (None, *choices):
                    action = sub.addAction(name or "Generated vocals")
                    action.setCheckable(True)
                    action.setChecked(self.band_vocals == name)
                    action.triggered.connect(
                        lambda checked=False, value=name: self.choose_band_vocals(value)
                    )
        renditions = list(sheet_words.edits(self.session, self.source))
        if renditions:
            sub = menu.addMenu("Words from a lyric edit")
            for name, changes in renditions:
                sub.addAction(name).triggered.connect(
                    lambda checked=False, label=name, cuts=changes: self.import_words(
                        label, cuts
                    )
                )
        if (
            self.source
            and self.source.name == "Vocal lead sheet.abc"
            and (self.source.parent / "Words.json").is_file()
        ):
            menu.addAction("Send words to Edit vocals…").triggered.connect(
                lambda: self.sendWords.emit()
            )
            menu.addAction("Send words and pitches to Edit vocals…").triggered.connect(
                lambda: self.sendMelody.emit()
            )
            menu.addAction(
                "Send words, pitches and timing to Edit vocals…"
            ).triggered.connect(lambda: self.sendPhrasing.emit())
        menu.addAction("Export a new copy").triggered.connect(self.export_sheet)
        drafts = menu.addMenu("Drafts")
        drafts.addAction("Save a copy…").triggered.connect(self.save_copy)
        drafts.addAction("Restore notes and lyrics from a copy…").triggered.connect(self.restore_copy)
        if self.path and self.path.parent.is_dir():
            drafts.addAction("Open drafts folder").triggered.connect(
                lambda: self.openFolder.emit(str(self.path.parent)))
        drafts.addSeparator()
        drafts.addAction("Restore original notes").triggered.connect(self.reset)
        if self.last_export:
            menu.addAction("Open last export").triggered.connect(self.open_edits)
        menu.addSeparator()
        menu.addAction("Sheet controls").triggered.connect(self.help)
        menu.popup(self.more.mapToGlobal(self.more.rect().bottomLeft()))

    def jump_to_note(self, note):
        if not self.canvas or note["id"] not in self.canvas.map.visible:
            return
        c = self.canvas
        c.lyric_cues.clear()
        c.section = c.pointer = c.hovered = None
        c.model.selection = {note["id"]}
        self.go_to(note["at"])
        self.seek(note["at"])
        c.show_hint()
        c.update()
        c.setFocus()

    def reset(self):
        if not self.canvas:
            return
        self.canvas.do("Restore original", lambda: self.canvas.model.reset(self.base))

    def open_edits(self):
        if self.path:
            self.openFolder.emit(str(self.last_export or self.path.parent))

    def help(self):
        band = (
            "Click an instrument name to focus on that part. Click it again to see the band. "
            "Use Choose parts to read several instruments together. "
            "Essentials shows the main line and rhythm. Choose All notes for full detail. "
            "Click a bar number or press D to show every note in one bar. Click again to return. "
            "Ctrl+A selects visible notes only. Export the visible sheet for printing or the full band for playback.\n\n"
            if self.canvas and self.canvas.band else ""
        )
        QMessageBox.information(
            self,
            "Edit a sheet",
            band + "Right-click a blank slot or press Insert to add a note. Set the duration with Note length. Click a blank slot to seek.\n\n"
            "Ctrl+Left or Ctrl+Right selects notes. Hold Shift too to extend a selection. Press Enter for note actions.\n\n"
            "Click a note to select it. Drag horizontally for time and vertically for pitch. Snap sets the time division. The arrow keys nudge selected notes.\n\n"
            "Hover for details or press Delete to remove that note. Right-click a note to change its duration, pitch, lyric or articulation. Saved studio edits can supply words on the corresponding vocal sheet.\n\n"
            "Drag across empty space to select a group. Shift-click to adjust it. Right-click for slurs, ties and beams. Use Ctrl+Z and Ctrl+Shift+Z for undo and redo.\n\n"
            "Drafts save automatically. Preview uses local instruments. Export creates a new copy of the score and timed note data. Original audio and PDFs stay intact.",
        )

    def shutdown(self):
        self.player.mapPosition = None
        self.watch.stop()
        self.resizeDelay.stop()
        self.area.viewport().removeEventFilter(self)
        self.discard_view()
        self.fonts = None
        for process in list(self.work):
            if process.state() != QProcess.ProcessState.NotRunning:
                if self.work[process]["action"] == "read":
                    process.kill()
                    process.waitForFinished(1000)
                elif not process.waitForFinished(20000):
                    process.kill()
                    process.waitForFinished(1000)
