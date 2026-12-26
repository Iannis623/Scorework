"""Use an in-memory test signal and a simulated input process. Never open a microphone."""

from pathlib import Path
import math, json, os, sys, runpy, time, tempfile, subprocess
from array import array
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))

from PyQt6.QtWidgets import QApplication, QScrollArea
from PyQt6.QtTest import QTest

package = Path(__file__).resolve().parents[1]
source = package / ("Scorework" if (package / "Scorework").is_dir() else "app")
ui = runpy.run_path(str(source / "scorework"))
sys.path.insert(0, str(source))
import word_capture as capture
import word_library as wl
from word_dialog import SingAs
import word_samples as ws
import word_edits as we

sys.path.pop(0)
app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(ui["STYLE"])
lyrics = "[00:01.00]I see rain.\n[00:03.00]I see rain!\n[00:05.00]We see snow.\n"
phrases = [
    dict(start=t, units=[[a, 18], ["see", 26], [b, 47]])
    for t, a, b in [(1.0, "I", "rain."), (3.0, "I", "rain!"), (5.0, "We", "snow.")]
]
rows = ws.slots(lyrics, lyrics, phrases)


def wait(fn, limit=28):
    t = time.monotonic()
    while not fn():
        QTest.qWait(20)
        if time.monotonic() - t > limit:
            raise RuntimeError("The offscreen operation did not finish")
    QTest.qWait(30)


