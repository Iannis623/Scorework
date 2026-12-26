"""Offline lyric review dialogs in Scorework's isolated Qt process."""

import base64
import io
import json
import wave
from pathlib import Path
import setup_dialog
import studio_ui as ui
import platform_support as host
from playback import Playback
from PyQt6.QtCore import QProcess, QProcessEnvironment, QTemporaryDir, Qt, QEvent, QTimer, QUrl
from PyQt6.QtGui import QAction, QColor, QDesktopServices, QKeySequence
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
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
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
import word_edits
import word_phones
import vocal_activity
import lyric_reference
from lyric_editor import ChoiceButton, DifferenceTable, LyricSplitter, ReferenceText
from lyric_review import LyricReview, ReviewAudio
from phrase_editor import PhraseEditor
from vocal_workspace import utf16_length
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


class SingAs(QLineEdit):
    """Show dictionary sounds in plain language while keeping exact phones."""

    def __init__(self, value):
        self.stored = value
        self.label = word_phones.display(value)
        super().__init__(self.label)
        self.setClearButtonEnabled(True)
        if self.label != value:
            self.setToolTip(
                "Dictionary pronunciation. Type a different spelling or clear for Auto."
            )

    def value(self):
        text = self.text().strip()
        return self.stored if text == self.label else text

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if self.label != self.stored and self.text() == self.label:
            self.selectAll()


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
        backend="auto",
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
        self.backend = backend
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
        self.suggestions = {}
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
        self.stop_audio = button("Stop", self.stop)
        sources.addWidget(self.stop_audio)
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
            "Note guide uses the note singer. Hold last syllable moves time from long "
            "earlier syllables to the end of each word. The instruments stay in place."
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
            "Auto blend follows detected screams and grunts with Auto guide and the note guides. "
            "Choose a sound to override it for this word, or Lead forward for regular singing. "
            "Clear consonants keeps more of the new word when the old syllables bleed through. "
            "Instrument levels stay the same."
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
        for caption, widget in (("Guide", self.guide), ("Variation", self.take), ("Blend", self.blend)):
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
            "to adjust the level, tone, consonants and stereo width of one word."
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
            "Listen while adjusting vocal level, tone, consonants and width. Copy or reset those settings here."
        )
        self.voice_button.setEnabled(False)
        row.addWidget(self.voice_button)
        advanced.addLayout(row)
        self.phrase_status = note("")
        timing.insertWidget(1, self.phrase_status, 1)
        outer.addWidget(ui.rule())
        self.msg.setAccessibleName("Timing and preview status")
        status = QHBoxLayout()
        status.addWidget(self.msg, 1)
        self.preview_clock = ui.Elapsed("Preview")
        status.addWidget(self.preview_clock)
        self.cancel_preview = button("Stop preview", self.stop)
        self.cancel_preview.setToolTip("Cancel this preview and keep the current edit.")
        self.cancel_preview.hide()
        status.addWidget(self.cancel_preview)
        outer.addLayout(status)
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
            self.suggestions = result.get("suggestions", {})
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
            alias = SingAs(p.get("pronounce", ""))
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
                + ("\n" + description if (description := word_edits.delivery_label(cuts[j])) else "")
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
        delivery = word_edits.delivery_label(cuts[i])
        automatic = word_edits.delivery_label(dict(cuts[i], voicing="auto"))
        self.blend.setItemText(self.blend.findData("auto"), automatic or word_edits.VOICINGS["auto"])
        title = word_fit.short(r)
        if delivery:
            title = delivery + "   ·   " + title
        if self.guides[i] == "hold" and r.get("replacement"):
            if r["replacement"]["syllables"] == 1:
                title += "   ·   One syllable uses normal note timing"
            else:
                title += "   ·   Hold last syllable"
        self.fit_label.setText(title + "\n" + r["reason"])
        self.fit_label.setToolTip(
            (delivery + "\nChange it in Voice and mix settings → Blend.\n" if delivery else "")
            + r["reason"]
        )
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
        minimum = word_edits.minimum_ms(alias.value() or p["new"]) / 1000.0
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
                if word_edits.requires_phrase_voice(self.guide.currentData()) and not setup_dialog.require(
                        self, "Use a phrase singing guide", ["guide"]):
                    self.guide.blockSignals(True)
                    self.guide.setCurrentIndex(self.guide.findData(self.guides[self.selected]))
                    self.guide.blockSignals(False)
                    return
                self.stop()
            self.guides[self.selected] = self.guide.currentData()
            self.fit_clock.start()

    def choose_blend(self, *args):
        if self.selected is not None and self.blend.currentData():
            if self.blends[self.selected] != self.blend.currentData():
                self.stop()
            self.blends[self.selected] = self.blend.currentData()
            self.fit_clock.start()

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
            "" if recording.endswith("|voice") else self.fields[i][2].value()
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
                not word_samples.assigned(cut)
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
            self.msg.setText(f"Preparing {name.lower()}…")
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
        if any(word_edits.requires_phrase_voice(word_edits.guide(c)) for c in passage):
            packs.append("guide")
        if not setup_dialog.require(self, "Preview vocal changes", packs):
            return
        self.rehearsal = job = QProcess(self)
        self.pending_preview = key, channel
        self.preview_clock.begin()
        self.stop_audio.hide()
        self.cancel_preview.show()
        self.msg.setText(f"Preparing a local preview of cut {i + 1}…")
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
                        label = str(part["label"]).split("  ·  ", 1)[0][:85]
                        self.msg.setText(f"Cut {i + 1}   ·   {label}…")
                except (ValueError, TypeError):
                    pass

        def finish(*_):
            if self.rehearsal is not job:
                return
            progress()
            output_channel = self.pending_preview[1]
            self.end_preview()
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
                backend=self.backend,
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
            + word_edits.TECHNIQUES.get((data.get("check") or {}).get("delivery_used"),
                                        self.blend.currentText())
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
                parts.append(f"EQ fit {check['voice_fit']:.3f}")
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
        self.listen_clip(i, path, start, duration, show_position=True)

    def listen_clip(self, i, path, start, duration, audio=None, *, show_position=False):
        # A bounded preview shares listening volume but has its own playhead.
        self.active = i
        self.grid.setCurrentCell(i, 0)
        self.grid.selectRow(i)
        self.grid.cellWidget(i, 5).setText("Replay")
        self.clip = p = Playback(
            self, path, audio=audio, start=start, duration=duration,
            speed=self.player.speed.currentData(),
        )

        p.completed.connect(self.listened)
        if show_position:
            self.wave.follow(p)
        p.start()

    def listened(self, clip):
        if self.clip is clip:
            if clip.error:
                self.msg.setText(clip.error[-190:])
            self.stop()

    def end_preview(self):
        self.rehearsal = self.pending_preview = None
        self.preview_clock.end()
        self.cancel_preview.hide()
        self.stop_audio.show()

    def stop(self):
        if self.rehearsal is not None:
            job = self.rehearsal
            self.end_preview()
            job.kill()
            job.waitForFinished(1000)
            job.deleteLater()
            self.msg.setText("Preview stopped. No song files changed.")
        if self.clip is None:
            return
        self.wave.follow()
        p, self.clip = self.clip, None
        self.grid.cellWidget(self.active, 5).setText("Play")
        self.active = None
        p.stop()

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
            override = alias.value() if alias.isEnabled() else ""
            minimum = word_edits.minimum_ms(override or p["new"])
            if a < previous or (b - a) * 1000 < minimum - 0.00001:
                explain(
                    f"Check cut {i}. Allow at least {minimum} ms and avoid overlap."
                )
                return
            if override:
                try:
                    word_samples.sources(dict(p, pronounce=override, diction=self.languages[i - 1]))
                except ValueError as exc:
                    explain(f"Sing as, row {i}  ·  {exc}")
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
            # Use the same evidence as the worker even when the boundaries
            # move after analysis. Manual blends remain independent.
            if str(i - 1) in self.suggestions:
                kind, interval = self.suggestions[str(i - 1)]
                if vocal_activity.same_call(a, b, interval):
                    cut["detected_delivery"] = kind
                else:
                    cut.pop("detected_delivery", None)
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


