"""Listen to a word while adjusting only the changed singing."""

import base64
import json
from pathlib import Path
from PyQt6.QtCore import QProcess, QTimer, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
)
import word_edits
from playback import master

ROWS = {
    "level": (
        "Vocal level",
        "Move the singing forward or back. The band keeps its level.",
    ),
    "body": (
        "Body",
        "Raise the middle harmonics for fullness. Lower them for a lighter vowel.",
    ),
    "brightness": (
        "Brightness",
        "Brighten or darken the whole word, including its vowels.",
    ),
    "consonants": (
        "Consonants",
        "Lift short bursts and sounds like S, SH and T. Turn down to soften sharp edges.",
    ),
    "width": (
        "Stereo width",
        "100% keeps the current width. 0% centers the singing. A mono voice stays centered.",
    ),
}


class Adjust(QDialog):
    def __init__(self, parent, interpreter, mixer, clip, label, trims):
        super().__init__(parent)
        self.setWindowTitle("Scorework  ·  Fine-tune the voice")
        self.setObjectName("voiceAdjust")
        self.setMinimumWidth(530)
        self.resize(576, 412)
        self.loaded = self.playing = self.closed = False
        master().changed.connect(self.change_volume)
        self.values = word_edits.fine(clip.get("check", {}))
        self.start_values = dict(self.values)
        self.trim = trims
        request = clip["audit_request"]
        a, b = request["limits"][-2:]
        self.cue = max(0.0, a / 44100 - 0.88)
        self.duration = b / 44100 + 0.94 - self.cue
        neutral = clip.get("neutral")
        if neutral:
            audio = [
                base64.b64decode(neutral[f], validate=True) for f in ("mix", "voice")
            ]
            solo_gain = neutral["solo_gain"]
        else:
            audio = [clip["mix"], clip["voice"]]
            solo_gain = request["solo_gain"]
        options = dict(
            sizes=[len(x) for x in audio],
            limits=[a, b],
            gain=request["band_gain"] / solo_gain,
        )
        self.send_later = QTimer(self)
        self.send_later.setSingleShot(True)
        self.send_later.setInterval(22)
        self.send_later.timeout.connect(self.change)
        stack = QVBoxLayout(self)
        stack.setContentsMargins(21, 17, 21, 17)
        stack.setSpacing(13)
        heading = QLabel(label)
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setWordWrap(True)
        heading.setStyleSheet("font-size:18px;font-weight:600;")
        stack.addWidget(heading)
        note = QLabel(
            "Loop this word with the band. Changes affect only this word, across its takes."
        )
        note.setWordWrap(True)
        note.setObjectName("sub")
        stack.addWidget(note)
        controls = QGridLayout()
        controls.setHorizontalSpacing(14)
        controls.setVerticalSpacing(9)
        self.sliders = {}
        self.boxes = {}
        for i, (key, (name, hint)) in enumerate(ROWS.items()):
            lbl = QLabel(name)
            lbl.setToolTip(hint)
            low, high = word_edits.FINE_LIMITS[key]
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(low, high)
            slider.setPageStep(10)
            slider.setMinimumWidth(180)
            lbl.setBuddy(slider)
            spin = QDoubleSpinBox()
            spin.setDecimals(0 if key == "width" else 1)
            spin.setRange(*[self.display_value(key, v) for v in (low, high)])
            spin.setSuffix(" %" if key == "width" else " dB")
            spin.setSingleStep(5 if key == "width" else 0.5)
            spin.setMinimumWidth(105)
            spin.setKeyboardTracking(False)
            for w in slider, spin:
                w.setToolTip(hint)
                w.setAccessibleName(name)
            self.sliders[key] = slider
            self.boxes[key] = spin
            slider.valueChanged.connect(lambda value, k=key: self.set_value(k, value))
            spin.valueChanged.connect(
                lambda value, k=key: self.set_value(
                    k, round(value - 100 if k == "width" else value * 10)
                )
            )
            self.set_value(key, self.values.get(key, 0), silent=True)
            small = QPushButton("↺")
            small.setAutoDefault(False)
            small.setFixedWidth(37)
            small.setAccessibleName("Reset " + name.lower())
            small.setToolTip("Reset " + name.lower())
            small.clicked.connect(lambda _, k=key: self.set_value(k, 0))
            for col, w in enumerate((lbl, slider, spin, small)):
                controls.addWidget(w, i, col)
        stack.addLayout(controls)
        playback = QHBoxLayout()
        self.play = QPushButton("Play loop")
        self.play.setAutoDefault(False)
        self.play.setMinimumWidth(103)
        self.play.clicked.connect(self.toggle)
        playback.addWidget(self.play)
        self.solo = QCheckBox("Vocals only")
        self.solo.setToolTip("V switches between the mix and vocals.")
        self.bypass = QCheckBox("Bypass")
        self.bypass.setToolTip(
            "B switches off the sliders. The automatic mix stays in place."
        )
        for check in self.solo, self.bypass:
            check.toggled.connect(self.change)
            playback.addWidget(check)
        playback.addStretch()
        self.clock = QLabel()
        self.clock.setObjectName("sub")
        playback.addWidget(self.clock)
        stack.addLayout(playback)
        self.status = QLabel("Preparing local playback…")
        self.status.setObjectName("sub")
        self.status.setWordWrap(True)
        stack.addWidget(self.status)
        stack.addStretch()
        bottom = QHBoxLayout()
        self.reset = QPushButton("Reset all")
        self.reset.setAutoDefault(False)
        self.reset.clicked.connect(self.reset_values)
        bottom.addWidget(self.reset)
        bottom.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        cancel.setAutoDefault(False)
        bottom.addWidget(cancel)
        self.apply = QPushButton("Use settings")
        self.apply.setObjectName("primary")
        self.apply.setAutoDefault(False)
        self.apply.clicked.connect(self.accept)
        self.apply.setToolTip(
            "Keep these controls with this word. Choose Apply timing before rendering."
        )
        bottom.addWidget(self.apply)
        stack.addLayout(bottom)
        for key, cb in (
            ("Space", self.toggle),
            ("B", self.bypass.click),
            ("V", self.solo.click),
        ):
            QShortcut(QKeySequence(key), self, activated=cb)
        self.play.setEnabled(False)
        self.apply.setEnabled(False)
        self.worker = QProcess(self)
        self.worker.readyReadStandardOutput.connect(self.read)
        self.worker.finished.connect(self.failed)
        self.worker.errorOccurred.connect(self.failed)
        self.worker.start(
            str(interpreter),
            ["-u", str(Path(mixer)), "--voice-controls", json.dumps(options)],
        )
        for buf in audio:
            self.worker.write(buf)

    @staticmethod
    def display_value(key, value):
        return 100 + value if key == "width" else value / 10

    def set_value(self, key, value, silent=False):
        if value:
            self.values[key] = int(value)
        else:
            self.values.pop(key, None)
        for box, v in (
            (self.sliders[key], value),
            (self.boxes[key], self.display_value(key, value)),
        ):
            state = box.blockSignals(True)
            box.setValue(v)
            box.blockSignals(state)
        if not silent:
            self.send_later.start()

    def reset_values(self):
        for key in ROWS:
            self.set_value(key, 0, silent=True)
        self.bypass.setChecked(False)
        self.change()

    def send(self, **msg):
        if self.loaded and not self.closed:
            self.worker.write((json.dumps(msg) + "\n").encode())

    def change_volume(self, level):
        self.send(volume=level)

    def change(self, *_):
        self.send_later.stop()
        self.send(
            controls=self.values,
            bypass=self.bypass.isChecked(),
            solo=self.solo.isChecked(),
            trim=self.trim[int(self.solo.isChecked())],
        )

    def toggle(self):
        if self.loaded:
            self.change()
            self.playing = not self.playing
            self.send(play=self.playing)

    def read(self):
        while self.worker.canReadLine():
            try:
                msg = json.loads(bytes(self.worker.readLine()))
            except ValueError:
                continue
            if self.closed:
                continue
            if msg.get("error"):
                self.failed()
            elif msg.get("ready"):
                self.loaded = True
                self.change_volume(master().level)
                self.play.setEnabled(True)
                self.apply.setEnabled(True)
                self.change()
                self.send(
                    seek=self.cue, loop=self.cue, loop_seconds=self.duration, play=False
                )
            elif "amount" in msg:
                amount = msg["amount"]
                if self.bypass.isChecked():
                    info = (
                        "Bypassed for listening. Use settings keeps the slider values."
                    )
                elif amount < 0.995:
                    info = f"Peak protection reduced the change to {amount:.0%}. Try a lower vocal level."
                else:
                    info = "Space plays or pauses. B compares with the automatic mix. V switches to vocals."
                self.status.setText(info)
            elif "position" in msg:
                self.playing = msg["playing"]
                self.play.setText("Pause" if self.playing else "Play loop")
                self.clock.setText(
                    f"{max(0.0, msg['position'] - self.cue):.2f} / {self.duration:.2f} s"
                )

    def failed(self, *_):
        if self.closed:
            return
        self.loaded = False
        self.play.setEnabled(False)
        self.apply.setEnabled(False)
        self.status.setText(
            "Could not open this voice. Close the controls and try a fresh clip."
        )

    def done(self, result):
        self.closed = True
        self.send_later.stop()
        if self.worker.state() != QProcess.ProcessState.NotRunning:
            self.worker.closeWriteChannel()
            if not self.worker.waitForFinished(700):
                self.worker.kill()
                self.worker.waitForFinished(700)
        super().done(result)
