"""Time a lyric, move lines together or combine them into a single phrase."""

from pathlib import Path

from PyQt6.QtCore import QSignalBlocker, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QVBoxLayout,
)

from lyric_reference import time_ms, time_text
from playback import Playback, VolumeControl


def _action(title, callback, style="small"):
    button = QPushButton(title)
    button.setAutoDefault(False)
    button.setObjectName(style)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(lambda _: callback())
    return button


class PhraseEditor(QDialog):
    """Keep edits local until the user accepts the preview."""

    def __init__(self, parent, draft, first, last, *, merge, player=None, voice=None, review=True, selected=None):
        super().__init__(parent)
        self.draft = draft
        self.player = player
        self.review = review
        self.duration = getattr(player, "length", 0) or 0
        self.voice = voice if voice and voice.is_file() else None
        if not self.voice and getattr(player, "track", None):
            track = player.track.currentData()
            if isinstance(track, (str, Path)) and Path(track).is_file():
                self.voice = Path(track)
        self.clip = None
        self.merge = merge
        self.index = draft.owners[first]
        self.end = draft.owners[last] if merge else self.index
        self.cues = draft.cues()
        self.scope = None
        self.scopes = [(self.index,)]
        self.range_key = None
        self.typed_phrases = {}
        self.setWindowTitle("Merge lines" if merge else "Edit time")
        self.resize(540, 380 if merge else 290)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        self.heading = QLabel()
        self.heading.setObjectName("head")
        heading = QHBoxLayout()
        heading.addWidget(self.heading)
        heading.addStretch()
        if self.voice:
            heading.addWidget(VolumeControl())
        layout.addLayout(heading)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(form)
        if merge:
            displayed = draft.words()
            self.first = QComboBox()
            self.last = QComboBox()
            for box, label, initial in ((self.first, "First line", self.index), (self.last, "Last line", self.end)):
                box.setAccessibleName(label)
                box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
                box.setMinimumContentsLength(12)
                for i in self.cues:
                    words = displayed[i]
                    box.addItem(f"{draft.stamp(i)}    {words[:55]}" + ("…" if len(words) > 55 else ""), i)
                box.setCurrentIndex(box.findData(initial))
                form.addRow(label, box)
            self.first.currentIndexChanged.connect(self.change_first)
            self.last.currentIndexChanged.connect(self.change_last)
        elif len(self.cues) > 1:
            self.scope = QComboBox()
            self.scope.setAccessibleName("Lines to move")
            self.scope.setToolTip("Change this start time and move the other chosen lines by the same amount.")
            self.scope.addItem("This line only")
            chosen = tuple(sorted({draft.owners[i] for i in selected or ()}))
            for title, indices in (
                ("Selected lines", chosen),
                ("All lyrics", tuple(self.cues)),
                ("This line and the rest of the song", tuple(i for i in self.cues if i >= self.index)),
            ):
                if len(indices) > 1 and indices not in self.scopes:
                    self.scopes.append(indices)
                    self.scope.addItem(f"{title} ({len(indices)})")
            if len(chosen) > 1:
                self.scope.setCurrentIndex(1)
            form.addRow("Move", self.scope)
            self.scope.currentIndexChanged.connect(self.validate)
        timing = QHBoxLayout()
        self.start = QLineEdit()
        self.start.setAccessibleName("Start time")
        self.start.setPlaceholderText("01:23.45")
        self.start.setToolTip("Enter minutes and seconds, or total seconds. ↑ and ↓ adjust by 0.1 seconds.")
        self.start.setMinimumWidth(108)
        timing.addWidget(self.start, 1)
        for label, amount, key in (("−0.1 s", -100, "Down"), ("+0.1 s", 100, "Up")):
            step = _action(label, lambda ms=amount: self.nudge(ms))
            step.setAccessibleName("Start 0.1 seconds earlier" if amount < 0 else "Start 0.1 seconds later")
            timing.addWidget(step)
            shortcut = QShortcut(QKeySequence(key), self.start, activated=lambda ms=amount: self.nudge(ms))
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        reset = _action("Reset time", lambda: self.start.setText(draft.times[self.index]), "quiet")
        reset.setToolTip("Restore this line’s original start time.")
        timing.addWidget(reset)
        form.addRow("Start time", timing)
        self.words = QPlainTextEdit()
        self.words.setAccessibleName("Phrase")
        self.words.setTabChangesFocus(True)
        self.words.setMinimumHeight(64)
        self.words.setMaximumHeight(106)
        self.words.setPlaceholderText("Enter the words for this time…")
        form.addRow("Phrase", self.words)
        self.help = QLabel()
        self.help.setObjectName("sub")
        self.help.setTextFormat(Qt.TextFormat.PlainText)
        self.help.setWordWrap(True)
        self.help.setAccessibleName("Timing and phrase preview")
        layout.addWidget(self.help)
        actions = QHBoxLayout()
        self.hear = _action("Listen", self.listen)
        self.hear.setToolTip("Listen to the isolated vocal at this time." if self.voice and self.voice == voice
                             else "Listen to the selected playback track at this time.")
        actions.addWidget(self.hear)
        self.hear.setVisible(bool(self.voice))
        self.use_time = _action("Use playback time", self.playhead, "ghost")
        self.use_time.setToolTip("Set the start to the point you hear during Listen, or to the main player position.")
        self.use_time.setVisible(bool(self.duration or self.voice))
        self.use_time.setEnabled(bool(self.duration))
        actions.addWidget(self.use_time)
        actions.addStretch()
        actions.addWidget(_action("Cancel", self.reject, "quiet"))
        self.apply = _action("Set time", self.accept, "primary")
        self.apply.setDefault(True)
        actions.addWidget(self.apply)
        layout.addLayout(actions)
        self.start.textChanged.connect(self.validate)
        self.words.textChanged.connect(self.validate)
        self.load(reset_time=True)
        self.start.setFocus()
        self.start.selectAll()

    def change_first(self):
        self.index = self.first.currentData()
        if self.end < self.index:
            self.end = self.index
            with QSignalBlocker(self.last):
                self.last.setCurrentIndex(self.first.currentIndex())
        self.load(reset_time=True)

    def change_last(self):
        self.end = self.last.currentData()
        self.load(reset_time=False)

    def load(self, *, reset_time):
        self.stop()
        # Looking at a neighboring range and then returning to this one
        # should restore any words the user has already typed.
        if self.range_key is not None and not self.problem:
            if self.text() == self.initial:
                self.typed_phrases.pop(self.range_key, None)
            else:
                self.typed_phrases[self.range_key] = self.words.toPlainText()
        self.range_key = (self.index, self.end)
        self.problem = ""
        try:
            self.initial = self.draft.phrase(self.index, self.end)
        except ValueError as exc:
            self.problem = str(exc)
            self.initial = ""
        self.count = sum(self.index <= i <= self.end for i in self.cues)
        self.heading.setText("Combine into one phrase" if self.merge else "Edit this line")
        with QSignalBlocker(self.start), QSignalBlocker(self.words):
            if reset_time:
                self.start.setText(self.draft.stamp(self.index))
            self.words.setPlainText(self.typed_phrases.get(self.range_key, self.initial))
        self.words.setEnabled(not self.problem)
        self.validate()

    def text(self):
        return " ".join(self.words.toPlainText().splitlines())

    @property
    def moving(self):
        return self.scopes[self.scope.currentIndex()] if self.scope else (self.index,)

    def validate(self):
        self.stop()
        text = self.text()
        moving = self.moving
        if len(moving) > 1:
            self.apply.setText(f"Move {len(moving)} lines")
        elif self.count > 1:
            self.apply.setText(f"Merge {self.count} lines")
        else:
            self.apply.setText("Use phrase" if text != self.initial or self.merge else "Set time")
        if not self.merge:
            self.heading.setText("Move lyrics together" if len(moving) > 1 else "Edit this line")
        try:
            if self.problem:
                raise ValueError(self.problem)
            if len(moving) > 1:
                self.ms = self.draft.check_shift(self.index, moving, self.start.text(), self.duration)
            else:
                self.ms = self.draft.check_time(self.index, self.end, self.start.text(), self.duration)
            self.draft.validate_words(text)
            if self.count > 1 and not text.strip():
                raise ValueError("Enter the words for the combined phrase.")
        except ValueError as exc:
            self.help.setStyleSheet("color:#ffcf8a")
            self.help.setText(str(exc))
            self.apply.setEnabled(False)
            self.hear.setEnabled(False)
            return
        self.help.setStyleSheet("")
        if len(moving) > 1:
            delta = self.ms - time_ms(self.draft.stamp(self.index))
            first, last = (time_text(time_ms(self.draft.stamp(i)) + delta) for i in (moving[0], moving[-1]))
            if delta:
                size = f"{abs(delta) / 1000:g}"
                timing = f"{size} s " + ("later" if delta > 0 else "earlier")
                self.help.setText(f"{len(moving)} lines will move {timing}. First at {first}, last at {last}.")
            else:
                self.help.setText("Set a new start for the phrase above. The other chosen lines will move with it.")
            self.apply.setEnabled(bool(delta))
            self.hear.setEnabled(True)
            return
        if self.count > 1:
            undo = "Use Split phrase to undo." if self.review else "Press Ctrl+Z to undo."
            self.help.setText(f"{self.count} lines will become one phrase at {time_text(self.ms)}. {undo}")
        elif self.merge:
            self.help.setText("These words share a start time. Edit the phrase or select another line to merge.")
        else:
            self.help.setText("Use minutes and seconds (01:23.45) or total seconds (83.45).")
        self.apply.setEnabled(True)
        self.hear.setEnabled(True)

    def nudge(self, amount):
        try:
            if len(self.moving) > 1:
                low, high = self.draft.shift_bounds(self.index, self.moving, self.duration)
            else:
                low, high = self.draft.bounds(self.index, self.end, self.duration)
        except ValueError:
            return
        try:
            ms = time_ms(self.start.text())
        except ValueError:
            self.start.setText(self.draft.stamp(self.index))
            return
        value = max(low, ms + amount)
        value = min(value, high) if high is not None else value
        self.start.setText(time_text(min(value, 599999999)))

    def playhead(self):
        playback = self.clip or getattr(self.player, "run", None)
        position = getattr(playback, "position", getattr(self.player, "pos", 0))
        self.start.setText(time_text(round(position * 1000)))

    def listen(self):
        if self.clip is not None:
            self.stop()
            return
        if self.player:
            self.player.pause()
        if len(self.moving) > 1:
            start = time_ms(self.draft.stamp(self.index))
            length = next((ms - start for i in self.cues if i > self.index
                           and (ms := time_ms(self.draft.stamp(i))) > start), 4000)
            end = self.ms + min(length, 12000)
        else:
            _, end = self.draft.bounds(self.index, self.end, self.duration)
        if end is None:
            end = max(self.ms, time_ms(self.draft.stamp(self.end))) + 4000
        self.clip = Playback(self, self.voice, start=self.ms / 1000, duration=max(.5, (end - self.ms) / 1000))
        self.clip.completed.connect(self.heard)
        self.hear.setText("Stop")
        self.use_time.setEnabled(True)
        self.clip.start()

    def heard(self, clip):
        if self.clip is clip:
            self.stop()

    def stop(self):
        if self.clip is not None:
            clip, self.clip = self.clip, None
            clip.stop()
            self.hear.setText("Listen")
            self.use_time.setEnabled(bool(self.duration))
            if clip.error:
                self.help.setText(clip.error[-180:])

    def accept(self):
        if not self.apply.isEnabled():
            return
        try:
            if len(self.moving) > 1:
                self.draft.shift(self.index, self.moving, self.start.text(), self.duration)
                if self.text() != self.initial:
                    self.draft.set_phrase(self.index, self.index, self.start.text(), self.text(), self.duration)
            else:
                self.draft.set_phrase(self.index, self.end, self.start.text(), self.text(), self.duration)
        except ValueError as exc:
            self.help.setText(str(exc))
            return
        super().accept()

    def done(self, result):
        self.stop()
        super().done(result)
