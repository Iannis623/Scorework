"""Drive the real clip mixer and live tuning panel through a muted audio device."""

import io, os, sys, math, wave, traceback
from array import array
from pathlib import Path

os.environ.update(QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy")
from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

root = Path(__file__).resolve().parents[1]
src = root / ("app" if (root / "app").exists() else "Scorework")
sys.path.insert(0, str(src))
import platform_support as host
from word_panel import ClipPlayer, RATE
from word_adjust import Adjust


def tone():
    return array(
        "h",
        [
            round(2900 * math.sin(2 * math.pi * i * 330 / RATE))
            for i in range(RATE * 3)
            for _ in range(2)
        ],
    )


def wave_bytes(samples, level):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setnchannels(2)
        f.setframerate(RATE)
        f.setsampwidth(2)
        f.writeframes(array("h", (round(s * level) for s in samples)).tobytes())
    return buf.getvalue()


def fixture():
    samples = tone()
    first, second, third, fourth = [
        wave_bytes(samples, level) for level in (0.5, 1, 1.8, 2)
    ]
    item = dict(
        start=RATE,
        stop=2 * RATE,
        offset=0,
        intervals=[[1.0, 2.0]],
        recording=third,
        isolated=second,
        before=fourth,
        before_voice=first,
        mix=third,
        voice=first,
    )
    item["audit_request"] = dict(
        new="test",
        limits=[RATE, 2 * RATE, RATE, 2 * RATE],
        band_gain=1.0,
        solo_gain=1.0,
        diction="en",
    )
    item["balances"] = {
        key: dict(item, check=dict(mix_balance=key)) for key in ("raw", "music")
    }
    item["check"] = dict(mix_balance="smooth")
    return item


def wait(predicate):
    for _ in range(240):
        QTest.qWait(40)
        if predicate():
            return
    raise AssertionError("The clip control did not respond.")


def main():
    app = QApplication.instance() or QApplication([])
    home = host.app_dir()
    data = fixture()
    player = ClipPlayer(
        None, host.interpreter(home), src / "word_try.py", data, "Test"
    )
    failures = []

    def interact(commit):
        panel = app.activeModalWidget()
        try:
            assert isinstance(panel, Adjust)
            wait(lambda: panel.loaded or "Could not" in panel.status.text())
            assert panel.loaded, (
                panel.status.text(),
                bytes(panel.worker.readAllStandardError())[-300:],
            )
            assert not panel.playing
            panel.play.click()
            wait(lambda: panel.playing)
            for key, v in (
                ("level", -22),
                ("brightness", -11),
                ("consonants", 25),
                ("body", 12),
                ("width", -33),
            ):
                panel.sliders[key].setValue(v)
            QTest.qWait(140)
            assert panel.boxes["width"].value() == 67
            assert panel.boxes["level"].value() == -2.2
            assert panel.boxes["consonants"].value() == 2.5
            QTest.keyClick(panel, Qt.Key.Key_B)
            wait(lambda: "Bypassed" in panel.status.text())
            QTest.keyClick(panel, Qt.Key.Key_V)
            assert panel.playing and panel.solo.isChecked()
            panel.reset.click()
            assert panel.values == {} and not panel.bypass.isChecked()
            panel.boxes["brightness"].setValue(-1.4)
            panel.boxes["consonants"].setValue(1.7)
            assert panel.values == dict(brightness=-14, consonants=17)
            if commit:
                panel.apply.click()
            else:
                panel.reject()
        except Exception:
            failures.append(traceback.format_exc())
            if panel:
                panel.reject()

    player.show()
    try:
        wait(lambda: player.ready)
        assert player.match.isChecked() and player.match.isEnabled()
        assert (
            abs(player.trims[0][1] - 0.9) < 0.001
            and abs(player.trims[1][0] - 0.5) < 0.001
        )
        QTest.keyClick(player, Qt.Key.Key_L)
        assert player.preferences()[-1] is False and not player.match.isChecked()
        for commit in (False, True):
            player.activateWindow()
            QTest.qWait(70)
            QTimer.singleShot(60, lambda job=commit: interact(job))
            QTest.keyClick(player, Qt.Key.Key_T)
            QTest.qWait(120)
            assert not failures, failures
            if not commit:
                assert not player.closed and not player.take_action
        assert player.take_action == ("adjust", ({"brightness": -14, "consonants": 17}, None, None))
        print(
            "Match levels, live sliders, clip loop, bypass, reset, cancel and apply passed"
        )
    finally:
        if not player.closed:
            player.reject()
        QTest.qWait(90)


if __name__ == "__main__":
    main()
