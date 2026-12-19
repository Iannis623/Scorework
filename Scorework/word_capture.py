"""Private, bounded word recordings. The microphone starts only on Record."""

from array import array
import base64
import json
from pathlib import Path
import setup_dialog
import studio_ui as ui
import shutil
import sys

from PyQt6.QtCore import QProcess, QTimer, Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
import word_edits as we
import word_samples as ws
import platform_support as host
from word_wave import CutWave, peaks

APP = host.app_dir()
PY = host.interpreter(APP)
WORKER = Path(__file__).with_name("word_sample_io.py")
R = ws.RATE
FILES = (
    "Audio (*.wav *.flac *.mp3 *.m4a *.aac *.ogg *.opus *.aif *.aiff *.wma "
    "*.mp4 *.webm *.mov *.mkv *.WAV *.FLAC *.MP3 *.M4A);;All files (*)"
)


def label(text="", style="sub", wrap=True):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(style)
    item.setWordWrap(wrap)
    return item


def button(text, action, style="small"):
    item = QPushButton(text)
    item.setAutoDefault(False)
    item.setObjectName(style)
    item.setCursor(Qt.CursorShape.PointingHandCursor)
    item.clicked.connect(lambda _: action())
    return item


def row(*items):
    layout = QHBoxLayout()
    for item in items:
        if item is None:
            layout.addStretch()
        else:
            layout.addWidget(item)
    return layout


def choice(items, name):
    box = QComboBox()
    box.setAccessibleName(name)
    for k, v in items.items():
        box.addItem(v, k)
    return box


def seconds(name, max_time=12):
    item = QDoubleSpinBox()
    item.setDecimals(3)
    item.setRange(0, max_time)
    item.setKeyboardTracking(False)
    item.setSingleStep(0.01)
    item.setSuffix(" s")
    item.setAccessibleName(name)
    item.setMinimumWidth(114)
    return item


def b64(data):
    return base64.b64encode(data).decode("ascii")


class Job:
    """One running operation per window. Closing discards unfinished results."""

    def __init__(self, parent, root, base):
        self.parent, self.root, self.base = parent, Path(root), base
        self.proc = None
        self.timer = QTimer(parent)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.timeout)
        self.failed = None

    def start(self, data, success, failed):
        self.stop()
        p = self.proc = QProcess(self.parent)
        env = p.processEnvironment().systemEnvironment()
        env.remove("PYTHONPATH")
        env.insert("HF_HUB_OFFLINE", "1")
        env.insert("TRANSFORMERS_OFFLINE", "1")
        env.insert("OMP_NUM_THREADS", "6")
        env.insert("OPENBLAS_NUM_THREADS", "1")
        p.setProcessEnvironment(env)
        self.failed = failed

        def done(*_):
            if self.proc is not p:
                return
            self.proc = None
            self.timer.stop()
            p.deleteLater()
            try:
                lines = bytes(p.readAllStandardOutput()).splitlines()
                if not lines or p.exitCode() != 0:
                    raise ValueError
                result = json.loads(lines[-1])
                if not isinstance(result, dict):
                    raise ValueError
            except (ValueError, TypeError):
                failed(
                    "Couldn’t load that take. Check the audio and local vocal tools."
                )
                return
            if result.get("error"):
                failed(str(result["error"])[:280])
            else:
                success(result)

        p.errorOccurred.connect(
            lambda err: done() if err == QProcess.ProcessError.FailedToStart else None
        )
        p.finished.connect(done)
        p.start(str(PY), ["-Bu", str(WORKER)])
        p.write(json.dumps(dict(data, root=str(self.root), base=self.base)).encode())
        p.closeWriteChannel()
        self.timer.start(240000 if data["op"] == "tts" else 60000)

    def timeout(self):
        if self.proc:
            self.stop()
            self.failed(
                "The recording took too long to prepare. Try a shorter selection."
            )

    def stop(self):
        self.timer.stop()
        p, self.proc = self.proc, None
        if p:
            p.kill()
            p.waitForFinished(700)
            p.deleteLater()


