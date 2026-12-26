"""Private, bounded word recordings. The microphone starts only on Record."""

from array import array
from collections import OrderedDict
import base64
import json
from pathlib import Path
import setup_dialog
import studio_ui as ui
import shutil
import sys

from PyQt6.QtCore import QProcess, QTimer, Qt
from PyQt6.QtWidgets import (
    QBoxLayout,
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
import word_phones
import word_samples as ws
import platform_support as host
from playback import Playback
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
        script = WORKER.with_name("word_example.py") if data["op"] == "pronunciation" else WORKER
        p.start(str(PY), ["-Bu", str(script)])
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


class ExampleJob(Job):
    """The same local speech preview for the lyric and the recording dialogs."""

    def __init__(self, parent, root, base):
        super().__init__(parent, root, base)
        self.cache = OrderedDict()

    def hear(self, cut, neighbors, player, failed):
        import model_store

        key = (model_store.fingerprint(APP, "dictionary"), cut["new"], cut["diction"],
               cut.get("pronounce"), neighbors)
        if key in self.cache:
            self.cache.move_to_end(key)
            pcm, rate = self.cache[key]
            player.toggle(pcm, rate=rate)
            return

        def ready(data):
            try:
                pcm = base64.b64decode(data["pcm"], validate=True)
                rate = data["rate"]
                if (type(rate) is not int or not 8000 <= rate <= 48000
                        or not 0 < len(pcm) <= 9 * rate * 4 or len(pcm) % 4):
                    raise ValueError
            except (TypeError, KeyError, ValueError):
                failed("Couldn’t read this example. Try a shorter spelling.")
                return
            # Replaying a comparison never adds audio to the song.
            self.cache[key] = (pcm, rate)
            if len(self.cache) > 8:
                self.cache.popitem(last=False)
            player.toggle(pcm, rate=rate)

        self.start(dict(op="pronunciation", cut=cut, neighbors=neighbors), ready, failed)


class Player:
    def __init__(self, parent, failed, playing):
        self.parent, self.failed, self.playing = parent, failed, playing
        self.proc = None

    def stop(self):
        p, self.proc = self.proc, None
        if p:
            p.stop()
            self.playing(False)

    def toggle(self, pcm, *, rate=R):
        if self.proc:
            self.stop()
            return
        if not pcm:
            return
        p = self.proc = Playback(self.parent, audio=ws.wav(pcm, rate=rate))
        p.completed.connect(self.done)
        self.playing(True)
        p.start()

    def done(self, p):
        if p is not self.proc:
            return
        self.proc = None
        p.deleteLater()
        self.playing(False)
        if p.error:
            self.failed("Can’t play this recording. Check the audio output.")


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
        + ("" if phrases else f"{ws.spelling(p)}   ·   ~{p['end'] - p['start']:.2f} s   ·   ")
        + p["line"][:110]
    )


