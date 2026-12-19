"""Offline lyric review dialogs in Scorework's isolated Qt process."""

import base64
import io
import json
import wave
from pathlib import Path
import setup_dialog
import studio_ui as ui
import platform_support as host
from PyQt6.QtCore import QProcess, QProcessEnvironment, QTemporaryDir, Qt, QEvent, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFrame,
    QDoubleSpinBox,
    QSpinBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QCheckBox,
    QComboBox,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
import word_edits
import word_fit
import word_listen
import word_samples
import word_library
from word_wave import CutWave
from word_panel import ClipPlayer, listening_hint, save_wave

COMPARISONS = {
    "player": ("Open clip player…", None, "mix"),
    "compare": ("Generated mix → edited mix", "before", "mix"),
    "recording": ("Original recording → edited mix", "recording", "mix"),
    "voices": ("Generated vocals → edited vocals", "before_voice", "voice"),
    "isolated": ("Isolated singer → edited vocals", "isolated", "voice"),
    "finished": ("Edited mix only", None, "mix"),
    "finished_voice": ("Edited vocals only", None, "voice"),
}


def note(text):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName("sub")
    item.setWordWrap(True)
    return item


def button(text, action, style="small"):
    item = QPushButton(text)
    item.setAutoDefault(False)
    item.setCursor(Qt.CursorShape.PointingHandCursor)
    item.setObjectName(style)
    item.clicked.connect(lambda _: action())
    return item


def table(headings):
    grid = QTableWidget(0, len(headings))
    grid.setHorizontalHeaderLabels(headings)
    grid.verticalHeader().hide()
    grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    grid.setStyleSheet(
        "QHeaderView::section{background:#252936;color:#c0c6d6;padding:6px;border:0;} QTableWidget{background:#191c25;gridline-color:#303543;border:1px solid #343846;} QLineEdit{padding:5px;}"
    )
    return grid


class Phrasing(QDialog):
    """Adjust the performance without moving a cut onto another syllable."""

    def __init__(self, parent, cuts, index, frames):
        super().__init__(parent)
        self.setWindowTitle("Scorework  ·  Vocal phrasing")
        self.setMinimumWidth(460)
        self.setMaximumWidth(590)
        self.resize(500, 290)
        self.cut = cuts[index]
        self.neighbors = (
            cuts[index - 1] if index else None,
            cuts[index + 1] if index + 1 < len(cuts) else None,
        )
        self.frames = frames
        self.length = round((self.cut["end"] - self.cut["start"]) * 1000)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(12)
        word = self.cut["new"].strip(".,!?")
        header = note(f"{word}   ·   {self.length} ms in the recording")
        header.setObjectName("head")
        box.addWidget(header)
        box.addWidget(
            note(
                "Move the sung word or hold it longer. The band stays fixed. Up to 580 ms of nearby singing on each side can shift to make room."
            )
        )
        line = QHBoxLayout()
        self.shift = QSpinBox()
        self.hold = QSpinBox()
        for field, title, cap, hint in [
            (
                self.shift,
                "Start",
                250,
                "Negative moves the word earlier. Positive moves it later.",
            ),
            (
                self.hold,
                "Length",
                400,
                "Negative makes the word shorter. Positive makes it longer.",
            ),
        ]:
            field.setRange(-cap, cap)
            field.setSingleStep(5)
            field.setSuffix(" ms")
            field.setAccessibleName("Change in sung " + title.lower())
            field.setToolTip(hint)
            line.addWidget(note(title))
            line.addWidget(field, 1)
        box.addLayout(line)
        box.addWidget(
            note("Negative values move the start earlier or shorten the word.")
        )
        self.info = note("")
        box.addWidget(self.info)
        row = QHBoxLayout()
        row.addWidget(button("Give word room", self.make_room))
        row.addWidget(button("Reset", lambda: self.set_values(0, 0)))
        row.addStretch()
        row.addWidget(button("Cancel", self.reject))
        self.save = button("Apply", self.accept, "primary")
        self.save.setDefault(True)
        row.addWidget(self.save)
        box.addLayout(row)
        self.shift.valueChanged.connect(self.update_notice)
        self.hold.valueChanged.connect(self.update_notice)
        self.set_values(*word_edits.rhythm(self.cut))

    def set_values(self, shift, hold):
        self.shift.setValue(shift)
        self.hold.setValue(hold)
        self.update_notice()

    def make_room(self):
        delta = min(160, round(self.length * 0.50))
        self.set_values(-round(delta / 3), delta)

    def update_notice(self, *args):
        self.values = [self.shift.value(), self.hold.value()]
        self.save.setEnabled(False)
        if not any(self.values):
            if self.cut.get("pitch_only") and not self.cut.get("pitch_steps"):
                self.info.setText(
                    "This note only changes timing. Enter a shift or undo the move on the sheet."
                )
                return
            self.info.setText("Original timing. The surrounding words stay in place.")
        else:
            try:
                c = dict(self.cut, rhythm_ms=self.values)
                _, _, a, b, u, v = word_edits.phrasing_plan(
                    [c], self.frames, self.neighbors
                )[0]
            except ValueError as exc:
                self.info.setText(str(exc))
                return

            def ms(n):
                return round(1000 * n / word_edits.VOICE_RATE)

            actual = [ms(u - a), ms(v - u - (b - a))]
            msg = f"Sung length   {ms(v - u)} ms     ·     Start   {actual[0]:+d} ms"
            if self.values != actual:
                msg += "   ·   Limited by available room"
            self.info.setText(msg)
        self.save.setEnabled(True)


