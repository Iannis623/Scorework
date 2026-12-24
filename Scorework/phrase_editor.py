"""Time a single lyric or combine consecutive timed lines in the review draft."""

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

    def __init__(self, parent, draft, first, last, *, merge, player=None, voice=None, review=True):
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
        self.end = draft.owners[last]
        self.cues = draft.cues()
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

    def validate(self):
        self.stop()
        text = self.text()
        if self.count > 1:
            self.apply.setText(f"Merge {self.count} lines")
        else:
            self.apply.setText("Use phrase" if text != self.initial or self.merge else "Set time")
        try:
            if self.problem:
                raise ValueError(self.problem)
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
        _, end = self.draft.bounds(self.index, self.end, self.duration)
        if end is None:
            end = max(self.ms, time_ms(self.draft.stamp(self.end))) + 4000
        self.clip = Playback(self, self.voice, start=self.ms / 1000, duration=max(.5, (end - self.ms) / 1000))
        self.clip.finished.connect(lambda clip=self.clip: self.stop() if self.clip is clip else None)
        self.hear.setText("Stop")
        self.use_time.setEnabled(True)
        self.clip.start()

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
            self.draft.set_phrase(self.index, self.end, self.start.text(), self.text(), self.duration)
        except ValueError as exc:
            self.help.setText(str(exc))
            return
        super().accept()

    def done(self, result):
        self.stop()
        super().done(result)
