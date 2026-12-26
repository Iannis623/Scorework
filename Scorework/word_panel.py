"""Paused, synchronized mixer for one short lyric preview."""

import base64
from array import array
import io
import json
import math
from pathlib import Path
import platform_support as host
import setup_dialog
import studio_ui as ui
import sys
import wave

from PyQt6.QtCore import (QIODevice, QProcess, QProcessEnvironment, Qt, QRectF,
                          QSaveFile, QTemporaryDir, QTimer, pyqtSignal)
from PyQt6.QtGui import QColor, QPainter, QPen, QShortcut, QKeySequence
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QScrollArea,
    QLabel,
    QWidget,
    QButtonGroup,
    QComboBox,
    QCheckBox,
)
from word_wave import peaks, time_text
from playback import master
import word_edits
import word_levels
import word_adjust

RATE = 44100
VERSIONS = {
    "A": ("recording", "isolated"),
    "U": ("before", "before_voice"),
    "B": ("mix", "voice"),
}
LABELS = {
    "recording": "Original recording",
    "isolated": "Isolated singer",
    "before": "Before edit",
    "before_voice": "Before edit",
    "mix": "Edited mix",
    "voice": "Edited vocals",
}


def save_wave(parent, data, initial):
    """Keep the original file if the disk fills up or the dialog is cancelled."""
    path, _ = QFileDialog.getSaveFileName(
        parent, "Save word comparison", str(initial), "WAV audio (*.wav)"
    )
    if not path:
        return ""
    if Path(path).suffix.lower() != ".wav":
        return "Choose a WAV filename to save the comparison."
    file = QSaveFile(path)
    if (
        not file.open(QIODevice.OpenModeFlag.WriteOnly)
        or file.write(data) != len(data)
        or not file.commit()
    ):
        return "Could not save this clip. Check the destination folder."
    return "Saved the clip as " + Path(path).name


def excerpt(tracks, start, stop):
    """Write one pass through the selected region, using the player's gains."""
    result = io.BytesIO()
    left, right = round(RATE * start), round(RATE * stop)
    if not (1 <= len(tracks) <= 2 and 0 <= left < right <= RATE * 38):
        raise ValueError("Check the selected interval.")
    with wave.open(result, "wb") as target:
        target.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        for i, (clip, gain) in enumerate(tracks):
            with wave.open(io.BytesIO(clip), "rb") as src:
                if (
                    src.getparams()[:3] != (2, 2, RATE)
                    or right > src.getnframes()
                    or not 0 < gain <= 1
                ):
                    raise ValueError("Check the clip format and gain.")
                src.setpos(left)
                raw = src.readframes(right - left)
            if len(raw) != 4 * (right - left):
                raise ValueError("The clip ended too early.")
            if gain != 1:
                # Only needed for two solo takes with different peak headroom.
                samples = array("h", raw)
                if sys.byteorder != "little":
                    samples.byteswap()
                scaled = array("h", (round(s * gain) for s in samples))
                if sys.byteorder != "little":
                    scaled.byteswap()
                raw = scaled.tobytes()
            if i:
                target.writeframes(bytes(4 * round(0.27 * RATE)))
            target.writeframes(raw)
    return result.getvalue()


def listening_hint(hit, *, suggest=False):
    """Keep unknown checks distinct from a missed word."""
    if not isinstance(hit, dict):
        return ""
    names = (("mix", "mix"), ("vocal", "vocals"), ("alone", "word alone"))
    missed = [label for key, label in names if hit.get(key) is False]
    if missed:
        detail = "Review " + ", ".join(missed)
        if suggest:
            detail += ". Try another take or use Sing as."
        return detail
    heard = [label for key, label in names if hit.get(key) is True]
    return "Heard in " + ", ".join(heard) if heard else ""