def samples(root):
    st = ui["stem_audio"]
    g = root / "Generated"
    g.mkdir()
    (g / "Arrangement.json").write_text(json.dumps(dict(phrases=phrases)))
    (g / "Lyrics.lrc").write_text(lyrics)
    (g / "Performance.json").write_text("{}")
    source = root / "test.wav"
    silence = array("h", [0] * int(0.18 * ws.RATE))
    y = (
        silence
        + array(
            "h",
            [
                int(8100 * math.sin(2 * math.pi * 272 * t / ws.RATE))
                for t in range(int(0.56 * ws.RATE))
            ],
        )
        + silence
    )
    raw = root / "input.raw"
    raw.write_bytes(y.tobytes())
    stereo = array("h", (v for n in y for v in (n, n))).tobytes()
    source.write_bytes(ws.wav(stereo))
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=210:sample_rate=44100:duration=7",
            "-ac",
            "2",
            str(root / "vocals.flac"),
        ],
        check=True,
    )
    for f in st.generated_files(g) + [g / st.GENERATED_MIX]:
        f.write_bytes((root / "vocals.flac").read_bytes())

    # Microphone is substituted even for tests that should never start it.
    def fake():
        return [
            sys.executable,
            "-I",
            "-c",
            "import sys,time;sys.stdout.buffer.write(open(sys.argv[1],'rb').read());sys.stdout.flush();time.sleep(20)",
            str(raw),
        ]

    with patch.object(capture, "recorder", side_effect=fake) as microphone:

        def make(op, path=None):
            win = capture.Capture(
                None, root, "Generated", op, [dict(rows[2], new="moon")], rows, path
            )
            win.show()
            QTest.qWait(55)
            return win

        d = make("mic")
        assert (
            not microphone.called and d.mic.proc is None and not d.saveBtn.isEnabled()
        )
        d.recButton.click()
        wait(lambda: len(d.mic.raw) > len(y))
        assert microphone.call_count == 1 and not d.saveBtn.isEnabled()
        d.recButton.click()
        wait(lambda: not d.busy and d.mic.proc is None)
        assert d.valid() and d.a > 100 and d.b < d.frames - 100
        assert d.mode.currentData() == "guide" and d.word.text() == "moon"
        with patch.object(capture.setup_dialog, "require", return_value=False) as asked:
            d.find_word()
            asked.assert_called_once_with(
                d, "Find the word in this recording", ["phones", "dictionary"]
            )
            assert not d.busy
        d.reading(dict(heard=["R", "EH1"], standard=["R", "EH1", "D"],
                       clipped=False, ambiguous=True, check_ending=True))
        assert "red" in d.analysis.text() and "last consonant" in d.status.text()
        assert d.phones.text() == "R EH1 D" and d.useDetected.isEnabled()
        d.advancedToggle.setChecked(True)
        d.useDetected.click()
        assert d.phones.text() == "R EH1" and d.useDetected.text() == "Use dictionary"
        assert "Selected" in d.analysis.text().splitlines()[0]
        d.resize(496, 610)
        QTest.qWait(70)
        assert not d.findChild(QScrollArea).horizontalScrollBar().isVisible()
        assert d.hearPhones.width() >= d.hearPhones.minimumSizeHint().width()
        before = d.selection()
        with patch.object(capture.setup_dialog, "require", return_value=False) as asked, \
                patch.object(d.exampleJob, "start") as read:
            d.hearPhones.click()
            asked.assert_called_once_with(d, "Hear a spoken example", ["dictionary"])
            assert not read.called
            asked.return_value = True
            d.hearPhones.click()
            request, ready, error = read.call_args.args
            assert request["cut"]["pronounce"] == "[R EH1]"
            with patch.object(d.examplePlayer, "toggle") as play:
                ready({"pcm": "AAAAAA==", "rate": 22050})
                play.assert_called_once_with(bytes(4), rate=22050)
                d.useDetected.click()
                assert d.phones.text() == "R EH1 D" and d.useDetected.text() == "Use detected"
                assert "Selected" in d.analysis.text().splitlines()[1]
                d.hearPhones.click()
                assert read.call_args.args[0]["cut"]["pronounce"] == "[R EH1 D]"
                read.call_args.args[1]({"pcm": "AQ==", "rate": 22050})
                assert "Couldn’t read" in d.status.text() and play.call_count == 1
                d.phones.setText("bad")
                d.hearPhones.click()
                assert "Check the sounds" in d.status.text()
                d.useDetected.click()
                d.hearPhones.click()
                assert play.call_count == 2 and read.call_count == 2
        assert d.selection() == before and not d.wave.playback
        a, b = d.a, d.b
        d.wave.moved.emit((a + 500) / ws.RATE, (b - 520) / ws.RATE)
        assert d.a == a + 500 and d.b == b - 520
        assert not d.hearPhones.isEnabled() and not d.useDetected.isEnabled() and not d.phones.text()
        d.reset_trim()
        assert (d.a, d.b) == (a, b)
        d.style.setCurrentIndex(d.style.findData("short"))
        d.name.setText("Moon · short")
        d.play.click()
        assert d.wave.playback is d.player.proc and d.wave.cursor_timer.isActive()
        assert d.wave.clip_offset == a / ws.RATE
        assert d.player.proc.audio == ws.wav(d.selection())
        wait(lambda: d.player.proc is None)
        assert d.wave.playback is None and not d.wave.cursor_timer.isActive()
        d.context.setChecked(True)
        d.play.click()
        assert d.player.proc.audio == ws.wav(d.pcm)
        assert d.wave.clip_offset == 0
        d.play.click()
        assert d.player.proc is None and d.wave.playback is None
        assert "Can’t play" not in d.status.text()
        d.saveBtn.click()
        wait(lambda: d.entry is not None or not d.busy)
        assert d.entry and d.entry["style"] == "short" and d.entry["origin"] == "mic", (
            d.status.text()
        )
        short = d.entry
        assert ws.load(root, short["id"], full=True)[1] == d.selection()
        d = make("mic")
        d.recButton.click()
        wait(lambda: len(d.mic.raw) > len(y))
        d.reject()
        assert d.mic.proc is None and not d.mic.raw and len(ws.library(root)) == 1
        d = make("file", source)
        wait(lambda: not d.busy)
        assert d.valid() and (d.a, d.b) == (a, b)
        d.style.setCurrentIndex(d.style.findData("held"))
        d.mode.setCurrentIndex(d.mode.findData("voice"))
        d.name.setText("Moon · held")
        d.saveBtn.click()
        wait(lambda: d.entry is not None or not d.busy)
        held = d.entry
        assert held and held["mode"] == "voice" and held["origin"] == "file", (
            d.status.text()
        )
        d = make("song")
        d.find.setText("snow")
        wait(lambda: not d.busy and d.valid())
        assert (
            d.word.text() == "snow"
            and d.mode.currentData() == "voice"
            and d.origin == "generated"
        )
        d.set_frames(d.a + 500, d.b - 300)
        keep = d.a, d.b, d.offset
        d.word.setText("snowing")
        d.track.setCurrentIndex(d.track.findData("isolated"))
        wait(lambda: not d.busy and d.valid())
        assert d.origin == "isolated"
        assert d.word.text() == "snowing" and (d.a, d.b, d.offset) == keep
        d.reset_trim()
        assert (d.a, d.b) == d.initial
        d.reject()
        # A requested phrase that already exists should open directly on
        # that phrase. The worker must receive and trim the complete span.
        d = capture.Capture(
            None, root, "Generated", "song", [dict(rows[8], new="see rain")], rows
        )
        d.show()
        wait(lambda: not d.busy and d.valid())
        assert d.find.text() == "see rain" and d.source.count() == 2
        assert d.word.text() == "see rain" and "Closest fit" in d.help.text()
        assert d.b - d.a > 0.72 * ws.RATE
        # Font substitution can make the controls wider than the default
        # window. Exercise both arrangements using their actual minimum sizes.
        pair, preview, trim = next(p for p in d.pairs if p[1].indexOf(d.context) >= 0)
        together = preview.minimumSize().width() + pair.spacing() + trim.minimumSize().width()
        d.resize(min(610, together), 490)
        QTest.qWait(50)
        assert not d.findChild(QScrollArea).horizontalScrollBar().isVisible()
        assert d.track.width() >= d.track.fontMetrics().horizontalAdvance(d.track.currentText()) + 44
        check_bottom = d.context.mapTo(d, d.context.rect().bottomLeft()).y()
        trim_top = d.left.mapTo(d, d.left.rect().topLeft()).y()
        assert check_bottom < trim_top, (check_bottom, trim_top, d.width(), together)
        # Include the dialog margins and room for a vertical scrollbar.
        d.resize(max(790, together + 96), 610)
        QTest.qWait(50)
        assert not d.findChild(QScrollArea).horizontalScrollBar().isVisible()
        # A check box and a spin box can have odd/even pixel heights on
        # Windows. Their integer centres can round in opposite directions.
        check_y = d.context.mapTo(d, d.context.rect().center()).y()
        trim_y = d.left.mapTo(d, d.left.rect().center()).y()
        assert abs(check_y - trim_y) <= 1, (check_y, trim_y, d.width(), together)
        assert "Target" in d.help.text() and "Selected" in d.help.text()
        d.set_frames(d.a, d.a + round(ws.RATE * 0.16))
        assert "Large stretch" in d.help.text() and "Closest fit" not in d.help.text()
        assert "Selected 0.16 s" in d.help.text()
        d.reset_trim()
        assert "Closest fit" in d.help.text()
        d.fetch(5.2)
        wait(lambda: not d.busy and d.valid())
        assert "Custom clip" in d.help.text() and "Closest fit" not in d.help.text()
        d.set_frames(500, round(ws.RATE * 0.62))
        keep = d.a, d.b, d.offset
        d.track.setCurrentIndex(d.track.findData("isolated"))
        wait(lambda: not d.busy and d.valid())
        assert (d.a, d.b, d.offset) == keep and "Custom clip" in d.help.text()
        d.fetch()
        wait(lambda: not d.busy and d.valid())
        assert "Closest fit" in d.help.text() and d.offset < 1
        d.source.setCurrentIndex(1)
        wait(lambda: not d.busy and d.valid())
        assert d.offset > 2 and "Match 2 of 2" in d.help.text()
        d.find.setText("rain")
        d.find.setText("never sung")
        QTest.qWait(240)
        assert not d.busy and not d.valid() and not d.saveBtn.isEnabled()
        assert "Selected" not in d.help.text() and not d.context.isEnabled()
        d.find.clear()
        assert d.source.count() == len(rows) and d.word.text() == "snow"
        d.reject()
        assert len(ws.library(root)) == 2
        d = make("tts")
        assert not d.job.proc and not d.saveBtn.isEnabled()
        d.reject()
        assert microphone.call_count == 2
    return short, held


