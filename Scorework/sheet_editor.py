"""Non-destructive sheet editor embedded in Scorework's score viewer."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import platform_support as host

from PyQt6.QtCore import QEvent, QProcess, QProcessEnvironment, QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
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
import sheet_band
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
        self.revision = None
        self.work = {}
        self.serial = 0
        self.last_row = None
        self.want_seek = None
        self.band_vocals = None
        self.last_export = None
        self.unsaved = False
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
        self.newName = text("New")
        self.undo = button("↶", "Undo  ·  Ctrl+Z", lambda: self.canvas.undo())
        self.redo = button("↷", "Redo  ·  Ctrl+Shift+Z", lambda: self.canvas.redo())
        self.undo.setFixedWidth(37)
        self.redo.setFixedWidth(37)
        self.undo.setStyleSheet("font-size:17px;padding:2px;")
        self.redo.setStyleSheet("font-size:17px;padding:2px;")
        self.listen = button(
            "Hear edits",
            "Audition the edited score with local instruments",
            lambda: self.start("preview"),
        )
        self.export = button(
            "Export",
            "Save a new PDF, MusicXML, MIDI, audio preview and timed note data",
            lambda: self.start("export"),
        )
        self.more = button("•••", "Edit tools and sheet help", self.menu)
        for w in (
            self.snapName,
            self.snap,
            self.newName,
            self.new_length,
            self.undo,
            self.redo,
            None,
            self.listen,
            self.export,
            self.more,
        ):
            if w:
                header.addWidget(w)
            else:
                header.addStretch()
        root.addLayout(header)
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
        self.state.addWidget(self.hint, 1)
        self.state.addWidget(self.status)
        root.addLayout(self.state)
        bottom = row()
        self.bar = QSpinBox()
        self.bar.setPrefix("Bar ")
        self.bar.setKeyboardTracking(False)
        self.bar.setMinimumWidth(94)
        self.bar.setStyleSheet("padding:4px 7px;font-size:13px;")
        self.bar.setToolTip("Go to a measure and seek the selected track")
        self.bar.valueChanged.connect(self.goto_bar)
        self.follow = QCheckBox("Follow")
        self.follow.setToolTip("Scroll with playback")
        self.follow.setChecked(self.config.value("sheet/follow", True, type=bool))
        self.follow.toggled.connect(
            lambda value: self.config.setValue("sheet/follow", value)
        )
        self.review_btn = button("Lyrics", "Review the transcription", self.review.emit)
        self.folder = button("Edits", "Open this score’s saved copies", self.open_edits)
        self.minus = button("−", "Zoom out", lambda: self.zoom(0.86))
        self.fit = button("Fit", "Fit to width", lambda: self.zoom(0))
        self.plus = button("+", "Zoom in", lambda: self.zoom(1 / 0.86))
        for w in (
            self.bar,
            self.follow,
            self.review_btn,
            None,
            self.folder,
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
        self.hint.setText(label)
        self.hint.setToolTip(label)

    def active_buttons(self):
        canvas = self.canvas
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
        self.folder.setVisible(bool(self.path and self.path.parent.is_dir()))

    def showEvent(self, event):
        super().showEvent(event)
        self.watch.start()
        self.resizeDelay.start()

    def hideEvent(self, event):
        self.watch.stop()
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
            self.newName.setVisible(self.width() >= 626)
            self.snapName.setVisible(self.width() >= 564)
            self.listen.setText("Hear edits" if self.width() > 524 else "Hear")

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
        c.scale = sm.limit(c.scale * amount, 0.65, 2.15) if amount else 1.0
        c.dimensions(True, bar if bar else None)
        self.fit.setText(f"{round(c.scale * 100)}%" if c.scale != 1.0 else "Fit")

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

    def clock_for_track(self):
        name = Path(self.player.track.currentData() or "").name
        return "score" if name in ("Lead sheet.flac", "Score.flac") else "audio"

    def reclock(self, position, before, after):
        if not self.base or before == after or position <= 0:
            return position
        return sm.seconds(self.base, sm.ticks(self.base, position, before), after)

    def position_on_track(self, position):
        if not self.canvas:
            return position
        return self.reclock(position, self.canvas.clock, self.clock_for_track())

    def track_changed(self):
        if self.canvas:
            self.canvas.clock = self.clock_for_track()
        self.last_row = None

    def set_head(self, tick):
        c = self.canvas
        if not c:
            return
        if tick != c.playhead:
            c.playhead = tick
            c.update()

    def play_tick(self):
        c = self.canvas
        if not c or not self.player.length:
            return
        if self.want_seek is not None:
            at = self.want_seek
            self.want_seek = None
            self.seek(at)
        pos = self.player.pos
        if pos == 0 and not self.player.run:
            self.set_head(None)
            return
        tick = sm.ticks(self.base, pos, c.clock)
        changed = c.playhead != tick
        self.set_head(tick)
        if changed and not c.moving:
            m, _ = c.map.anchor(tick)
            if self.follow.isChecked() and self.last_row != m.row:
                row = c.map.rows[m.row]
                y = self.area.verticalScrollBar().value()
                if (
                    row.top * c.scale < y
                    or row.bottom * c.scale > y + self.area.viewport().height()
                ):
                    self.go_to(tick)
            self.last_row = m.row
            if self.player.run:
                self.show_bar(m.index)

    def discard_view(self):
        self.serial += 1
        self.band_vocals = None
        self.last_preview = None
        self.last_export = None
        self.unsaved = False
        self.saved = None
        self.alternate = False
        self.last_row = None
        self.want_seek = None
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
            if self.loading or self.base["hash"] == sm.fingerprint(source):
                self.track_changed()
                self.refresh_preview()
                self.resizeDelay.start()
                return
        self.discard_view()
        self.session = Path(session)
        self.source = source
        if not source:
            self.failed.emit("Could not locate editable notation for this PDF.")
            return
        self.fit.setText("Fit")
        self.set_hint("Opening the notation and matching the music…")
        self.status.clear()
        self.loading = True
        self.start("read")

    def start(self, action):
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
            job["score"] = c.model.snapshot()
            if self.base.get("band"):
                job["vocals"] = self.band_vocals
            self.status.setText("Rendering…" if action == "preview" else "Exporting…")
            self.message.emit(
                "Making an instrument preview…"
                if action == "preview"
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
                        "Preview saved for an earlier revision. Choose Hear edits to update it."
                    )
            else:
                self.last_export = Path(response["export"])
                self.status.setText("Exported")
                played = response.get("performance")
                if played and "error" in played:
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
                self.failed.emit("Opening original PDF. " + str(err))
            else:
                self.status.setText("Try again")
                self.message.emit("Sheet editor  ·  " + str(err))
        self.active_buttons()

    def open_score(self, base):
        self.base = base
        self.path = sm.edit_file(self.session, self.source, base["hash"])
        data = copy.deepcopy(base)
        loaded = False
        if self.path.is_file():
            raw = self.path.read_bytes()
            draft = json.loads(raw)
            if draft["hash"] != base["hash"]:
                raise ValueError("This draft belongs to another score.")
            for key in ("notes", "ties", "slurs", "beams"):
                data[key] = draft[key]
            if base.get("band") and draft.get("band_vocals") in sheet_band.vocals(
                self.session, self.source
            ):
                self.band_vocals = draft["band_vocals"]
            self.saved = hashlib.sha256(raw).digest()
            loaded = True
        model = sm.Score(data)
        if self.fonts is None:
            self.fonts = Glyphs(self.home)
        c = Canvas(self.area, model, self.fonts)
        self.canvas = c
        self.area.setWidget(c)
        c.changed.connect(self.save)
        c.hint.connect(self.set_hint)
        c.seek.connect(self.seek)
        c.focusBar.connect(self.show_bar)
        c.zoomRequested.connect(self.zoom)
        c.exportRequested.connect(lambda: self.start("export"))
        c.playRequested.connect(self.player.toggle)
        self.bar.blockSignals(True)
        self.bar.setRange(1, len(data["bars"]))
        self.bar.setValue(1)
        self.bar.blockSignals(False)
        self.track_changed()
        c.dimensions(True)
        c.grid = self.snap.currentData()
        c.duration = self.new_length.currentData()
        self.status.setText("Draft saved" if loaded else "Editable")
        self.refresh_preview()
        self.statsChanged.emit()
        self.set_hint(c.HOTKEYS)
        self.resizeDelay.start()
        self.active_buttons()
        self.play_tick()

    def save(self, label):
        if not self.canvas or not self.path:
            return
        self.statsChanged.emit()
        self.refresh_preview()
        self.unsaved = True
        try:
            with sm.locked(self.path.parent):
                disk = (
                    hashlib.sha256(self.path.read_bytes()).digest()
                    if self.path.exists()
                    else None
                )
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
                document = self.canvas.model.snapshot()
                if self.base.get("band") and self.band_vocals:
                    document["band_vocals"] = self.band_vocals
                sm.atomic(self.path, document)
                self.saved = hashlib.sha256(self.path.read_bytes()).digest()
            self.unsaved = False
            if self.alternate:
                self.status.setText("Separate copy")
                self.message.emit(
                    "A newer draft exists. This window is saving to " + str(self.path)
                )
                return
            self.status.setText("Draft saved")
            self.message.emit(
                label
                + "   ·   "
                + self.source.stem
                + ("   ·   Ctrl+Z to undo" if label != "Vocal choice saved" else "")
            )
        except (OSError, ValueError) as exc:
            self.status.setText("Save failed")
            self.message.emit("Draft could not be saved. " + str(exc))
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

    def menu(self):
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.addAction("Go to current playback").triggered.connect(
            lambda: self.go_to(sm.ticks(self.base, self.player.pos, self.canvas.clock))
        )
        for caption, lyrics in (("First note", False), ("First lyric", True)):
            note = min(
                (
                    n
                    for n in self.canvas.model.notes.values()
                    if not lyrics or n.get("lyric")
                ),
                key=sm.note_order,
                default=None,
            )
            if note:
                menu.addAction(caption).triggered.connect(
                    lambda checked=False, n=note: self.jump_to_note(n)
                )
        if self.player.mixer.isVisible():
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
        menu.addAction("Export a new copy").triggered.connect(
            lambda: self.start("export")
        )
        menu.addAction("Restore original notes").triggered.connect(self.reset)
        menu.addSeparator()
        menu.addAction("Sheet controls").triggered.connect(self.help)
        menu.popup(self.more.mapToGlobal(self.more.rect().bottomLeft()))

    def jump_to_note(self, note):
        if not self.canvas or note["id"] not in self.canvas.model.notes:
            return
        c = self.canvas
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
        QMessageBox.information(
            self,
            "Edit a sheet",
            "Right-click a blank slot to add a note. Choose its starting length in New. Left-click a slot to seek.\n\n"
            "Click a note to select it. Drag horizontally for time and vertically for pitch. Snap sets the time division. The arrow keys nudge selected notes.\n\n"
            "Hover for details or press Delete to remove that note. Right-click a note to change its duration, pitch, lyric or articulation. Saved studio edits can supply words on the corresponding vocal sheet.\n\n"
            "Drag across empty space to select a group. Shift-click to adjust it. Right-click for slurs, ties and beams. Use Ctrl+Z and Ctrl+Shift+Z for undo and redo.\n\n"
            "Drafts save automatically. Hear edits uses local instruments. Export creates a new copy of the score and timed note data. Original audio and PDFs stay intact.",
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