class Player:
    def __init__(self, parent, failed, playing):
        self.parent, self.failed, self.playing = parent, failed, playing
        self.proc = None

    def stop(self):
        p, self.proc = self.proc, None
        if p:
            p.kill()
            p.waitForFinished(450)
            p.deleteLater()
            self.playing(False)

    def toggle(self, pcm):
        if self.proc:
            self.stop()
            return
        if not pcm:
            return
        p = self.proc = QProcess(self.parent)

        def done(*_):
            if p is not self.proc:
                return
            self.proc = None
            p.deleteLater()
            self.playing(False)
            if p.exitCode() != 0 or p.error() == QProcess.ProcessError.FailedToStart:
                self.failed("Can’t play this recording. Check the audio output.")

        p.finished.connect(done)
        p.errorOccurred.connect(
            lambda err: done() if err == QProcess.ProcessError.FailedToStart else None
        )
        self.playing(True)
        p.start(
            host.media("ffplay"),
            [
                "-loglevel",
                "error",
                "-nostats",
                "-nodisp",
                "-autoexit",
                "-f",
                "wav",
                "-i",
                "pipe:0",
            ],
        )
        p.write(ws.wav(pcm))
        p.closeWriteChannel()


def recorder():
    if host.WINDOWS:
        return [str(PY), "-I", "-B", "-u", str(WORKER.with_name("record_windows.py"))]
    if shutil.which("pw-cat"):
        return [
            "pw-cat",
            "--record",
            "--raw",
            "--rate=44100",
            "--channels=1",
            "--format=s16",
            "-",
        ]
    return ["parec", "--raw", "--format=s16le", "--rate=44100", "--channels=1"]


