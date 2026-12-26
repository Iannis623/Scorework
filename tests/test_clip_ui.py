"""Paused local playback of six unsaved tracks with identical timestamps."""

import io
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
import wave

os.environ.update(QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy")
from PyQt6.QtCore import Qt, QProcess, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QPushButton, QLabel

root = Path(__file__).resolve().parents[1]
src = root / ("app" if (root / "app").exists() else "Scorework")
sys.path.insert(0, str(src))
import platform_support as host
import studio_ui
from word_panel import ClipPlayer, VERSIONS, RATE, excerpt


def fixture():
    data = dict(start=RATE, stop=RATE * 2, offset=37 * RATE, intervals=[[38.0, 39.0]])
    for i, channel in enumerate(f for fields in VERSIONS.values() for f in fields):
        body = io.BytesIO()
        with wave.open(body, "wb") as w:
            w.setnchannels(2)
            w.setframerate(RATE)
            w.setsampwidth(2)
            w.writeframes(bytes([0, i + 1]) * RATE * 6)
        data[channel] = body.getvalue()
    data["audit_request"] = dict(
        new="word",
        diction="en",
        pitch_only=True,
        band_gain=1.0,
        solo_gain=1.0,
        limits=[RATE, 2 * RATE, RATE, 2 * RATE],
    )
    return data


def check(data, style=""):
    app = QApplication([])
    if style:
        app.setStyleSheet(style)
    home = host.app_dir()
    panel = ClipPlayer(
        None, host.interpreter(home), src / "word_try.py", data, "Held → bright"
    )
    panel.show()

    def wait(fn):
        for _ in range(310):
            QTest.qWait(40)
            if fn():
                return
        raise AssertionError(
            (panel.status.text(), panel.process.readAllStandardError().data()[-400:])
        )

    try:
        wait(lambda: panel.ready)
        assert not panel.playing and panel.selected == "B"
        assert panel.timeline.current == 0 and panel.duration == 3.0
        QTest.keyClick(panel, Qt.Key.Key_A)
        assert panel.selected == "A"
        QTest.keyClick(panel, Qt.Key.Key_V)
        assert panel.vocals.isChecked() and panel.selected == "A"
        assert "Isolated" in panel.buttons["A"].text()
        panel.loop.setCurrentIndex(2)
        wait(lambda: panel.timeline.current == 1.0)
        QTest.keyClick(panel, Qt.Key.Key_Space)
        wait(lambda: panel.playing and panel.timeline.current > 1.18)
        QTest.keyClick(panel, Qt.Key.Key_U)
        assert panel.selected == "U"
        prior = panel.timeline.current
        wait(lambda: panel.timeline.current > prior + 0.1)
        panel.vocals.click()
        assert not panel.vocals.isChecked()
        QTest.keyClick(panel, Qt.Key.Key_B)
        wait(lambda: panel.timeline.current > 1.8)
        wait(lambda: 1 <= panel.timeline.current < 1.38)
        assert panel.selected == "B" and panel.playing
        panel.play.click()
        wait(lambda: not panel.playing)
        panel.jump(0.5)
        wait(lambda: panel.timeline.current == 0.5)
        assert panel.loop.currentIndex() == 1
        panel.restart.click()
        wait(lambda: panel.timeline.current == 0)
        assert len(panel.traces) >= 5
        panel.audit.click()
        assert panel.checking is not None
        assert panel.audit_clock.timer.isActive() and panel.audit_clock.isVisible()
        panel.audit.click()
        assert panel.checking is None and panel.audit.text() == "Check clip"
        assert not panel.audit_clock.timer.isActive() and panel.audit_clock.isHidden()
        panel.audit.click()
        wait(lambda: panel.checking is None)
        assert not panel.audit_clock.timer.isActive() and panel.audit_clock.isHidden()
        assert "audit" in data and data["audit"]["band"], panel.result.text()
        assert panel.audit.text() == "Checked"
        # The second reader is optional. Its audio must be the same as the
        # first reader's and its result cannot alter the first transcript.
        with tempfile.TemporaryDirectory() as name:
            worker = Path(name) / "check.py"
            worker.write_text(
                'import sys,json,time\n'
                'd=json.load(sys.stdin)\n'
                'assert d["reader"]=="qwen" and d["voice"] and d["mix"]\n'
                'time.sleep(.12)\n'
                'print(json.dumps(dict(backend="cpu",readings=dict(alone="bright"),'
                'recognized=dict(alone=True))))\n'
            )
            previous, original = panel.audit_worker, data["audit"]
            panel.audit_worker = str(worker)
            data["audit"] = dict(original, readings=dict(alone="bride"),
                                 listening_frames=[0, RATE * 3, RATE, RATE * 2],
                                 recognized=dict(alone=False))
            initial = panel.timeline.current

            def compare(report, title):
                assert title == "Lyric checks"
                report.show()
                controls = {b.text(): b for b in report.findChildren(QPushButton)}
                compare = controls["Compare with Qwen3"]
                with patch("setup_dialog.require", return_value=False) as asked:
                    compare.click()
                    assert asked.called and "reader" in asked.call_args.args[-1]
                    assert compare.text() == "Compare with Qwen3"
                compare.click()
                assert compare.text() == "Stop comparison"
                compare.click()
                assert compare.text() == "Compare with Qwen3" and "qwen" not in data["audit"]
                compare.click()
                wait(lambda: "qwen" in data["audit"])
                assert data["audit"]["readings"]["alone"] == "bride"
                labels = [field.text() for field in report.findChildren(QLabel)]
                assert "bright" in labels and "bride" in labels
                assert compare.isHidden()
                controls["Word alone"].click()
                wait(lambda: panel.playing and 1 <= panel.timeline.current < 2)
                controls["Edited mix"].click()
                wait(lambda: panel.playing and panel.timeline.current < 1)
                assert not controls["Word alone"].isChecked()
                controls["Edited mix"].click()
                wait(lambda: not panel.playing and abs(panel.timeline.current - initial) < .02)
                controls["Edited vocals"].click()
                wait(lambda: panel.playing)
                report.accept()

            with patch.object(studio_ui, "present", side_effect=compare):
                panel.show_readings(data)
            wait(lambda: not panel.playing and abs(panel.timeline.current - initial) < .02)
            assert panel.selected == "B" and not panel.vocals.isChecked()
            assert "Whisper   ·   Review word alone" in panel.result.text()
            assert "Qwen3   ·   Heard in word alone" in panel.result.text()
            panel.audit_worker, data["audit"] = previous, original
        panel.reject()
        second = fixture()
        second["check"] = dict(voice_fit=0.923, recognized=dict(mix=True, alone=False))
        pair = dict(here=2, current=1, other=(1, data), next=3)
        panel = ClipPlayer(
            None,
            host.interpreter(home),
            src / "word_try.py",
            second,
            "Try two takes",
            takes=pair,
            navigation=(
                1,
                [
                    dict(old="fast", new="slow", start=6.9),
                    dict(old="cold", new="hold", start=38),
                    dict(old="still", new="sing", start=49),
                ],
            ),
        )
        panel.show()
        wait(lambda: panel.ready)
        assert len(panel.names) == 8 and panel.use.isEnabled()
        assert "Review word alone" in panel.result.text()
        assert "Take 2" in panel.buttons["B"].text()
        panel.audit.click()
        assert panel.checking is not None
        QTest.keyClick(panel, Qt.Key.Key_C)
        assert panel.selected == "C" and not panel.use.isEnabled()
        wait(lambda: panel.checking is None)
        assert "audit" in second and "Take 1" in panel.result.text()
        assert panel.audit.text() == "Checked"
        QTest.keyClick(panel, Qt.Key.Key_V)
        assert "alt_voice" in panel.traces
        assert panel.word.count() == 3 and panel.word.currentIndex() == 1
        panel.loop.setCurrentIndex(2)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "comparison.wav"
            with patch.object(
                QFileDialog, "getSaveFileName", return_value=(str(target), None)
            ):
                panel.save_sequence("AC")
            with wave.open(str(target), "rb") as wav:
                gap = round(0.27 * RATE)
                assert wav.getnframes() == 2 * RATE + gap
                assert wav.readframes(RATE) == bytes([0, 2]) * RATE * 2
                assert wav.readframes(gap) == bytes(gap * 4)
                assert wav.readframes(RATE) == bytes([0, 6]) * RATE * 2
            with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
                panel.save_sequence("B")
            assert target.stat().st_size == (2 * RATE + gap) * 4 + 44
            scaled = excerpt([(second["voice"], 0.5)], 0.25, 0.75)
            with wave.open(io.BytesIO(scaled), "rb") as wav:
                assert wav.readframes(RATE) == bytes([0, 3]) * RATE
        QTest.keyClick(panel, Qt.Key.Key_B)
        assert "Take 2" in panel.result.text() and panel.use.isEnabled()
        panel.use.click()
        assert panel.take_action == ("use", 2)
        assert panel.process.state() == QProcess.ProcessState.NotRunning
        # A saved recording can be compared with Auto or another value.
        # A direct voice needs no synthetic delivery number.
        guide = "a" * 32 + "|guide"
        voice = "a" * 32 + "|voice"
        variants = {"": "Auto", guide: "Rain · held", voice: "Rain · held"}
        pair.update(
            variants=variants, recording=voice, previous=guide, draft="", count=4
        )

        def recording_player():
            return ClipPlayer(
                None,
                host.interpreter(home),
                src / "word_try.py",
                second,
                "Two ways to use the recording",
                takes=pair,
            )

        panel = recording_player()
        panel.show()
        wait(lambda: panel.ready)
        assert not panel.another.isVisible() and panel.use.text() == "Use B"
        assert "Voice" in panel.buttons["B"].text()
        panel.choose("C")
        assert panel.another.isVisible() and panel.another.text() == "Try take 2"
        assert "Guide" in panel.buttons["C"].text()
        assert panel.use.isEnabled() and panel.use.text() == "Use C"
        panel.use.click()
        assert panel.take_action == ("assign", (1, guide))
        panel = recording_player()
        panel.show()
        wait(lambda: panel.ready)
        panel.try_record.click()
        app.processEvents()
        menu = app.activePopupWidget()
        action = next(a for a in menu.actions() if a.text() == "Auto")
        menu.hide()
        action.trigger()
        assert panel.take_action == ("recording", (2, "", (2, voice)))
        group = fixture()
        group["intervals"] = [[37.4, 37.9], [38.1, 38.9]]
        group["clip_words"] = [
            dict(
                old="cold",
                new="bold",
                check=dict(
                    voice_fit=0.91,
                    line_check=dict(mix=True, vocal=False, alone=False),
                    melody_check=dict(
                        within=9, frames=10, octaves=True, register_within=4
                    ),
                ),
            ),
            dict(old="dark", new="bright", check=dict(voice_fit=0.93)),
        ]
        group["focus"] = 1
        group["audit_request"].update(
            focus=1,
            changes=[
                dict(new="bold", pitch_only=True, limits=[17640, 39690] * 2),
                dict(new="bright", pitch_only=True, limits=[48510, 83790] * 2),
            ],
        )
        panel = ClipPlayer(
            None,
            host.interpreter(home),
            src / "word_try.py",
            group,
            "Two short changes",
            surround=False,
        )
        panel.show()
        wait(lambda: panel.ready)
        assert panel.focus == panel.timeline.focus == 1
        assert "0.930" in panel.result.text()
        QTest.keyClick(panel, Qt.Key.Key_BracketLeft)
        wait(lambda: abs(panel.timeline.current - 0.4) < 0.001)
        assert "0.910" in panel.result.text()
        assert "Review vocals, word alone" in panel.result.text()
        assert "4/10 in the same octave" in panel.result.text()
        panel.audit.click()
        QTest.keyClick(panel, Qt.Key.Key_BracketRight)
        wait(lambda: abs(panel.timeline.current - 1.1) < 0.001)
        wait(lambda: panel.checking is None)
        assert len(group["audit"]["items"]) == 2 and panel.focus == 1
        assert panel.audit.text() == "Checked"
        assert panel.timeline.focus == panel.focus
        panel.reject()
        panel = ClipPlayer(
            None,
            host.interpreter(home),
            src / "word_try.py",
            group,
            "Same group plus a distant cut",
            navigation=(2, [dict(old="top", new="stop"), *group["clip_words"]]),
            preferences=("A", True, 2),
        )
        panel.show()
        wait(lambda: panel.ready)
        assert panel.first == 1 and panel.word.currentIndex() == 2
        assert panel.preferences() == ("A", True, 2)
        panel.prev_cut.click()
        assert panel.focus == 0 and not panel.closed
        QTest.keyClick(panel, Qt.Key.Key_BracketLeft)
        assert panel.take_action == ("navigate", 0) and panel.closed

        def balances(scale):
            item = fixture()
            item["check"] = dict(
                mix_balance="smooth",
                balance_fit=dict(change_db=-0.85, attack_ms=141, release_ms=260),
            )
            item["audit_request"]["solo_gain"] = scale
            others = {}
            for mode in ("raw", "music"):
                variant = fixture()
                variant["check"] = dict(mix_balance=mode)
                variant["audit_request"]["solo_gain"] = scale * (
                    0.9 if mode == "music" else 1.0
                )
                variant["mix"] = item["voice"] if mode == "music" else item["isolated"]
                others[mode] = variant
            item["balances"] = others
            return item

        first, other = balances(1.0), balances(0.8)
        panel = ClipPlayer(
            None,
            host.interpreter(home),
            src / "word_try.py",
            first,
            "Two recordings with three balances",
            takes=dict(here=2, current=1, other=(1, other), next=3),
            mix_balance="raw",
        )
        panel.show()
        wait(lambda: panel.ready)
        assert len(panel.names) == 16 and panel.balance_buttons["raw"].isChecked()
        assert panel.mix_toggle.isVisible() and not panel.adjust.isVisible()
        panel.mix_toggle.click()
        assert panel.adjust.isVisible()
        assert panel.checked_data() is first["balances"]["raw"]
        assert abs(panel.listen_gain["voice"] - 0.72) < 0.00001
        assert panel.listen_gain["music_alt_voice"] == 1
        panel.loop.setCurrentIndex(3)
        panel.play.click()
        wait(lambda: panel.playing and panel.timeline.current > 0.2)
        before = panel.timeline.current
        QTest.keyClick(panel, Qt.Key.Key_M)
        assert panel.mix_balance == "smooth" and "141 ms" in panel.result.text()
        panel.buttons["C"].click()
        panel.balance_buttons["music"].click()
        assert (
            panel.selected == "C" and panel.checked_data() is other["balances"]["music"]
        )
        assert panel.versions["C"] == ("music_alt_mix", "music_alt_voice")
        assert panel.audio["music_alt_mix"] == other["voice"]
        wait(lambda: panel.timeline.current > before + 0.06)
        assert panel.playing and panel.loop.currentIndex() == 3
        panel.play.click()
        wait(lambda: not panel.playing)
        panel.vocals.click()
        panel.buttons["U"].click()
        panel.balance_buttons["raw"].click()
        assert panel.selected == "B" and panel.vocals.isChecked()
        panel.audit.click()
        panel.next_balance()
        wait(lambda: panel.checking is None)
        assert "audit" in first["balances"]["raw"] and "audit" not in first
        assert panel.audit.text() == "Check clip"
        panel.reject()
        # Exercise the actual embedded preview. Escape must stop the clip's
        # playback process and return to the same parent window.
        workspace = studio_ui.Workspace(None, "Edit vocals")
        workspace.show()
        panel = ClipPlayer(workspace, host.interpreter(home), src / "word_try.py",
                           fixture(), "Held → bright")
        checked = []

        def verify_page():
            try:
                wait(lambda: panel.ready)
                panel.timeline.setFocus()
                start = panel.timeline.current
                QTest.keyClick(panel.timeline, Qt.Key.Key_Right)
                wait(lambda: panel.timeline.current > start)
                checked.append(workspace.currentPage() is panel and panel.window() is workspace)
            except Exception as exc:
                checked.append(str(exc))
            finally:
                QTest.keyClick(workspace, Qt.Key.Key_Escape)

        QTimer.singleShot(100, verify_page)
        studio_ui.present(panel, "Compare clip")
        assert checked == [True] and panel.closed, checked
        assert workspace.isVisible() and workspace.currentPage() is workspace
        workspace.close()
    finally:
        panel.reject()
        assert panel.process.state() == QProcess.ProcessState.NotRunning
        app.processEvents()
    print("Synchronized clip transport, source switching, looping and teardown passed")


if __name__ == "__main__":
    check(fixture())