def _reference_box(dialog, layout, error):
    ref = ReferenceText(dialog)

    def browse():
        path, _ = QFileDialog.getOpenFileName(
            dialog, "Open lyrics", "",
            "Lyrics and subtitles (*.txt *.lrc *.srt *.vtt *.TXT *.LRC *.SRT *.VTT);;All files (*)"
        )
        if path:
            try:
                ref.replace_text(lyric_reference.load(path))
            except (OSError, ValueError) as exc:
                error.setText("Could not load these lyrics. " + str(exc))
                return
            ref.setFocus()

    def open_page():
        url = lyric_reference.genius_page(ref.toPlainText())
        if url:
            ref.setFocus()
            ref.selectAll()
            if not QDesktopServices.openUrl(QUrl(url)):
                error.setText("Open the link in your browser and paste the lyrics here.")

    tools = QHBoxLayout()
    open_file = button("Open lyrics…", browse, "ghost")
    open_file.setToolTip("Open TXT, LRC, SRT or WebVTT. Matching keeps the current cue times.")
    ref.heading = QLabel("Provided lyrics")
    ref.heading.setObjectName("purple")
    ref.heading.setBuddy(ref)
    ref.heading.setToolTip("Paste the lyrics or open TXT, LRC, SRT or WebVTT.")
    tools.addWidget(ref.heading)
    tools.addWidget(open_file)
    tools.addStretch(1)
    web = button("Open Genius in browser", open_page, "ghost")
    tools.addWidget(web)
    tools.addWidget(ref.search)
    clear = ref.clear_button = button("Clear lyrics", lambda: ref.replace_text(""), "quiet")
    clear.setToolTip("Clear the pasted or imported text. Ctrl+Z restores it.")
    tools.addWidget(clear)

    def update_tools():
        value = ref.toPlainText()
        link = bool(lyric_reference.genius_page(value))
        web.setVisible(link)
        ref.search.setVisible(not link)
        clear.setVisible(bool(value))

    layout.addLayout(tools)
    ref.textChanged.connect(update_tools)
    update_tools()
    QTimer.singleShot(0, ref.setFocus)
    return ref, tools, open_file