class CutReview(QDialog):
    def __init__(
        self,
        parent,
        player,
        session,
        patches,
        worker,
        interpreter,
        selected=0,
        *,
        match_tone=True,
        check_words=True,
    ):
        super().__init__(parent)
        self.setWindowTitle("Timing and preview")
        self.resize(936, 652)
        self.player = player
        self.player.pause()
        self.clip = None
        self.rehearsal = None
        self.short_cache = {}
        self.match_tone = match_tone
        self.check_words = check_words
        self.last_clip = None
        self.pending_preview = None
        self.clip_preferences = None
        self.open_controls = False
        self.fit_history = []
        self.fit_clock = QTimer(self)
        self.fit_clock.setSingleShot(True)
        self.fit_clock.setInterval(125)
        self.fit_clock.timeout.connect(self.check_fit)
        self.session = str(session)
        self.recording = str(player.track.itemData(0) or "")
        self.base = None
        self.interpreter = str(interpreter)
        self.try_worker = str(Path(worker).with_name("word_try.py"))
        self.active = None
        self.patches = [dict(p) for p in patches]
        self.recordings = {v["id"]: v for v in word_samples.library(session)}
        self.value_boxes = []
        self.first_row = selected
        self.fields = []
        self.selected = None
        self.choices = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(15, 12, 15, 12)
        outer.setSpacing(9)
        content = QFrame()
        content.setObjectName("clear")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 3, 0)
        layout.setSpacing(9)
        self.setProperty("scrollableBody", True)
        outer.addWidget(ui.scroll(content), 1)
        layout.addWidget(note("Select a change. Drag the handles to trim it or enter the times. "
                              "Use Sing as for an alternate spelling."))
        sources = QHBoxLayout()
        sources.addWidget(note("Listen to"))
        self.tracks = QComboBox()
        self.tracks.setAccessibleName("Listen to word boundaries on")
        isolated = str(Path(session) / "vocals.flac")
        self.isolated = isolated
        if Path(isolated).is_file():
            self.tracks.addItem("Isolated singer", isolated)
        for i in range(player.track.count()):
            path = player.track.itemData(i)
            if not path or path == isolated or not Path(path).is_file():
                continue
            if (
                i == 0
                or word_edits.EDIT.fullmatch(Path(path).stem)
                or Path(path).name == "Generated performance.flac"
            ):
                self.tracks.addItem(player.track.itemText(i), path)
        sources.addWidget(self.tracks, 1)
        self.context = QCheckBox("Include nearby words")
        self.context.setChecked(True)
        sources.addWidget(self.context)
        self.nearby = QCheckBox("Compare nearby edits")
        self.nearby.setToolTip(
            "Compare clip can include up to six edits within eight seconds of the same line or passage. "
            "The quick previews in Other previews always play one edit."
        )
        self.nearby.hide()
        sources.addWidget(self.nearby)
        sources.addWidget(button("Stop", self.stop))
        layout.addLayout(sources)
        self.grid = table(
            ["From", "To", "Start (s)", "End (s)", "Sing as", "Listen", "Recording"]
        )
        self.grid.horizontalHeader().setSectionResizeMode(
            5, QHeaderView.ResizeMode.Fixed
        )
        self.grid.setColumnWidth(5, 70)
        self.grid.horizontalHeader().setSectionResizeMode(
            6, QHeaderView.ResizeMode.Interactive
        )
        self.grid.setColumnWidth(6, 147)
        self.grid.setColumnHidden(6, not self.recordings and not any(p.get("sample") for p in self.patches))
        self.grid.setMinimumHeight(99)
        self.grid.setAccessibleName("Changed word boundaries")
        layout.addWidget(self.grid, 1)
        room = QHBoxLayout()
        self.fit_label = note("Checking how the words fit…")
        self.fit_label.setAccessibleName("Word timing and stress")
        self.fit_label.setMinimumHeight(2 * self.fontMetrics().height() + 2)
        room.addWidget(self.fit_label, 1)
        self.issue_button = button("Next issue", self.next_issue)
        self.fit_button = button("Fit word", self.fit_word)
        self.fit_all = button("Fit tight words", lambda: self.fit_word(True))
        self.undo_fit = button("Undo fit", self.undo_fitting)
        for control in self.fit_button, self.fit_all:
            control.setToolTip(
                "Give crowded syllables room using up to 580 ms of nearby vocals on either side. "
                "Keep source cuts, sheet timing, manual phrasing and the instruments in place."
            )
        self.issue_button.setToolTip(
            "Jump to the next tight fit or pronunciation warning, then other changes in rhythm."
        )
        for control in self.issue_button, self.fit_button, self.fit_all, self.undo_fit:
            control.hide()
            room.addWidget(control)
        layout.addLayout(room)
        self.wave = CutWave(self)
        self.wave.moved.connect(self.drag_edges)
        self.wave.audition.connect(self.preview_selection)
        self.tracks.currentIndexChanged.connect(self.track_changed)
        layout.addWidget(self.wave)
        self.tuning = QFrame()
        self.tuning.setObjectName("panel")
        advanced = QVBoxLayout(self.tuning)
        advanced.setContentsMargins(12, 9, 12, 9)
        self.tune = ui.Disclosure("Voice and mix settings", self.tuning)
        timing = QHBoxLayout()
        timing.addWidget(self.tune)
        timing.addStretch()
        layout.addLayout(timing)
        layout.addWidget(self.tuning)
        reference = QHBoxLayout()
        self.ref_text = note("Singer reference")
        self.chooser = QComboBox()
        self.chooser.setAccessibleName("Singer reference for the selected word")
        self.chooser.setToolTip(
            "Pick a line by this singer in the isolated vocal. The new words keep the melody of the cut."
        )
        self.chooser.setMinimumWidth(140)
        self.chooser.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.chooser.setMaxVisibleItems(12)
        self.chooser.addItem("Automatic", "auto")
        self.chooser.addItem("Clear lead", "lead")
        self.chooser.addItem("Similar pitch and tone", "closest")
        self.chooser.setEnabled(False)
        self.chooser.currentIndexChanged.connect(self.choose_reference)
        self.sources = {}
        self.audition = button("Hear reference", self.listen_reference)
        self.audition.setEnabled(False)
        reference.addWidget(self.ref_text)
        reference.addWidget(self.chooser, 1)
        reference.addWidget(self.audition)
        advanced.addLayout(reference)
        trial = QHBoxLayout()
        self.guide = QComboBox()
        self.guide.setAccessibleName("Singing guide for the selected word")
        for key, title in word_edits.GUIDES.items():
            self.guide.addItem(title, key)
        self.guide.setToolTip(
            "Auto guide chooses from the local singers. Line guide sings the phrase "
            "and keeps only your cut. Word guide sings just the change. "
            "Context guide keeps neighboring generated vocals in place while the singer "
            "fills the gap. Listen for leftover sounds at the edges. "
            "Pitch guide gives the word singer the isolated voice's pitch curve. "
            "Ensemble guide uses the generated vocal tracks to retain more of a chorus. "
            "Octave guide sings the lower part separately when the pitch tracker switches voices. "
            "Note guide uses the note singer. The instruments stay in place."
        )
        self.guide.currentIndexChanged.connect(self.choose_guide)
        self.take = QComboBox()
        self.take.setAccessibleName("Performance of the selected word")
        for i in range(1, len(word_edits.TAKES) + 1):
            self.take.addItem(f"Take {i}", i)
        self.take.setToolTip(
            "Try a different delivery of this word. Your choice is saved with this cut."
        )
        self.take.currentIndexChanged.connect(self.choose_take)
        self.blend = QComboBox()
        self.blend.setAccessibleName("Vocal blend for the selected word")
        for key, title in word_edits.VOICINGS.items():
            self.blend.addItem(title, key)
        self.blend.setToolTip(
            "Auto blend adapts to the original. Pick a sound to keep that blend "
            "for this word. Instrument levels stay the same."
        )
        self.blend.currentIndexChanged.connect(self.choose_blend)
        self.compare = ui.decorate(button("Compare clip", lambda: self.try_word("player"), "ghost"), "play")
        self.compare.setToolTip(
            "Re-sing just this cut with the tone and word checks selected in Edit vocals. "
            "Hear the generated mix before and after at the same volume. Enable nearby edits to hear them together."
        )
        self.more_clips = QPushButton("Other previews")
        self.more_clips.setAutoDefault(False)
        self.more_clips.setObjectName("ghost")
        self.more_clips.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_clips.setMenu(self.comparison_menu())
        self.more_clips.setToolTip(
            "Play a quick preview, compare with the recording or hear only the edited vocals."
        )
        self.save_clip = button("Save clip…", self.write_clip)
        self.save_clip.setToolTip(
            "Save the last finished clip exactly as heard, at normal speed."
        )
        self.save_clip.setEnabled(False)
        self.save_clip.hide()
        sound = QHBoxLayout()
        for caption, widget in (("Guide", self.guide), ("Delivery", self.take), ("Blend", self.blend)):
            sound.addWidget(note(caption))
            sound.addWidget(widget, 1)
        advanced.addLayout(sound)
        trial.addWidget(self.compare)
        trial.addWidget(self.more_clips)
        trial.addWidget(self.save_clip)
        trial.addStretch()
        for control in (
            self.guide,
            self.take,
            self.blend,
            self.try_mix,
            self.try_solo,
            self.compare,
            self.more_clips,
        ):
            control.setEnabled(False)
        self.grid.currentCellChanged.connect(self.change_row)
        self.msg = note("Checking repeated phrases in the vocal track…")
        row = QHBoxLayout()
        self.reset = button("Reset timing", self.reset_cut)
        self.reset.setEnabled(False)
        self.reset.setToolTip(
            "Return to the times for this row when the review opened."
        )
        timing.addWidget(self.reset)
        self.phrase_button = button("Phrasing…", self.phrasing)
        self.phrase_button.setEnabled(False)
        self.phrase_button.setToolTip(
            "Change when this word is sung, keeping the band in place."
        )
        timing.addWidget(self.phrase_button)
        row.addWidget(note("Language"))
        self.diction = QComboBox()
        self.diction.setAccessibleName("Pronunciation language for the selected word")
        for code, name in word_edits.DICTION.items():
            self.diction.addItem(name, code)
        self.diction.setEnabled(False)
        self.diction.setToolTip(
            "Pronounce the selected replacement or Sing as spelling in this language. "
            "The singers approximate sounds with English phonemes. Other languages "
            "use local eSpeak NG. The automatic English word check skips those cuts."
        )
        self.diction.currentIndexChanged.connect(self.choose_diction)
        for box in (self.chooser, self.take, self.guide, self.blend, self.diction):
            box.currentIndexChanged.connect(self.clear_comparison)
        self.context.toggled.connect(self.clear_comparison)
        self.nearby.toggled.connect(self.stop)
        self.nearby.toggled.connect(self.clear_comparison)
        row.addWidget(self.diction)
        row.addWidget(note("Mix"))
        self.balance = QComboBox()
        self.balance.setAccessibleName("Mix balance for this word")
        for key, label in word_edits.BALANCES.items():
            self.balance.addItem(label, key)
        self.balance.setEnabled(False)
        self.balance.setToolTip(
            "Smooth softens prominent vocal overtones to fit the band. "
            "More band takes the voice further back. As sung keeps the original edit. "
            "All three leave the instruments unchanged. Open the clip player and press T "
            "to fine-tune the level, body, brightness and stereo width of one word."
        )
        self.balance.currentIndexChanged.connect(self.choose_balance)
        row.addWidget(self.balance)
        self.balance_all = button("Apply mix to all", self.apply_balance)
        self.balance_all.setAccessibleName(
            "Apply this mix balance to all changed words"
        )
        self.balance_all.setToolTip(
            "Use this mix balance for all changed words in this review. "
            "Pitch-only edits stay as they are."
        )
        self.balance_all.setEnabled(False)
        row.addWidget(self.balance_all)
        self.voice_button = button("Fine-tune voice", self.controls_menu)
        self.voice_button.setAccessibleName(
            "Fine-tune or copy the voice settings for this word"
        )
        self.voice_button.setToolTip(
            "Listen while adjusting vocal level, body, brightness and width. Copy or reset those settings here."
        )
        self.voice_button.setEnabled(False)
        row.addWidget(self.voice_button)
        advanced.addLayout(row)
        self.phrase_status = note("")
        timing.insertWidget(1, self.phrase_status, 1)
        outer.addWidget(ui.rule())
        self.msg.setAccessibleName("Timing and preview status")
        outer.addWidget(self.msg)
        trial.addWidget(button("Cancel", self.reject))
        self.doneBtn = button("Apply timing", self.finish, "primary")
        self.doneBtn.setEnabled(False)
        trial.addWidget(self.doneBtn)
        outer.addLayout(trial)
        self.proc = QProcess(self)
        self.proc.finished.connect(self.ready)
        self.proc.errorOccurred.connect(self.error)
        # Standard input avoids command-line limits on longer transcripts.
        self.proc.start(str(interpreter), ["-u", str(worker)])
        self.proc.write(
            json.dumps(
                dict(session=str(session), patches=patches, references=True)
            ).encode()
        )
        self.proc.closeWriteChannel()

    def error(self, *args):
        if not self.fields:
            self.fill(
                self.patches,
                "Audio refinement unavailable. Check the original cue times by ear.",
            )

    def ready(self, *args):
        if self.fields:
            return
        try:
            result = json.loads(bytes(self.proc.readAllStandardOutput()))
            rows = result["rows"]
            self.base = result.get("base")
            if len(rows) != len(self.patches):
                raise ValueError
            for idx, start, seconds, words in result["references"]:
                self.sources[idx] = (max(0.0, start), seconds)
                self.chooser.addItem(
                    f"{int(start) // 60}:{int(start) % 60:02d}   {words[:63]}", idx
                )
        except (ValueError, TypeError, KeyError):
            self.error()
            return
        n = sum(p.get("timing") == "repeated phrase" for p in rows)
        prior = sum(p.get("timing") == "last review" for p in rows)
        onsets = sum(p.get("timing") == "vocal boundary" for p in rows)
        details = [f"{len(rows)} change{'s' if len(rows) != 1 else ''}"]
        if n:
            details.append(f"{n} timed from repeated phrases")
        if onsets:
            details.append(f"{onsets} timed from the vocal track")
        if prior:
            details.append(f"{prior} from an earlier review")
        self.fill(rows, "  ·  ".join(details) + ". Compare clip to hear the edit before applying it.")

    def fill(self, items, status):
        self.patches = [dict(p) for p in items]
        self.choices = [p.get("reference", "auto") for p in items]
        self.takes = [word_edits.take_number(p) for p in items]
        self.guides = [
            word_edits.guide(p) if not self.guide.isHidden() else "auto" for p in items
        ]
        self.blends = [word_edits.voicing(p) for p in items]
        self.balances = [word_edits.balance(p) for p in items]
        self.undo_controls = None
        self.languages = [word_edits.diction(p) for p in items]
        self.rhythms = [word_edits.rhythm(p) for p in items]
        self.grid.setRowCount(len(items))
        self.msg.setText(status)

        def spin(v):
            t = QDoubleSpinBox()
            t.setDecimals(3)
            t.setRange(
                0.0,
                self.player.length if self.player.length > 0 else max(v + 120.0, 1.0),
            )
            t.setSingleStep(0.01)
            t.setValue(v)
            t.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
            return t

        for i, p in enumerate(items):
            self.grid.setRowHeight(i, 43)
            for column, key in enumerate(("old", "new")):
                value = p[key]
                cell = QTableWidgetItem(value)
                if key == "new":
                    self.word_cell(cell, p)
                else:
                    cell.setToolTip(value)
                self.grid.setItem(i, column, cell)
            start = spin(p["start"])
            end = spin(p["end"])
            start.setAccessibleName(f"Start in seconds, word {i + 1}")
            end.setAccessibleName(f"End in seconds, word {i + 1}")
            alias = QLineEdit(p.get("pronounce", ""))
            alias.setAccessibleName(f"Sing as, word {i + 1}")
            alias.setPlaceholderText("Optional")
            alias.setMaxLength(120)
            if p.get("pitch_only"):
                alias.setPlaceholderText(
                    "Same words" if any(word_edits.rhythm(p)) else "Pitch only"
                )
                alias.setEnabled(False)
                alias.setToolTip("Keep the original word and change its performance.")
            listen = button("Play", lambda i=i: self.play(i))
            listen.setEnabled(self.tracks.count() > 0)
            listen.setAccessibleName(f"Listen to cut {i + 1}")
            for col, w in enumerate((start, end, alias, listen), 2):
                self.grid.setCellWidget(i, col, w)
            self.fields.append((start, end, alias))
            box = QComboBox()
            box.setAccessibleName(f"Recording for cut {i + 1}")
            box.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            box.setMinimumContentsLength(8)
            box.setMaxVisibleItems(12)
            box.addItem("Auto", None)
            for uid, entry in self.recordings.items():
                for mode in (
                    entry["mode"],
                    "voice" if entry["mode"] == "guide" else "guide",
                ):
                    box.addItem(
                        entry["name"] + "  ·  " + word_samples.MODES[mode],
                        uid + "|" + mode,
                    )
                    box.setItemData(
                        box.count() - 1,
                        word_library.description(entry),
                        Qt.ItemDataRole.ToolTipRole,
                    )
            link = word_samples.assignment(p)
            if link:
                box.setPlaceholderText("Missing recording")
                box.setCurrentIndex(box.findData(link["id"] + "|" + link["mode"]))
            box.setEnabled(not p.get("pitch_only"))
            box.setToolTip(
                "Add recordings in Edit vocals → Pronunciation. Auto sings the change without a recording."
            )
            if link and link["mode"] == "voice":
                alias.setEnabled(False)
            self.value_boxes.append(box)
            self.grid.setCellWidget(i, 6, box)
            box.currentIndexChanged.connect(lambda _, j=i: self.choose_recording(j))
            box.installEventFilter(self)
            start.valueChanged.connect(self.show_edges)
            end.valueChanged.connect(self.show_edges)
            alias.textChanged.connect(self.show_edges)
            for field in (start, end, alias):
                field.installEventFilter(self)
        if items:
            row = min(max(0, self.first_row), len(items) - 1)
            self.grid.setCurrentCell(row, 0)
            self.change_row(row)
            self.grid.scrollToItem(self.grid.item(row, 0))
        self.doneBtn.setEnabled(True)
        self.check_fit()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.FocusIn:
            if obj in self.value_boxes:
                self.grid.setCurrentCell(self.value_boxes.index(obj), 6)
            for i, fields in enumerate(self.fields):
                if obj in fields:
                    self.grid.setCurrentCell(i, fields.index(obj) + 2)
                    break
        return super().eventFilter(obj, event)

    def change_row(self, i, *args):
        if not 0 <= i < len(self.fields):
            return
        refresh = self.selected != i
        self.selected = i
        if refresh:
            self.stop()
            self.clear_comparison()
            self.track_changed()
        self.ref_text.setText("Singer reference")
        self.phrase_button.setEnabled(True)
        self.phrase_status.setText(word_edits.rhythm_label(self.rhythms[i]))
        direct = (self.patches[i].get("sample") or {}).get("mode") == "voice"
        self.chooser.setEnabled(not self.patches[i].get("pitch_only") and not direct)
        idx = self.chooser.findData(self.choices[i])
        self.chooser.setCurrentIndex(max(0, idx))
        self.choose_reference()
        self.guide.setEnabled(self.chooser.isEnabled())
        self.guide.setCurrentIndex(self.guide.findData(self.guides[i]))
        self.take.setEnabled(self.chooser.isEnabled())
        self.take.setCurrentIndex(self.take.findData(self.takes[i]))
        self.blend.setEnabled(self.chooser.isEnabled())
        self.blend.setCurrentIndex(self.blend.findData(self.blends[i]))
        self.balance.setEnabled(not self.patches[i].get("pitch_only"))
        self.balance.setCurrentIndex(self.balance.findData(self.balances[i]))
        self.balance_all.setVisible(len(self.patches) > 1)
        self.balance_all.setEnabled(self.balance.isEnabled() and len(self.patches) > 1)
        self.voice_button.setEnabled(self.balance.isEnabled())
        self.diction.setEnabled(self.chooser.isEnabled())
        self.diction.setCurrentIndex(self.diction.findData(self.languages[i]))
        for control in self.try_mix, self.try_solo, self.compare, self.more_clips:
            control.setEnabled(True)
        self.fit_clock.start()

    @staticmethod
    def word_cell(cell, p):
        pitch = word_edits.pitch_label({"pitch_steps": p.get("pitch_steps", [])})
        value = p["new"] + ("   " + pitch if pitch else "")
        cell.setText(
            value
            + ("   ↔" if any(word_edits.rhythm(p)) else "")
            + ("   •" if word_edits.fine(p) else "")
        )
        cell.setToolTip((p["new"] + "   " + word_edits.pitch_label(p)).rstrip())

    def recording_length(self):
        return round(
            word_edits.VOICE_RATE
            * (
                self.player.length
                if self.player.length > 0
                else self.fields[-1][1].maximum()
            )
        )

    def check_fit(self):
        """Check the current cuts without replacing the audio playback status."""
        self.fit_clock.stop()
        self.issues = []
        i = self.selected
        if i is None or not self.fields:
            return
        self.fit_button.hide()
        self.fit_all.hide()
        self.issue_button.hide()
        self.undo_fit.setVisible(bool(self.fit_history))
        colors = ["#80e3ce", "#c3b4ff", "#ffcb83"]
        try:
            cuts = self.read_cuts(validate_phrasing=False, quiet=True)
            if not cuts:
                raise ValueError(self.fit_error)
            left, right = word_edits.clip_window(cuts, i)
            self.nearby.setVisible(right - left > 1)
            self.nearby.setText(f"Compare nearby edits {left + 1}–{right}")
            reports = word_fit.read(cuts, self.recording_length())
        except (ValueError, KeyError, TypeError) as err:
            self.fit_label.setText(str(err))
            self.fit_label.setToolTip(str(err))
            self.fit_label.setStyleSheet("color: " + colors[2])
            return
        for j, r in enumerate(reports):
            item = self.grid.item(j, 1)
            item.setForeground(
                QColor(colors[r["level"]])
                if r["level"]
                else self.palette().text().color()
            )
            item.setToolTip(
                cuts[j]["new"]
                + "   "
                + word_edits.pitch_label(cuts[j])
                + "\n"
                + word_fit.short(r)
                + "\n"
                + r["reason"]
                + (
                    "\n" + word_edits.fine_summary(cuts[j])
                    if word_edits.fine(cuts[j])
                    else ""
                )
            )
        r = reports[i]
        self.fit_label.setStyleSheet("color: " + colors[r["level"]])
        self.fit_label.setText(word_fit.short(r) + "\n" + r["reason"])
        self.fit_label.setToolTip(r["reason"])
        self.issues = [j for j in range(len(cuts)) if reports[j]["level"] == 2]
        if not self.issues or self.issues == [i]:
            self.issues = [j for j in range(len(cuts)) if reports[j]["level"]]
        self.issue_button.setVisible(bool(set(self.issues) - {i}))
        possible = {
            j
            for j, r in enumerate(reports)
            if r["extra_ms"] >= 10
            and not any(self.rhythms[j])
            and not cuts[j].get("sheet_rhythm")
        }
        self.fit_button.setVisible(i in possible)
        self.fit_all.setVisible(len(possible) > 1)

    def next_issue(self):
        self.check_fit()
        if self.issues:
            j = next((j for j in self.issues if j > self.selected), self.issues[0])
            self.grid.setCurrentCell(j, 1)
            self.grid.scrollToItem(self.grid.item(j, 1))
            self.check_fit()

    def refresh_rhythm(self, indices):
        self.clear_comparison()
        for j in indices:
            self.word_cell(
                self.grid.item(j, 1), dict(self.patches[j], rhythm_ms=self.rhythms[j])
            )
        self.phrase_status.setText(word_edits.rhythm_label(self.rhythms[self.selected]))
        self.check_fit()

    def fit_word(self, all_rows=False):
        self.stop()
        cuts = self.read_cuts()
        if not cuts or self.selected is None:
            return
        try:
            proposed, changed = word_fit.fit(
                cuts, self.recording_length(), None if all_rows else [self.selected]
            )
        except ValueError as exc:
            self.msg.setText(str(exc))
            return
        if not changed:
            self.msg.setText(
                "There is no safe room here. Try a shorter spelling in Sing as or re-sing the line."
            )
            return
        self.fit_history.append({j: self.rhythms[j] for j in changed})
        for j in changed:
            self.rhythms[j] = word_edits.rhythm(proposed[j])
        self.refresh_rhythm(changed)
        self.msg.setText(
            f"Adjusted {len(changed)} "
            + ("word" if len(changed) == 1 else "words")
            + ". Compare clip to hear the timing. The band stays in place."
        )

    def undo_fitting(self):
        self.stop()
        if self.fit_history:
            old = self.fit_history.pop()
            for j, values in old.items():
                self.rhythms[j] = values
            self.refresh_rhythm(old)
            self.msg.setText("Restored the earlier phrasing.")

    def phrasing(self):
        self.stop()
        i = self.selected
        if i is None:
            return
        cuts = self.read_cuts(validate_phrasing=False)
        if not cuts:
            return
        dialog = Phrasing(self, cuts, i, self.recording_length())
        accepted = ui.present(dialog, "Phrasing") == QDialog.DialogCode.Accepted
        self.activateWindow()
        self.grid.setFocus()
        dialog.deleteLater()
        if not accepted:
            return
        self.rhythms[i] = dialog.values
        self.clear_comparison()
        for before in self.fit_history:
            before.pop(i, None)
        self.fit_history = [before for before in self.fit_history if before]
        self.check_fit()
        item = self.grid.item(i, 1)
        self.word_cell(item, dict(cuts[i], rhythm_ms=dialog.values))
        self.phrase_status.setText(word_edits.rhythm_label(dialog.values))
        self.msg.setText(
            "Choose Compare clip to hear the new timing. Play checks the original audio."
        )

    def track_changed(self, *args):
        if self.selected is None:
            return
        a, b, _ = self.fields[self.selected]
        self.wave.bind(
            self.tracks.currentData(), a.value(), b.value(), self.player.length
        )
        self.show_edges()

    def show_edges(self, *args):
        i = self.selected
        if i is None or i >= len(self.fields):
            return
        if self.rehearsal is not None:
            self.stop()
        self.clear_comparison()
        self.fit_clock.start()
        p = self.patches[i]
        a, b, alias = self.fields[i]
        low = self.fields[i - 1][1].value() if i else 0.0
        high = (
            self.fields[i + 1][0].value() if i + 1 < len(self.fields) else b.maximum()
        )
        minimum = word_edits.minimum_ms(alias.text().strip() or p["new"]) / 1000.0
        self.wave.set_cut(a.value(), b.value(), low, high, minimum)
        self.reset.setEnabled(
            abs(a.value() - p["start"]) > 0.000501
            or abs(b.value() - p["end"]) > 0.000501
        )

    def drag_edges(self, left, right):
        if self.selected is None:
            return
        a, b, _ = self.fields[self.selected]
        if (a.value(), b.value()) != (left, right):
            self.stop()
            a.setValue(left)
            b.setValue(right)

    def reset_cut(self):
        if self.selected is not None:
            p = self.patches[self.selected]
            self.drag_edges(p["start"], p["end"])
            self.track_changed()

    def preview_selection(self):
        if self.clip is not None or self.rehearsal is not None:
            self.stop()
        elif self.selected is not None:
            self.play(self.selected)

    def choose_reference(self, *args):
        selected = self.chooser.currentData()
        self.audition.setEnabled(
            self.chooser.isEnabled()
            and type(selected) is int
            and selected in self.sources
        )
        if self.selected is not None:
            if self.choices[self.selected] != selected:
                self.stop()
            self.choices[self.selected] = selected

    def choose_take(self, *args):
        if self.selected is not None and self.take.currentData():
            if self.takes[self.selected] != self.take.currentData():
                self.stop()
            self.takes[self.selected] = self.take.currentData()

    def choose_recording(self, i):
        box = self.value_boxes[i]
        if box.currentIndex() < 0 or self.patches[i].get("pitch_only"):
            return
        self.stop()
        self.clear_comparison()
        p = self.patches[i]
        if box.currentData():
            uid, mode = box.currentData().split("|")
            entry = self.recordings[uid]
            p["sample"] = word_samples.recording(entry, mode)
            box.setToolTip(
                box.currentText() + "  ·  " + word_library.description(entry)
            )
            self.msg.setText(
                word_library.describe_fit(p, entry, mode)
                or (
                    "Uses the recording’s voice fitted to this line."
                    if mode == "voice"
                    else "Follows the take’s rhythm and emphasis. Sing as overrides saved English sounds."
                )
            )
        else:
            p.pop("sample", None)
            box.setToolTip("Auto sings the change without a recording.")
            self.msg.setText(
                "Auto selected. Unchanged words without other edits keep their generated vocals."
            )
        self.fields[i][2].setEnabled((p.get("sample") or {}).get("mode") != "voice")
        self.grid.setCurrentCell(i, 6)
        self.change_row(i)

    def choose_guide(self, *args):
        if self.selected is not None and self.guide.currentData():
            if self.guides[self.selected] != self.guide.currentData():
                if self.guide.currentData() not in ("auto", "notes") and not setup_dialog.require(
                        self, "Use a phrase singing guide", ["guide"]):
                    self.guide.blockSignals(True)
                    self.guide.setCurrentIndex(self.guide.findData(self.guides[self.selected]))
                    self.guide.blockSignals(False)
                    return
                self.stop()
            self.guides[self.selected] = self.guide.currentData()

    def choose_blend(self, *args):
        if self.selected is not None and self.blend.currentData():
            if self.blends[self.selected] != self.blend.currentData():
                self.stop()
            self.blends[self.selected] = self.blend.currentData()

    def choose_balance(self, *args):
        i, mode = self.selected, self.balance.currentData()
        if i is not None and mode and mode != self.balances[i]:
            self.stop()
            self.clear_comparison()
            self.balances[i] = mode

    def update_controls(self, indices, values, *, undo=False):
        self.stop()
        self.clear_comparison()
        saved = {}
        for i in indices:
            p = self.patches[i]
            use = values[i] if undo else values
            if p.get("pitch_only") or word_edits.fine(p) == use:
                continue
            saved[i] = word_edits.fine(p)
            p["vocal_controls"] = dict(use)
            self.word_cell(self.grid.item(i, 1), dict(p, rhythm_ms=self.rhythms[i]))
        if saved:
            self.undo_controls = None if undo else saved
        self.msg.setText(
            f"Voice settings changed on {len(saved)} edits. Compare a clip or choose Apply timing to keep them."
        )
        self.fit_clock.start()

    def controls_menu(self):
        i = self.selected
        if i is None or self.patches[i].get("pitch_only"):
            return
        menu = QMenu(self)
        p = self.patches[i]
        active = word_edits.fine(p)
        menu.addSection("Voice settings   ·   " + ("Adjusted" if active else "Auto"))
        tune = menu.addAction("Fine-tune this word…")
        tune.triggered.connect(lambda: self.try_word("player", open_controls=True))
        if self.fields[i][1].value() - self.fields[i][0].value() > 8:
            tune.setText("Fine-tune a cut up to eight seconds")
            tune.setEnabled(False)
        rows = [j for j, q in enumerate(self.patches) if not q.get("pitch_only")]
        same = [
            j
            for j in rows
            if word_edits.clean(self.patches[j]["new"]) == word_edits.clean(p["new"])
        ]
        if active and len(rows) > 1:
            menu.addSeparator()
            if len(same) > 1:
                copy = menu.addAction(f"Copy sliders to matching words ({len(same)})")
                copy.triggered.connect(lambda: self.update_controls(same, active))
            if len(same) != len(rows):
                copy = menu.addAction(f"Copy sliders to all vocal edits ({len(rows)})")
                copy.triggered.connect(lambda: self.update_controls(rows, active))
        touched = [j for j in rows if word_edits.fine(self.patches[j])]
        if touched or self.undo_controls:
            menu.addSeparator()
        if active:
            menu.addAction("Reset this word to Auto").triggered.connect(
                lambda: self.update_controls([i], {})
            )
        if len(touched) > int(bool(active)):
            menu.addAction(
                f"Reset all adjusted words ({len(touched)})"
            ).triggered.connect(lambda: self.update_controls(touched, {}))
        if self.undo_controls:
            last = self.undo_controls
            menu.addAction("Undo last slider change").triggered.connect(
                lambda: self.update_controls(last, last, undo=True)
            )
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.voice_button.mapToGlobal(self.voice_button.rect().bottomLeft()))

    def apply_balance(self):
        mode = self.balance.currentData()
        self.stop()
        self.clear_comparison()
        count = 0
        for i, patch in enumerate(self.patches):
            if not patch.get("pitch_only"):
                self.balances[i] = mode
                count += 1
        self.msg.setText(
            f"{word_edits.BALANCES[mode]} applied to {count} vocal edits. "
            "Choose Apply timing to keep the change."
        )

    def choose_diction(self, *args):
        if self.selected is not None and self.diction.currentData():
            if self.languages[self.selected] != self.diction.currentData():
                self.stop()
            self.languages[self.selected] = self.diction.currentData()
            self.fit_clock.start()

    def clear_comparison(self, *args):
        if self.last_clip is not None:
            self.msg.setText(
                "The selection or settings changed. Compare clip again to hear this version."
            )
        self.last_clip = None
        self.save_clip.setEnabled(False)
        self.save_clip.hide()

    def write_clip(self):
        """Only write a WAV when requested. A failed save leaves the old file intact."""
        if self.last_clip is None:
            return
        data, i = self.last_clip
        initial = Path(self.session) / f"Word comparison {i + 1:03d}.wav"
        message = save_wave(self, data, initial)
        if message:
            self.msg.setText(message)

    def comparison_menu(self):
        menu = QMenu(self.more_clips)
        menu.addSection("Quick preview without voice checks")
        self.try_mix = menu.addAction("Edited word with music")
        self.try_mix.triggered.connect(lambda: self.try_word("mix"))
        self.try_solo = menu.addAction("Edited word without music")
        self.try_solo.triggered.connect(lambda: self.try_word("voice"))
        menu.addSection("Before and after")
        for channel, (name, _, _) in COMPARISONS.items():
            if channel == "player":
                continue
            if channel == "finished":
                menu.addSection("Finished preview")
            action = menu.addAction(name)
            if channel == "recording":
                action.setEnabled(Path(self.recording).is_file())
            action.triggered.connect(lambda _, key=channel: self.try_word(key))
        return menu

    @staticmethod
    def recording_key(cut):
        link = word_samples.assignment(cut)
        return link["id"] + "|" + link["mode"] if link else ""

    def audition_cut(self, i, cut, number, recording):
        """Build a throwaway variant. Never change the review fields to hear it."""
        p = dict(cut, take=number)
        p.pop("sample", None)
        if recording:
            uid, mode = recording.split("|")
            if self.recording_key(self.patches[i]) == recording:
                # Retain exact placement of previously swapped song words.
                p["sample"] = self.patches[i]["sample"]
            else:
                p["sample"] = word_samples.recording(self.recordings[uid], mode)
        p["pronounce"] = (
            "" if recording.endswith("|voice") else self.fields[i][2].text().strip()
        )
        return p

    def try_word(
        self,
        channel,
        *,
        audition_take=None,
        audition_recording=None,
        against=None,
        preferences=None,
        open_controls=False,
        single=False,
    ):
        """Preview only this word. Keep recent comparisons in this dialog."""
        self.clip_preferences = preferences
        self.open_controls = open_controls
        self.clip_against = against
        i = self.selected
        if i is None:
            return
        cuts = self.read_cuts()
        if not cuts:
            return

        # Returning an otherwise unedited word to Auto removes that cut
        # from the saved plan. Don't re-sing it just for a comparison.
        def cleared(cut):
            return (
                not cut.get("sample")
                and not cut.get("pitch_only")
                and not cut.get("pitch_steps")
                and not cut.get("sheet_rhythm")
                and word_edits.clean(cut.get("old", "")) == word_edits.clean(cut["new"])
            )

        if cleared(cuts[i]):
            self.stop()
            self.msg.setText(
                "Auto keeps this word unchanged. Choose the generated performance and Play to hear it."
            )
            return
        nearby = self.nearby.isChecked() and not open_controls and not single
        if nearby and channel in COMPARISONS:
            left, right = word_edits.clip_window(cuts, i)
            if any(cleared(p) for p in cuts[left:right]):
                self.msg.setText(
                    "A nearby word returned to Auto. Apply timing to remove it or turn off Compare nearby edits."
                )
                return
        if audition_take is not None or audition_recording is not None:
            n = audition_take if audition_take is not None else cuts[i]["take"]
            if channel != "player" or not 1 <= n <= len(word_edits.TAKES):
                return
            if audition_recording is None:
                audition_recording = self.recording_key(cuts[i])
            if (
                audition_recording
                and self.value_boxes[i].findData(audition_recording) < 0
            ):
                self.msg.setText("That recording is no longer available.")
                return
            cuts[i] = self.audition_cut(i, cuts[i], n, audition_recording)
            alias = cuts[i]["pronounce"]
            if alias and not word_edits.TOKEN.search(alias):
                self.msg.setText(
                    "Check the pronunciation in Sing as before trying this voice."
                )
                return
        request = dict(
            session=self.session,
            base=self.base,
            cut=cuts[i],
            neighbors=[
                cuts[i - 1] if i else None,
                cuts[i + 1] if i + 1 < len(cuts) else None,
            ],
            until=cuts[i + 1]["start"] if i + 1 < len(cuts) else None,
        )
        if channel in COMPARISONS:
            request.update(
                final=True,
                references=True,
                recording=self.recording,
                match_tone=self.match_tone,
                check_words=self.check_words,
                related=cuts,
                index=i,
                nearby=nearby,
            )
            # One request prepares all three balances for a single performance.
            # Keep unrelated words intact so grouped auditions use their choices.
            if (
                not cuts[i].get("pitch_only")
                and cuts[i]["end"] - cuts[i]["start"] <= 8.0
                and (not nearby or right - left == 1)
            ):
                request["balances"] = True
                request["related"] = list(cuts)
                request["related"][i] = request["cut"] = dict(
                    cuts[i], mix_balance="smooth"
                )
        key = json.dumps(request, sort_keys=True)
        if (
            self.rehearsal is not None
            and self.pending_preview
            and self.pending_preview[0] == key
        ):
            self.pending_preview = key, channel
            name = (
                COMPARISONS[channel][0] if channel in COMPARISONS else "Quick preview"
            )
            self.msg.setText(f"Preparing {name.lower()}…   Stop cancels it.")
            return
        self.stop()
        if key in self.short_cache:
            self.short_cache[key] = self.short_cache.pop(key)
            self.hear_take(i, channel, self.short_cache[key])
            return
        packs = ["studio"]
        if request.get("match_tone"):
            packs.append("tone")
        if request.get("check_words"):
            packs.append("turbo")
        passage = cuts[left:right] if request.get("nearby") else [cuts[i]]
        if any(word_edits.guide(c) not in ("auto", "notes") for c in passage):
            packs.append("guide")
        if not setup_dialog.require(self, "Preview vocal changes", packs):
            return
        self.rehearsal = job = QProcess(self)
        self.pending_preview = key, channel
        self.msg.setText(
            f"Preparing a local preview of cut {i + 1}…   Stop cancels it."
        )
        final_row = None

        def progress():
            nonlocal final_row
            if self.rehearsal is not job:
                return
            while job.canReadLine():
                line = bytes(job.readLine())
                if not line.startswith(b"@"):
                    continue
                try:
                    part = json.loads(line[1:])
                    if "mix" in part or part.get("error"):
                        final_row = part
                    elif part.get("label"):
                        self.msg.setText(
                            str(part["label"]).split("  ·  ", 1)[0][:85]
                            + "…   Stop cancels it."
                        )
                except (ValueError, TypeError):
                    pass

        def finish(*_):
            if self.rehearsal is not job:
                return
            progress()
            output_channel = self.pending_preview[1]
            self.pending_preview = None
            self.rehearsal = None
            job.deleteLater()
            try:
                item = final_row or {}
                if item.get("error"):
                    self.msg.setText(str(item["error"])[:200])
                    return
                data = {
                    track: base64.b64decode(item[track], validate=True)
                    for track in ("mix", "voice")
                }
                data.update(
                    start=item["start"], stop=item["stop"], guide=item.get("guide")
                )
                if channel in COMPARISONS:
                    for field in ("before", "recording", "before_voice", "isolated"):
                        if field in item:
                            data[field] = base64.b64decode(item[field], validate=True)
                    data["check"] = item.get("check", {})
                    data["count"] = item.get("count", 1)
                    data["focus"] = item.get("focus", 0)
                    data["offset"] = item.get("offset", 0)
                    data["intervals"] = item.get("intervals", [])
                    data["clip_words"] = item.get("clip_words", [])
                    data["audit_request"] = item.get("audit_request")
                    if "neutral" in item:
                        data["neutral"] = item["neutral"]
                    profiles = {}
                    for mode, variant in item.get("balances", {}).items():
                        alt = dict(
                            data,
                            neutral=variant.get("neutral"),
                            check=variant["check"],
                            audit_request=dict(
                                data["audit_request"], solo_gain=variant["solo_gain"]
                            ),
                        )
                        for field in ("mix", "voice", "before_voice"):
                            alt[field] = base64.b64decode(variant[field], validate=True)
                        profiles[mode] = alt
                    if profiles:
                        data["balances"] = profiles
            except (KeyError, ValueError, TypeError):
                self.msg.setText(
                    "The preview could not finish. Check the local singer and the cut length."
                )
                return
            if len(self.short_cache) >= 4:
                self.short_cache.pop(next(iter(self.short_cache)))
            self.short_cache[key] = data
            self.hear_take(i, output_channel, data)

        job.readyReadStandardOutput.connect(progress)
        job.finished.connect(finish)
        job.errorOccurred.connect(finish)
        job.start(self.interpreter, ["-u", self.try_worker])
        job.write(key.encode())
        job.closeWriteChannel()

    def compare_takes(self, i, data):
        """Only offer B/C switching for the same word on the same clock."""
        if (
            i != self.selected
            or data.get("count", 1) != 1
            or not data.get("audit_request")
            or self.patches[i].get("pitch_only")
        ):
            return None
        key = next((k for k, v in self.short_cache.items() if v is data), None)
        if key is None:
            return None
        request = json.loads(key)
        current = self.takes[i]
        here = request["cut"]["take"]
        draft = self.recording_key(self.patches[i])
        recording = self.recording_key(request["cut"])
        variants = {}
        if self.recordings:
            if word_edits.clean(request["cut"]["old"]) != word_edits.clean(
                request["cut"]["new"]
            ):
                variants[""] = "Auto"
            for uid, entry in self.recordings.items():
                for mode in ("guide", "voice"):
                    variants[uid + "|" + mode] = entry["name"]
        preferred = getattr(self, "clip_against", None) or (current, draft)
        other = None
        previous = ""
        for key, prior in reversed(self.short_cache.items()):
            if (
                prior is data
                or not prior.get("audit_request")
                or prior.get("count", 1) != 1
            ):
                continue
            old = json.loads(key)
            n = old["cut"]["take"]
            token = self.recording_key(old["cut"])
            if token and token not in variants:
                continue
            test = self.audition_cut(i, request["cut"], n, token)
            edits = request["related"].copy()
            edits[i] = test
            if key != json.dumps(
                dict(request, cut=test, related=edits), sort_keys=True
            ):
                continue
            if any(
                data.get(k) != prior.get(k)
                for k in (
                    "offset",
                    "intervals",
                    "start",
                    "stop",
                    "before",
                    "recording",
                    "isolated",
                )
            ):
                continue
            if not all(len(data[k]) == len(prior[k]) for k in ("voice", "mix")):
                continue
            if other is None or (n, token) == preferred:
                other = (n, prior)
                previous = token
            if (n, token) == preferred:
                break
        return dict(
            here=here,
            current=current,
            other=other,
            next=here % len(word_edits.TAKES) + 1,
            count=len(word_edits.TAKES),
            variants=variants,
            recording=recording,
            draft=draft,
            previous=previous,
        )

    def hear_take(self, i, channel, data):
        if channel == "player":
            p = self.patches[i]
            text = (
                (p.get("old", "") + " → " + p.get("new", ""))
                if not p.get("pitch_only")
                else p["old"]
            )
            if len(text) > 62:
                text = text[:59] + "…"
            self.msg.setText(f"Cut {i + 1}   ·   {text}")
            options = [
                dict(
                    old=cut.get("old", ""),
                    new=cut.get("new", cut.get("old", "")),
                    start=fields[0].value(),
                )
                for cut, fields in zip(self.patches, self.fields)
            ]
            dialog = ClipPlayer(
                self,
                self.interpreter,
                self.try_worker,
                data,
                text,
                surround=self.context.isChecked(),
                takes=self.compare_takes(i, data),
                navigation=(i, options),
                preferences=self.clip_preferences,
                mix_balance=self.balances[i],
            )
            dialog.open_controls = self.open_controls
            ui.present(dialog, "Compare clip")
            if self.selected == i and dialog.mix_balance in word_edits.BALANCES:
                self.balance.setCurrentIndex(self.balance.findData(dialog.mix_balance))
            action = dialog.take_action
            preferences = dialog.preferences()
            focused = dialog.first + dialog.focus
            dialog.deleteLater()
            if not action and self.selected == i and focused != i:
                self.grid.setCurrentCell(focused, 0)
            if action and self.selected == i:
                command, number = action
                if command == "adjust":
                    knobs, take, recording = number
                    self.update_controls([i], knobs)
                    self.msg.setText("Preparing the same word with your settings…")
                    QTimer.singleShot(
                        0,
                        lambda: (
                            self.try_word(
                                "player",
                                audition_take=take,
                                audition_recording=recording,
                                preferences=("B", *preferences[1:]),
                                single=True,
                            )
                            if self.isVisible() and self.selected == i
                            else None
                        ),
                    )
                elif command == "assign":
                    n, recording = number
                    box = self.value_boxes[i]
                    index = box.findData(recording) if recording else 0
                    if index < 0:
                        self.msg.setText("That recording is no longer available.")
                        return
                    box.setCurrentIndex(index)
                    self.take.setCurrentIndex(self.take.findData(n))
                    self.msg.setText(
                        f"Cut {i + 1}   ·   {box.currentText()}   ·   Selected for review."
                    )
                elif command == "use":
                    self.take.setCurrentIndex(self.take.findData(number))
                    self.msg.setText(f"Take {number} selected for cut {i + 1}.")
                elif command in ("navigate", "try", "recording"):
                    destination = number if command == "navigate" else i
                    variant = against = None
                    if command == "navigate":
                        self.grid.setCurrentCell(destination, 0)
                    else:
                        if command == "recording":
                            number, variant, against = number
                        preferences = ("B", *preferences[1:])
                    QTimer.singleShot(
                        0,
                        lambda: (
                            self.try_word(
                                "player",
                                audition_take=number if command != "navigate" else None,
                                audition_recording=variant,
                                against=against,
                                preferences=preferences,
                            )
                            if self.isVisible() and self.selected == destination
                            else None
                        ),
                    )
            return
        data = data.get("balances", {}).get(self.balances[i], data)
        compare = channel in COMPARISONS
        title, before, after = COMPARISONS.get(channel, ("", None, channel))
        if before and before not in data:
            self.clear_comparison()
            self.msg.setText(
                "The selected reference is unavailable. Try the generated mix."
            )
            return
        try:
            with wave.open(io.BytesIO(data[after]), "rb") as source:
                begin, end = 0, source.getnframes()
                if not self.context.isChecked():
                    begin, end = data["start"], data["stop"]
                if not 0 <= begin < end <= source.getnframes():
                    raise ValueError
                source.setpos(begin)
                output = io.BytesIO()
                with wave.open(output, "wb") as target:
                    target.setparams(source.getparams())
                    gap = 0
                    if before:
                        with wave.open(io.BytesIO(data[before]), "rb") as original:
                            if original.getparams() != source.getparams():
                                raise ValueError
                            original.setpos(begin)
                            target.writeframes(original.readframes(end - begin))
                        gap = round(0.27 * source.getframerate())
                        target.writeframes(
                            bytes(gap * source.getnchannels() * source.getsampwidth())
                        )
                    target.writeframes(source.readframes(end - begin))
                duration = (
                    (end - begin) * (2 if before else 1) + gap
                ) / source.getframerate()
        except (wave.Error, EOFError, ValueError, TypeError, KeyError):
            self.msg.setText("This preview has invalid audio. Try another cut.")
            return
        name = "Mix" if channel == "mix" else "Vocals"
        take = (
            word_edits.GUIDES.get(data.get("guide"), self.guide.currentText())
            + "   ·   "
            + self.take.currentText()
            + "   ·   "
            + self.blend.currentText()
            if self.take.isEnabled()
            else "Sheet timing"
            if any(self.rhythms[i])
            else "Sheet pitch"
        )
        if compare:
            self.last_clip = output.getvalue(), i
            self.save_clip.setEnabled(True)
            self.save_clip.show()
            check = data.get("check", {})
            count, first = data.get("count", 1), i - data.get("focus", 0) + 1
            parts = [
                f"Cuts {first}–{first + count - 1}" if count > 1 else f"Cut {i + 1}",
                title,
            ]
            if check.get("mix_balance") in word_edits.BALANCES:
                parts.append(word_edits.BALANCES[check["mix_balance"]])
            if count > 1:
                parts.append(f"Check for cut {i + 1}")
            if check.get("line_check"):
                line = check["line_check"]
                parts.append(f"{line['mix_hits']}/{line['count']} edits heard in mix")
            hint = listening_hint(check.get("line_check") or check.get("recognized"))
            if hint:
                parts.append(hint)
            if check.get("voice_fit") is not None:
                parts.append(f"Tone fit {check['voice_fit']:.3f}")
            if check.get("delivery"):
                parts.append(
                    f"Timing difference {check['delivery']['timing_ms']:.0f} ms"
                )
            self.msg.setText("   ·   ".join(parts))
        else:
            self.msg.setText(
                f"Cut {i + 1}   ·   {take}   ·   {name}   ·   Preview only. Auto may try other guides."
            )
        self.listen_clip(i, "pipe:0", 0.0, duration, output.getvalue())

    def listen_reference(self):
        idx = self.chooser.currentData()
        if self.selected is None or idx not in self.sources:
            return
        self.stop()
        start, duration = self.sources[idx]
        self.listen_clip(self.selected, self.isolated, start, duration)

    def play(self, i):
        self.stop()
        a, b, alias = self.fields[i]
        if b.value() <= a.value():
            self.msg.setText("The end of the cut must be later than its start.")
            return
        context = 0.78 if self.context.isChecked() else 0.0
        start = max(0.0, a.value() - context)
        duration = b.value() + context - start
        path = self.tracks.currentData()
        if not path:
            return
        self.listen_clip(i, path, start, duration)

    def listen_clip(self, i, path, start, duration, audio=None):
        # A separate, bounded player keeps the user's main playhead, track
        # selection and volume intact. No continuous playback after a cut.
        self.active = i
        self.grid.setCurrentCell(i, 0)
        self.grid.selectRow(i)
        self.grid.cellWidget(i, 5).setText("Replay")
        self.clip = p = QProcess(self)

        def ended(*_):
            if self.clip is p:
                error = host.playback_error(p.readAllStandardError())
                if error:
                    self.msg.setText(error[-190:])
                self.stop()

        p.finished.connect(ended)
        p.errorOccurred.connect(ended)
        p.start(
            host.media("ffplay"),
            [
                "-nodisp",
                "-nostats",
                "-autoexit",
                "-v",
                "error",
                *(["-ss", str(start)] if audio is None else []),
                "-t",
                str(duration),
                "-af",
                f"atempo={self.player.speed.currentData()}",
                path,
            ],
        )
        if audio is not None:
            p.write(audio)
            p.closeWriteChannel()

    def stop(self):
        if self.rehearsal is not None:
            job, self.rehearsal = self.rehearsal, None
            self.pending_preview = None
            job.kill()
            job.waitForFinished(1000)
            job.deleteLater()
            self.msg.setText("Preview stopped. No song files changed.")
        if self.clip is None:
            return
        p, self.clip = self.clip, None
        self.grid.cellWidget(self.active, 5).setText("Play")
        self.active = None
        if p.state() != QProcess.ProcessState.NotRunning:
            p.kill()
            p.waitForFinished(600)
        p.deleteLater()

    def read_cuts(self, *, validate_phrasing=True, quiet=False):
        def explain(error):
            self.fit_error = str(error)
            if not quiet:
                self.msg.setText(self.fit_error)

        previous = 0
        cuts = []
        for i, (p, (start, end, alias)) in enumerate(zip(self.patches, self.fields), 1):
            a = start.value()
            b = end.value()
            # The controls display milliseconds. Preserve exact, previously
            # confirmed sample boundaries when the controls were left alone.
            if abs(a - p["start"]) < 0.000501:
                a = p["start"]
            if abs(b - p["end"]) < 0.000501:
                b = p["end"]
            if self.value_boxes[i - 1].currentIndex() < 0:
                explain(f"Choose an available recording or Auto on row {i}.")
                return
            override = alias.text().strip() if alias.isEnabled() else ""
            minimum = word_edits.minimum_ms(override or p["new"])
            if a < previous or (b - a) * 1000 < minimum - 0.00001:
                explain(
                    f"Check cut {i}. Allow at least {minimum} ms and avoid overlap."
                )
                return
            if override and not word_edits.TOKEN.search(override):
                explain(f"Enter a pronunciation in words on row {i}.")
                return
            cut = dict(
                p,
                reviewed=True,
                start=a,
                end=b,
                pronounce=override,
                reference=self.choices[i - 1],
                take=self.takes[i - 1],
                voicing=self.blends[i - 1],
                mix_balance=self.balances[i - 1],
                guide=self.guides[i - 1],
            )
            if self.languages[i - 1] != "en" or "diction" in p:
                cut["diction"] = self.languages[i - 1]
            if any(self.rhythms[i - 1]) or "rhythm_ms" in p:
                cut["rhythm_ms"] = list(self.rhythms[i - 1])
            if abs(a - p["start"]) > 0.001 or abs(b - p["end"]) > 0.001:
                cut.pop("context", None)
            cuts.append(cut)
            previous = b
        if validate_phrasing and cuts:
            try:
                word_edits.phrasing_plan(cuts, self.recording_length())
            except ValueError as exc:
                explain(exc)
                return
        return cuts

    def finish(self):
        cuts = self.read_cuts()
        if not cuts:
            return
        self.patches = cuts
        self.accept()

    def done(self, result):
        self.stop()
        self.fit_clock.stop()
        self.last_clip = None
        self.short_cache.clear()
        self.wave.stop()
        self.player.pause()
        if self.proc.state() != QProcess.ProcessState.NotRunning:
            self.proc.kill()
            self.proc.waitForFinished(1200)
        super().done(result)


