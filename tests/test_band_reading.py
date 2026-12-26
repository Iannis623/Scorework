"""Reversible band reductions, automatic beams and independent part exports."""

import json
from pathlib import Path
import sys
import tempfile
import xml.etree.ElementTree as ET

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import band_reading as br
import sheet_band as sb
import sheet_export
import sheet_layout
import sheet_model as sm
import sheet_worker


def fixture(folder):
    source = folder / "Generated/Arrangement.json"
    source.parent.mkdir()
    notes = dict(
        guitar=[[i / 4, i / 4 + 0.25, 70 + i % 2, 94] for i in range(8)]
        + [[0, 0.12, 72, 24], [0.50, 0.62, 78, 20], [1, 1.24, 74, 91]],
        bass=[[0, 1, 38, 40], [1, 2, 41, 96]],
        drums=[[i / 4, i / 4 + 0.09, 36, 96] for i in range(16)],
        piano=[[11.25, 11.5, 65, 34]],
    )
    raw = dict(sample_rate=44100, frames=44100 * 12, bpm=120, notes=notes)
    source.write_text(json.dumps(raw))
    return source, sb.read(source, folder), raw


def beams():
    def run(meter, reserved=(), rest=None):
        length = sm.PPQ // 2
        notes = [
            sm.make_note(str(i), i * length, length, 40, 0, 1)
            for i in range(6) if i != rest
        ]
        return [
            [n["id"] for n in group]
            for group in br.automatic_beams(notes, dict(at=0, meter=meter), reserved)
        ]

    assert run([6, 8]) == [["0", "1", "2"], ["3", "4", "5"]]
    assert run([3, 4], {"1", "2"}) == [["4", "5"]]
    assert run([3, 4], rest=2) == [["0", "1"], ["4", "5"]]


