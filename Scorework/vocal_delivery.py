"""Local descriptions of how a specific lyric was delivered."""

from dataclasses import dataclass
import json

from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
)

from lyric_reference import time_text
from vocal_activity import TECHNIQUES
import word_edits


@dataclass(frozen=True)
class Delivery:
    key: str
    interval: tuple | None
    name: str = ""
    detail: str = ""
    detected: str = ""
    automatic: bool = False

    @property
    def caption(self):
        return "Auto · " + self.name if self.automatic else self.name

    @property
    def description(self):
        return " · ".join(filter(None, (self.caption, self.detail)))

    @property
    def duration(self):
        if self.interval:
            length = self.interval[1] - self.interval[0]
            return f"≈ {length:.1f} s" if length >= 1 else f"≈ {length:.2f} s"
        return ""

    def save(self, config, name, detail=""):
        """Only explicit labels go into local settings. Never write into a project."""
        name, detail = name.strip(), detail.strip()
        if len(name) > 48 or len(detail) > 80 or (detail and not name):
            raise ValueError("Check the delivery label and detail.")
        if name:
            config.setValue(self.key, json.dumps([name, detail], ensure_ascii=False))
        else:
            config.remove(self.key)
        config.sync()
        if config.status() != QSettings.Status.NoError:
            raise OSError("Scorework could not save the label in your local settings.")


def describe(config, activity, rows, holds):
    """Keep the sound, its estimated length and the listener's label independent."""
    events = {}
    if not activity:
        return events
    used = set()
    for i, row in enumerate(rows):
        if not row.text or row.text.startswith("(") or row.start >= activity.duration:
            continue
        held = max(holds.get(row.start, ()), key=lambda h: h.duration, default=None)
        interval = None
        if held:
            interval = (held.start, held.end)
        elif len(row.text) <= 4096 and len(word_edits.TOKEN.findall(row.text)) == 1:
            until = rows[i + 1].start if i + 1 < len(rows) else activity.duration
            burst = activity.sound(row.start, min(until, activity.duration))
            if burst and .08 <= burst[1] - burst[0] < 1:
                interval = burst
        # A late cue can fall in the middle of a scream. Anchor to the actual
        # sound when possible. Otherwise the label describes the timed line.
        anchor = interval[0] if interval else row.start
        anchor_ms = round(anchor * 1000)
        # Two rapid consonants can land in the same 40 ms frame. A second
        # written occurrence must still be independently editable.
        if anchor_ms in used:
            anchor_ms = f"cue-{round(row.start * 1000)}"
        used.add(anchor_ms)
        key = f"vocalDelivery/{activity.identity}/{anchor_ms}"
        name = detail = ""
        raw = config.value(key) if config is not None else None
        if isinstance(raw, str) and len(raw) <= 1024:
            try:
                pair = json.loads(raw)
                if (isinstance(pair, list) and len(pair) == 2 and all(isinstance(s, str) for s in pair)
                        and 0 < len(pair[0]) <= 48 and len(pair[1]) <= 80):
                    name, detail = pair
            except (ValueError, RecursionError):
                pass
        detected = TECHNIQUES.get(activity.technique(interval), "")
        events[row.start] = Delivery(key, interval, name or detected, detail, detected,
                                     automatic=bool(detected and not name))
    return events


class DeliveryDialog(QDialog):
    """The label describes a performance. It never selects a synthesis preset."""

    def __init__(self, parent, config, event, row):
        super().__init__(parent)
        self.setWindowTitle("Vocal delivery")
        self.resize(454, 270)
        self.config, self.event_data = config, event
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(9)
        title = QLabel()
        title.setObjectName("head")
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setText(title.fontMetrics().elidedText(row.text, Qt.TextElideMode.ElideRight, 390))
        title.setToolTip(row.text)
        layout.addWidget(title)
        a = event.interval[0] if event.interval else row.start
        stamp = time_text(round(a * 1000))
        if event.interval:
            stamp += f" – {time_text(round(event.interval[1] * 1000))}   ·   {event.duration}"
        timing = QLabel(stamp)
        timing.setObjectName("time")
        layout.addWidget(timing)
        self.sound = QComboBox()
        self.sound.setEditable(True)
        self.sound.addItems([*TECHNIQUES.values(), "Growl", "Shout", "Scream",
                             "Spoken", "Sung", "Whisper", "Falsetto", "Belt"])
        self.sound.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.sound.setCurrentIndex(-1)
        self.sound.lineEdit().setMaxLength(48)
        self.sound.lineEdit().setPlaceholderText("Choose a sound or type your own")
        self.sound.setEditText(event.name)
        self.detail = QLineEdit(event.detail)
        self.detail.setMaxLength(80)
        self.detail.setPlaceholderText("For example, false cord or breakdown callout")
        for caption, field in (("Vocal delivery", self.sound), ("Technique or role (optional)", self.detail)):
            label = QLabel(caption)
            label.setBuddy(field)
            field.setAccessibleName(caption)
            layout.addWidget(label)
            layout.addWidget(field)
        self.hint = QLabel(
            (f"Auto detected {event.detected.lower()} from this vocal. " if event.detected else "")
            + "Labels are local notes. To change how an edit sounds, choose a blend in Timing and preview."
        )
        self.hint.setObjectName("sub")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        actions = QHBoxLayout()
        self.clear = QPushButton("Remove label")
        self.clear.setObjectName("quiet")
        if event.detected:
            self.clear.setText("Use auto label")
        self.clear.setVisible(bool(event.name) and not event.automatic)
        self.clear.setAutoDefault(False)
        self.clear.clicked.connect(lambda: self.save("", ""))
        actions.addWidget(self.clear)
        actions.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.apply = QPushButton("Save label")
        self.apply.setObjectName("primary")
        self.apply.setDefault(True)
        self.apply.setEnabled(bool(event.name))
        self.sound.currentTextChanged.connect(lambda text: self.apply.setEnabled(bool(text.strip())))
        self.apply.clicked.connect(lambda: self.save(self.sound.currentText(), self.detail.text()))
        actions.addWidget(self.apply)
        layout.addLayout(actions)
        self.sound.setFocus()

    def save(self, name, detail):
        try:
            self.event_data.save(self.config, name, detail)
        except (OSError, ValueError) as exc:
            self.hint.setText(str(exc))
            return
        self.accept()