def check(root, short, held):
    def editor():
        d = wl.WordMap(None, root, "Generated", lyrics, lyrics, phrases, [])
        d.show()
        QTest.qWait(50)
        return d

    d = editor()
    assert d.grid.rowCount() == 9 and d.value.itemText(0) == "Auto"
    assert all(d.grid.item(i, 3).text() == "Auto" for i in range(9))
    d.search.setText("rain")
    d.select([2])
    d.matches()
    assert d.indices() == [2, 5]
    d.value.setCurrentIndex(d.value.findData(short["id"]))
    d.useWord.setChecked(True)
    d.assignBtn.click()
    assert d.grid.item(2, 2).text() == "moon" and d.grid.item(5, 2).text() == "moon"
    d.select([5])
    d.value.setCurrentIndex(d.value.findData(held["id"]))
    d.assignBtn.click()
    assert (
        d.rows[2]["sample"]["id"] == short["id"]
        and d.rows[5]["sample"]["id"] == held["id"]
    )
    d.select([2])
    d.autoBtn.click()
    assert d.grid.item(2, 3).text() == "Auto" and ws.assignment(
        d.rows[5]
    ) == ws.recording(held)
    d.undoBtn.click()
    assert d.rows[2]["sample"]["id"] == short["id"]
    d.assignAll.click()
    assert d.rows[5]["sample"]["id"] == short["id"]
    d.reviewBtn.click()
    assert d.review and d.result() == 1 and len(d.assignments) == 2
    assert "moon!" in d.resultText and "moon." in d.resultText
    d = editor()
    d.restoreBtn.click()
    assert len(ws.mappings(d.rows)) == 2
    d.select([2])
    d.autoBtn.click()
    d.applyBtn.click()
    assert (
        d.result() == 1 and len(d.assignments) == 1 and d.assignments[0]["phrase"] == 1
    )
    d = editor()
    assert not d.swapOptions.isEnabled()
    d.select([2, 5])
    assert d.swapOptions.isEnabled() and not d.textSwap.isEnabled()
    assert "Same word" in d.status.text()
    d.select([2, 8])
    assert d.swapBtn.isEnabled() and d.swapOptions.isEnabled() and d.textSwap.isEnabled()
    assert "Lyrics only" in d.status.text() and "s and" in d.status.text()
    assert "stretching" in wl.swap_hint(dict(start=4, end=4.2), dict(start=7, end=8.5), different=True)
    d.textSwap.trigger()
    assert not d.job.proc and not ws.mappings(d.rows)
    assert d.rows[2]["new"] == "snow" and d.rows[8]["new"] == "rain"
    assert ws.revise(d.text, d.rows) == "[00:01.00]I see snow.\n[00:03.00]I see rain!\n[00:05.00]We see rain.\n"
    assert not d.swapOptions.isEnabled()
    d.undoBtn.click()
    assert d.indices() == [2, 8] and d.swapOptions.isEnabled()
    d.isolatedSwap.trigger()
    wait(lambda: not d.job.proc)
    for i in [2, 8]:
        entry = d.entries[d.rows[i]["sample"]["id"]]
        assert entry["origin"] == "isolated" and entry["mode"] == "voice"
    assert "background" in d.status.text() and not d.swapBtn.isEnabled()
    assert "Reset to Auto" in d.status.text()
    d.autoBtn.click()
    assert "unchanged" in d.status.text() and not ws.mappings(d.rows)
    assert d.rows[2]["new"] == "snow" and d.rows[8]["new"] == "rain"
    d.undoBtn.click()
    assert len(ws.mappings(d.rows)) == 2
    d.undoBtn.click()
    assert d.indices() == [2, 8] and not ws.mappings(d.rows)
    d.swapBtn.click()
    wait(lambda: not d.job.proc)
    assert d.rows[2]["new"] == "snow" and d.rows[8]["new"] == "rain", d.status.text()
    assert all(d.entries[d.rows[i]["sample"]["id"]]["origin"] == "generated" for i in [2, 8])
    assert "window" in d.rows[2]["sample"] and "window" in d.rows[8]["sample"]
    d.filter.setCurrentIndex(d.filter.findData("assigned"))
    assert d.indices() == [2, 8]
    d.reviewBtn.click()
    assert d.result() == 1
    changes = we.plans(lyrics, d.resultText, phrases, samples=d.assignments)
    assert len(changes) == 2 and all(p["timing"] == "swap" for p in changes)
    previous = ws.read_draft(root, "Generated")
    d = editor()
    d.grid.item(0, 2).setText("test")
    d.reject()
    assert ws.read_draft(root, "Generated") == previous


