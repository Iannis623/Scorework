"""Off-screen Scorework UI test. Run with system Python, PyQt6 and FFmpeg."""

from pathlib import Path
import tempfile
import json
import runpy
import os
import shutil
import subprocess
import traceback
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SDL_AUDIODRIVER"] = "dummy"
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
)
from PyQt6.QtTest import QTest


def test(directory):
    root = Path(__file__).resolve().parent
    os.environ["XDG_CONFIG_HOME"] = str(directory / "config")
    directory = directory / "session"
    directory.mkdir()
    ui = runpy.run_path(
        str(
            (root / "app" if (root / "app").is_dir() else root.parent / "Scorework")
            / "scorework"
        )
    )
    st = ui["stem_audio"]
    lrc = directory / "Lyrics.lrc"
    lrc.write_text("[00:01.00]Test\n[00:20.00]Again\n")
    (directory / "Words.json").write_text(
        json.dumps(
            [
                dict(start=1.0, end=2.0, line=0),
                dict(start=20.0, end=20.5, line=1),
            ]
        )
    )
    assert ui["mixer_cues"](lrc) == [
        (1.0, "Test"),
        (2.65, ""),
        (20.0, "Again"),
        (21.15, ""),
    ]
    (directory / "Words.json").write_text("null")
    assert ui["mixer_cues"](lrc) == [(1.0, "Test"), (20.0, "Again")]
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(ui["STYLE"])
    w = ui["Studio"]()
    w.show()
    source = directory / "short song.flac"
    subprocess.run(
        [
            ui["host"].media("ffmpeg"),
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:duration=1",
            "-ac",
            "2",
            source,
        ],
        check=True,
    )
    w.ready(source)
    w.select("Song")
    first = w.options()
    assert not first["full_stereo"] and first["stem"] == "mix"
    w.song_options["keep_parts"].setChecked(False)
    w.song_options["full_stereo"].click()
    assert (
        w.options()["full_stereo"]
        and w.options()["keep_parts"]
        and not w.song_options["keep_parts"].isEnabled()
    )
    w.select("Piano")
    assert "full_stereo" not in w.options()
    w.select("Song")
    w.resetOptions()
    (directory / "Session.json").write_text(
        json.dumps(dict(options=first, summary={"words": 4}))
    )
    (directory / "Words.json").write_text("[]")
    w.restore(str(directory))
    assert w.generate.isVisible()
    calls = []
    w.begin = calls.append

    def select():
        dialog = app.activeModalWidget()
        try:
            combos = dialog.findChildren(QComboBox)
            plan = next(c for c in combos if c.accessibleName() == "What to generate")
            assert plan.currentData() == "notes" and plan.findData("stereo") >= 0
            assert plan.findData("lead") == plan.findData("quick") == -1
            singer = next(c for c in combos if c.accessibleName() == "Lead singer")
            choices = next(c for c in combos if c.findData("automatic") >= 0)
            choices.setCurrentIndex(choices.findData("automatic"))
            compare = next(c for c in dialog.findChildren(QCheckBox) if "second take" in c.text())
            assert compare.isVisible() and not compare.isChecked()
            compare.click()
            dialog.resize(510, 400)
            QTest.qWait(20)
            area = dialog.findChild(QScrollArea)
            help_text = dialog.findChild(QLabel, "callout")
            assert help_text.height() >= help_text.heightForWidth(help_text.width())
            assert area.verticalScrollBar().maximum() > 0
            assert not area.horizontalScrollBar().maximum()
            submit = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Generate")
            assert not area.isAncestorOf(submit) and submit.isVisible()
            singer.setCurrentIndex(singer.findData("hybrid"))
            assert compare.isHidden()
            singer.setCurrentIndex(singer.findData("chiaki"))
            assert compare.isVisible()
            choices.setCurrentIndex(choices.findData("off"))
            assert compare.isHidden()
            choices.setCurrentIndex(choices.findData("automatic"))
            plan.setCurrentIndex(plan.findData("stereo"))
            assert compare.isHidden()
            choices.setCurrentIndex(choices.findData("off"))
            assert "Audio only" in choices.currentText()
            assert all(c.isHidden() for c in combos if c not in (choices, plan))
            choices.setCurrentIndex(choices.findData("automatic"))
            next(b for b in dialog.findChildren(QPushButton) if b.text()=="Generate").click()
        except Exception:
            traceback.print_exc()
            dialog.reject()

    QTimer.singleShot(60, select)
    # A ready installation for the selection test, without fetching any packs.
    # First-run and missing-pack behaviour are covered by test_setup_ui.
    installed = dict(
        system={}, worker=[],
        models={key: {"state": "ready"} for key in ui["model_store"].CATALOG},
    )
    with (patch.object(ui["setup_check"], "report", return_value=installed),
          patch.object(ui["model_store"], "inventory", return_value=installed["models"])):
        w.generate.click()
    assert (
        calls
        and calls[0]["mode"] == "Generate"
        and calls[0]["full_stereo"]
        and calls[0]["automatic_words"]
    )
    assert calls[0]["singer"] == "rvc_ref" and calls[0]["guitar"] == "partials"
    assert not calls[0].get("compare_takes")

    def check_lead():
        dialog = app.activeModalWidget()
        try:
            for name, value in [("What to generate", "notes"), ("English lyrics", "automatic"),
                                ("Lead singer", "chiaki")]:
                box = next(c for c in dialog.findChildren(QComboBox) if c.accessibleName() == name)
                box.setCurrentIndex(box.findData(value))
            next(c for c in dialog.findChildren(QCheckBox) if "second take" in c.text()).click()
            next(b for b in dialog.findChildren(QPushButton) if b.text()=="Generate").click()
        except Exception:
            traceback.print_exc()
            dialog.reject()

    QTimer.singleShot(60, check_lead)
    with (patch.object(ui["setup_check"], "report", return_value=installed),
          patch.object(ui["model_store"], "inventory", return_value=installed["models"])):
        w.generate.click()
    assert calls[-1]["singer"] == "chiaki" and calls[-1]["compare_takes"]

    take = directory / "Generated"
    take.mkdir()
    for path in [*st.generated_files(take), take / st.GENERATED_MIX]:
        shutil.copyfile(source, path)
    (take / "Performance.json").write_text(
        json.dumps(
            dict(
                lead_mode="rvc_stereo",
                lyrics_source="Automatic",
                mix_comparison={"seconds": 1, "spectral_cosine": 0.99123},
            )
        )
    )
    (take / "Words.json").write_text('[{"word":"test"}]')
    (take / "Lyric review.json").write_text('{"words":[]}')
    (take / "Stereo review.txt").write_text("Report test")
    vocal = take / "Vocal comparison.json"
    vocal.write_text('{"phrases": []}')
    assert ui["vocal_findings"](take) == ([], [], "")
    vocal.write_text(
        json.dumps(
            dict(
                coverage=dict(
                    active_seconds=0.8, quiet_lead_seconds=0, quiet_combined_seconds=0
                ),
                phrases=dict(
                    mean=0.95,
                    minimum=0.95,
                    n=1,
                    above=1,
                    different=None,
                    intervals=[dict(start=0.1, end=0.9, cosine=0.95)],
                ),
            )
        )
    )
    rows, points, details = ui["vocal_findings"](take)
    assert rows == [("Lead phrases", "0.950", "1 / 1")] and points[0][0] == 0.1
    assert "WavLM cosine" in details and "Unmatched intervals" not in details
    w.restore(str(directory))
    QTest.qWait(120)
    assert w.song_options["full_stereo"].isChecked()
    assert w.stats.text() == "1 word"
    if not w.reportButton.isVisible():
        w.filesBtn.click()
    assert w.reportButton.isVisible()
    state = []

    def report():
        dialog = app.activeModalWidget()
        try:
            text = dialog.findChild(QPlainTextEdit)
            assert text.toPlainText().endswith("Report test") and not text.isVisible()
            assert "Vocal comparison" in text.toPlainText()
            next(
                b
                for b in dialog.findChildren(QPushButton)
                if b.text() == "Show details"
            ).click()
            assert text.isVisible()
            state.append(True)
        except Exception:
            traceback.print_exc()
        finally:
            dialog.reject()

    QTimer.singleShot(60, report)
    w.reportButton.click()
    assert state
    (take / "Arrangement.json").write_text("{}")
    (take / "Lyrics.lrc").write_text(lrc.read_text())

    def replace_without_vocals():
        dialog = app.activeModalWidget()
        try:
            combos = dialog.findChildren(QComboBox)
            plan = next(c for c in combos if c.accessibleName() == "What to generate")
            singer = next(c for c in combos if c.accessibleName() == "Lead singer")
            assert plan.findData("lead") >= 0 and plan.findData("quick") == -1
            plan.setCurrentIndex(plan.findData("lead"))
            assert singer.isVisible() and singer.currentData() == "rvc_lite"
            singer.setCurrentIndex(singer.findData("studio"))
            assert any(b.text() == "Generate" for b in dialog.findChildren(QPushButton))
            singer.setCurrentIndex(singer.findData("rvc_lite"))
            next(b for b in dialog.findChildren(QPushButton)
                 if b.text() == "Prepare tracks and generate").click()
        except Exception:
            traceback.print_exc()
            dialog.reject()

    QTimer.singleShot(60, replace_without_vocals)
    with (patch.object(ui["setup_check"], "report", return_value=installed),
          patch.object(ui["model_store"], "inventory", return_value=installed["models"])):
        w.generate.click()
    assert calls[-1]["mode"] == "Resing" and calls[-1]["singer"] == "rvc_lite"
    assert calls[-1]["prepare_tracks"] and calls[-1]["take"] == "Generated"
    w.close()
    print(
        "New song, first take, audio-only label, restored settings and stereo report controls passed"
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        test(Path(temp))
