"""Selecting, editing and undoing in a reduced band must leave hidden events safe."""

import os
from pathlib import Path
import runpy
import json
import tempfile
import wave
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))

from PyQt6.QtCore import QPoint, QPointF, Qt, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QCheckBox, QComboBox, QMenu, QPushButton, QSpinBox


def exercise(folder):
    root = Path(__file__).resolve().parents[1]
    os.environ["XDG_CONFIG_HOME"] = str(folder / "settings")
    ui = runpy.run_path(str(root / "Scorework/scorework"))
    sm, sb = ui["sheet_editor"].sm, ui["sheet_editor"].sheet_band
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(ui["STYLE"])
    w = ui["Studio"]()
    w.resize(880, 660)
    w.show()
    source = folder / "Generated/Arrangement.json"
    source.parent.mkdir()
    raw = dict(
        sample_rate=44100, frames=44100 * 12, bpm=120,
        notes=dict(
            guitar=[[i / 4, i / 4 + 0.25, 68 + i % 2, 94] for i in range(8)]
            + [[0, 0.12, 72, 18]],
            bass=[[1, 2, 38, 84]],
            drums=[[i / 4, i / 4 + 0.09, 36, 98] for i in range(8)],
            piano=[[11.25, 11.5, 65, 34], [11.25, 11.5, 41, 65]],
        ),
    )
    source.write_text(json.dumps(raw))
    e = w.sheet
    w.result = e.session = folder
    w.source = folder / "audio.wav"
    w.doc = str(source)
    w.view.setCurrentIndex(1)
    w.viewer.setCurrentWidget(e)
    e.source = source
    e.open_score(sb.read(source, folder))
    c, model = e.canvas, e.canvas.model
    initial = sm.revision(model.snapshot())
    ctrl, keys = Qt.KeyboardModifier.ControlModifier, Qt.Key
    e.detail.setCurrentText("Main notes")
    QTest.qWait(120)
    assert e.band_controls.isVisible() and e.export.text() == "Export…"
    for control in (e.part, e.detail, e.plus, e.export):
        assert control.mapTo(e, control.rect().topRight()).x() < e.width()
    assert not e.path.exists() and "guitar:8" not in c.map.visible
    assert c.map.view.omitted == 1 and c.engraver.beams
    assert c.map.rows[0].staffs == (0, 3, 4)
    assert c.map.rows[-1].staffs == (2,)
    w.docBox.blockSignals(True)
    w.docBox.addItem("Band arrangement", str(source))
    w.docBox.blockSignals(False)

    def find_tool(dialog):
        for search, title in (
            ("simplify", "Band sheet detail"), ("band parts", "Choose band parts"),
            ("band", "Band arrangement"), ("sheet", "Sheet music"),
            ("export", "Export edited sheet"), ("loop measures", "Practice bars"),
        ):
            dialog.search.setText(search)
            assert dialog.current()[0] == title and not dialog.current()[4], dialog.current()
        dialog.search.setText("two staves")
        assert "Select Keys or Piano" in dialog.status.text()
        dialog.search.setText("fewer notes")
        return 1

    with patch.object(ui["ui"].Finder, "exec", find_tool), patch.object(e.detail, "showPopup") as popup:
        w.searchTools()
        popup.assert_called_once_with()
    # Follow across a zoomed-in bar without losing a lower instrument.
    e.zoom(2.15)
    QTest.qWait(120)
    h, v = e.area.horizontalScrollBar(), e.area.verticalScrollBar()
    tick = e.base["bars"][1]["at"] - 50
    _, x = c.map.anchor(tick)
    assert x * c.scale > e.area.viewport().width()
    e.player.length = 12
    e.player.pos = sm.seconds(e.base, tick)
    e.follow.setChecked(False)
    h.setValue(0)
    e.play_tick()
    assert h.value() == 0
    e.follow.setChecked(True)
    v.setValue(104)
    e.player.pos += 0.01
    e.play_tick()
    assert 0 < x * c.scale - h.value() < e.area.viewport().width() and v.value() == 104
    e.player.pos = e.player.length = 0
    e.set_head(None)
    e.zoom(0)
    v.setValue(0)
    QTest.qWait(120)
    assert h.maximum() == 0
    # Loop the selected full measures using the current track's clock.
    # Switching speed and stopping playback must never touch the draft.
    player = e.player
    path = folder / "test-loop.wav"
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", ""))
        file.writeframes(bytes(12 * 16000 * 2))
    player.track.blockSignals(True)
    player.track.addItem("Song", str(path))
    player.track.setCurrentIndex(player.track.count() - 1)
    player.track.blockSignals(False)
    player.length = 12
    # Opt in to a single lyric line without engraving new marks on the band.
    (folder / "Lyrics.lrc").write_text(
        "[00:01.00]A little spark\n[00:01.00](Echo)\n[00:03.00]\n[00:05.00]Try again\n[00:08.00]\n"
    )
    (folder / "Words.json").write_text(json.dumps([
        dict(start=1.0, end=1.2, word="A"), dict(start=1.2, end=1.6, word="little"),
        dict(start=1.6, end=2.2, word="spark."), dict(start=5.0, end=5.4, word="Fly"),
        dict(start=5.5, end=6.0, word="again"),
    ]))
    e.review_btn.setText("Lyrics")
    e.review_btn.show()
    e.more.click()
    QTest.qWait(20)
    popup = app.activePopupWidget()
    show = next(a for a in popup.actions() if a.text() == "Show lyrics above the sheet")
    assert not show.isChecked() and e.guide.isHidden()
    show.trigger()
    popup.close()
    guide = e.guide
    assert guide.isVisible() and guide.caption.text() == "A little spark"
    assert guide.caption.upcoming and not guide.previous.isEnabled()
    guide.next.click()
    assert abs(player.pos - 1) < 0.0001 and not guide.caption.upcoming
    player.pos = 1.25
    e.play_tick()
    assert guide.caption.mark == (2, 8)
    guide.caption.grab()
    left, right, start = guide.caption.targets[-1]
    QTest.mouseClick(guide.caption, Qt.MouseButton.LeftButton, pos=QPoint(round((left + right) / 2), 5))
    assert abs(player.pos - start) < 0.001 and start == 1.6
    QTest.keyClick(guide.caption, keys.Key_Left)
    assert abs(player.pos - 1.2) < 0.001
    QTest.keyClick(guide.caption, keys.Key_Right)
    assert abs(player.pos - 1.6) < 0.001
    QTest.keyClick(guide.caption, keys.Key_Return)
    assert abs(player.pos - 1) < 0.001
    guide.next.click()
    assert player.pos == 5 and guide.caption.text() == "Try again"
    assert guide.caption.mark is None and not guide.next.isEnabled()
    guide.previous.click()
    assert abs(player.pos - 1) < 0.0001
    player.pos = 3.5
    e.play_tick()
    assert guide.caption.upcoming and "05.00" in guide.clock.text()
    player.pos = 8.1
    e.play_tick()
    assert guide.caption.text() == "End of lyrics"
    (folder / "Vocal cues.lrc").write_text("[00:01.00]A different spark\n[00:05.00]Try again")
    player.pos = 1.2
    w.refreshLyricGuide()
    assert guide.caption.text() == "A different spark" and guide.caption.mark is None
    # A saved edit has its own clock in the original take, which can differ
    # from both the first transcription and the latest generated version.
    rendered = folder / "Lyric edit 002.lrc"
    rendered.write_text(
        "\ufeff[00:01,00]A bright new spark\n[00:04.00]Our silver sky\n[00:07.00]Café · Αθήνα 🎵\n",
        encoding="utf-8",
    )
    take = folder / "Generated (2)"
    take.mkdir()
    (take / "Words.json").write_text(json.dumps([
        None, {"word": "Bad", "start": [], "end": 0.4},
        dict(start=1.0, end=1.3, word="A", line=0),
        dict(start=1.3, end=1.8, word="small", line=0),
        dict(start=1.8, end=2.2, word="spark.", line=0),
    ]))
    edits = [dict(old="small", new="bright new", start=1.22, end=1.73),
             dict(old="blue", new="silver", start=4.2, end=4.9)]
    rendered.with_suffix(".json").write_text(json.dumps(dict(base=take.name, changes=edits)))
    timing = ui["lyric_guide"]
    details = timing.timings(rendered)
    shown = ui["mixer_cues"](rendered)
    assert shown[0] == (1, "A bright new spark")
    assert shown[-1] == (7, "Café · Αθήνα 🎵")
    guide.set_lines(shown, details)
    guide.sync(1.23)
    assert guide.caption.mark == (2, 12)
    guide.sync(4.25)
    assert guide.caption.mark == (4, 10)
    guide.set_lines([(4.0, "Silver or silver?")], details)
    guide.sync(4.25)
    assert guide.caption.mark is None  # avoid guessing between repeated words
    # A cut starting early must keep its attack when clicked, without
    # rescheduling the corresponding cue in the written lyrics.
    early = [(1.0, "One bright new spark")]
    changed = [*edits, dict(old="A", new="One", start=.87, end=1.15)]
    guide.set_lines(early, (details[0], changed))
    guide.sync(.88)
    assert guide.caption.mark == (0, 3) and early[0][0] == 1
    guide.caption.grab()
    assert guide.caption.targets[0][2] == .87
    guide.sync(1.76)
    assert guide.caption.mark is None
    QTest.keyClick(guide.caption, keys.Key_Left)
    assert abs(player.pos - 1.22) < .001
    rendered.with_suffix(".json").write_text(json.dumps(dict(base="../Generated", changes=edits)))
    assert timing.timings(rendered) == ([], [])
    assert ui["mixer_cues"](rendered, "[" + "9" * 5000 + ":00]bad\n[0:02]ok") == [(2, "ok")]
    guide.dismiss.click()
    assert guide.isHidden() and not model.history and not e.path.exists()
    player.pos = 0
    e.set_head(None)
    try:
        e.show_bar(1)
        QTest.keyClick(c, keys.Key_L)
        assert e.looping() and e.stop_loop.isVisible()
        assert abs(player.run.offset - sm.seconds(e.base, e.base["bars"][1]["at"])) < 0.001
        assert abs(player.run.property("clipEnd") - sm.seconds(e.base, e.base["bars"][2]["at"])) < 0.001
        player.speed.setCurrentIndex(1)
        assert e.looping() and player.run.speed == 0.75
        QTest.keyClick(c, keys.Key_L)
        assert not player.run and not e.stop_loop.isVisible()
        # A practice range includes silent bars and survives opening the
        # dialog again as playback advances. Export must not stop the loop.
        def pick_loop():
            dialog = app.activeModalWidget()
            assert next(b for b in dialog.findChildren(QPushButton) if b.isDefault()).text() == "Loop"
            start, end = dialog.findChildren(QSpinBox)
            assert start.value() == end.value()
            start.setValue(4)
            assert end.value() == 4
            end.setValue(2)
            assert start.value() == 2
            end.setValue(4)
            next(b for b in dialog.findChildren(QPushButton) if b.text() == "Loop").click()

        QTimer.singleShot(60, pick_loop)
        e.practice()
        assert e.looping() and e.loop_range == (1, 3)
        assert c.loop_range == (1, 3)
        assert not c.grab().isNull()
        assert abs(player.run.offset - sm.seconds(e.base, e.base["bars"][1]["at"])) < 0.001
        assert abs(player.run.property("clipEnd") - sm.seconds(e.base, e.base["bars"][4]["at"])) < 0.001

        # Compare the same bars on two tracks with different tempo maps.
        score_audio = folder / "Score.flac"
        score_audio.write_bytes(path.read_bytes())
        player.track.addItem("Sheet preview", str(score_audio))

        def switch_audio():
            dialog = app.activeModalWidget()
            source = next(box for box in dialog.findChildren(QComboBox)
                          if box.accessibleName() == "Practice audio track")
            source.setCurrentIndex(source.findData(str(score_audio)))
            with patch.object(ui["playback"], "save_excerpt", return_value="Saved clip") as save:
                next(b for b in dialog.findChildren(QPushButton) if b.text() == "Save clip…").click()
                save.assert_called_once_with(dialog, str(score_audio), 1.5, 6.0, folder, "Bars 2-4")
            assert player.track.currentData() == str(path)
            next(b for b in dialog.findChildren(QPushButton) if b.text() == "Loop").click()

        def ready():
            for _ in range(500):
                if player.run is not None and not player.probe:
                    return
                QTest.qWait(20)
            raise AssertionError("The track did not start playing within the loop.")

        clock = [[0, 0.0], [sm.end_time(e.base), 9.0]]
        with patch.dict(e.base["times"], score=clock):
            QTimer.singleShot(60, switch_audio)
            e.practice()
            assert e.looping()
            ready()
            assert player.run.property("clipSource") == str(score_audio)
            assert c.clock == "score" and player.barRange() == (1.5, 6.0)
            player.track.setCurrentIndex(player.track.findData(str(path)))
            assert e.looping()
            ready()
            assert player.run.property("clipSource") == str(path)
            assert c.clock == "audio" and player.barRange() == (2.0, 8.0)

        def pick_export():
            dialog = app.activeModalWidget()
            assert next(b for b in dialog.findChildren(QPushButton) if b.isDefault()).text() == "Export bars"
            assert [v.value() for v in dialog.findChildren(QSpinBox)] == [2, 4]
            next(b for b in dialog.findChildren(QPushButton) if b.text() == "Export bars").click()

        with patch.object(e, "start") as launch:
            QTimer.singleShot(60, pick_export)
            e.practice(exporting=True)
            launch.assert_called_once_with("notation", bars=(1, 3))
        assert e.looping()
        e.end_loop()
        model.selection = {"guitar:0", max(model.notes.values(), key=lambda n: n["at"])["id"]}
        c.open_menu(c.mapToGlobal(QPoint(194, 75)))
        action = next(a for a in c.context.actions() if a.text().startswith("Loop selected bars"))
        action.trigger()
        c.context.close()
        assert e.looping() and e.loop_bounds() == (0, len(e.base["bars"]) - 1)
        assert player.run.property("clipEnd") == 12
        player.pause()
        e.play_tick()
        assert not e.looping() and e.stop_loop.isHidden() and c.loop_range is None
        assert sm.revision(model.snapshot()) == initial and not model.history
    finally:
        player.pause()
        player.speed.setCurrentIndex(2)
        player.track.blockSignals(True)
        player.track.removeItem(player.track.count() - 1)
        player.track.blockSignals(False)
        player.pos = player.length = 0
        model.selection.clear()
        e.show_bar(0)
        v.setValue(0)
        e.set_head(None)
    # Part names in the left margin toggle focus without touching audio.
    seeking = []
    c.seek.connect(seeking.append)
    # Revealing a measure restores the exact pitches and drum durations
    # without seeking, unsaved edits or changing the rest of the sheet.
    left, top, width, height = c.map.number_box(0)
    point = QPointF(left + 5, top + height / 2)
    c.update_hover(point)
    assert c.number_label == 0 and "Show all notes in bar 1" in e.hint.toolTip()
    assert "Right-click to practice" in e.hint.toolTip()
    # Practice works across rests and in either direction. Dismissing the
    # dialog must not select notes, seek the player or unfold a measure.
    ranges = []

    def check_range():
        dialog = app.activeModalWidget()
        ranges.append(tuple(box.value() for box in dialog.findChildren(QSpinBox)))
        dialog.reject()

    e.show_bar(3)
    for interaction, modifier in (
        (Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier),
        (Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier),
    ):
        QTimer.singleShot(60, check_range)
        QTest.mouseClick(c, interaction, modifier, (point * c.scale).toPoint())
    assert ranges == [(1, 1), (1, 4)]
    assert not seeking and c.expanded is None and not model.history
    e.show_bar(0)
    QTest.mouseClick(c, Qt.MouseButton.LeftButton, pos=(point * c.scale).toPoint())
    assert c.expanded == c.map.view.expanded == 0 and "guitar:8" in c.map.visible
    assert {n["dur"] for n in c.map.view.notes if n["staff"] == 4} == {sm.PPQ // 4}
    model.selection = {"guitar:8"}
    QTest.keyClick(c, keys.Key_D)
    assert c.expanded is None and not model.selection and "guitar:8" not in c.map.visible
    QTest.keyClick(c, keys.Key_D)
    assert c.expanded == 0
    e.show_bar_detail(1)
    assert c.expanded == 1 and "guitar:8" not in c.map.visible
    e.detail.setCurrentText("All notes")
    assert c.expanded is None and "guitar:8" in c.map.visible
    assert c.map.number_at(point.x(), point.y()) is None
    assert c.map.number_at(point.x(), point.y(), detail_only=False) == 0
    QTimer.singleShot(60, check_range)
    QTest.mouseClick(c, Qt.MouseButton.RightButton, pos=(point * c.scale).toPoint())
    assert ranges[-1] == (1, 1) and len(ranges) == 3 and not model.history
    e.detail.setCurrentText("Main notes")
    e.go_to(0)
    assert not seeking and c.origin is None and not e.path.exists() and not model.history
    for focused in ("guitar", None):
        y = c.map.rows[0].lines[0] + 20
        c.update_hover(QPointF(30, y))
        assert c.cursor().shape() == Qt.CursorShape.PointingHandCursor
        assert "Click to show" in e.hint.toolTip()
        QTest.mouseClick(c, Qt.MouseButton.LeftButton,
                         pos=QPoint(round(30 * c.scale), round(y * c.scale)))
        assert c.part == e.part.currentData() == focused
        assert not seeking and c.origin is None and not e.path.exists()
    assert c.map.part_at(30, c.map.rows[-1].lines[2] + 20) == (c.map.rows[-1].start, 2)
    assert c.map.part_at(c.map.rows[0].clef_x + 20, y) is None
    # A custom grouping is a view, including when a label temporarily
    # focuses one member, or the user cancels the next change.
    def pick(accept):
        def finish():
            dialog = app.activeModalWidget()
            boxes = dialog.findChildren(QCheckBox)
            show = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Show parts")
            for box in boxes:
                box.setChecked(False)
            assert not show.isEnabled()
            for box in boxes:
                box.setChecked(box.text() in ("Guitar", "Bass"))
            assert show.isEnabled()
            show.click() if accept else dialog.reject()

        QTimer.singleShot(50, finish)
        i = e.part.findData("pick")
        e.part.setCurrentIndex(i)
        e.part.activated.emit(i)

    pick(False)
    assert c.part is None and e.part.currentText() == "All parts"
    pick(True)
    e.detail.setCurrentText("Essentials")
    assert c.part == ("guitar", "bass") and c.map.staffs == (0, 3)
    assert e.part.currentText() == "2 parts…" and "Guitar + Bass" in e.part.toolTip()
    QTest.keyClick(c, keys.Key_A, ctrl)
    assert {model.notes[n]["staff"] for n in model.selection} == {0, 3}
    e.focus_part(0, 3)
    assert c.part == "bass" and model.selection == {"bass:0"}
    e.focus_part(0, 3)
    assert c.part == ("guitar", "bass") and c.map.staffs == (0, 3)
    assert not seeking and not e.path.exists() and not model.history
    e.export.click()
    QTest.qWait(20)
    menu = app.activePopupWidget()
    assert any("Guitar + Bass · Essentials" in a.text() for a in menu.actions())
    assert any("Choose bars" in a.text() for a in menu.actions())
    menu.close()
    e.part.setCurrentText("Piano")
    e.detail.setCurrentText("All notes")
    e.more.click()
    QTest.qWait(26)
    menu = app.activePopupWidget()
    split = next(a for a in menu.actions() if a.text() == "Show on two staves")
    split.trigger()
    menu.close()
    assert c.map.split and c.map.drawn == (2, 5)
    low = c.map.by_id["piano:1"][0]
    assert low.note["staff"] == 5
    c.update_hover(QPointF(low.x, low.y))
    assert "Piano" in e.hint.toolTip()
    m = c.map.measures[low.bar]
    pt = QPointF(m.point(e.base["bars"][low.bar]["at"] + sm.PPQ), m.height(5, 28))
    before = len(model.notes)
    QTest.mouseClick(c, Qt.MouseButton.RightButton, pos=(pt * c.scale).toPoint())
    assert len(model.notes) == before + 1 and model.events()[0]["staff"] == 2
    assert model.events()[0]["step"] == 28
    e.undo.click()
    assert sm.revision(model.snapshot()) == initial
    e.split_keys(False)
    assert c.map.drawn == (2,)
    e.part.setCurrentText("All parts")
    e.detail.setCurrentText("Main notes")
    model.selection.clear()
    # A click on a condensed row must address its actual source staff.
    m = c.map.measures[-1]
    assert c.map.locate(m.columns[0][1], m.lines[2], c.grid).staff == 2
    e.part.setCurrentText("Drums")
    pos = c.map.measures[0]
    assert c.map.locate(pos.columns[0][1], pos.lines[4], c.grid).staff == 4
    QTest.keyClick(c, keys.Key_Right, ctrl)
    assert model.selection == {"drums:0"}
    QTest.keyClick(c, keys.Key_A, ctrl)
    assert model.selection == {f"drums:{i}" for i in range(8)}
    e.part.setCurrentText("Guitar")
    assert not model.selection
    quiet = model.notes["guitar:8"]
    c.do("Add note", lambda: model.add(quiet["at"], 240, quiet["step"], 0, quiet["alter"]))
    assert not model.selection and "hidden" in e.hint.toolTip()
    c.hovered = "guitar:1"
    QTest.keyClick(c, keys.Key_A, ctrl)
    assert len(model.selection) == 8 and c.hovered is None
    QTest.keyClick(c, keys.Key_Delete)
    assert not c.map.visible and model.notes["guitar:8"] == quiet
    assert len(sb.project(e.base, model.snapshot(), raw)) == 8
    e.part.setCurrentText("Drums")
    QTest.keyClick(c, keys.Key_Z, ctrl)
    assert not model.selection and sm.revision(model.snapshot()) == initial
    QTest.keyClick(c, keys.Key_Delete)
    assert sm.revision(model.snapshot()) == initial
    e.part.setCurrentText("All parts")
    e.detail.setCurrentText("All notes")
    assert c.map.visible == set(model.notes)
    model.selection = {"guitar:8"}
    c.do("Mark", lambda: model.articulation("accent"))
    e.detail.setCurrentText("Main notes")
    assert "guitar:8" in c.map.visible
    c.undo()
    assert "guitar:8" not in c.map.visible and not model.selection
    assert not sb.project(e.base, model.snapshot(), raw)
    assert len(json.loads(e.path.read_text())["notes"]) == len(e.base["notes"])
    e.export.click()
    QTest.qWait(30)
    menu = app.activePopupWidget()
    assert isinstance(menu, QMenu)
    assert any("Visible sheet" in a.text() for a in menu.actions())
    assert any("Full band" in a.text() for a in menu.actions())
    menu.close()
    e.discard_view()
    assert e.band_controls.isHidden() and w.close()
    app.processEvents()


with tempfile.TemporaryDirectory() as name:
    exercise(Path(name))
print("Visible part editing, keyboard navigation, export choices and hidden notes passed")