def compare(parent, text, *, voice=None, interpreter=None, app=None, player=None, backend="auto"):
    d = QDialog(parent)
    d.setWindowTitle("Scorework  ·  Compare lyrics")
    d.resize(855, 615)
    layout = QVBoxLayout(d)
    layout.addWidget(
        note(
            "Paste an English reference with repeats written out. Select the lead lyrics to correct. The comparison and corrections stay in this window until you apply them."
        )
    )
    ref = QPlainTextEdit()
    ref.setPlaceholderText("Paste reference lyrics or timed LRC…")
    ref.setAccessibleName("Reference lyrics")
    isolated = voice is not None and voice.is_file()
    can_read = isolated and app and interpreter
    reader = QProcess(d)
    scratch = None
    clip = QProcess(d)
    local_text = None
    running = False
    reader_error = None
    transcribe = button("Transcribe vocals", lambda: listen())
    if can_read:
        controls = QHBoxLayout()
        controls.addWidget(transcribe)
        controls.addWidget(
            note(
                "Qwen3 listens to the isolated voice locally. Both transcripts can have mistakes."
            ),
            1,
        )
        layout.addLayout(controls)
        transcribe.setToolTip(
            "Create a second transcript of this song. Clear the reference box first."
        )
    else:
        transcribe.hide()
        transcribe.setParent(d)
    layout.addWidget(ref, 2)
    hint = "Case, punctuation, time tags and bracketed section headings are ignored."
    msg = note(hint)
    layout.addWidget(msg)
    grid = table(["Cue", "Editor", "Reference", "Editor line"])
    grid.setAccessibleName("Lyric differences")
    grid.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    grid.horizontalHeader().setSectionResizeMode(
        0, QHeaderView.ResizeMode.ResizeToContents
    )
    grid.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
    grid.setWordWrap(False)
    layout.addWidget(grid, 3)
    guide = "Use Ctrl or Shift to select several changes. Check the preview below. Backing lines and gaps between cues need manual review."
    detail = note(guide)
    layout.addWidget(detail)
    state = []
    result = []

    def selected():
        return [
            state[i.row()]
            for i in grid.selectionModel().selectedRows()
            if 0 <= i.row() < len(state)
        ]

    def selection():
        items = selected()
        edits = sum(1 for r in items if r["correction"])
        use.setEnabled(edits > 0)
        use.setText(f"Use {edits} selected" if edits else "Use selected")
        jump.setEnabled(len(items) == 1 and items[0]["line"] is not None)
        hear.setEnabled(
            clip.state() != QProcess.ProcessState.NotRunning
            or (len(items) == 1 and bool(items[0]["cue"]))
        )
        if items and not edits:
            detail.setText(
                "No clear lead cue for this selection. Use Go to line to review an existing cue."
            )
        elif items:
            try:
                preview, _ = word_edits.apply_reference(text, items)
            except ValueError as exc:
                use.setEnabled(False)
                detail.setText(str(exc))
                return
            lines = sorted({r["line"] for r in items if r["correction"]})
            phrases = preview.splitlines()
            sample = "   ·   ".join(phrases[i] for i in lines[:2])
            if len(sample) > 135 or len(lines) > 2:
                sample = sample[:135].rstrip() + "…"
            detail.setText(
                f"{edits} of {len(items)} changes can be applied. Ctrl+Z in the editor undoes the batch.\n"
                + sample
            )
        else:
            detail.setText(guide)

    def reset():
        nonlocal local_text
        if local_text is not None and ref.toPlainText() != local_text:
            local_text = None
        state.clear()
        grid.setRowCount(0)
        msg.setText(hint)
        transcribe.setEnabled(running or not ref.toPlainText().strip())
        selection()

    def check():
        reset()
        try:
            stats = word_edits.comparison(ref.toPlainText(), text)
        except ValueError as exc:
            msg.setText(str(exc))
            return
        state.extend(word_edits.reference_rows(ref.toPlainText(), text, stats))
        grid.setRowCount(len(state))
        for i, diff in enumerate(state):
            for col, key in enumerate(("cue", "current", "reference", "excerpt")):
                item = QTableWidgetItem(diff[key] or "—")
                action = {
                    "add": "Insert missing word",
                    "remove": "Remove extra word",
                    "replace": "Replace word",
                }[diff["kind"]]
                item.setToolTip(
                    (action if diff["correction"] else "Review manually")
                    + "\n"
                    + (diff["excerpt"] or "Missing from the editor")
                )
                grid.setItem(i, col, item)
        if local_text is not None:
            msg.setText(
                f"Qwen3 and editor differ on {len(state)} words   ·   {stats['words']} Qwen3 words   ·   Select a cue to listen before applying changes."
            )
        else:
            msg.setText(
                f"Word error rate {stats['wer']:.1%}   ·   {stats['words']} reference words   ·   {stats['substitutions']} substitutions   ·   {stats['deletions']} missing   ·   {stats['insertions']} extra"
            )

    def idle():
        nonlocal running
        running = False
        ref.setReadOnly(False)
        transcribe.setText("Transcribe vocals")
        transcribe.setEnabled(not ref.toPlainText().strip())
        compare_btn.setEnabled(True)

    def transcript(rows):
        nonlocal local_text
        local_text = word_listen.as_text(rows)
        idle()
        if not local_text:
            msg.setText("The local reader could not make out the words.")
            return
        ref.setPlainText(local_text)
        check()

    def read():
        nonlocal reader_error
        while reader.canReadLine():
            line = bytes(reader.readLine())
            if not running:
                continue
            try:
                event = json.loads(line)
                if "sections" in event:
                    transcript(event["sections"])
                elif "status" in event:
                    msg.setText(event["status"])
                elif "error" in event:
                    reader_error = event["error"]
            except (TypeError, ValueError, KeyError, AttributeError):
                continue

    def ended(*args):
        nonlocal scratch
        read()
        if scratch is not None and reader.state() == QProcess.ProcessState.NotRunning:
            scratch.remove()
            scratch = None
        if running:
            idle()
            msg.setText(
                reader_error
                or "Could not read the isolated vocal. Check the installed lyric model."
            )

    def halt(proc):
        if proc.state() != QProcess.ProcessState.NotRunning:
            if proc is reader:
                # The GPU decoder is a child of the Python reader.
                host.stop_group(proc)
                if not proc.waitForFinished(1200):
                    host.stop_group(proc, force=True)
                    proc.waitForFinished(600)
            else:
                proc.kill()
                proc.waitForFinished(1800)

    def listen():
        nonlocal running, reader_error, scratch
        if running:
            idle()
            halt(reader)
            msg.setText("Stopped transcription. The editor is unchanged.")
            return
        if not can_read or ref.toPlainText().strip():
            return
        packs = ["reader", "song"] if backend == "vulkan" else ["reader"]
        if not setup_dialog.require(d, "Transcribe the isolated vocal", packs):
            return
        saved = word_listen.load(voice, app, backend)
        if saved is not None:
            transcript(saved)
            return
        # The desktop owns this directory so it can also clean up after a
        # forced stop, including when Windows terminates the whole job.
        scratch = QTemporaryDir()
        if not scratch.isValid():
            msg.setText("Could not create a temporary folder for the lyric reader.")
            return
        env = QProcessEnvironment.systemEnvironment()
        for key in ("TMPDIR", "TEMP", "TMP"):
            env.insert(key, scratch.path())
        reader.setProcessEnvironment(env)
        running = True
        reader_error = None
        ref.setReadOnly(True)
        compare_btn.setEnabled(False)
        transcribe.setText("Stop transcription")
        msg.setText("Starting the local lyric reader…")
        host.start_group(
            reader, interpreter, ["-B", "-u", str(Path(word_listen.__file__)), str(voice), backend]
        )

    def play_cue():
        if clip.state() != QProcess.ProcessState.NotRunning:
            halt(clip)
            return
        choices = selected()
        if len(choices) != 1 or not isolated:
            return
        bounds = word_edits.audition_span(text, choices[0]["line"])
        if bounds is None:
            return
        if player is not None:
            player.pause()
        start, length = bounds
        hear.setText("Stop cue")
        clip.start(
            host.media("ffplay"),
            [
                "-nodisp",
                "-nostats",
                "-autoexit",
                "-v",
                "error",
                "-ss",
                str(start),
                "-t",
                str(length),
                "-protocol_whitelist",
                "file",
                str(voice),
            ],
        )

    def stopped(*args):
        hear.setText("Hear cue")
        selection()

    def cleanup():
        idle()
        halt(reader)
        halt(clip)

    def apply():
        choices = [item for item in selected() if item["correction"]]
        if choices:
            try:
                after, count = word_edits.apply_reference(text, choices)
            except ValueError as exc:
                detail.setText(str(exc))
                return
            result.append((after, count, min(r["line"] for r in choices)))
            d.accept()

    def locate():
        choices = selected()
        if len(choices) == 1 and choices[0]["line"] is not None:
            result.append((text, 0, choices[0]["line"]))
            d.accept()

    row = QHBoxLayout()
    hear = button("Hear cue", play_cue)
    hear.setToolTip("Listen to the selected line on the original isolated vocal.")
    row.addWidget(hear)
    if not isolated:
        hear.hide()
    jump = button("Go to line", locate)
    use = button("Use selected", apply, "ghost")
    row.addWidget(jump)
    row.addWidget(use)
    row.addStretch()
    row.addWidget(button("Close", d.reject))
    compare_btn = button("Compare text", check, "primary")
    row.addWidget(compare_btn)
    layout.addLayout(row)
    grid.itemSelectionChanged.connect(selection)
    grid.doubleClicked.connect(lambda index: locate())
    ref.textChanged.connect(reset)
    reader.readyReadStandardOutput.connect(read)
    reader.finished.connect(ended)
    reader.errorOccurred.connect(ended)
    clip.finished.connect(stopped)
    clip.errorOccurred.connect(stopped)
    reset()
    try:
        accepted = ui.present(d, "Compare lyrics") == QDialog.DialogCode.Accepted
    finally:
        cleanup()
    if accepted and result:
        return result[0]
    return None