def readings(root):
    song = "[00:01.00]We live here.\n[00:04.00]A live show.\n"
    parts = [dict(start=t, units=[[w, 42] for w in line.split()])
             for t, line in ((1.0, "We live here."), (4.0, "A live show."))]
    lex = root / "models/performance/cmudict.dict"
    lex.parent.mkdir(parents=True, exist_ok=True)
    lex.write_text("live L AY1 V\nlive(2) L IH1 V\n")
    exact = "[L IH1 V]"

    def make(links=()):
        page = wl.WordMap(None, root, "Generated", song, song, parts, links)
        page.show()
        QTest.qWait(20)
        page.select([1])
        return page

    with patch.object(wl, "APP", root):
        page = make()
        assert "live here" in page.detail.text() and page.preview.isVisible()
        assert "spoken" in page.preview.text() and page.assignBtn.isHidden()
        with patch.object(wl.setup_dialog, "require", return_value=False) as require, \
                patch.object(page.exampleJob, "start") as read:
            page.preview.click()
            require.assert_called_once_with(page, "Hear a spoken example", ["dictionary"])
            assert not read.called
            require.return_value = True
            page.preview.click()
            data, ready, _ = read.call_args.args
            assert data["neighbors"] == ("we", "here")
            assert data["op"] == "pronunciation" and data["cut"]["new"] == "live"
            with patch.object(page.player, "toggle") as play:
                ready({"pcm": "AAAAAA==", "rate": 22050})
                play.assert_called_once_with(bytes(4), rate=22050)
                page.preview.click()
                assert play.call_count == 2 and read.call_count == 1
                page.select([4])  # Same spelling, other reading.
                page.preview.click()
                assert read.call_count == 2
                page.select([1])
            assert not ws.assigned(page.rows[1])
        option = page.value.findData(exact)
        assert option > 1 and "live here" in page.value.itemText(option)
        page.value.setCurrentIndex(option)
        page.value.activated.emit(option)
        assert page.rows[1]["pronounce"] == exact and not ws.assigned(page.rows[4])
        assert "live here" in page.grid.item(1, 3).text()
        assert page.assignAll.isVisible() and page.assignBtn.isHidden()
        with patch.object(wl.setup_dialog, "require", return_value=True), \
                patch.object(page.exampleJob, "start") as read:
            page.preview.click()
            assert read.call_args.args[0]["cut"]["pronounce"] == exact
        page.assignAll.click()
        assert page.rows[4]["pronounce"] == exact
        page.undo()
        assert not ws.assigned(page.rows[4])
        page.select([4])
        option = page.value.findData("spelling")
        page.value.setCurrentIndex(option)
        page.value.activated.emit(option)
        assert page.spelling.isVisible() and not page.assignAll.isEnabled()
        QTest.keyClicks(page.spelling, "lyve")
        assert page.assignAll.isEnabled() and page.preview.isEnabled()
        page.select([1])
        assert page.rows[4]["pronounce"] == "lyve"
        assert page.rows[1]["pronounce"] == exact
        page.reviewBtn.click()
        assert page.review and page.result() == 1 and page.resultText == song
        saved = ws.read_draft(root, "Generated")
        assert saved == (song, page.assignments)
        assert len(we.plans(song, song, parts, samples=saved[1])) == 2
        page = make(saved[1])
        assert page.value.currentData() == exact
        page.value.setCurrentIndex(0)
        page.value.activated.emit(0)
        assert not ws.assigned(page.rows[1])
        page.select([4])
        assert page.spelling.text() == "lyve"
        page.autoBtn.click()
        page.applyBtn.click()
        assert ws.read_draft(root, "Generated") == (song, [])
        assert page.result() == 1 and not page.assignments
    edit = SingAs(exact)
    assert edit.value() == exact and "live here" in edit.text()
    edit.setText("liv")
    assert edit.value() == "liv"
    edit.clear()
    assert not edit.value()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        os.environ["XDG_CONFIG_HOME"] = str(root / "settings")
        check(root, *samples(root))
        readings(root)
    print(
        "Offscreen input, preview, recording library, draft, assignment and swap passed"
    )