class Capture(QDialog):
    """Preview and trim one value before assigning it to any word."""

    def __init__(self, parent, root, base, op, targets, sources, file=None):
        super().__init__(parent)
        self.op, self.targets, self.sources, self.file = op, targets, sources, file
        self.catalog = sources
        self.phrases = getattr(parent, "phrases", ())
        self.exact = []
        self.job = Job(self, root, base)
        self.player = Player(self, self.error, self.playing)
        self.exampleJob = ExampleJob(self, root, base)
        self.examplePlayer = Player(self, self.example_error, self.playing_example)
        self.standard = []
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
        self.pairs = []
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
        layout.addLayout(self.pair(row(label("Word", wrap=False), self.word), row(self.replace)))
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
            layout.addLayout(self.pair(
                row(self.fileName, button("Browse…", self.choose), None),
                row(label("Start", wrap=False), self.window, button("Load", self.fetch)),
            ))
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
            pick = self.pair(
                row(label("Reference" if op == "tts" else "From", wrap=False), self.find),
                row(self.source),
            )
            pick.setStretch(1, 1)
            layout.addLayout(pick)
            self.find.textChanged.connect(self.filter)
            self.source.currentIndexChanged.connect(self.source_changed)
            if op == "song":
                self.find.setPlaceholderText("Find a word or phrase…")
                self.find.setToolTip(
                    "Search the original words, a short phrase in one line or a time. "
                    "Exact matches are ordered by length and pitch fit."
                )
                self.source.setAccessibleName("Matching song passage")
                self.track = choice(
                    {"generated": "Generated vocals", "isolated": "Isolated singer"},
                    "Vocal source",
                )
                # The native size hint can miss the padding and drop-down
                # arrow in the desktop theme, truncating both track names.
                self.track.ensurePolished()
                metrics = self.track.fontMetrics()
                self.track.setMinimumWidth(
                    max(metrics.horizontalAdvance(self.track.itemText(i)) for i in range(self.track.count())) + 50
                )
                self.track.currentIndexChanged.connect(self.track_changed)
                layout.addLayout(self.pair(
                    row(self.track, button("Go to match", self.fetch), None),
                    row(
                        label("Window start", wrap=False),
                        self.window,
                        button("Load", lambda: self.fetch(self.window.value())),
                    ),
                ))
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
                layout.addLayout(self.pair(
                    row(self.method, self.lang), row(self.number, None, self.generate)
                ))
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
        self.context = QCheckBox("With context")
        self.context.setToolTip(
            "Hear up to 0.35 seconds on each side. Only the highlighted audio is saved."
        )
        self.context.toggled.connect(self.player.stop)
        layout.addLayout(self.pair(
            row(self.play, self.context, None),
            self.pair(
                row(label("In", wrap=False), self.left, label("Out", wrap=False), self.right),
                row(None, self.locate, button("Reset trim", self.reset_trim)),
            ),
        ))
        self.mode = choice(ws.MODES, "Use recording as")
        self.mode.setCurrentIndex(
            self.mode.findData("voice" if op == "song" else "guide")
        )
        self.style = choice(ws.STYLES, "Delivery")
        self.name = QLineEdit()
        self.name.setAccessibleName("Recording name")
        self.name.setMaxLength(120)
        self.name.setMinimumWidth(130)
        layout.addLayout(self.pair(row(label("Name", wrap=False), self.name), row(self.style, self.mode)))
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
        self.phones.setMinimumWidth(120)
        self.useDetected = button("Use dictionary", self.toggle_reading)
        self.useDetected.ensurePolished()
        self.useDetected.setMinimumWidth(self.useDetected.sizeHint().width())
        self.useDetected.setText("Use detected")
        self.useDetected.setEnabled(False)
        self.hearPhones = button("Hear sounds", self.hear_sounds)
        self.hearPhones.setEnabled(False)
        self.hearPhones.setToolTip(
            "Listen to the sounds in the box as a spoken example. Preview plays the recording."
        )
        self.phones.textChanged.connect(self.sounds_changed)
        self.advancedToggle.toggled.connect(self.stop_example)
        choices.addLayout(self.pair(
            row(self.analyze, self.phones), row(self.useDetected, self.hearPhones)
        ))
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
        if (
            op == "song" and self.same and we.clean(self.original) != we.clean(targets[0]["old"])
            and ws.matching_takes(self.catalog, targets, self.phrases, self.original)
        ):
            # Offer a re-sung occurrence of the requested lyric instead of
            # silently filling Word with the old lyric at this position.
            self.find.setText(self.original)
            self.find.selectAll()
        elif op in ("song", "tts"):
            self.filter("")
        if op == "file" and file:
            QTimer.singleShot(0, self.fetch)

    def pair(self, left, right):
        layout = QHBoxLayout()
        layout.addLayout(left)
        layout.addLayout(right)
        self.pairs.append((layout, left, right))
        return layout

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # A vertical scrollbar may appear as soon as the controls wrap.
        room = self.contentsRect().width() - self.layout().contentsMargins().left()
        room -= self.layout().contentsMargins().right() + 22
        for layout, left, right in getattr(self, "pairs", ()):
            needed = left.minimumSize().width() + right.minimumSize().width() + layout.spacing()
            direction = QBoxLayout.Direction
            layout.setDirection(direction.TopToBottom if needed > room else direction.LeftToRight)

    def filter(self, text):
        self.source.blockSignals(True)
        self.source.clear()
        hit = 0
        seen = set()
        if self.op == "song":
            self.exact = ws.matching_takes(self.catalog, self.targets, self.phrases, text)
            matched = {ws.index(p) for p in self.exact}
            self.sources = self.exact + [p for p in self.catalog if ws.index(p) not in matched]
        for i, p in enumerate(self.sources):
            if self.op == "tts" and p["phrase"] in seen:
                continue
            show = format_source(p, self.op == "tts")
            haystack = (
                show if self.op == "tts" else ws.spelling(p) + " " + stamp(p["start"])
            )
            if i >= len(self.exact) and text.strip().casefold() not in haystack.casefold():
                continue
            if not self.exact and ((
                self.op == "tts" and p["phrase"] == self.targets[0]["phrase"]
            ) or ws.index(p)[:2] == ws.index(self.targets[0])[:2]):
                hit = self.source.count()
            self.source.addItem(show, i)
            self.source.setItemData(self.source.count() - 1, show, Qt.ItemDataRole.ToolTipRole)
            seen.add(p["phrase"])
        self.source.setCurrentIndex(hit if self.source.count() else -1)
        self.source.blockSignals(False)
        self.source_changed()

    def show_song_match(self, stretch=False):
        idx = self.source.currentData()
        details = []
        manual = self.pcm and (self.b <= self.matched[0] or self.a >= self.matched[1])
        if manual:
            details.append("Custom clip")
        elif idx is not None and idx < len(self.exact):
            details.append(f"Match {idx + 1} of {len(self.exact)}")
        if self.pcm:
            details.append(f"Selected {(self.b - self.a) / R:.2f} s")
            if len(self.targets) == 1:
                goal = self.targets[0]["end"] - self.targets[0]["start"]
                details.append(f"Target {goal:.2f} s")
            if stretch:
                details.append("Large stretch")
            elif not manual and idx == 0 and len(self.exact) > 1 and (self.a, self.b) == self.initial:
                details.append("Closest fit")
        fit = "  ·  ".join(details)
        self.help.setText(
            (fit + "\n" if fit else "")
            + ("Outside the matching lyric. Check the word above or choose Go to match."
               if manual else "Uses the isolated singer. Other sounds may be audible."
               if self.track.currentData() == "isolated"
               else "Uses generated vocals. Drag the edges to adjust what you hear.")
        )

    def track_changed(self):
        if not self.pcm:
            self.source_changed()
            return
        # A/B the same syllable. Keep manual edges, the search and any
        # hand-edited spelling, even after moving to a custom window.
        self.fetch(self.loaded_offset, keep=(self.a, self.b))

    def source_changed(self, *args):
        if self.op == "tts":
            self.invalidate_speech()
            return
        self.clear()
        idx = self.source.currentData()
        self.source.setToolTip(self.source.currentText())
        if idx is None:
            if hasattr(self, "debounce"):
                self.debounce.stop()
            self.status.setText(
                "No match. Try part of a word or a phrase up to 8 seconds in a single line."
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
        self.stop_example()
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
        self.wave.follow(self.player.proc, self.preview_start / R)

    def selection(self):
        return self.pcm[self.a * 4 : self.b * 4]

    def valid(self):
        return bool(
            self.pcm and round(R * ws.MIN_SEC) <= self.b - self.a <= R * ws.MAX_SEC
        )

    def preview(self):
        self.stop_example()
        if not self.busy and not self.mic.proc and self.valid():
            pad = round(R * 0.35) if self.context.isChecked() else 0
            self.preview_start = max(0, self.a - pad)
            self.player.toggle(self.pcm[self.preview_start * 4 : (self.b + pad) * 4])

    def busy_state(self, busy, message):
        if busy:
            self.stop_example()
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
        self.context.setEnabled(ready and (self.a > 0 or self.b < self.frames))
        for obj in (self.play, self.saveBtn, self.analyze):
            obj.setEnabled(ready)

    def error(self, message):
        self.recButton.setText("Start recording")
        self.busy_state(False, message)

    def stop_example(self, *_):
        self.exampleJob.stop()
        self.examplePlayer.stop()
        self.playing_example(False)

    def playing_example(self, on):
        self.hearPhones.setText("Stop" if on else "Hear sounds")

    def example_error(self, message):
        self.playing_example(False)
        self.status.setText(message)

    def sounds_changed(self, *_):
        self.stop_example()
        current = self.phones.text().upper().split()
        self.hearPhones.setEnabled(bool(current))
        switch_back = self.standard and (not self.heard or current == self.heard)
        self.useDetected.setText("Use dictionary" if switch_back else "Use detected")
        if self.heard or self.standard:
            self.describe_reading(current)
        self.useDetected.setEnabled(bool(
            self.standard and current != self.standard or self.heard and current != self.heard
        ))

    def describe_reading(self, current):
        def line(name, seq):
            if not seq:
                return name + "  ·  No clear English sounds"
            sounds = word_phones.describe(seq) + "  (" + " ".join(seq) + ")"
            return name + "  ·  " + sounds + ("  ·  Selected" if seq == current else "")

        if self.heard == self.standard and self.heard:
            result = line("Detected and dictionary", self.heard)
        else:
            result = line("Detected", self.heard)
            if self.standard:
                result += "\n" + line("Dictionary", self.standard)
        self.analysis.setText(result)

    def toggle_reading(self):
        current = self.phones.text().upper().split()
        choice = self.heard if self.heard and current != self.heard else self.standard
        self.phones.setText(" ".join(choice))

    def hear_sounds(self):
        if self.exampleJob.proc or self.examplePlayer.proc:
            self.stop_example()
            return
        if self.busy or self.mic.proc or not self.phones.text().strip():
            return
        self.player.stop()
        code = "[" + " ".join(self.phones.text().upper().split()) + "]"
        try:
            word_phones.manual(code)
        except ValueError:
            self.example_error("Check the sounds. Use English codes with a vowel, such as R EH1 D.")
            return
        if not setup_dialog.require(self, "Hear a spoken example", ["dictionary"]):
            return
        self.hearPhones.setText("Cancel")
        cut = dict(new=self.word.text().strip(), diction="en", pronounce=code)
        self.exampleJob.hear(cut, ("", ""), self.examplePlayer, self.example_error)

    def reset_analysis(self):
        self.heard = []
        self.standard = []
        self.phones.clear()
        self.analysis.hide()
        self.sounds_changed()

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
        if self.op == "song":
            self.show_song_match()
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

    def fetch(self, offset=None, *, keep=None):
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
                self.loaded_offset = offset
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
        self.job.start(req, lambda result: self.receive(result, keep), self.error)

    def receive(self, result, keep=None):
        self.pcm = base64.b64decode(result["pcm"])
        self.offset = float(result["offset"])
        self.window.setValue(self.offset if self.op != "tts" else 0)
        self.frames = len(self.pcm) // 4
        self.initial = result["start"], result["end"]
        self.matched = result.get("matched") or self.initial
        self.trim_note = (
            result.get("note")
            or "Drag either edge to trim. Press Space on the waveform to play."
        )
        self.wave.samples = peaks(self.pcm)
        self.wave.status = ""
        self.wave.duration = self.frames / R
        self.wave.span = (0, self.frames / R)
        self.busy_state(False, self.trim_note)
        self.set_frames(*(keep or self.initial))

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
        stretch = False
        if not self.valid():
            self.status.setText("Trim this take to 8 seconds or less.")
        else:
            ratios = [
                (p["end"] - p["start"]) * R / (self.b - self.a) for p in self.targets
            ]
            stretch = min(ratios) < 0.45 or max(ratios) > 2.25
            if stretch:
                self.status.setText(
                    "Large stretch for this lyric. Trim the take or try Pronunciation.  "
                    + self.trim_note
                )
            else:
                self.status.setText(self.trim_note)
        if self.op == "song":
            self.show_song_match(stretch)
        self.rename()
        self.enable_audio()

    def find_word(self):
        if self.busy or not self.pcm:
            return
        self.player.stop()
        if not setup_dialog.require(
            self, "Find the word in this recording", ["phones", "dictionary"]
        ):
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
        self.standard = standard = result["standard"]
        self.phones.setText(" ".join(standard))
        self.sounds_changed()

        self.describe_reading(standard)
        self.analysis.show()
        message = "Check these sounds by ear. A scream or a long vowel can confuse the reader."
        if result["clipped"]:
            message = "The take may be clipped. Try a quieter recording."
        elif result.get("check_ending"):
            message = (
                "Check the last consonant. Try moving the right edge later, then read "
                "the sounds again. Hear sounds plays the current selection."
            )
        elif result["ambiguous"]:
            message = "The sounds differ. Switch between them and choose Hear sounds to compare."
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
        self.stop_example()
        self.exampleJob.cache.clear()
        self.player.stop()
        self.wave.stop()
        super().done(result)