def provide(parent, current=""):
    """Collect a reference for just this recording before transcription."""
    d = QDialog(parent)
    d.setWindowTitle("Provide lyrics")
    d.resize(710, 510)
    layout = QVBoxLayout(d)
    layout.addWidget(note(
        "Paste the song’s words or open a file. Include every repeat. Scorework will "
        "match the lead lyrics to this recording and automatically fix clear differences."
    ))
    status = note("")
    ref, _, _ = _reference_box(d, layout, status)
    layout.addWidget(ref, 1)
    layout.addWidget(status)
    buttons = QHBoxLayout()
    buttons.addStretch()
    buttons.addWidget(button("Cancel", d.reject, "quiet"))
    use = button("Use these lyrics", d.accept, "primary")
    buttons.addWidget(use)
    layout.addLayout(buttons)

    def validate():
        if not ref.toPlainText().strip() and current:
            use.setEnabled(True)
            use.setText("Remove lyrics")
            status.setText("Use automatic recognition alone for this recording.")
            return
        use.setText("Use these lyrics")
        try:
            text = lyric_reference.prepare(ref.toPlainText())
        except ValueError as exc:
            use.setEnabled(False)
            status.setText(str(exc) if ref.toPlainText().strip() else
                           "Timing comes from the recording. Section labels and backing lines stay out of the lead.")
            return
        use.setEnabled(True)
        status.setText(f"{len(word_edits.comparison_tokens(text))} lead words  ·  "
                       "Only this recording. Uncertain phrases keep the recognized words.")

    ref.textChanged.connect(validate)
    ref.setPlainText(current)
    validate()
    ref.setFocus()
    result = ref.toPlainText().strip() if ui.present(d, "Provide lyrics") else None
    d.deleteLater()
    return result