def essentials(folder):
    source = folder / "Generated/Arrangement.json"
    source.parent.mkdir(parents=True)
    raw = dict(sample_rate=44100, frames=44100 * 4, bpm=120, notes=dict(
        guitar=[
            [0, .5, 59, 48], [0, .25, 71, 110], [.125, .25, 70, 95],
            [1, 1.125, 60, 74], [1.125, 1.25, 60, 76],
            [1.25, 1.375, 60, 74], [1.375, 1.5, 60, 104],
        ],
        drums=[[0, .08, 36, 110], [0, .08, 42, 38], [.25, .33, 46, 99], [.5, .58, 38, 124]],
        bass=[[0, 1, 39, 39]],
    ))
    source.write_text(json.dumps(raw))
    base = sb.read(source, folder)
    reading = br.Reading(base)
    model = sm.Score(sm.draft_data(base))
    initial = sm.revision(model.snapshot())

    def visible():
        return {n["id"]: n for n in reading.view(model.snapshot(), br.ESSENTIALS).notes}

    # Keep strong reattacks, an exposed hat and the bass. The short
    # overlap is cut for reading but the actual duration stays intact.
    seen = visible()
    assert set(model.notes) - seen.keys() == {"guitar:0", "guitar:4", "drums:1"}
    assert seen["guitar:1"]["dur"] == sm.PPQ // 4
    assert model.notes["guitar:1"]["dur"] == sm.PPQ // 2
    assert seen["guitar:3"]["dur"] == sm.PPQ // 2
    assert model.notes["guitar:3"]["dur"] == sm.PPQ // 4
    assert visible() == seen
    in_full = reading.view(model.snapshot(), br.ESSENTIALS, expanded=0)
    assert in_full.expanded == 0 and not in_full.omitted
    assert {n["id"]: n for n in in_full.notes} == model.notes
    assert reading.view(model.snapshot(), br.ESSENTIALS, expanded=1).omitted == 3
    assert visible() == seen
    crossing = model.snapshot()
    crossing["notes"] = [
        dict(note, dur=5 * sm.PPQ) if note["id"] == "guitar:0" else note
        for note in crossing["notes"]
    ]
    sustained = br.Reading(crossing)
    held = sustained.view(crossing, br.ESSENTIALS, expanded=1)
    assert any(n["id"] == "guitar:0" and n["dur"] == 5 * sm.PPQ for n in held.notes)
    assert held.omitted == 2  # The rest of the preceding measure stays simple.
    for bad in (-1, 2000, True, "0"):
        try:
            reading.view(model.snapshot(), br.MAIN, expanded=bad)
            raise AssertionError("Invalid bar number")
        except ValueError:
            pass
    # Modifying either member restores both strokes. Deleting the visible
    # one must not leave the surviving one hidden.
    for uid in ("guitar:3", "guitar:4"):
        model.selection = {uid}
        model.articulation("accent")
        notes = visible()
        assert all(notes[k]["dur"] == sm.PPQ // 4 for k in ("guitar:3", "guitar:4"))
        model.undo()
        assert visible() == seen
    model.remove({"guitar:3"})
    assert "guitar:4" in visible()
    model.undo()
    model.selection = {"guitar:0", "guitar:3"}
    model.connect("slurs")
    assert {"guitar:0", "guitar:3", "guitar:4"} <= visible().keys()
    model.undo()
    assert visible() == seen
    view = reading.view(model.snapshot(), br.ESSENTIALS, ("guitar", "bass"))
    assert view.staffs == (0, 3) and view.omitted == 2
    partial = view.notation(model.snapshot())
    assert [s["name"] for s in partial["staffs"]] == ["Guitar", "Bass"]
    assert {n["staff"] for n in partial["notes"]} == {0, 1}
    assert all(len(b["clefs"]) == 2 for b in partial["bars"])
    assert partial["title"].endswith("Guitar + Bass · Essentials")
    job = dict(action="notation", source=str(source), session=str(folder),
               score=model.snapshot(), detail=br.ESSENTIALS, part=["bass", "guitar"])
    printed = ET.parse(Path(sheet_worker.handle(job)["export"]) / "Score.musicxml")
    assert [p.text for p in printed.findall(".//part-name")] == ["Guitar", "Bass"]
    assert len(printed.findall(".//pitch")) == len(view.notes)
    local = ET.parse(Path(sheet_worker.handle(dict(job, expanded=0))["export"]) / "Score.musicxml")
    assert len(local.findall(".//pitch")) == len(view.notes) + view.omitted
    passage = dict(job, bars=[0, 1], expanded=0)
    target = Path(sheet_worker.handle(passage)["export"])
    sample = ET.parse(target / "Score.musicxml")
    assert {p.name for p in target.iterdir()} == {"Score.musicxml", "Score.pdf"}
    assert sample.findtext(".//work-title").endswith("Bars 1–2")
    assert [p.text for p in sample.findall(".//part-name")] == ["Guitar", "Bass"]
    assert [len(p.findall("measure")) for p in sample.findall("part")] == [2, 2]
    assert len(sample.findall(".//pitch")) == len(local.findall(".//pitch"))
    assert sm.revision(model.snapshot()) == initial and not sb.project(base, model.snapshot(), raw)
    for parts in ([], ["guitar", "typo"]):
        try:
            reading.view(model.snapshot(), br.MAIN, parts)
        except ValueError:
            continue
        raise AssertionError("Invalid subset accepted")


def keyboards(folder):
    source = folder / "Keyboards" / "Generated" / "Arrangement.json"
    source.parent.mkdir(parents=True)
    keys = [[i / 4, (i + 1) / 4, (40 if 16 <= i < 32 else 72) + i % 2, 80]
            for i in range(48)]
    raw = dict(sample_rate=44100, frames=44100 * 12, bpm=120, notes=dict(
        other=keys, piano=[[0, 1, 42, 75], [0, 1, 78, 70]], guitar=[[0, 1, 69, 80]]
    ))
    source.write_text(json.dumps(raw))
    data = sb.read(source, source.parent.parent)
    model = sm.Score(sm.draft_data(data))
    original = sm.revision(model.snapshot())
    reading = br.Reading(data)
    view = reading.view(model.snapshot(), br.ALL, "other")
    assert [b["clefs"][1] for b in view.bars] == ["G2", "G2", "F4", "F4", "G2", "G2"]
    assert [b["clefs"][1] for b in data["bars"]] == ["G2"] * 6
    written = view.notation(data)
    assert [b["clefs"][0] for b in written["bars"]] == ["G2", "G2", "F4", "F4", "G2", "G2"]
    # Changes on Keys should not force extra line breaks on a guitar solo.
    guitar = reading.view(data, br.ALL, "guitar")
    assert len(sheet_layout.Layout(model, 1800, guitar).rows) == 2
    for instrument, staff in (("other", 1), ("piano", 2)):
        view = reading.view(model.snapshot(), br.ALL, instrument, split=True)
        layout = sheet_layout.Layout(model, 880, view)
        assert layout.staffs == (staff,) and layout.drawn == (staff, 5)
        assert layout.split and all(row.staffs == layout.drawn for row in layout.rows)
        for i, heads in layout.heads.items():
            for head in heads:
                physical = head.note["staff"]
                assert layout.instrument(physical) == staff
                assert physical == (5 if head.note["step"] < 35 else staff)
                assert layout.hit(head.x, head.y) is head
                spot = layout.locate(head.x, head.y, sb.TIME_GRID)
                assert spot.staff == physical and spot.step == head.note["step"]
        written = view.notation(data)
        assert {n["staff"] for n in written["notes"]} == {0, 1}
        assert all(b["clefs"] == ["G2", "F4"] for b in written["bars"])
        dest = folder / (instrument + ".musicxml")
        sheet_export.musicxml(written, dest)
        music = ET.parse(dest)
        assert music.findtext(".//part-name") == sb.NAMES[instrument]
        assert music.findtext(".//staves") == "2"
        assert {n.findtext("staff") for n in music.findall(".//note") if n.find("pitch") is not None} == {"1", "2"}
        assert len(music.findall(".//pitch")) == len(raw["notes"][instrument])
    assert sm.revision(model.snapshot()) == original
    assert not sb.project(data, model.snapshot(), raw)
    assert reading.view(data, br.MAIN, None, split=True).lower is None

    # The first voice in each hand stops at the bar line. The held notes
    # must keep their original voices when the other notes are gone.
    raw["notes"]["piano"] = [
        [0, 2, 79, 80], [1, 3, 72, 80], [0, 2, 46, 80], [1, 3, 43, 80]
    ]
    source.write_text(json.dumps(raw))
    data = sb.read(source, source.parent.parent)
    hands = br.Reading(data).view(data, br.ALL, "piano", split=True).notation(data)
    original = sm.revision(hands)
    music = sheet_export.musicxml(hands, None)
    tied = [(n.findtext("staff"), n.findtext("voice"), n.find("tie").get("type"))
            for n in music.findall(".//note") if n.find("tie") is not None]
    assert len(tied) == 4 and len({voice for _, voice, _ in tied}) == 2, tied
    for staff in ("1", "2"):
        same = [(v, t) for s, v, t in tied if s == staff]
        assert same == [(same[0][0], "start"), (same[0][0], "stop")], same
    assert sm.revision(hands) == original


def check(folder):
    source, base, raw = fixture(folder)
    reading = br.Reading(base)
    model = sm.Score(sm.draft_data(base))
    original = sm.revision(model.snapshot())
    view = reading.view(model.snapshot())
    assert view.staffs == (0, 2, 3, 4)
    assert reading.secondary == {"guitar:8", "guitar:9"} and view.omitted == 2
    assert reading.view(model.snapshot(), False).staffs == (0, 1, 2, 3, 4)
    assert any(n["id"] == "guitar:10" for n in view.notes)
    drums = reading.view(model.snapshot(), True, "drums")
    assert all(n["dur"] == sm.PPQ // 2 for n in drums.notes)
    assert model.notes["drums:0"]["dur"] == sm.PPQ // 4
    for width in (414, 630, 940, 1370):
        layout = sheet_layout.Layout(model, width, view)
        assert 2 not in layout.rows[0].staffs and 2 in layout.rows[-1].staffs
        assert layout.group(0, 0, layout.width, layout.height) == layout.visible
        for i, heads in layout.heads.items():
            measure = layout.measures[i]
            for h in heads:
                assert layout.hit(h.x, h.y) is h
                assert abs(measure.time(measure.point(h.note["at"])) - h.note["at"]) < 1e-5
    assert sm.revision(model.snapshot()) == original
    assert not sb.project(base, model.snapshot(), raw)
    assert not model.history
    # Explicit edits and manual links always win, even on quiet chord tones.
    model.selection = {"guitar:8"}
    model.articulation("accent")
    model.selection = {"guitar:9", "guitar:10"}
    model.connect("slurs")
    assert reading.view(model.snapshot()).omitted == 0
    model.undo()
    model.undo()
    assert reading.view(model.snapshot()).omitted == 2
    model.selection = {"drums:0"}
    model.duration(120)
    assert reading.view(model.snapshot(), True, "drums").notes[0]["dur"] == 120
    model.undo()
    # The print path does not require the playback bank, reconstructed audio
    # or a worker with installed neural models.
    for part in ("drums", None):
        job = dict(action="notation", source=str(source), session=str(folder),
                   score=model.snapshot(), simple=True, part=part)
        exported = Path(sheet_worker.handle(job)["export"])
        assert {p.name for p in exported.iterdir()} == {"Score.musicxml", "Score.pdf"}
        assert (exported / "Score.pdf").read_bytes().startswith(b"%PDF")
        tree = ET.parse(exported / "Score.musicxml")
        expected = ["Drums"] if part else ["Guitar", "Piano", "Bass", "Drums"]
        assert [p.text for p in tree.findall(".//part-name")] == expected
        assert tree.find(".//beam") is not None
        assert tree.find(".//unpitched") is not None
        assert len(tree.findall(".//unpitched")) == 16
        assert len(tree.findall(".//pitch")) == (0 if part else 12)
    assert sm.revision(model.snapshot()) == original and not sb.project(base, model.snapshot(), raw)
    full = folder / "all.musicxml"
    sheet_export.musicxml(model.snapshot(), full)
    assert len(ET.parse(full).findall(".//pitch")) == 14
    assert json.loads(source.read_text()) == raw


if __name__ == "__main__":
    beams()
    with tempfile.TemporaryDirectory() as name:
        check(Path(name))
        keyboards(Path(name))
        essentials(Path(name) / "practice")
    print("Band beams, reversible reading views and visible sheet exports passed")