class Timeline(ui.Waveform):
    seek = pyqtSignal(float)

    def __init__(self, duration, regions):
        super().__init__()
        self.duration = duration
        self.regions = regions
        self.focus = 0
        self.current = 0.0
        self.amplitudes = []
        self.setMinimumSize(420, 122)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Clip waveform and edited intervals")
        self.setToolTip("Click to jump, drag to scrub or use the arrow keys to seek.")
        self.setAccessibleDescription(self.toolTip())

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End):
            step = 0.05 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0.25
            target = {Qt.Key.Key_Home: 0, Qt.Key.Key_End: self.duration, Qt.Key.Key_Left: self.current-step,
                      Qt.Key.Key_Right: self.current+step}[key]
            self.seek.emit(max(0., min(self.duration, target)))
        else:
            super().keyPressEvent(event)

    def seek_at(self, x):
        self.seek.emit(
            max(0.0, min(self.duration, (x - 12) * self.duration / (self.width() - 24)))
        )

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.seek_at(e.position().x())

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.MouseButton.LeftButton:
            self.seek_at(e.position().x())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor("#8cebcf" if self.keyboard_focus else "#343948"),
                      2 if self.keyboard_focus else 1))
        p.setBrush(QColor("#1a1e29"))
        p.drawRoundedRect(box, 10, 10)
        width = self.width() - 24
        half = (self.height() - 24) // 2
        middle = self.height() // 2

        def x(t):
            return 12 + round(width * max(0.0, min(1.0, t / self.duration)))

        for i, (a, b) in enumerate(self.regions):
            p.fillRect(
                x(a),
                9,
                max(1, x(b) - x(a)),
                self.height() - 18,
                QColor("#40385d" if self.focus == i else "#312c45"),
            )
            if self.focus == i:
                p.fillRect(x(a), 6, max(1, x(b) - x(a)), 3, QColor("#b9a2ff"))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        n = len(self.amplitudes)
        if n:
            for k in range(0, width, 3):
                start = k * n // width
                stop = max(start + 1, (k + 3) * n // width)
                amp = max(2, round(half * max(self.amplitudes[start:stop])))
                p.setPen(
                    QPen(
                        QColor("#60e0c3" if k + 12 < x(self.current) else "#b9a2ff"), 2
                    )
                )
                p.drawLine(k + 12, middle - amp, k + 12, middle + amp)
        p.setPen(QPen(QColor("#fafaff"), 2))
        p.drawLine(x(self.current), 6, x(self.current), self.height() - 6)


def button(text, cb, main=False):
    control = QPushButton(text)
    control.setAutoDefault(False)
    control.setObjectName("primary" if main else "ghost")
    control.setCursor(Qt.CursorShape.PointingHandCursor)
    control.clicked.connect(lambda _: cb())
    return control


class ClipPlayer(QDialog):
    def __init__(
        self,
        parent,
        interpreter,
        worker,
        data,
        title,
        *,
        surround=True,
        takes=None,
        navigation=None,
        preferences=None,
        mix_balance=None,
        backend="auto",
    ):
        super().__init__(parent)
        self.session_folder = Path(getattr(parent, "session", Path.home()))
        self.setObjectName("clipPlayer")
        self.setWindowTitle("Scorework  ·  Compare clip")
        self.resize(728, 352)
        self.setStyleSheet("""
          QDialog#clipPlayer QPushButton:checked {background:#baa3ff;color:#211832;border-color:#baa3ff;}
          QLabel#clipTitle {font-size:19px;font-weight:600;}
          QLabel#clipTime {font:13px 'IBM Plex Mono';color:#c7cddd;}
        """)
        self.data = data
        self.interpreter = str(interpreter)
        self.backend = backend
        self.audit_worker = str(Path(worker).with_name("word_clip_audit.py"))
        self.checking = None
        self.takes = takes
        self.variants = takes.get("variants", {}) if takes else {}
        self.take_action = None
        self.versions = dict(VERSIONS)
        self.labels = dict(LABELS)
        self.audio = {
            f: data[f] for keys in VERSIONS.values() for f in keys if f in data
        }
        self.listen_gain = {}
        self.alternative = None
        if takes and takes.get("other"):
            n, self.alternative = takes["other"]
            self.versions["C"] = ("alt_mix", "alt_voice")
            for name, field in zip(self.versions["C"], VERSIONS["B"]):
                self.audio[name] = self.alternative[field]
                self.labels[name] = self.take_title("C")
        if takes:
            for field in VERSIONS["B"]:
                self.labels[field] = self.take_title("B")
        self.mix_balance = None
        self.balance_buttons = {}
        self.profiles = {}
        self.prepare_balances(mix_balance)
        self.names = list(self.audio)
        self.traces = {}
        with wave.open(io.BytesIO(data["mix"]), "rb") as wav:
            self.duration = wav.getnframes() / RATE
        self.offset = data.get("offset", 0) / RATE
        regions = [
            (a - self.offset, b - self.offset) for a, b in data.get("intervals", ())
        ]
        if not regions:
            regions = [(data["start"] / RATE, data["stop"] / RATE)]
        self.trims = [
            word_levels.match(
                self.audio.get(a),
                self.audio.get(b),
                regions,
                before_gain=self.listen_gain.get(b, 1.0),
            )
            for a, b in zip(VERSIONS["A"], VERSIONS["U"])
        ]
        self.focus = min(max(0, data.get("focus", 0)), len(regions) - 1)
        self.region = regions[self.focus]
        self.words = data.get("clip_words", [])
        self.first = 0
        choices = self.words if len(self.words) == len(regions) else []
        if navigation:
            at, items = navigation
            start = at - self.focus
            if 0 <= start <= len(items) - len(regions):
                self.first, choices = start, items
        self.ready = self.playing = self.closed = False
        master().changed.connect(self.change_volume)
        self.open_controls = False
        self.selected = "B"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(11)
        heading = QHBoxLayout()
        line = QLabel(title)
        line.setObjectName("clipTitle")
        line.setTextFormat(Qt.TextFormat.PlainText)
        line.setWordWrap(True)
        if len(choices) > 1:
            self.word = QComboBox()
            self.word.setAccessibleName("Selected lyric edit")
            self.word.setToolTip(
                "Use [ and ] to change edits. Outside this passage, only the new clip loads and playback pauses."
            )
            for i, cut in enumerate(choices):
                old, new = cut["old"], cut["new"]
                label = old if old == new else f"{old} → {new}"
                when = time_text(cut["start"]) + "   ·   " if "start" in cut else ""
                self.word.addItem(
                    f"{i + 1} of {len(choices)}   ·   "
                    + when
                    + (label if len(label) <= 45 else label[:43] + "…")
                )
            self.word.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            self.word.setMinimumContentsLength(20)
            self.word.setCurrentIndex(self.first + self.focus)
            self.word.currentIndexChanged.connect(self.select_cut)
            self.prev_cut = button("‹", lambda: self.step(-1))
            self.next_cut = button("›", lambda: self.step(1))
            heading.addWidget(self.prev_cut)
            heading.addWidget(self.word, 1)
            heading.addWidget(self.next_cut)
            for key, control, label in (
                ("[", self.prev_cut, "Previous edit"),
                ("]", self.next_cut, "Next edit"),
            ):
                control.setAccessibleName(label)
                control.setToolTip(f"{label} ({key})")
                control.setFixedWidth(40)
                QShortcut(QKeySequence(key), self, activated=control.click)
        else:
            heading.addWidget(line, 1)
        self.time = QLabel()
        self.time.setObjectName("clipTime")
        heading.addWidget(self.time)
        layout.addLayout(heading)
        self.timeline = Timeline(self.duration, regions)
        self.timeline.setMaximumHeight(205)
        self.timeline.focus = self.focus
        self.timeline.seek.connect(self.jump)
        layout.addWidget(self.timeline, 1)
        versions = QHBoxLayout()
        self.buttons = {}
        self.group = QButtonGroup(self)
        for key in self.versions:
            btn = button(key, lambda k=key: self.choose(k))
            btn.setCheckable(True)
            self.group.addButton(btn)
            self.buttons[key] = btn
            versions.addWidget(btn, 1)
        self.buttons["B"].setChecked(True)
        versions.addSpacing(8)
        self.vocals = button("Vocals only", lambda: self.choose(self.selected))
        self.vocals.setCheckable(True)
        versions.addWidget(self.vocals)
        layout.addLayout(versions)
        if self.profiles:
            self.mix_options = QWidget()
            self.mix_toggle = ui.Disclosure("Mix and voice settings", self.mix_options)
            row = QHBoxLayout(self.mix_options)
            row.setContentsMargins(0, 0, 0, 0)
            label = QLabel("Mix for this word")
            row.addWidget(label)
            self.balance_group = QButtonGroup(self)
            for mode, name in word_edits.BALANCES.items():
                control = button(name, lambda m=mode: self.change_balance(m))
                control.setCheckable(True)
                control.setChecked(self.mix_balance == mode)
                control.setAccessibleName(name + " mix for this word")
                control.setToolTip(
                    {
                        "raw": "Keep the edited voice as it was sung.",
                        "smooth": "Soften vocal overtones that stand out against the instruments.",
                        "music": "Tuck the voice further into the music. Listen for quieter syllables.",
                    }[mode]
                    + " Changes the Mix setting in Timing and preview. Apply timing to keep it."
                )
                self.balance_buttons[mode] = control
                self.balance_group.addButton(control)
                row.addWidget(control, 1)
            tuned = bool(self.data.get("check", {}).get("vocal_controls"))
            self.adjust = button("Fine-tune…" + (" •" if tuned else ""), self.tune)
            self.adjust.setToolTip(
                "T adjusts level, tone, consonants and stereo width for this word. "
                "M switches between automatic mixes."
            )
            row.addWidget(self.adjust)
            QShortcut(QKeySequence("T"), self, activated=self.adjust.click)
            QShortcut(QKeySequence("M"), self, activated=self.next_balance)
        actions = QHBoxLayout()
        self.play = ui.decorate(button("Play", self.toggle, True), "play", dark=True)
        self.play.setMinimumWidth(94)
        self.restart = ui.decorate(button("Restart", self.rewind), "again")
        self.loop = QComboBox()
        self.loop.setAccessibleName("Repeat region")
        self.loop.addItems(
            ["Play once", "Loop clip", "Loop selected word", "Loop word with context"]
        )
        self.loop.setCurrentIndex(0 if surround else 2)
        self.match = QCheckBox("Match levels")
        self.match.setAccessibleName(
            "Match recording and preview levels for listening only"
        )
        self.match.setChecked(True)
        self.match.clicked.connect(lambda: self.choose(self.selected))
        QShortcut(QKeySequence("L"), self, activated=self.match.click)
        if preferences:
            key, solo, mode, *extra = preferences
            if extra:
                self.match.setChecked(extra[0])
            self.selected = key if key in self.versions else "B"
            self.vocals.setChecked(solo)
            self.loop.setCurrentIndex(mode)
        self.loop.currentIndexChanged.connect(self.repeat)
        actions.addWidget(self.play)
        actions.addWidget(self.restart)
        self.save = button("Save clip…", self.save_menu)
        self.save.setToolTip(
            "Save the current mix or vocals, or a comparison. A word loop saves only that section, once."
        )
        actions.addStretch()
        actions.addWidget(self.match)
        actions.addWidget(self.loop)
        layout.addLayout(actions)
        layout.addWidget(ui.rule())
        if self.takes:
            row = QHBoxLayout()
            self.draft = QLabel(
                "Draft   ·   " + self.take_title("draft", detail=True)
                if self.variants
                else f"Draft uses take {self.takes['current']}"
            )
            self.draft.setTextFormat(Qt.TextFormat.PlainText)
            self.draft.setObjectName("sub")
            self.draft.setWordWrap(True)
            row.addWidget(self.draft, 1)
            if self.variants:
                self.try_record = button("Try recording…", self.recording_menu)
                self.try_record.setToolTip(
                    "Compare Auto or a saved recording with the current delivery. Your draft stays as it is."
                )
                row.addWidget(self.try_record)
            n = self.takes["next"]
            self.another = button(f"Try take {n}", self.try_next)
            self.another.setToolTip(
                "Hear a new delivery of this word. Your draft stays on the current take until you choose another."
            )
            row.addWidget(self.another)
            self.use = button("Use take", self.adopt)
            row.addWidget(self.use)
            layout.addLayout(row)
            self.resize(774, 477)
        if self.profiles:
            layout.addWidget(self.mix_toggle, 0, Qt.AlignmentFlag.AlignLeft)
            layout.addWidget(self.mix_options)
        if data.get("audit_request") and "isolated" in data:
            row = QHBoxLayout()
            self.audit = button("Check clip", self.check)
            self.audit.setToolTip(
                "Verify the final clip with a separate local speaker model and an English lyric reader."
            )
            row.addWidget(self.audit)
            self.audit_clock = ui.Elapsed("Clip check")
            row.addWidget(self.audit_clock)
            self.result = QLabel()
            self.result.setTextFormat(Qt.TextFormat.PlainText)
            self.result.setWordWrap(True)
            self.result.setObjectName("sub")
            self.result.setToolTip(
                "Voice on word compares the edit with the isolated singer using WeSpeaker. Context includes nearby vocals. "
                "Unchanged sounds can raise this score. Very short words are unreliable. "
                "EQ fit uses the WavLM model that guided the equalizer. None of these scores is a percentage. "
                "In harmonies, the pitch check shows shared voiced frames within a semitone across octaves and in the original octave. "
                "The isolated word must match exactly. In a line the reader looks for the changed words in order."
            )
            row.addWidget(self.result, 1)
            layout.addLayout(row)
            if not self.takes:
                self.resize(736, 418)
            self.show_check()
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setObjectName("sub")
        self.status.setWordWrap(True)
        footer = QHBoxLayout()
        footer.addWidget(self.status, 1)
        footer.addWidget(self.save)
        footer.addWidget(button("Done", self.reject))
        layout.addLayout(footer)
        for key, cb in (
            ("Space", self.toggle),
            ("R", self.rewind),
            ("V", self.vocals.click),
            *((k, b.click) for k, b in self.buttons.items()),
        ):
            QShortcut(QKeySequence(key), self, activated=cb)
        self.enable(False)
        self.status.setText("Preparing synchronized playback…")
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self.read)
        self.process.finished.connect(self.finished_worker)
        self.process.errorOccurred.connect(self.finished_worker)
        sizes = [len(self.audio[field]) for field in self.names]
        self.process.start(
            str(interpreter),
            [
                "-u",
                str(Path(worker).with_name("mixer.py")),
                "--clip",
                json.dumps(sizes),
            ],
        )
        for field in self.names:
            self.process.write(self.audio[field])

    def prepare_balances(self, requested):
        # Send all the aligned buffers once. Profile changes only move faders
        # on the existing playback clock, even when comparing two recordings.
        versions = {"B": self.data}
        if self.alternative:
            versions["C"] = self.alternative
        primary = self.data.get("check", {}).get("mix_balance")
        switch = primary in word_edits.BALANCES and all(
            item.get("check", {}).get("mix_balance") == primary
            and set(item.get("balances", {})) == set(word_edits.BALANCES) - {primary}
            for item in versions.values()
        )
        gain = {}
        for mode in word_edits.BALANCES if switch else (primary,):
            active = {}
            fields = {}
            for code, item in versions.items():
                group = self.versions[code]
                if mode != primary:
                    item = item["balances"][mode]
                    names = tuple(f"{mode}_{key}" for key in group)
                    for target, label, key in zip(names, group, VERSIONS["B"]):
                        self.audio[target] = item[key]
                        self.labels[target] = self.labels[label]
                    group = names
                active[code] = item
                fields[code] = group
                gain[group[1]] = (item.get("audit_request") or {}).get("solo_gain", 1.0)
            if switch:
                self.profiles[mode] = active["B"], active.get("C"), fields
        # Keep vocal-only volume comparable without changing any check inputs.
        gain["before_voice"] = gain["voice"]
        common = min(gain.values())
        self.listen_gain = {name: common / scale for name, scale in gain.items()}
        if switch:
            self.mix_balance = requested if requested in self.profiles else primary
            self.data, self.alternative, fields = self.profiles[self.mix_balance]
            self.versions.update(fields)

    def change_balance(self, mode):
        if not self.ready or mode not in self.profiles:
            return
        self.mix_balance = mode
        self.data, self.alternative, fields = self.profiles[mode]
        self.versions.update(fields)
        self.balance_buttons[mode].setChecked(True)
        self.choose("C" if self.selected == "C" else "B")

    def next_balance(self):
        modes = list(self.balance_buttons)
        if self.ready and modes:
            self.change_balance(modes[(modes.index(self.mix_balance) + 1) % len(modes)])

    def tune(self):
        if not self.ready or self.closed or self.checking is not None:
            return
        self.send(play=False)
        item = self.checked_data()
        if not item.get("audit_request"):
            return
        name = (
            item["audit_request"]["new"].strip(" ,.!?;…")
            or item["audit_request"]["new"]
        )
        label = f"{name}   ·   {word_edits.BALANCES[self.mix_balance]}"
        if self.takes:
            label += "   ·   " + self.take_title("C" if self.selected == "C" else "B")
        gains = [p[1] if self.match.isChecked() else 1.0 for p in self.trims]
        dialog = word_adjust.Adjust(
            self,
            self.interpreter,
            Path(self.audit_worker).with_name("mixer.py"),
            item,
            label,
            gains,
        )
        accepted = ui.present(dialog, "Voice settings")
        dialog.deleteLater()
        if accepted and dialog.values != dialog.start_values:
            option = self.variant(self.selected) if self.takes else (None, None)
            self.pick("adjust", (dict(dialog.values), *option))

    def active_take(self):
        return self.takes["other"][0] if self.selected == "C" else self.takes["here"]

    def variant(self, button):
        if button == "C":
            return self.takes["other"][0], self.takes.get("previous", "")
        if button == "draft":
            return self.takes["current"], self.takes.get("draft", "")
        return self.takes["here"], self.takes.get("recording", "")

    def take_title(self, button, *, detail=False):
        n, token = self.variant(button)
        if not self.variants:
            return f"Take {n}"
        if not token:
            return f"Auto · {n}"
        name = self.variants[token]
        mode = "Voice" if token.endswith("|voice") else f"Guide {n}"
        alternate_name = ""
        if not detail and self.takes.get("other"):
            alternate_name = self.variants.get(
                self.variant("C" if button == "B" else "B")[1], ""
            )
            if alternate_name == name:
                return mode
        if not detail and "·" in name:
            ending = name.rsplit("·", 1)[1].strip()
            if ending and not alternate_name.endswith(ending):
                name = ending
        limit = 22 if detail else 13
        if len(name) > limit:
            name = name[: limit - 7].rstrip() + "…" + name[-6:].lstrip()
        return name + " · " + mode if detail else name

    def recording_menu(self):
        n, active = self.variant(self.selected)
        menu = QMenu(self)
        menu.addSection("Preview on this word")
        for token, name in self.variants.items():
            if token:
                method = "Use voice" if token.endswith("|voice") else "Pronunciation"
                name = name + "   ·   " + method
            action = menu.addAction(name.replace("&", "&&"))
            action.setCheckable(True)
            action.setChecked(token == active)
            action.setEnabled(token != active)
            action.triggered.connect(
                lambda _checked, key=token: self.pick(
                    "recording", (n, key, (n, active))
                )
            )
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.try_record.mapToGlobal(self.try_record.rect().bottomLeft()))

    def try_next(self):
        if not self.variants:
            self.pick("try", self.takes["next"])
            return
        n, token = self.variant(self.selected)
        self.pick("recording", (n % self.takes["count"] + 1, token, (n, token)))

    def adopt(self):
        if self.variants:
            self.pick("assign", self.variant(self.selected))
        else:
            self.pick("use", self.active_take())

    def preferences(self):
        base = (self.selected, self.vocals.isChecked(), self.loop.currentIndex())
        return base if self.match.isChecked() else (*base, False)

    def step(self, direction):
        self.word.setCurrentIndex(
            (self.word.currentIndex() + direction) % self.word.count()
        )

    def select_cut(self, index):
        if self.closed or index < 0:
            return
        if self.first <= index < self.first + len(self.timeline.regions):
            self.select_word(index - self.first)
        else:
            self.pick("navigate", index)

    def save_menu(self):
        menu = QMenu(self)
        layer = int(self.vocals.isChecked())
        name = "Vocals" if layer else "Mix"
        start, stop = self.span()
        menu.addSection(f"{name}   ·   {stop - start:.2f} s per version")
        for sequence in (self.selected, "AB", "UB", "AC", "UC", "BC"):
            if any(
                k not in self.versions or self.versions[k][layer] not in self.audio
                for k in sequence
            ):
                continue
            label = " → ".join(
                f"{k}  {self.labels[self.versions[k][layer]]}" for k in sequence
            )
            if len(sequence) == 1:
                label += " only"
            entry = menu.addAction(label + "…")
            entry.triggered.connect(
                lambda _checked, seq=sequence: self.save_sequence(seq)
            )
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.save.mapToGlobal(self.save.rect().bottomLeft()))

    def save_sequence(self, sequence):
        self.send(play=False)
        layer = int(self.vocals.isChecked())
        fields = [self.versions[k][layer] for k in sequence]
        try:
            data = excerpt(
                [(self.audio[f], self.listen_gain.get(f, 1.0)) for f in fields],
                *self.span(),
            )
        except (ValueError, KeyError, wave.Error, EOFError):
            self.status.setText("Could not read the selected passage.")
            return
        root = self.session_folder
        name = "Vocals" if layer else "Mix"
        number = self.first + self.focus + 1
        suffix = ""
        if self.mix_balance and any(k in sequence for k in ("B", "C")):
            suffix = " - " + word_edits.BALANCES[self.mix_balance]
        initial = root / f"{name} {number:03d} - {' and '.join(sequence)}{suffix}.wav"
        message = save_wave(self, data, initial)
        if message:
            self.status.setText(message)

    def pick(self, command, number):
        self.take_action = (command, number)
        self.accept()

    def checked_data(self):
        return self.alternative if self.selected == "C" else self.data

    def enable(self, enabled):
        self.ready = enabled
        for w in [
            *self.buttons.values(),
            *self.balance_buttons.values(),
            *([self.adjust] if self.profiles else []),
            *([self.another, self.use] if self.takes else []),
            *([self.try_record] if self.variants else []),
            self.play,
            self.restart,
            self.loop,
            self.timeline,
            self.vocals,
            self.match,
        ]:
            w.setEnabled(enabled)

    def send(self, **msg):
        if self.ready and not self.closed:
            self.process.write((json.dumps(msg) + "\n").encode())

    def change_volume(self, level):
        self.send(volume=level)

    def choose(self, key):
        if not self.ready:
            return
        layer = int(self.vocals.isChecked())
        for code, btn in self.buttons.items():
            field = self.versions[code][layer]
            btn.setText(f"{code}   {self.labels[field]}")
            if self.variants and code in ("B", "C"):
                n, token = self.variant(code)
                btn.setToolTip(
                    self.variants.get(token, "Auto")
                    + "   ·   "
                    + (
                        "Use voice"
                        if token.endswith("|voice")
                        else ("Pronunciation   ·   " if token else "") + f"Take {n}"
                    )
                )
            btn.setEnabled(field in self.names)
        if not self.buttons[key].isEnabled():
            key = "B"
        self.selected = key
        self.buttons[key].setChecked(True)
        name = self.versions[key][layer]
        if self.takes:
            n = self.active_take()
            if self.variants:
                self.another.setVisible(not self.variant(key)[1].endswith("|voice"))
                self.another.setText(f"Try take {n % self.takes['count'] + 1}")
                self.use.setText(f"Use {key}" if key in ("B", "C") else "Use edit")
            else:
                self.use.setText(f"Use take {n}")
            self.use.setEnabled(
                key in ("B", "C") and self.variant(key) != self.variant("draft")
            )
        if self.checking is None and hasattr(self, "audit"):
            self.show_check()
        i = self.names.index(name)
        trim = self.trims[layer]
        self.match.setEnabled(trim != word_levels.UNITY)
        if trim == word_levels.UNITY:
            explanation = (
                "The sources are already close or there is too little matching audio."
            )
        else:
            who = "Recording" if trim[0] < 1 else "All generated versions"
            explanation = f"{who}   {20 * math.log10(min(trim)):.1f} dB"
        self.match.setToolTip(
            explanation + "\nL matches the surrounding passage for playback only. "
            "The mix, checks and saved WAV keep their own levels."
        )
        gain = self.listen_gain.get(name, 1.0)
        if self.match.isChecked():
            gain *= trim[int(key != "A")]
        self.send(
            # The mixer's first source is weighted by 1 - blend.
            blend=1.0 if i else 1.0 - gain,
            faders=[gain if j == i else 0 for j in range(1, len(self.names))],
        )
        if name not in self.traces:
            with wave.open(io.BytesIO(self.audio[name]), "rb") as wav:
                self.traces[name] = peaks(wav.readframes(wav.getnframes()))
        self.timeline.amplitudes = self.traces[name]
        self.timeline.update()

    def span(self):
        mode = self.loop.currentIndex()
        if mode < 2:
            return 0.0, self.duration
        pad = 0 if mode == 2 else 0.64
        return max(0.0, self.region[0] - pad), min(self.duration, self.region[1] + pad)

    def select_word(self, index):
        if not 0 <= index < len(self.timeline.regions):
            return
        self.focus = self.timeline.focus = index
        self.timeline.update()
        self.region = self.timeline.regions[index]
        if self.checking is None and hasattr(self, "audit"):
            self.show_check()
        if self.ready:
            self.repeat()
            self.jump(
                self.span()[0]
                if self.loop.currentIndex() >= 2
                else max(0.0, self.region[0] - 0.35)
            )

    def repeat(self, *args):
        start, stop = self.span()
        self.send(
            loop=start if self.loop.currentIndex() else None, loop_seconds=stop - start
        )

    def jump(self, position):
        start, stop = self.span()
        if not start <= position < stop and self.loop.currentIndex() >= 2:
            self.loop.setCurrentIndex(1)
        self.send(seek=position)

    def toggle(self):
        self.send(play=not self.playing)

    def rewind(self):
        self.send(seek=self.span()[0])

    def read(self):
        while self.process.canReadLine():
            try:
                msg = json.loads(bytes(self.process.readLine()))
            except ValueError:
                continue
            if self.closed:
                return
            if msg.get("error"):
                self.enable(False)
                self.status.setText(str(msg["error"])[:210])
                self.failed = True
            elif msg.get("ready"):
                self.enable(True)
                self.change_volume(master().level)
                self.choose(self.selected)
                self.repeat()
                if self.open_controls and self.profiles:
                    self.open_controls = False
                    QTimer.singleShot(0, self.tune)
                self.status.setText("Switch versions to compare the same moment. Space plays or pauses.")
                self.status.setToolTip(
                    "A for original, U for before the edit, B for the new version. "
                    + ("C for an alternate take. " if self.alternative else "")
                    + ("M switches mixes. T fine-tunes. " if self.profiles else "")
                    + "V toggles vocals. L matches levels."
                )
            elif "position" in msg:
                position = msg["position"]
                self.timeline.current = position
                self.timeline.update()
                self.time.setText(
                    f"{time_text(self.offset + position)}   ·   {self.duration:.2f} s"
                )
                self.playing = msg["playing"]
                if self.play.text() != ("Pause" if self.playing else "Play"):
                    self.play.setText("Pause" if self.playing else "Play")
                    ui.decorate(self.play, "pause" if self.playing else "play", dark=True)

    def finished_worker(self, *args):
        if self.closed:
            return
        self.read()
        self.enable(False)
        if not getattr(self, "failed", False):
            self.status.setText("Could not start clip playback. Try Compare clip.")

    def show_check(self):
        data = self.checked_data()
        self.audit.setEnabled(True)
        prefix = (
            self.take_title(self.selected, detail=True) + "   ·   "
            if self.takes
            else ""
        )
        check = self.words[self.focus]["check"] if self.words else data.get("check", {})
        if self.mix_balance:
            prefix += word_edits.BALANCES[self.mix_balance] + "   ·   "
        hit_main = check.get("line_check") or check.get("recognized")
        summary = data.get("audit")
        if summary:
            test = summary["items"][self.focus] if summary.get("items") else summary

            def value(k):
                return "—" if test.get(k) is None else f"{test[k]:.3f}"

            fields = [
                f"Voice on word {value('word')}",
                f"With context {value('context')}",
            ]
            fields.append(
                "Backing unchanged" if summary["band"] else "Check backing levels"
            )
            lines = ["   ·   ".join(fields)]
            hint = listening_hint(hit_main)
            extra = listening_hint(test.get("recognized"))
            if hint and hint != extra and not summary.get("qwen"):
                lines.append("During generation   ·   " + hint)
            if extra:
                notes = ["Whisper   ·   " + extra]
                if summary.get("line"):
                    group = summary["line"]
                    notes.append(
                        f"{group['mix_hits']}/{group['count']} edits heard in mix"
                    )
                lines.append("   ·   ".join(notes))
            if summary.get("qwen"):
                answer = summary["qwen"]
                other = answer["items"][self.focus] if answer.get("items") else answer
                clue = listening_hint(other.get("recognized"))
                if clue:
                    lines.append("Qwen3   ·   " + clue)
            if test.get("word") is None:
                lines.append(
                    "A dash means the voice check had too little audio or was unavailable."
                )
            self.result.setText(prefix + "\n".join(lines))
            can_read = bool(test.get("readings"))
            if test.get("extra_words"):
                self.result.setText(
                    self.result.text()
                    + "\nThe reader heard extra repetitions. Check Readings and listen."
                )
            self.audit.setText("Readings…" if can_read else "Checked")
            self.audit.setEnabled(can_read)
            if can_read:
                self.audit.setToolTip(
                    "Compare the words heard in the mix, vocals and word alone. Loop any passage to check it."
                )
            return
        fields = []
        if check.get("sample_info") and not self.variants:
            item = check["sample_info"]
            fields.append(
                ("Voice" if item["mode"] == "voice" else "Pronunciation")
                + " · "
                + item["name"][:26]
            )
        if check.get("letter_choice"):
            fields.append("Letter check helped choose this take")
        if check.get("voice_fit") is not None:
            fields.append(f"EQ fit {check['voice_fit']:.3f}")
        if check.get("balance_fit"):
            stats = check["balance_fit"]
            fields.append(f"Auto vocal {stats['change_db']:+.1f} dB")
            fields.append(f"{stats['attack_ms']} ms in / {stats['release_ms']} ms out")
            if stats.get("stereo"):
                fields.append("Stereo harmonies")
            if "center_mix" in stats:
                fields.append("Gentler EQ for this voice")
        elif self.mix_balance in ("smooth", "music"):
            fields.append("Kept the original edit to protect the mix")
        if check.get("delivery"):
            fields.append(
                f"Vocal timing difference {check['delivery']['timing_ms']:.0f} ms"
            )
        lines = [
            "   ·   ".join(fields)
            or "Compare the selected voice and verify that the backing is unchanged."
        ]
        if adjustment := word_edits.fine_summary(check):
            lines.append(adjustment)
        if check.get("melody_check"):
            m = check["melody_check"]
            prefix_pitch = (
                "Before mix   ·   "
                if check.get("balance_fit") or check.get("control_fit")
                else ""
            )
            text = (
                prefix_pitch + f"{m['within']}/{m['frames']} frames within a semitone"
            )
            if m.get("octaves"):
                text += " across octaves"
            if "register_within" in m:
                text += (
                    f"   ·   {m['register_within']}/{m['frames']} in the same octave"
                )
            lines.append(text)
        hint = listening_hint(hit_main, suggest=True)
        if hint:
            lines.append(hint)
        self.result.setText(prefix + "\n".join(lines))
        self.audit.setText("Check clip")
        self.audit.setToolTip(
            "Verify the final clip with a separate local speaker model and an English lyric reader."
        )

    @staticmethod
    def audit_payload(data):
        params = dict(data["audit_request"])
        for key in ("before", "before_voice", "mix", "voice", "isolated"):
            params[key] = base64.b64encode(data[key]).decode("ascii")
        return params

    def reading_loops(self, box, item):
        """Audition the exact clips sent to both readers on the existing mixer."""
        spans = item.get("listening_frames")
        if not spans or not self.ready:
            return lambda: None
        left, right, start, end = spans
        position = self.timeline.current
        selected = self.selected
        group = self.versions["C" if selected == "C" else "B"]
        active = None
        actions = QHBoxLayout()
        actions.addWidget(QLabel("Loop"))
        box.addLayout(actions)

        def stop():
            nonlocal active
            if active is not None:
                active.setChecked(False)
                ui.decorate(active, "play")
                active = None
                self.send(play=False, loop=None, seek=position)
                self.choose(selected)
                self.repeat()

        def toggle(control, name, first, last):
            nonlocal active
            if active is control:
                stop()
                return
            if active is not None:
                active.setChecked(False)
                ui.decorate(active, "play")
            active = control
            active.setChecked(True)
            ui.decorate(active, "pause")
            gain = self.listen_gain.get(name, 1.0)
            # Pause before routing to avoid crossfading a previous take into
            # the attack of a very short word. Leave master volume untouched.
            self.send(play=False, blend=1.0, faders=[
                gain if key == name else 0. for key in self.names[1:]
            ])
            self.send(seek=first / RATE, loop=first / RATE,
                      loop_seconds=(last - first) / RATE, play=True)

        def add(text, name, first, last):
            control = button(text, lambda: toggle(control, name, first, last))
            control.setCheckable(True)
            control.setAccessibleName("Loop " + text.lower() + " from the lyric check")
            control.setToolTip("Click again to stop. Closing the check returns to the preview.")
            actions.addWidget(ui.decorate(control, "play"))

        add("Edited mix", group[0], left, right)
        add("Edited vocals", group[1], left, right)
        add("Word alone", group[1], start, end)
        actions.addStretch()
        return stop

    def show_readings(self, data):
        summary = data["audit"]
        item = summary["items"][self.focus] if summary.get("items") else summary
        if not item.get("readings"):
            return
        if self.playing:
            self.send(play=False)
        report = QDialog(self)
        report.setWindowTitle("Scorework  ·  Clip readings")
        report.resize(672, 476)
        box = QVBoxLayout(report)
        box.setContentsMargins(19, 16, 19, 16)
        box.setSpacing(7)

        def line(text, small=False):
            label = QLabel()
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            if small:
                label.setObjectName("sub")
            label.setText(text)
            box.addWidget(label)
            return label

        target = (
            self.words[self.focus]["new"]
            if self.words
            else data["audit_request"]["new"]
        )
        prefix = (
            self.take_title(self.selected, detail=True) + "   ·   "
            if self.takes
            else ""
        )
        line(prefix + "Listening for “" + target + "”").setObjectName("clipTitle")
        stop_listening = self.reading_loops(box, item)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        grid = QGridLayout()
        grid.setContentsMargins(8, 8, 8, 8)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(7)
        body = QWidget()
        body.setLayout(grid)
        scroll.setWidget(body)
        box.addWidget(scroll, 1)

        def cell(row, column, text, role=""):
            field = QLabel()
            field.setWordWrap(True)
            field.setObjectName(role)
            field.setTextFormat(Qt.TextFormat.PlainText)
            field.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
                | Qt.TextInteractionFlag.TextSelectableByKeyboard
            )
            field.setText(text)
            grid.addWidget(field, row, column, Qt.AlignmentFlag.AlignTop)

        def column(index, name, result):
            grid.setColumnStretch(index, 1)
            cell(0, index, name, "head")
            for row, (key, text) in enumerate((
                ("mix", "Edited mix"), ("vocal", "Edited vocals"), ("alone", "Word alone")
            )):
                found = result["recognized"].get(key)
                extra = result.get("extra_words", {}).get(key, 0)
                suffix = f"   ·   {extra} extra" if extra else ""
                title = text + "   ·   " + ("Heard" if found else "Review") + suffix
                cell(row * 2 + 1, index, title, "sub")
                cell(row * 2 + 2, index, result["readings"].get(key) or "No words detected")
            grid.setRowStretch(7, 1)

        column(0, "Whisper  ·  CPU", item)
        line(
            "Each reader hears the audio without a lyric prompt. Compare the word alone with the mix. "
            "Echoes, screams and nearby words can confuse either reader.",
            True,
        )
        status = line("", True)
        status.hide()
        worker = None
        scratch = None

        def display_answer():
            answer = summary["qwen"]
            result = answer["items"][self.focus] if answer.get("items") else answer
            processor = {"cpu": "CPU", "vulkan": "GPU"}.get(answer.get("backend"))
            column(1, "Qwen3" + (f"  ·  {processor}" if processor else ""), result)
            compare.hide()
            status.hide()

        def stop():
            nonlocal worker, scratch
            task, worker = worker, None
            if task is not None:
                if task.state() != QProcess.ProcessState.NotRunning:
                    host.stop_group(task)
                    if not task.waitForFinished(1200):
                        host.stop_group(task, force=True)
                        task.waitForFinished(600)
                task.deleteLater()
            if scratch is not None:
                scratch.remove()
                scratch = None
            compare.setText("Compare with Qwen3")
            clock.end()

        def run():
            nonlocal worker, scratch
            if worker is not None:
                stop()
                status.hide()
                return
            stop_listening()
            packs = ["reader", "song"] if self.backend == "vulkan" else ["reader"]
            if not setup_dialog.require(report, "Compare clip readings", packs):
                return
            status.show()
            scratch = QTemporaryDir()
            if not scratch.isValid():
                status.setText("Could not create a temporary folder for this clip.")
                return
            params = dict(self.audit_payload(data), reader="qwen", backend=self.backend)
            status.setText("Listening to the same clip with the local Qwen3 reader…")
            compare.setText("Stop comparison")
            clock.begin()
            task = worker = QProcess(report)
            env = QProcessEnvironment.systemEnvironment()
            for key in ("TMPDIR", "TEMP", "TMP"):
                env.insert(key, scratch.path())
            task.setProcessEnvironment(env)

            def finish(*_):
                if task is not worker:
                    return
                try:
                    answer = json.loads(bytes(task.readAllStandardOutput()).splitlines()[-1])
                    if answer.get("error"):
                        status.setText(str(answer["error"])[:180])
                    else:
                        summary["qwen"] = answer
                        display_answer()
                except (ValueError, KeyError, TypeError, IndexError, AttributeError):
                    summary.pop("qwen", None)
                    status.setText("Qwen3 could not read this clip. Check the lyric reader in Models.")
                finally:
                    stop()

            task.finished.connect(finish)
            task.errorOccurred.connect(finish)
            host.start_group(task, self.interpreter, ["-B", "-u", self.audit_worker])
            task.write(json.dumps(params).encode())
            task.closeWriteChannel()

        actions = QHBoxLayout()
        compare = button("Compare with Qwen3", run)
        compare.setToolTip("Use an optional second local reader. This never changes the audio or scores.")
        actions.addWidget(compare)
        clock = ui.Elapsed("Second reading")
        actions.addWidget(clock)
        actions.addStretch()
        actions.addWidget(button("Close", report.accept))
        box.addLayout(actions)
        if summary.get("qwen"):
            display_answer()
        try:
            ui.present(report, "Lyric checks")
        finally:
            stop_listening()
            stop()
            report.deleteLater()
            if summary.get("qwen") and self.checked_data() is data:
                self.show_check()

    def cancel_check(self):
        worker, self.checking = self.checking, None
        if worker is not None:
            self.audit_clock.end()
            worker.kill()
            worker.waitForFinished(1200)
            worker.deleteLater()

    def check(self):
        if self.checking is not None:
            self.cancel_check()
            self.show_check()
            return
        data = self.checked_data()
        if data.get("audit"):
            self.show_readings(data)
            return
        packs = ["review"]
        request = data["audit_request"]
        if any(word_edits.check_english(p) for p in request.get("changes", [request])):
            packs.append("lyrics")
        if not setup_dialog.require(self, "Check the voice and lyrics", packs):
            return
        params = self.audit_payload(data)
        self.audit.setText("Stop check")
        self.audit_clock.begin()
        what = f"take {self.active_take()}" if self.takes else "the clip"
        self.result.setText(
            f"Checking {what} and its backing locally. You can keep listening."
        )
        worker = self.checking = QProcess(self)

        def finish(*args):
            if self.checking is not worker:
                return
            self.checking = None
            self.audit_clock.end()
            worker.deleteLater()
            self.audit.setText("Check clip")
            try:
                answer = json.loads(
                    bytes(worker.readAllStandardOutput()).splitlines()[-1]
                )
                if answer.get("error"):
                    self.result.setText(answer["error"][:160])
                    return
                data["audit"] = answer
                self.show_check()
            except (ValueError, TypeError, KeyError, IndexError):
                data.pop("audit", None)
                self.result.setText(
                    "The clip check could not finish. You can still compare by ear."
                )

        worker.finished.connect(finish)
        worker.errorOccurred.connect(finish)
        worker.start(self.interpreter, ["-u", self.audit_worker])
        worker.write(json.dumps(params).encode())
        worker.closeWriteChannel()

    def done(self, result):
        self.closed = True
        self.cancel_check()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.closeWriteChannel()
            if not self.process.waitForFinished(700):
                self.process.kill()
                self.process.waitForFinished(700)
        super().done(result)
