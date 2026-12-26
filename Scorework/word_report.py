"""Listening positions and independent local checks on an existing edit."""

import json

from PyQt6.QtCore import QProcess, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QHeaderView,
    QDialog,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTableWidgetItem,
    QAbstractItemView,
)

from word_dialog import button, note, table
import word_phones
from word_wave import time_text
import setup_dialog
import studio_ui as ui
import word_audit
import word_edits
import word_fit
import stem_audio


def score(value):
    return f"{value:.3f}" if isinstance(value, (int, float)) else "—"


def mix_status(result):
    if not isinstance(result, dict) or "mix" not in result:
        return "—"
    return "Heard" if result.get("mix") else "Check"


def describe(result):
    if not isinstance(result, dict) or "mix" not in result:
        return "No check"
    found = [
        title
        for key, title in (("mix", "mix"), ("vocal", "vocals"), ("alone", "word alone"))
        if result.get(key)
    ]
    return "Heard in " + ", ".join(found) if found else "Not confirmed"


class EditReport(QDialog):
    def __init__(self, parent, session, name, app, interpreter, script, selected=None):
        super().__init__(parent)
        self.setWindowTitle("Review edits")
        screen = self.screen().availableGeometry()
        self.resize(min(935, screen.width() - 45), min(580, screen.height() - 60))
        self.session = session
        self.name = name
        self.interpreter = interpreter
        self.script = script
        self.process = None
        self.pending = b""
        self.report = None
        self.result_index = None
        data, *_ = word_audit.paths(session, name)
        self.changes = data["changes"]
        self.retake_requested = False
        current = stem_audio.generated(session)
        self.can_retake = bool(
            current
            and current.name == data["base"]
            and (current / "Lyrics.lrc").is_file()
            and (current / "Arrangement.json").is_file()
        )
        if not self.changes:
            raise ValueError("No saved changes to review.")
        self.rows = [{} for _ in self.changes]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(17, 17, 17, 16)
        layout.setSpacing(10)
        head = QHBoxLayout()
        self.title = note(name + "   ·   " + data["base"])
        self.title.setObjectName("head")
        head.addWidget(self.title, 1)
        self.recheck = button("Check saved audio", self.check, "ghost")
        self.recheck.setToolTip(
            "Verify every frame. Run a second local recognition and speaker check when available. May take several minutes on CPU."
        )
        head.addWidget(self.recheck)
        layout.addLayout(head)
        self.status = note(
            "Select a change to listen to it. Check saved audio runs a second check on the finished mix."
        )
        layout.addWidget(self.status)
        self.grid = table(
            ["Time", "Change", "Mix", "Recheck", "EQ fit", "Voice", "Context", "Level Δ"]
        )
        self.grid.setAccessibleName("Checks on edited words and pitches")
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.setRowCount(len(self.changes))
        header = self.grid.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setMinimumSectionSize(72)
        header.setMaximumSectionSize(390)
        for j, text in enumerate(
            [
                "Start of the changed word",
                "The original word and its replacement, plus any lead pitch changes",
                "Whisper large-v3-turbo during rendering, with the full band",
                "Separate Whisper medium.en check of the saved full mix",
                "WavLM cosine used for the vocal EQ",
                "Separate WeSpeaker cosine for the changed vocal only",
                "WeSpeaker cosine including 1.30 s before and 1.18 s after the word",
                "Mean absolute change in full-mix level in 100 ms windows",
            ]
        ):
            self.grid.horizontalHeaderItem(j).setToolTip(text)
        for i in range(len(self.changes)):
            self.fill(i)
        layout.addWidget(self.grid, 1)
        self.overview = note("")
        layout.addWidget(self.overview)
        panel = QWidget()
        explanation = QVBoxLayout(panel)
        explanation.setContentsMargins(2, 0, 8, 2)
        self.details = note("")
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        explanation.addWidget(self.details)
        explanation.addWidget(ui.rule())
        explanation.addWidget(note(
            "Mix and Recheck use local speech recognition. EQ fit measures the vocal tone during "
            "rendering with WavLM. Voice compares the saved word with the original using WeSpeaker "
            "and needs at least 0.37 seconds. Context includes nearby singing. The scores are cosine "
            "similarities and depend on length and harmonies. Level Δ shows the average change in "
            "volume over 100 ms intervals."
        ))
        self.analysis = ui.scroll(panel)
        self.analysis.setMaximumHeight(175)
        self.analysis.setAccessibleName("Voice and mix details")
        self.disclosure = ui.Disclosure("Voice and mix details", self.analysis)
        self.disclosure.toggled.connect(self.show_metrics)
        self.show_metrics(False)
        layout.addWidget(self.disclosure)
        layout.addWidget(self.analysis)
        layout.addWidget(ui.rule())
        self.retake = button("Retake word", self.retry)
        self.retake.setToolTip(
            "Reopen this word in Timing and preview. Try a new delivery while keeping other changes from this version."
        )
        self.grid.currentCellChanged.connect(self.select)
        self.grid.cellActivated.connect(self.jump)
        self.grid.setCurrentCell(
            selected
            if type(selected) is int and 0 <= selected < len(self.changes)
            else 0,
            1,
        )
        self.grid.selectRow(self.grid.currentRow())
        row = QHBoxLayout()
        self.summary = note(
            "“Check” means the words weren’t confirmed. A dash means no result."
        )
        row.addWidget(self.summary, 1)
        row.addWidget(button("Close", self.reject))
        row.addWidget(self.retake)
        row.addWidget(button("Jump to word", self.jump, "primary"))
        layout.addLayout(row)
        cached = word_audit.saved(session, name, app)
        if cached:
            self.complete(cached)

    def show_metrics(self, visible):
        for column in range(4, self.grid.columnCount()):
            self.grid.setColumnHidden(column, not visible)

    def fill(self, i):
        p = self.changes[i]
        info = self.rows[i]
        manual = p.get("line_check") or p.get("recognized")
        second = info.get("recognition")
        change = str(p.get("old", ""))
        if not p.get("pitch_only"):
            change += " → " + str(p.get("new", ""))
        steps = word_edits.pitch_label(p)
        if steps:
            change += "   " + steps
        delta = p.get("flow", {}).get("mean_absolute_db")
        fields = [
            time_text(word_edits.audible_span(p)[0]),
            change,
            mix_status(manual),
            mix_status(second),
            score(p.get("voice_fit")),
            score(info.get("word")),
            score(info.get("context")),
            f"{delta:.2f} dB" if delta is not None else "—",
        ]
        for col, text in enumerate(fields):
            cell = QTableWidgetItem(text)
            if col != 1:
                cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            tip = {1: change, 2: describe(manual), 3: describe(second)}.get(col)
            cell.setToolTip(tip or self.grid.horizontalHeaderItem(col).toolTip())
            if col in (2, 3) and text != "—":
                cell.setForeground(QColor("#7de1c2" if text == "Heard" else "#ffca82"))
            self.grid.setItem(i, col, cell)
        self.grid.setRowHeight(i, 36)

    def select(self, i, *args):
        if not 0 <= i < len(self.changes):
            return
        p = self.changes[i]
        self.retake.setVisible(self.can_retake and not p.get("pitch_only"))
        a, b = word_edits.audible_span(p)
        self.overview.setText(
            f"{time_text(a)} – {time_text(b)}    ·    {self.grid.item(i, 1).text()}"
        )
        self.analysis.verticalScrollBar().setValue(0)
        status = [time_text(a) + " – " + time_text(b), f"{b - a:.3f} s"]
        if p.get("applied_ms"):
            status.append(word_edits.rhythm_label(p["applied_ms"]))
            if p.get("applied_ms") != word_edits.rhythm(p):
                status.append("Limited by available room")
            if p.get("sung_to_length"):
                status.append("Sung to new timing")
            if p.get("voice_fit") is not None:
                status.append("Fit uses retimed reference")
        if p.get("pitch_only"):
            status.append("Same words" if p.get("applied_ms") else "Lead pitch only")
        elif p.get("pronounce"):
            status.append("Sing " + word_phones.display(p["pronounce"]))
        if not p.get("pitch_only"):
            if p.get("mix_balance") in word_edits.BALANCES:
                status.append(word_edits.BALANCES[p["mix_balance"]])
                if fit := p.get("balance_fit"):
                    status.append(f"Vocal {fit['change_db']:+.1f} dB")
                    if fit.get("stereo"):
                        status.append("Matched stereo harmonies")
                    if fit.get("soft_attack"):
                        status.append("Softened entrance")
                    if fit.get("amount", 1) < 1:
                        status.append("Reduced adjustment for clarity")
                    if "center_mix" in fit:
                        status.append("Gentler EQ to preserve the singer’s tone")
                elif p["mix_balance"] != "raw":
                    status.append("Kept original edit")
            if controls := word_edits.fine_summary(p):
                status.append(controls)
            if p.get("lyric_fit"):
                status.append(word_fit.short(p["lyric_fit"]))
            if word_edits.diction(p) != "en":
                status.append(
                    word_edits.DICTION[word_edits.diction(p)] + " pronunciation"
                )
            if p.get("letter_choice"):
                status.append("The letter check helped choose between similar takes")
            if not word_edits.check_english(p):
                status.append("English word check skipped")
            sample = p.get("sample_info")
            if sample:
                status.append(
                    ("Voice" if sample["mode"] == "voice" else "Pronunciation")
                    + " · "
                    + sample["name"]
                )
                if sample["mode"] == "voice" and sample["origin"] == "isolated":
                    status.append("Uses the isolated vocal recording")
            if p.get("guide_used") != "recording":
                status.append(
                    word_edits.GUIDES.get(p.get("guide_used", "notes"), "Auto guide")
                )
            if p.get("lower_reference_time") is not None:
                status.append(
                    "Lower part from repeat at " + time_text(p["lower_reference_time"])
                )
            elif p.get("lower_register"):
                status.append("Separate lower melody")
            if p.get("direct_shout"):
                status.append("Natural shout")
            if p.get("early_release_ms"):
                status.append(
                    f"Earlier consonant release {abs(p['early_release_ms'])} ms"
                )
            if p.get("guide_take"):
                status.append(f"Auto take {p['guide_take']}")
            elif p.get("take", 1) != 1:
                status.append(f"Take {p['take']}")
            if p.get("delivery_used") in word_edits.TECHNIQUES:
                prefix = "Auto · " if word_edits.voicing(p) == "auto" else ""
                status.append(prefix + word_edits.TECHNIQUES[p["delivery_used"]])
            elif p.get("voicing", "auto") != "auto":
                status.append(word_edits.VOICINGS.get(p["voicing"], "Custom blend"))
        if p.get("full_release"):
            status.append("Extended consonant")
        if p.get("delay_ms"):
            status.append(f"Echo {p['delay_ms']:.0f} ms")
        if p.get("kept_from"):
            status.append("Kept from " + str(p["kept_from"]))
        elif p.get("reused_tone") or p.get("reused_words"):
            label = (
                "EQ and lyric check"
                if p.get("reused_tone") and p.get("reused_words")
                else "EQ"
                if p.get("reused_tone")
                else "lyric check"
            )
            status.append(f"Reused {label} on identical audio")
        if p.get("guide_error") and p.get("guide_used") == "notes":
            status.append("Automatic fallback")
        if p.get("level_before"):
            status.append("Vocal level adjusted")
        if p.get("projected"):
            status.append("Shouted vocal")
        if p.get("syllable_checks"):
            status.append("Adjusted pitch within word")
        gap = p.get("syllable_gap") or {}
        if "previous_ms" in gap and "offset_ms" in gap:
            shift = abs(gap["previous_ms"] - gap["offset_ms"])
            status.append(f"Adjusted syllable timing by {shift} ms")
        if gap.get("early_or_late"):
            status.append("Check syllable timing")
        if p.get("melody_check") and not p.get("pitch_steps"):
            m = p["melody_check"]
            status.append(
                f"Within 1 semitone on {m['within']} of {m['frames']} shared voiced frames"
                + (" (octaves together)" if m.get("octaves") else "")
            )
            if "register_within" in m:
                status.append(
                    f"{m['register_within']} of {m['frames']} also match in the same octave"
                )
        if p.get("delivery"):
            m = p["delivery"]
            status.append(f"Vocal energy timing difference {m['timing_ms']:.0f} ms")
            if p.get("accent_fit"):
                status.append("Matched accents to the original")
        if p.get("upper_fit"):
            status.append("Matched the upper harmony on held vowels")
        if p.get("harmony_fit"):
            status.append("Matched the pitches of held harmonies")
        if p.get("register_check"):
            tuning = p["register_check"]
            status.append(
                f"Guide pitch error {tuning['before']:.1f} → {tuning['after']:.1f} semitones"
            )
            if tuning.get("method") == "voiced cycles":
                status.append("Vowels retuned")
        if p.get("reviewed"):
            status.append("Reviewed timing")
        status.append(
            "Mix level change unavailable"
            if not p.get("flow")
            else f"Mix range {p['flow'].get('low_db', 0.0):+.2f} to {p['flow'].get('high_db', 0.0):+.2f} dB"
        )
        msg = "    ·    ".join(status)
        if not p.get("pitch_only"):
            msg += (
                "\nDuring render   "
                + describe(p.get("line_check") or p.get("recognized"))
                + "      ·      Saved audio   "
                + describe(self.rows[i].get("recognition"))
            )
        self.details.setText(msg)

    def complete(self, result):
        try:
            rows = result["cuts"]
            audio = result["audio"]
            if len(rows) != len(self.changes) or not all(
                isinstance(item, dict) for item in rows
            ):
                raise ValueError
            self.rows = rows
            for i in range(len(rows)):
                self.fill(i)
            self.select(self.grid.currentRow())
            same = audio.get("band_preserved")
            self.status.setText(
                "   ·   ".join(
                    [
                        "Band preserved" if same else "Check the band level",
                        f"{int(audio['frames']):,} stereo frames checked",
                        f"{int(audio['outside']):,} changed outside the cuts and releases",
                    ]
                )
            )
            self.status.setStyleSheet(
                "color:" + ("#80e2c2" if same and not audio["outside"] else "#ffca82")
            )
            hits = [
                r["recognition"]["mix"]
                for r in rows
                if isinstance(r.get("recognition"), dict)
            ]
            summary = (
                f"Whisper medium.en heard {sum(hits)} of {len(hits)} changes in the mix."
                if hits
                else "No second lyric check."
            )
            if not result.get("speaker"):
                summary += " No local speaker check."
            if result.get("temporary"):
                summary += " Review could not be cached."
            self.summary.setText(summary)
            self.report = result
            self.recheck.hide()
        except (ValueError, TypeError, KeyError, AttributeError):
            self.status.setText("Saved review is incomplete. Check the audio again.")

    def retry(self):
        i = self.grid.currentRow()
        if (
            self.can_retake
            and 0 <= i < len(self.changes)
            and not self.changes[i].get("pitch_only")
        ):
            self.retake_requested = True
            self.jump()

    def jump(self, *args):
        i = self.grid.currentRow()
        if 0 <= i < len(self.changes):
            self.result_index = i
            self.accept()

    def check(self):
        if self.process is not None:
            self.stop()
            self.status.setText("Review stopped. The saved audio is unchanged.")
            return
        packs = ["review"]
        if any(word_edits.check_english(p) for p in self.changes):
            packs.append("lyrics")
        if not setup_dialog.require(self, "Check saved audio", packs):
            return
        self.status.setText("Starting the local check…")
        self.recheck.setText("Stop check")
        self.pending = b""
        self.process = proc = QProcess(self)
        self.failure = ""

        def read():
            if self.process is not proc:
                return
            self.pending += bytes(proc.readAllStandardOutput())
            while b"\n" in self.pending:
                line, self.pending = self.pending.split(b"\n", 1)
                try:
                    d = json.loads(line)
                    if "status" in d:
                        self.status.setText(d["status"])
                    if "row" in d:
                        i = d["row"]
                        self.rows[i] = d["item"]
                        self.fill(i)
                        self.select(self.grid.currentRow())
                    if "report" in d:
                        self.complete(d["report"])
                    if "error" in d:
                        self.failure = d["error"]
                except (ValueError, TypeError, KeyError, IndexError):
                    continue

        def ended(*args):
            if self.process is not proc:
                return
            read()
            if self.report is None:
                self.status.setText(
                    self.failure
                    or "The local check failed. Verify the saved vocal tracks and installed models."
                )
            self.stop()

        proc.readyReadStandardOutput.connect(read)
        proc.finished.connect(ended)
        proc.errorOccurred.connect(ended)
        proc.start(
            str(self.interpreter),
            ["-B", "-u", str(self.script), str(self.session), self.name],
        )

    def stop(self):
        proc, self.process = self.process, None
        if proc:
            if proc.state() != QProcess.ProcessState.NotRunning:
                proc.kill()
                proc.waitForFinished(800)
            proc.deleteLater()
        self.recheck.setText("Check saved audio")

    def done(self, result):
        self.stop()
        super().done(result)