class Microphone:
    """No temporary device recordings on disk. Limit size as well as time."""

    def __init__(self, parent, progress, finished, failed):
        self.parent = parent
        self.progress, self.finished, self.failed = progress, finished, failed
        self.proc = None
        self.raw = bytearray()
        self.timer = QTimer(parent)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.finish)

    def start(self):
        if self.proc:
            return
        self.raw.clear()
        cmd = recorder()
        p = self.proc = QProcess(self.parent)
        p.readyReadStandardOutput.connect(lambda: self.read(p))
        p.errorOccurred.connect(
            lambda err: (
                self.lost(p) if err == QProcess.ProcessError.FailedToStart else None
            )
        )
        p.finished.connect(lambda *_: self.lost(p))
        p.start(cmd[0], cmd[1:])
        # PortAudio may need a moment to initialize the default input. Start
        # the recording deadline with the first audio, keeping a startup cap.
        self.timer.start(6000 if host.WINDOWS else ws.MAX_SEC * 1000 + 450)

    def read(self, p):
        if p is not self.proc:
            return
        maximum = ws.MAX_SEC * R * 2
        data = bytes(p.readAllStandardOutput())[: maximum - len(self.raw)]
        if host.WINDOWS and data and not self.raw:
            self.timer.start(ws.MAX_SEC * 1000 + 450)
        self.raw.extend(data)
        y = array("h")
        y.frombytes(data[: len(data) // 2 * 2])
        if sys.byteorder != "little":
            y.byteswap()
        peak = max((abs(t) for t in y), default=0) / 32768
        self.progress(len(self.raw) / (R * 2), peak)
        if len(self.raw) >= maximum:
            # Leave readyRead before shutting the input down.
            self.timer.start(0)

    def lost(self, p):
        if p is not self.proc:
            return
        self.read(p)
        if len(self.raw) >= ws.MAX_SEC * R * 2:
            self.finish()
            return
        self.stop()
        self.failed(
            "Couldn’t read the default microphone. Check the input or choose an audio file."
        )

    def stop(self):
        self.timer.stop()
        p, self.proc = self.proc, None
        if p:
            p.kill()
            p.waitForFinished(500)
            p.deleteLater()
        self.raw.clear()

    def finish(self):
        if not self.proc:
            return
        data = bytes(self.raw[: len(self.raw) // 2 * 2])
        self.stop()
        if len(data) < 2 * R * ws.MIN_SEC:
            self.failed(
                "Record at least a tenth of a second. Check your microphone input."
            )
        else:
            self.finished(data)


def stamp(pos):
    return f"{int(pos) // 60}:{pos % 60:05.2f}"


def format_source(p, phrases=False):
    return (
        f"{stamp(p['start'])}   "
        + ("" if phrases else f"{ws.spelling(p)}   ·   ")
        + p["line"][:110]
    )


class Capture(QDialog):
    """Preview and trim one value before assigning it to any word."""

    def __init__(self, parent, root, base, op, targets, sources, file=None):
        super().__init__(parent)
        self.op, self.targets, self.sources, self.file = op, targets, sources, file
        self.job = Job(self, root, base)
        self.player = Player(self, self.error, self.playing)
        self.mic = Microphone(self, self.level, self.mic_data, self.error)
        self.pcm = b""
        self.origin = op
        self.offset = 0.0
        self.entry = None
        self.a = self.b = 0
        self.heard = []
        self.busy = False
        self.original = ws.label(targets[0])
        self.same = len({ws.key(p)[3] for p in targets}) == 1
        self.setWindowTitle(
            "Scorework  ·  "
            + dict(
                mic="Record word",
                file="Add audio file",
                song="Pick from song",
                tts="Qwen speech",
            )[op]
        )
        self.resize(790, 610 if op in ("song", "tts") else 540)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(9)
        self.controls = QWidget()
        self.controls.setObjectName("clear")
        self.setProperty("scrollableBody", True)
        outer.addWidget(ui.scroll(self.controls), 1)
        layout = QVBoxLayout(self.controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        count = len(targets)
        title = (
            self.original[:52] + "  ·  " + stamp(targets[0]["start"])
            if count == 1
            else f"{count} selected words"
        )
        layout.addWidget(label(title, "head"))
        self.word = QLineEdit(self.original if self.same else "")
        self.word.setMaxLength(80 if op == "tts" else 120)
        self.word.setPlaceholderText("Word or short phrase in the recording")
        self.word.setAccessibleName("Recorded word")
        self.replace = QCheckBox("Also replace lyric text")
        self.replace.setChecked(self.same)
        self.replace.setToolTip(
            "Change the lyric at every selected position to the text in Word."
        )
        layout.addLayout(row(label("Word", wrap=False), self.word, self.replace))
        self.recButton = button("Start recording", self.toggle_mic)
        self.window = seconds("Start of audio window", 86400)
        self.window.setSingleStep(1.0)
        self.window.setValue(0)
        if op == "mic":
            self.meter = QProgressBar()
            self.meter.setRange(0, 100)
            self.meter.setAccessibleName("Microphone level")
            self.meter.setTextVisible(False)
            self.counter = label("0.0 / 8 s", "time", False)
            layout.addLayout(row(self.recButton, self.meter, self.counter))
            self.help = label(
                "Say or sing the word into your default microphone. Recording starts when you press the button."
            )
        if op == "file":
            self.fileName = label(
                Path(file).name[:60] if file else "Choose local audio"
            )
            self.fileName.setToolTip(str(file or ""))
            layout.addLayout(
                row(
                    self.fileName,
                    button("Browse…", self.choose),
                    None,
                    label("Start", wrap=False),
                    self.window,
                    button("Load", self.fetch),
                )
            )
            self.help = label(
                "Choose a clean voice. Use Start to move through a longer file in 12-second windows."
            )
        if op in ("song", "tts"):
            self.find = ui.search_field("Find lyrics…", "Search original lyrics")
            self.find.setMaximumWidth(207)
            self.source = QComboBox()
            self.source.setAccessibleName(
                "Source line" if op == "tts" else "Source word"
            )
            self.source.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            self.source.setMinimumContentsLength(12)
            self.source.setMaxVisibleItems(12)
            self.source.setMinimumWidth(255)
            pick = row(
                label("Reference" if op == "tts" else "From", wrap=False),
                self.find,
                self.source,
            )
            pick.setStretch(2, 1)
            layout.addLayout(pick)
            self.find.textChanged.connect(self.filter)
            self.source.currentIndexChanged.connect(self.source_changed)
            if op == "song":
                self.track = choice(
                    {"generated": "Generated vocals", "isolated": "Isolated singer"},
                    "Vocal source",
                )
                self.track.currentIndexChanged.connect(self.source_changed)
                layout.addLayout(
                    row(
                        self.track,
                        button("Go to word", self.fetch),
                        None,
                        label("Start", wrap=False),
                        self.window,
                        button("Load", lambda: self.fetch(self.window.value())),
                    )
                )
                self.help = label()
            else:
                self.method = choice(
                    {
                        "best": "Auto fit",
                        "phrase": "Use line and tone",
                        "speaker": "Tone only",
                    },
                    "Voice reference",
                )
                self.method.setToolTip(
                    "Auto fit can try Tone only and two more takes for a weak English word. It keeps your selected reference line."
                )
                self.lang = choice({s: s for s in ws.LANGUAGES}, "Speech language")
                import word_fit

                if we.clean(self.original) in word_fit.dictionary(
                    APP / "models/performance/cmudict.dict"
                ):
                    self.lang.setCurrentText("English")
                self.number = QSpinBox()
                self.number.setRange(1, len(we.TAKES))
                self.number.setPrefix("Take ")
                self.number.setAccessibleName("Speech take")
                self.generate = button("Generate speech", self.fetch)
                layout.addLayout(
                    row(self.method, self.lang, self.number, None, self.generate)
                )
                self.help = label(
                    "Qwen3-TTS uses a short isolated line as a voice reference. Preview the speech before assigning it."
                )
                self.method.currentIndexChanged.connect(self.invalidate_speech)
                self.lang.currentIndexChanged.connect(self.invalidate_speech)
                self.number.valueChanged.connect(self.invalidate_speech)
        layout.addWidget(self.help)
        self.wave = CutWave(self)
        self.wave.status = {
            "mic": "Ready for a recording",
            "tts": "Enter the word, then generate speech",
            "song": "Choose a word from the song",
            "file": "Choose an audio file",
        }[op]
        self.wave.moved.connect(self.drag)
        self.wave.audition.connect(self.preview)
        layout.addWidget(self.wave)
        self.left = seconds("Selection start")
        self.right = seconds("Selection end")
        self.left.valueChanged.connect(lambda _: self.spin(0))
        self.right.valueChanged.connect(lambda _: self.spin(1))
        self.play = button("Preview", self.preview)
        self.locate = button("Find word", self.find_word)
        self.locate.setToolTip(
            "Find a single English dictionary word in this audio window. Adjust either edge after locating it."
        )
        self.locate.setVisible(op in ("mic", "file", "tts"))
        self.length = label("0.00 s", "time", False)
        layout.addLayout(
            row(
                self.play,
                label("In", wrap=False),
                self.left,
                label("Out", wrap=False),
                self.right,
                self.length,
                None,
                self.locate,
                button("Reset trim", self.reset_trim),
            )
        )
        self.mode = choice(ws.MODES, "Use recording as")
        self.mode.setCurrentIndex(
            self.mode.findData("voice" if op == "song" else "guide")
        )
        self.style = choice(ws.STYLES, "Delivery")
        self.name = QLineEdit()
        self.name.setAccessibleName("Recording name")
        self.name.setMaxLength(120)
        self.name.setMinimumWidth(130)
        layout.addLayout(
            row(label("Name", wrap=False), self.name, self.style, self.mode)
        )
        self.explain = label()
        layout.addWidget(self.explain)
        self.advanced = QWidget()
        self.advanced.setObjectName("clear")
        choices = QVBoxLayout(self.advanced)
        choices.setContentsMargins(0, 0, 0, 0)
        self.advancedToggle = ui.Disclosure("Pronunciation details", self.advanced)
        self.analyze = button("Read English sounds", self.analyze_take)
        self.phones = QLineEdit()
        self.phones.setPlaceholderText("Automatic pronunciation")
        self.phones.setAccessibleName("Optional English ARPAbet pronunciation")
        self.phones.setToolTip(
            "Leave blank for the current lyric. For a single English word you can enter sounds, e.g. P IY1 T S AH0."
        )
        self.useDetected = button(
            "Use detected", lambda: self.phones.setText(" ".join(self.heard))
        )
        self.useDetected.setEnabled(False)
        choices.addLayout(row(self.analyze, self.phones, self.useDetected))
        self.analysis = label()
        self.analysis.hide()
        choices.addWidget(self.analysis)
        layout.addWidget(self.advancedToggle)
        layout.addWidget(self.advanced)
        layout.addStretch()
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.style.currentIndexChanged.connect(self.rename)
        self.word.textChanged.connect(self.word_changed)
        self.mode_changed()
        self.status = label("Drag the handles to trim your take to 0.1–8 seconds.")
        outer.addWidget(self.status)
        self.saveBtn = button("Save and assign", self.save, "primary")
        self.cancel = button("Cancel", self.reject, "ghost")
        outer.addLayout(row(None, self.cancel, self.saveBtn))
        self.rename()
        self.enable_audio()
        if op in ("song", "tts"):
            self.filter("")
        if op == "file" and file:
            QTimer.singleShot(0, self.fetch)

    def filter(self, text):
        self.source.blockSignals(True)
        self.source.clear()
        hit = 0
        seen = set()
        for i, p in enumerate(self.sources):
            if self.op == "tts" and p["phrase"] in seen:
                continue
            show = format_source(p, self.op == "tts")
            haystack = (
                show if self.op == "tts" else ws.spelling(p) + " " + stamp(p["start"])
            )
            if text.strip().casefold() not in haystack.casefold():
                continue
            if (
                self.op == "tts" and p["phrase"] == self.targets[0]["phrase"]
            ) or ws.index(p) == ws.index(self.targets[0]):
                hit = self.source.count()
            self.source.addItem(show, i)
            seen.add(p["phrase"])
        self.source.setCurrentIndex(hit if self.source.count() else -1)
        self.source.blockSignals(False)
        self.source_changed()

    def source_changed(self, *args):
        if self.op == "tts":
            self.invalidate_speech()
            return
        self.clear()
        self.help.setText(
            "This uses audio from the original isolated vocal. Other sounds may be audible."
            if self.track.currentData() == "isolated"
            else "This copies a word from the generated vocals. Drag its edges to fine-tune the selection."
        )
        idx = self.source.currentData()
        if idx is None:
            self.status.setText(
                "No matching word. Search for part of a word or clear the search."
            )
            return
        self.word.setText(ws.spelling(self.sources[idx]))
        # Debounce searches and arrow key navigation in long songs.
        if not hasattr(self, "debounce"):
            self.debounce = QTimer(self)
            self.debounce.setSingleShot(True)
            self.debounce.timeout.connect(self.fetch)
        self.debounce.start(200)

    def invalidate_speech(self, *_):
        if self.op == "tts":
            self.clear()
            self.wave.status = "Generate speech for this word and reference"
            self.wave.update()

    def word_changed(self, *args):
        self.rename()
        self.reset_analysis()
        self.invalidate_speech()

    def rename(self, *_):
        style = (
            ws.STYLES[self.style.currentData()]
            if self.style.currentData() != "auto"
            else ws.ORIGINS.get(self.origin, "Song")
        )
        name = (self.word.text().strip() or "Word")[:72]
        if self.op == "tts":
            style += f" {self.number.value()}"
        if self.op == "song" and self.pcm:
            style += " " + stamp(self.offset + self.a / R)
        self.name.setPlaceholderText(f"{name} · {style}")

    def mode_changed(self, *args):
        guide = self.mode.currentData() == "guide"
        self.explain.setText(
            "Pronunciation follows this take’s timing and emphasis with the generated singer. English sounds are optional."
            if guide
            else "Use voice puts this recording in the song. It fits the length and adjusts pitch where the melody is clear."
        )
        self.advancedToggle.setVisible(guide)
        self.advanced.setVisible(guide and self.advancedToggle.isChecked())

    def choose(self):
        path = QFileDialog.getOpenFileName(
            self,
            "Choose audio file",
            str(Path(self.file).parent if self.file else Path.home() / "Music"),
            FILES,
        )[0]
        if path:
            self.file = path
            self.fileName.setText(Path(path).name[:60])
            self.fileName.setToolTip(path)
            self.window.setValue(0)
            self.fetch()

    def playing(self, on):
        self.play.setText("Stop" if on else "Preview")

    def selection(self):
        return self.pcm[self.a * 4 : self.b * 4]

    def valid(self):
        return bool(
            self.pcm and round(R * ws.MIN_SEC) <= self.b - self.a <= R * ws.MAX_SEC
        )

    def preview(self):
        if not self.busy and not self.mic.proc and self.valid():
            self.player.toggle(self.selection())

    def busy_state(self, busy, message):
        self.busy = busy
        self.controls.setEnabled(not busy)
        self.status.setText(message)
        self.enable_audio()

    def enable_audio(self):
        ready = bool(self.pcm and not self.busy and not self.mic.proc)
        self.locate.setEnabled(ready)
        for obj in (self.left, self.right, self.wave):
            obj.setEnabled(ready)
        ready = bool(ready and self.valid())
        for obj in (self.play, self.saveBtn, self.analyze):
            obj.setEnabled(ready)

    def error(self, message):
        self.recButton.setText("Start recording")
        self.busy_state(False, message)

    def reset_analysis(self):
        self.heard = []
        self.phones.clear()
        self.analysis.hide()
        self.useDetected.setEnabled(False)

    def clear(self):
        self.player.stop()
        self.reset_analysis()
        self.wave.samples = []
        self.wave.interval = None
        self.wave.drag = None
        self.wave.status = "Select some audio"
        self.wave.update()
        self.pcm = b""
        self.a = self.b = 0
        self.enable_audio()
        if hasattr(self, "debounce"):
            self.debounce.stop()

    def toggle_mic(self):
        if self.busy or self.op != "mic":
            return
        if self.mic.proc:
            self.mic.finish()
            return
        self.clear()
        self.recButton.setText("Stop recording")
        self.wave.status = "Recording…"
        self.wave.update()
        self.status.setText("Recording the default microphone. Stops at 8 seconds.")
        self.level(0, 0)
        self.mic.start()

    def level(self, t, peak):
        self.meter.setValue(round(100 * peak**0.5))
        self.counter.setText(f"{t:.1f} / 8 s")
        if peak > 0.98:
            self.status.setText(
                "The input is loud. Move slightly away from the microphone and try again if it distorts."
            )

    def mic_data(self, data):
        self.recButton.setText("Record again")
        self.meter.setValue(0)
        self.busy_state(True, "Trimming the recording…")
        self.job.start(dict(op="mic", mono=b64(data)), self.receive, self.error)

    def fetch(self, offset=None):
        if self.busy or self.mic.proc:
            return
        if self.op == "tts" and not setup_dialog.require(self, "Generate speech", ["speech"]):
            return
        self.clear()
        req = dict(op=self.op)
        if self.op == "file":
            if not self.file:
                return
            req.update(file=str(self.file), offset=self.window.value())
        elif self.op in ("song", "tts"):
            idx = self.source.currentData()
            if idx is None:
                self.error("Choose a source word or a reference line.")
                return
            req.update(src=self.sources[idx])
            if self.op == "song":
                self.origin = self.track.currentData()
                req.update(origin=self.origin, dest=self.targets[0], offset=offset)
            else:
                req.update(
                    text=self.word.text().strip(),
                    language=self.lang.currentData(),
                    style=self.method.currentData(),
                    take=self.number.value(),
                )
        else:
            return
        self.busy_state(
            True,
            "Generating speech locally. This may take a little while…"
            if self.op == "tts"
            else "Reading a short audio window…",
        )
        self.job.start(req, self.receive, self.error)

    def receive(self, result):
        self.pcm = base64.b64decode(result["pcm"])
        self.offset = float(result["offset"])
        self.window.setValue(self.offset if self.op != "tts" else 0)
        self.frames = len(self.pcm) // 4
        self.initial = result["start"], result["end"]
        self.trim_note = (
            result.get("note")
            or "Drag either edge to trim. Press Space on the waveform to play."
        )
        self.wave.samples = peaks(self.pcm)
        self.wave.status = ""
        self.wave.duration = self.frames / R
        self.wave.span = (0, self.frames / R)
        self.busy_state(False, self.trim_note)
        self.reset_trim()

    def reset_trim(self):
        if self.pcm:
            self.set_frames(*self.initial)

    def spin(self, side):
        if not self.pcm:
            return
        minimum = round(R * ws.MIN_SEC)
        if side:
            self.set_frames(
                self.a, max(self.a + minimum, round(self.right.value() * R))
            )
        else:
            self.set_frames(min(self.b - minimum, round(self.left.value() * R)), self.b)

    def drag(self, a, b):
        self.set_frames(round(a * R), round(b * R))

    def set_frames(self, a, b):
        self.player.stop()
        self.reset_analysis()
        minimum = round(R * ws.MIN_SEC)
        self.a = max(0, min(self.frames - minimum, a))
        self.b = min(self.frames, max(b, self.a + minimum))
        for spin, t in ((self.left, self.a), (self.right, self.b)):
            spin.blockSignals(True)
            spin.setValue(t / R)
            spin.blockSignals(False)
        self.wave.set_cut(self.a / R, self.b / R, 0, self.frames / R, ws.MIN_SEC)
        self.length.setText(f"{(self.b - self.a) / R:.3f} s")
        if not self.valid():
            self.status.setText("Trim this take to 8 seconds or less.")
        else:
            ratios = [
                (p["end"] - p["start"]) * R / (self.b - self.a) for p in self.targets
            ]
            if min(ratios) < 0.45 or max(ratios) > 2.25:
                self.status.setText(
                    "Large stretch for this lyric. Trim the take or try Pronunciation.  "
                    + self.trim_note
                )
            else:
                self.status.setText(self.trim_note)
        self.rename()
        self.enable_audio()

    def find_word(self):
        if self.busy or not self.pcm:
            return
        self.player.stop()
        if not setup_dialog.require(self, "Find the word in this recording", ["phones"]):
            return
        self.busy_state(True, "Looking for an English word in this window…")
        self.job.start(
            dict(op="locate", word=self.word.text().strip(), pcm=b64(self.pcm)),
            self.found_word,
            self.error,
        )

    def found_word(self, result):
        if (
            result["score"] is None
            or result["uncertain"]
            or result["end"] - result["start"] > ws.MAX_SEC * R
        ):
            self.busy_state(
                False,
                "No confident English match. Kept your selection. Try another word or set both edges by hand.",
            )
            return
        self.busy_state(False, "")
        self.set_frames(result["start"], result["end"])
        self.status.setText(
            "The ending sounds different. Preview it and check the final consonant."
            if result.get("check_ending")
            else "Selected the likely word. Preview it and check both edges."
        )

    def analyze_take(self):
        if not self.valid():
            return
        self.player.stop()
        if not setup_dialog.require(self, "Read English sounds", ["phones", "dictionary"]):
            return
        self.busy_state(True, "Reading the sounds in the selection…")
        self.job.start(
            dict(
                op="analyze", pcm=b64(self.selection()), word=self.word.text().strip()
            ),
            self.reading,
            self.error,
        )

    def reading(self, result):
        self.heard = result["heard"]
        standard = result["standard"]
        self.phones.setText(" ".join(standard))
        self.useDetected.setEnabled(bool(self.heard))
        self.analysis.setText(
            "Detected  ·  "
            + (" ".join(self.heard) or "No clear English sounds")
            + ("      Dictionary  ·  " + " ".join(standard) if standard else "")
        )
        self.analysis.show()
        message = "Check these sounds by ear. A scream or a long vowel can confuse the reader."
        if result["clipped"]:
            message = "The take may be clipped. Try a quieter recording."
        elif result["ambiguous"]:
            message = "The sounds differ. The dictionary is selected. Choose Use detected to try what the reader heard."
        self.busy_state(False, message)

    def save(self):
        if not self.valid() or self.busy or self.mic.proc:
            return
        self.player.stop()
        word = self.word.text().strip()
        if not we.TOKEN.search(word) or any(c in word for c in "[]"):
            self.error("Enter the word or phrase in this recording.")
            self.word.setFocus()
            return
        meta = dict(
            name=self.name.text().strip() or self.name.placeholderText(),
            word=word,
            mode=self.mode.currentData(),
            origin=self.origin,
            style=self.style.currentData(),
        )
        if self.op == "song":
            meta["source_start"] = self.offset + self.a / R
        if self.phones.text().strip() and meta["mode"] == "guide":
            meta["phones"] = self.phones.text().upper().split()
        self.busy_state(True, "Saving to this song’s Word takes folder…")
        self.job.start(
            dict(op="save", pcm=b64(self.selection()), meta=meta),
            self.saved,
            self.error,
        )

    def saved(self, data):
        self.entry = data["entry"]
        self.accept()

    def done(self, result):
        if hasattr(self, "debounce"):
            self.debounce.stop()
        self.mic.stop()
        self.job.stop()
        self.player.stop()
        self.wave.stop()
        super().done(result)