def compare(parent, text, *, voice=None, interpreter=None, app=None, player=None, backend="auto", tracks=()):
    d = ui.StepDialog(parent)
    d.setWindowTitle("Scorework  ·  Match lyrics")
    d.resize(860, 620)
    outer = QVBoxLayout(d)
    d.setProperty("scrollableBody", True)
    content = QFrame()
    content.setObjectName("clear")
    outer.addWidget(content, 1)
    layout = QVBoxLayout(content)
    layout.setContentsMargins(2, 2, 2, 2)
    instructions = note(
        "Paste the full lyrics or open a file. Include each repeat. Automatic fixes keep your timing and backing lines."
    )
    layout.addWidget(instructions)
    hint = "Matching starts when you paste. Section headings and time tags are ignored."
    msg = note(hint)
    msg.setAccessibleName("Lyric match summary")
    msg.setToolTip("Text match uses word error rate against the supplied lead lyrics. It does not measure the audio.")
    ref, controls, open_file = _reference_box(d, layout, msg)
    isolated = voice is not None and voice.is_file()
    can_read = isolated and app and interpreter
    reader = QProcess(d)
    scratch = None
    local_text = None
    running = False
    reader_error = None
    transcribe = button("Transcribe vocals", lambda: listen())
    if can_read:
        controls.insertWidget(2, transcribe)
        transcribe.setToolTip(
            "Use the local Qwen3 reader to check the isolated voice. Clear the provided lyrics first."
        )
    else:
        transcribe.hide()
        transcribe.setParent(d)
    summary = QFrame()
    summary.setObjectName("clear")
    status = QHBoxLayout(summary)
    status.setContentsMargins(0, 0, 0, 0)
    status.addWidget(msg, 1)
    results = QFrame()
    results.setObjectName("clear")
    lower = QVBoxLayout(results)
    lower.setContentsMargins(0, 0, 0, 0)
    pages = ui.PageStack()
    pages.addWidget(ref)
    pair = LyricReview(text, ref)
    pages.addWidget(pair)
    draft = pair.draft
    split = LyricSplitter(pages, results)
    layout.addWidget(split, 1)
    layout.addWidget(summary)
    grid = DifferenceTable()
    lower.addWidget(grid, 1)

    review_tab = button("Review", lambda: view(True), "tab")
    input_tab = button("Provided lyrics", lambda: view(False), "tab")
    for i, tab in enumerate((review_tab, input_tab)):
        tab.setCheckable(True)
        controls.insertWidget(i, tab)
    review_tab.setToolTip("See current lyrics and edit the result side by side.")
    input_tab.setToolTip("Show or edit the words used to compare against your current lyrics.")
    edit_time = ChoiceButton("Edit time…", lambda: edit_phrase(False))
    edit_time.short = "Time…"
    edit_time.setToolTip("Move one or more lines in time. Click a time in Result or press F2 in the table.")
    merge_lines = ChoiceButton("Merge lines…", lambda: edit_phrase(True))
    controls.insertSpacing(2, 8)
    controls.insertWidget(3, edit_time)
    controls.insertWidget(4, merge_lines)

    def view(reviewing, *, focus=True):
        pages.setCurrentWidget(pair if reviewing else ref)
        pages.setMinimumHeight(85 if reviewing else 72)
        review_tab.setChecked(reviewing)
        input_tab.setChecked(not reviewing)
        edit_time.setVisible(reviewing)
        merge_lines.setVisible(reviewing)
        open_file.setVisible(not reviewing)
        # The tab already identifies the lyrics. Leave space for the find count.
        open_file.setText("Open…" if not input_tab.isHidden() else "Open lyrics…")
        ref.clear_button.setText("Clear" if not input_tab.isHidden() else "Clear lyrics")
        ref.clear_button.setVisible(not reviewing and bool(ref.toPlainText()))
        target = pair.result if reviewing else ref
        ref.search_in(target)
        if focus:
            target.setFocus()
            if ref.matches:
                ref.show_match(True)
            selection()

    def show_results(visible, *, reviewing=False, differences=False):
        if visible:
            d.set_back_step("Back to provide new lyrics", new_lyrics)
        else:
            d.set_back_step()
        if differences and summary.parentWidget() is not results:
            lower.insertWidget(0, summary)
        elif not differences and summary.parentWidget() is results:
            layout.addWidget(summary)
        review_tab.setVisible(visible)
        input_tab.setVisible(visible)
        input_tab.setText(ref.heading.text())
        ref.heading.setVisible(not visible)
        view(visible and reviewing, focus=False)
        split.show_results(differences)
        instructions.setVisible(not visible)
        detail.setVisible(visible)
        undo_button.setVisible(visible)
        redo_button.setVisible(visible)

    guide = "Click either word to keep it. Type in Result, click a time to change it, or select lines to merge."
    detail = note(guide)
    detail.setAccessibleName("Lyric choice preview")
    review_tools = QHBoxLayout()
    review_tools.addWidget(detail, 1)
    outer.addLayout(review_tools)
    decisions = {}
    history = None
    paused_review = None
    kept_lines = set()
    preview = (text, 0, None)
    result = []
    timer = QTimer(d)
    timer.setSingleShot(True)
    from_pane = False
    pane_range = None

    def history_button(name, keys, redo):
        action = QAction(name, d)
        action.setShortcuts([QKeySequence(key) for key in keys])
        action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        action.triggered.connect(lambda: move_history(redo))
        d.addAction(action)
        for pane in (pair.current, pair.result):
            pane.history_actions["edit-" + name.lower()] = action
        control = ui.decorate(button("", action.trigger, "quiet"), name.lower())
        icon = control.icon()
        icon.addPixmap(ui.icon(name.lower(), "#69738b").pixmap(32), icon.Mode.Disabled)
        control.setIcon(icon)
        control.setFixedSize(30, 28)
        control.setStyleSheet("padding:2px;")
        control.setAccessibleName(name + " review change")
        review_tools.addWidget(control)
        return action, control

    undo_action, undo_button = history_button("Undo", ("Ctrl+Z",), False)
    redo_action, redo_button = history_button("Redo", ("Ctrl+Shift+Z", "Ctrl+Y"), True)

    def update_history():
        for name, action, control, stack in (
            ("Undo", undo_action, undo_button, history and history.past),
            ("Redo", redo_action, redo_button, history and history.future),
        ):
            enabled = bool(grid.review and stack)
            action.setEnabled(enabled)
            control.setEnabled(enabled)
            action.setText(name + (" " + stack[-1].label if enabled else ""))
            control.setToolTip(action.text() + "   ·   " + action.shortcut().toString())

    def move_history(redo):
        nonlocal pane_range, preview, decisions
        if not grid.review or not history or not (history.future if redo else history.past):
            return
        hear.stop()
        pane_range = None
        review = grid.review
        preview, line, row, caret = history.move(review, draft, redo=redo)
        decisions = review.decisions()
        pair.display()
        grid.manual = set(draft.manual)
        for item in review.rows:
            grid.update_choice(item)
        if row is not None:
            grid.focus_difference(row)
            select_difference()
        elif caret is not None:
            cursor = pair.result.textCursor()
            cursor.setPosition(caret)
            pair.result.setTextCursor(cursor)
            pair.result.pick_line()
        elif line is not None:
            pair.follow(line)
            pick_line(line, 0)
        refresh_summary()

    def selected_cues():
        if pane_range is not None:
            first, last = pane_range
            lines = range(first, last + 1)
        else:
            lines = [r["line"] for r in grid.selected()]
            if not lines and pair.current.active is not None:
                lines = [pair.current.active]
        return sorted({draft.owners[i] for i in lines if i is not None and draft.times[i]})

    def pick_range(first, last):
        nonlocal from_pane, pane_range
        if not grid.review:
            return
        pane_range = (first, last)
        from_pane = True
        try:
            grid.select_lines(first, last)
            pair.follow(None, move=False)
        finally:
            from_pane = False
        selection()

    def edit_phrase(merge, index=None):
        if not grid.review:
            return
        hear.stop()
        selected = selected_cues() if index is None else [draft.owners[index]]
        if not selected:
            detail.setText("Select a timed line in Current lyrics, Result or the table first.")
            return
        first, last = selected[0], selected[-1]
        if merge and first == last and first in draft.merges:
            if first in draft.manual:
                confirm = QMessageBox(d)
                confirm.setWindowTitle("Split phrase")
                confirm.setText("Restore the separate lines and their times?")
                confirm.setInformativeText("This will discard changes typed into the combined phrase.")
                restore = confirm.addButton("Split phrase", QMessageBox.ButtonRole.AcceptRole)
                keep_phrase = confirm.addButton("Keep phrase", QMessageBox.ButtonRole.RejectRole)
                confirm.setDefaultButton(keep_phrase)
                confirm.setEscapeButton(keep_phrase)
                confirm.exec()
                confirm.deleteLater()
                if confirm.clickedButton() is not restore:
                    return
            try:
                draft.split(first)
            except ValueError as exc:
                detail.setText(str(exc))
                return
            label = "phrase split"
            message = "Restored the separate lines and their start times."
        else:
            if merge and first == last and len(grid.selected()) < 2:
                # With just one line selected, offer its neighbor. The preview
                # always shows both endpoints and lets the user adjust them.
                first, last = draft.neighboring_pair(first)
            dialog = PhraseEditor(d, draft, first, last, merge=merge, player=player, voice=voice, selected=selected)
            try:
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    return
                first = dialog.index
                if len(dialog.moving) > 1:
                    label = "timing shift"
                    message = f"Moved {len(dialog.moving)} lines together. Ctrl+Z to undo."
                elif dialog.count > 1:
                    label = "line merge"
                    message = f"Merged {dialog.count} lines at {draft.stamp(first)}. Choose Split phrase to restore them."
                else:
                    label = "line edit"
                    message = f"Line starts at {draft.stamp(first)}."
            finally:
                dialog.deleteLater()
        if pages.currentWidget() is not pair:
            view(True, focus=False)
        pair.display()
        pair.follow(first)
        pick_line(first, 0)
        typed(label)
        detail.setText(message)

    def word_offset(item):
        span = draft.span(item)
        return utf16_length(draft.current[item["line"]][:span[0]]) if span else 0

    def pick_line(index, offset):
        nonlocal from_pane, pane_range
        if not grid.review:
            return
        pane_range = None
        candidates = [r for r in grid.review.rows if r["line"] == index]

        def distance(row):
            start = word_offset(row)
            end = start + utf16_length(row["current"])
            return max(start - offset, offset - end, 0)

        from_pane = True
        try:
            if not candidates:
                grid.clearSelection()
            else:
                item = min(candidates, key=distance)
                grid.focus_difference(item["order"])
                grid.scrollToItem(grid.item(item["order"], 0))
        finally:
            from_pane = False
        selection()

    def select_difference():
        nonlocal pane_range
        if not from_pane:
            pane_range = None
        items = grid.selected()
        if len(items) == 1:
            item = items[0]
            ref.reveal(item.get("location"))
            if not from_pane:
                index = item["line"]
                if index is None and item.get("places"):
                    index = next(iter(item["places"].values()))["line"]
                pair.follow(index, offset=word_offset(item))
        elif not from_pane:
            pair.follow(None)
        selection()

    def selection():
        items = grid.selected()
        selected = selected_cues()
        split_phrase = len(selected) == 1 and selected[0] in draft.merges
        edit_time.setEnabled(bool(selected))
        merge_lines.setEnabled(bool(selected) and (split_phrase or len(draft.cues()) > 1))
        merge_lines.short = "Split" if split_phrase else "Merge…"
        merge_lines.setText("Split phrase" if split_phrase else "Merge lines…")
        merge_lines.setToolTip(
            "Restore the lines and times from before this merge." if split_phrase
            else "Select consecutive lines in either pane or the table. Check the phrase and time before merging."
        )
        single = items[0] if len(items) == 1 else None
        places = lyric_reference.Review.destinations(items)
        custom = any(r["line"] in draft.manual for r in items)
        keep.setVisible(bool(items) and not custom)
        use.setVisible(bool(items) and not custom)
        use.setEnabled(bool(items) and places != {} and all(lyric_reference.Review.can_use(r) for r in items))
        current_title = "Keep current"
        other_title = "Use provided" if local_text is None else "Use second"
        if single:
            original, other = single["current"], single["reference"]
            current_title = f"Keep “{original}”" if original else "Skip addition"
            if not other:
                other_title = "Leave blank" if single["manual"] else "Remove word"
            else:
                other_title = ("Use" if original else "Add") + f" “{other}”"
        if places:
            other_title = f"Place “{single['reference']}”…" if single else "Place words…"
        keep.describe(current_title, "Keep" if not single or single["current"] else "Skip", 1)
        use.describe(other_title, "Place…" if places else "Use" if not single or single["reference"] else "Remove", 2)
        jump.setVisible(bool(single and single["line"] is not None and not draft.changed))
        hear.offer(draft, selected)
        if len(selected) > 1:
            covered = sum(selected[0] <= i <= selected[-1] for i in draft.cues())
            if covered > len(selected):
                detail.setText(f"Merging will include all {covered} lines from {draft.stamp(selected[0])} to {draft.stamp(selected[-1])}.")
            elif items and not custom:
                detail.setText(f"{len(selected)} lines selected. Choose which words to keep, then select Merge lines to combine them.")
            else:
                detail.setText(f"{len(selected)} lines selected. Choose Merge lines to preview one phrase with one start time.")
        elif custom:
            detail.setText("Edited by hand. Choose Reset line in Result to use the word choices again.")
        elif split_phrase:
            detail.setText("These lines now share one start time. Edit the phrase in Result or split it back into separate lines.")
        elif grid.review and not grid.review.rows:
            detail.setText("Click a time in Result to edit it. Select consecutive lines to merge them into one phrase.")
        elif not items:
            detail.setText(guide if local_text is None else
                           "Both readings can have mistakes. Click a word to choose which reading to keep.")
        elif places == {}:
            detail.setText("Select missing words for one line at a time to choose their timing.")
        elif not use.isEnabled():
            detail.setText("No clear place for this word. Keep the current lyrics or edit the timing by hand.")
        elif places and (not single or single["line"] is None):
            detail.setText("Choose a timed line for the missing words, or skip the addition to keep the current lyrics.")
        elif not single:
            detail.setText(f"{len(items)} differences selected. Choose which words to keep for all of them.")
        else:
            reason = single["reason"]
            if single["manual"]:
                reason = "Choosing the blank cell removes the word and keeps the timestamp."
            elif single.get("repeated"):
                reason = "This phrase appears twice in the current lyrics and repeats in the provided lyrics."
            elif single["choice"] != "review":
                reason = "Click either word to change your choice. Apply when the result looks right."
            matching = len(grid.matching(single))
            if matching > 1:
                reason += f" Right-click or press Ctrl+D in the table to select {matching} matching changes."
            if pages.currentWidget() is ref and single["line"] is not None:
                phrase = draft.words()[draft.owners[single["line"]]].strip()
                if phrase:
                    reason += "\nResult   ·   " + phrase[:135] + ("…" if len(phrase) > 135 else "")
            detail.setText(reason)

    def typed(label):
        if not grid.review:
            return
        active = pair.result.active
        if label == "typing":
            command = (active, pair.result.document().availableUndoSteps())
            history.record(grid.review, draft, label, line=active, typing=command,
                           before=pair.before_edit, after=pair.result.textCursor().position())
        else:
            history.record(grid.review, draft, label, line=active)
        items = grid.selected()
        if active is not None and (len(items) != 1 or items[0]["line"] != active):
            pick_line(active, pair.result.textCursor().positionInBlock())
        changed = grid.manual ^ set(draft.manual)
        grid.manual = set(draft.manual)
        if changed:
            for item in grid.review.rows:
                if item["line"] in changed:
                    grid.update_choice(item)
        refresh_summary()

    def refresh_summary():
        review = grid.review
        update_history()
        grid.show_result(draft)
        stats = review.stats
        count = draft.result()[1] if draft.changed else preview[1]
        left = sum(r["choice"] == "review" and r["line"] not in draft.manual for r in review.rows)
        next_btn.setVisible(bool(left))
        next_btn.setText(f"Review next ({left})")
        reset_btn.setVisible(bool(decisions))
        pending = bool(decisions or draft.changed)
        close.setText("Cancel" if pending else "Close")
        automatic.setVisible(bool(count or pending))
        automatic.setEnabled(bool(count or pending) and (not draft.changed or draft.valid()))
        automatic.setText((f"Apply {count} fix" + ("es" if count != 1 else "")) if count else "Done")
        automatic.setToolTip("Apply the checked changes together. Ctrl+Z in Edit vocals undoes the batch."
                             if count else "Keep the current words and finish reviewing without changing any lyrics.")
        if draft.changed and not automatic.isEnabled():
            msg.setText("Keep at least one lead word in the result.")
        elif draft.changed:
            if count:
                automatic.setText("Apply changes")
            changes = [f"{count} line{'s' if count != 1 else ''} changed"]
            if draft.merges:
                n = len(draft.merges)
                changes.append(f"{n} merged phrase{'s' if n != 1 else ''}")
            shifted = sum(draft.owners[i] == i for i in draft.retimed)
            if shifted:
                changes.append(f"{shifted} retimed")
            if draft.manual:
                changes.append(f"{len({draft.owners[i] for i in draft.manual})} edited by hand")
            msg.setText("   ·   ".join(changes))
        elif not review.rows:
            msg.setText(f"All {stats['words']} lead words match. No fixes needed.")
        elif local_text is not None:
            msg.setText(f"Second transcript   ·   {len(review.rows)} differences   ·   {count} chosen")
        elif not review.aligned:
            msg.setText("Too few matching words for automatic fixes. Check the song, version and repeats.")
        else:
            score = f"Text match {stats['before']:.1%}"
            if count:
                after = max(0, 1 - (stats["differences"] - count) / stats["words"])
                score += f" → {after:.1%} with fixes"
            total = f"{stats['words']} lead words"
            if stats.get("repeats"):
                total += f" · {stats['repeats']} repeat" + ("s" if stats["repeats"] > 1 else "")
            msg.setText(f"{score}   ·   {total}")
        selection()

    def choose(choice, advance=False, *, reset_all=False):
        nonlocal preview, decisions
        review = grid.review
        items = review.rows if reset_all else grid.selected()
        if not items:
            return
        if not reset_all and any(r["line"] in draft.manual for r in items):
            detail.setText("Use Reset line in Result to change the choices on a hand-edited line.")
            return
        if choice == "provided":
            places = review.destinations(items)
            if places == {}:
                detail.setText("Select missing words for one line at a time to choose their timing.")
                return
            if places:
                menu = QMenu(d)
                menu.addSection("Where should the missing words go?")
                for side, place in places.items():
                    label = "End of" if side == "previous" else "Start of"
                    line = place["excerpt"]
                    if len(line) > 46:
                        line = "…" + line[-45:] if side == "previous" else line[:45] + "…"
                    option = menu.addAction(f"{label} {place['cue']}    ·    " + line.replace("&", "&&"))
                    option.setData(side)
                action = menu.exec(use.mapToGlobal(use.rect().topLeft()))
                menu.deleteLater()
                if action is None:
                    return
                choice = action.data()
                if places[choice]["line"] in draft.manual:
                    detail.setText("That line was edited by hand. Reset it or type the missing words in Result.")
                    return
        move = advance and len(items) == 1 and pane_range is None
        try:
            preview = review.choose(items, choice)
        except ValueError as exc:
            detail.setText(str(exc))
            return
        decisions = review.decisions()
        label = "reset choices" if reset_all else "word choice" if len(items) == 1 else "word choices"
        history.record(review, draft, label, row=items[0]["order"])
        pair.set_preview(preview[0], review.rows)
        for row in items:
            grid.update_choice(row)
        if len(items) == 1 and pane_range is None:
            pair.follow(items[0]["line"], offset=word_offset(items[0]))
        refresh_summary()
        if move:
            grid.review_next()

    def new_lyrics():
        """Return to the paste/file step without applying the pending review."""
        nonlocal draft, paused_review
        timer.stop()
        hear.stop()
        if grid.review is not None:
            row = grid.currentRow() if grid.selected() else -1
            paused_review = (ref.toPlainText(), local_text, decisions, draft, row, history)
        ref.find.clear()
        # A replacement comparison starts with the project's lyrics. Word
        # choices, hand edits and timing from the old review stay together.
        pair.follow(None)
        draft = pair.draft = lyric_reference.TimedDraft(text)
        pair.set_preview(text, [])
        pair.result.document().clearUndoRedoStacks()
        grid.manual.clear()
        kept_lines.clear()
        ref.loaded = False
        ref.clear()
        ref.setFocus()

    def resume_review():
        nonlocal paused_review, local_text, decisions, draft
        if paused_review is None or running:
            return
        supplied, local_text, decisions, draft, row, saved_history = paused_review
        paused_review = None
        pair.draft = draft
        ref.setPlainText(supplied)
        check(restore_history=saved_history)
        if 0 <= row < grid.rowCount():
            grid.focus_difference(row)
        pair.result.setFocus()

    def reset(*, pending=False):
        nonlocal local_text, decisions, preview, pane_range
        timer.stop()
        pane_range = None
        hear.stop()
        if local_text is not None and ref.toPlainText() != local_text:
            local_text = None
            decisions = {}
        if not ref.toPlainText().strip():
            decisions = {}
        ref.heading.setText("Second transcript" if local_text is not None else "Provided lyrics")
        ref.heading.setToolTip("Another automatic reading of the isolated vocals." if local_text is not None
                               else "Paste the lyrics or open TXT, LRC, SRT or WebVTT.")
        ref.setAccessibleName(ref.heading.text())
        preview = (text, 0, None)
        grid.populate(None)
        update_history()
        if not pending:
            show_results(False)
        next_btn.hide()
        reset_btn.hide()
        close.setText("Close")
        can_resume = paused_review is not None and not ref.toPlainText().strip()
        resume.setVisible(can_resume)
        compare_btn.setVisible(local_text is None and not can_resume)
        msg.setText("Comparing lyrics…" if pending else hint)
        automatic.setText("Apply fixes")
        automatic.setEnabled(False)
        automatic.hide()
        transcribe.setVisible(bool(can_read) and (running or not ref.toPlainText().strip()))
        transcribe.setEnabled(running or not ref.toPlainText().strip())
        selection()

    def edited():
        reset(pending=bool(ref.toPlainText().strip()))
        if ref.toPlainText().strip() and local_text is None:
            timer.start(350)

    def check(*, automatic_check=False, restore_history=None):
        nonlocal preview, decisions, paused_review, history
        # A pause while typing should not replace the editor under the user's fingers.
        open_review = (not automatic_check or ref.loaded or not ref.document().isUndoAvailable()
                       or pages.currentWidget() is pair)
        ref.loaded = False
        reset(pending=True)
        try:
            plan = lyric_reference.compare(ref.toPlainText(), text, locate=True)
        except ValueError as exc:
            show_results(False)
            msg.setText(str(exc))
            return
        paused_review = None
        review = lyric_reference.Review(text, plan, second_reading=local_text is not None, previous=decisions)
        if kept_lines:
            # A typed line can introduce new differences. On reopening this
            # exact comparison, don't offer to auto-correct it back again.
            for row in review.rows:
                if row["line"] in kept_lines:
                    review.set_choice(row, "current")
            kept_lines.clear()
        try:
            preview = review.preview()
        except ValueError:
            preview = review.choose(review.rows, None)
        decisions = review.decisions()
        history = restore_history or lyric_reference.ReviewHistory(review, draft)
        history.typing = None
        compare_btn.hide()
        pair.set_preview(preview[0], review.rows)
        pair.follow(next(iter(draft.cues()), None))
        show_results(True, reviewing=open_review, differences=bool(review.rows))
        grid.manual = set(draft.manual)
        grid.populate(review)
        refresh_summary()

    def idle():
        nonlocal running
        running = False
        ref.setReadOnly(False)
        open_file.setEnabled(True)
        transcribe.setText("Transcribe vocals")
        transcribe.setEnabled(not ref.toPlainText().strip())
        compare_btn.setEnabled(True)
        resume.setEnabled(True)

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

    def halt_reader():
        if reader.state() != QProcess.ProcessState.NotRunning:
            # The GPU decoder is a child of the Python reader.
            host.stop_group(reader)
            if not reader.waitForFinished(1200):
                host.stop_group(reader, force=True)
                reader.waitForFinished(600)

    def listen():
        nonlocal running, reader_error, scratch
        if running:
            idle()
            halt_reader()
            msg.setText("Stopped transcription. The current lyrics are unchanged.")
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
        open_file.setEnabled(False)
        compare_btn.setEnabled(False)
        resume.setEnabled(False)
        transcribe.setText("Stop transcription")
        msg.setText("Starting the local lyric reader…")
        host.start_group(
            reader, interpreter, ["-B", "-u", str(Path(word_listen.__file__)), str(voice), backend]
        )

    def cleanup():
        timer.stop()
        idle()
        halt_reader()
        hear.stop()

    def remember(target, picks, edited=()):
        if parent is not None and local_text is None:
            parent.lyricChoices = ((target.rstrip("\r\n"), ref.toPlainText(), picks, set(edited))
                                   if picks or edited else None)

    def apply():
        final = draft.result() if draft.changed else preview
        if final[1]:
            result.append(final)
        kept = {}
        for (key, occurrence), choice in decisions.items():
            if choice == "current":
                index = draft.output_index(key[0]) if key[0] is not None else None
                kept[((index, *key[1:]), occurrence)] = choice
        remember(final[0], kept, {draft.output_index(i) for i in draft.manual})
        d.accept()

    def locate():
        if draft.changed:
            detail.setText("Apply your result first to keep your words and timing.")
            return
        choices = grid.selected()
        if len(choices) == 1 and choices[0]["line"] is not None:
            remember(text, decisions)
            result.append((text, 0, choices[0]["line"]))
            d.accept()

    row = QHBoxLayout()
    if not tracks and isolated:
        tracks = [("Original vocals", str(voice))]
    hear = ReviewAudio(d, tracks, player, msg.setText)
    row.addWidget(hear)
    jump = button("Go to line", locate)
    row.addWidget(jump)
    keep = ChoiceButton("Keep current", lambda: choose("current", advance=True))
    use = ChoiceButton("Use provided", lambda: choose("provided", advance=True))
    row.addWidget(keep)
    row.addWidget(use)
    row.addStretch()
    close = button("Close", d.reject)
    row.addWidget(close)
    compare_btn = button("Compare text", check)
    status.addWidget(compare_btn)
    resume = button("Resume review", resume_review, "ghost")
    resume.setToolTip("Return to your previous lyrics and pending changes.")
    status.addWidget(resume)
    reset_btn = button("Reset choices", lambda: choose(None, reset_all=True), "quiet")
    reset_btn.setToolTip("Restore the suggested choices. Backspace resets selected rows in the table.")
    status.addWidget(reset_btn)
    def review_next():
        if pages.currentWidget() is ref:
            view(True)
        grid.review_next()
        grid.setFocus()

    next_btn = button("Review next", review_next, "ghost")
    next_btn.setToolTip("Jump to the next word waiting for a choice.")
    status.addWidget(next_btn)
    automatic = button("Apply fixes", apply, "primary")
    row.addWidget(automatic)
    outer.addLayout(row)
    grid.itemSelectionChanged.connect(select_difference)
    grid.pick.connect(choose)
    grid.locate.connect(locate)
    grid.editTime.connect(lambda i: edit_phrase(False, i))
    pair.timeRequested.connect(lambda i: edit_phrase(False, i))
    pair.selected.connect(pick_line)
    pair.rangePicked.connect(pick_range)
    pair.edited.connect(typed)
    pair.warning.connect(detail.setText)
    timer.timeout.connect(lambda: check(automatic_check=True))
    ref.textChanged.connect(edited)
    reader.readyReadStandardOutput.connect(read)
    reader.finished.connect(ended)
    reader.errorOccurred.connect(ended)
    reset()
    if getattr(parent, "lyricReference", ""):
        ref.setPlainText(parent.lyricReference)
        saved = getattr(parent, "lyricChoices", None)
        if saved and saved[:2] == (text.rstrip("\r\n"), ref.toPlainText()):
            decisions = saved[2]
            kept_lines.update(saved[3])
        check()
    (pair.result if pages.currentWidget() is pair else ref).setFocus()
    try:
        accepted = ui.present(d, "Match lyrics") == QDialog.DialogCode.Accepted
    finally:
        cleanup()
        if local_text is None and parent is not None:
            parent.lyricReference = ref.toPlainText()
        d.deleteLater()
    if accepted and result:
        return result[0]
    return None
