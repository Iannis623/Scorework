"""Notation round trips, reversible actions and tempo mapping without a GUI."""

import copy
from collections import Counter
import json
from pathlib import Path
import tempfile
import sys
from unittest.mock import patch
import mido

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import sheet_read as rd
import sheet_export as ex
import sheet_layout as ly
import sheet_model as sm
import sheet_words as sw

ABC = """X:1
T:Edit fixture
M:4/4
L:1/16
Q:1/4=105
V: Vocal clef=treble name="Voice"
V: Ins clef=treble name="Lead"
K:F
% intro
V: Vocal
Z2|
V: Ins
Z2|
V: Vocal
"C"c2d2e4Bc=B=BG4-|"F"G4z4F8|
w: One two three _ * * * high _ low
V: Ins
C,2D,2E,4z8|z16|
V: Vocal
M:3/4
"Bb"BA2z9|
V: Ins
M:3/4
Z|
"""


def notes(seq):
    return Counter((n["at"], n["step"], n["alter"], n["staff"], n["dur"]) for n in seq)


def check_excerpt(folder, source, score):
    import sheet_worker

    before = copy.deepcopy(score)
    bars = score["bars"]
    start = bars[4]["at"]
    stop = bars[6]["at"]
    part = copy.deepcopy(score)
    part["notes"] = [
        dict(score["notes"][0], at=start - 120, dur=240, marks=["accent"]),
        dict(score["notes"][1], at=start + 240, dur=0),
        dict(score["notes"][2], at=stop - 240, dur=480),
        dict(score["notes"][3], at=stop, dur=240),
    ]
    part.update(ties=[], beams=[], slurs=[[part["notes"][i]["id"] for i in [2, 3]]])
    part["marks"] += [
        dict(kind="tempo", text="107", staff=0, at=start - 1000),
        dict(kind="dynamics", text="p", staff=0, at=start - 120),
        dict(kind="pedal", text="start", staff=0, at=start - 120),
        dict(kind="pedal", text="stop", staff=0, at=start + 450),
        dict(kind="wedge", text="crescendo", staff=0, at=start + 720),
        dict(kind="wedge", text="stop", staff=0, at=stop + 30),
        dict(kind="lyric", text="cue", staff=0, at=stop - 120),
    ]
    excerpt = ex.excerpt(part, [4, 5])
    assert [b["number"] for b in excerpt["bars"]] == [bars[4]["number"], bars[5]["number"]]
    assert [n["dur"] for n in excerpt["notes"]] == [120, 0, 240]
    assert "lyric" not in excerpt["notes"][0] and "marks" not in excerpt["notes"][0]
    assert excerpt["notes"][2]["lyric"] == "tune" and not excerpt["slurs"]
    assert excerpt["bars"][1]["key_changes"][0]["at"] == bars[5]["at"] + 480 - start
    active = {(m["kind"], m["at"], m["text"]) for m in excerpt["marks"]}
    assert {("pedal", 0, "start"), ("pedal", 450, "stop"), ("tempo", 0, "107"),
            ("dynamics", 0, "p"), ("wedge", stop - start, "stop"),
            ("lyric", stop - start - 120, "cue")} <= active
    for clock in ("audio", "score"):
        assert excerpt["times"][clock][0] == [0, 0.0]
        assert abs(sm.seconds(excerpt, stop - start, clock) -
                   (sm.seconds(part, stop, clock) - sm.seconds(part, start, clock))) < 1e-6
    for bad in ([2, 1], [1, 7], [True, 4], ["0", 5], [0], None, [-1, 1]):
        try:
            ex.excerpt(score, bad)
        except ValueError:
            continue
        raise AssertionError("Invalid bar range accepted")
    # Exercise the actual notation-only worker, including a tie inside a bar.
    result = sheet_worker.handle(dict(action="notation", source=str(source),
                                     session=str(folder), score=score, bars=[1, 1]))
    saved = Path(result["export"])
    assert {f.name for f in saved.iterdir()} == {"Score.musicxml", "Score.pdf"}
    one = rd.xml(saved / "Score.musicxml")
    assert len(one["bars"]) == 1 and one["bars"][0]["number"] == bars[1]["number"]
    assert len(one["ties"]) == 1 and one["notes"][0]["lyric"] == "now"
    assert score == before


def check_key_changes(base):
    """Interleaved voices can each change key at any tick, even during rests."""
    path = base / "Changes.abc"
    text = """X:1
M:4/4
L:1/16
V: Vocal
V: Ins
K:Gm
V: Vocal
"Gm"^B2[K:F#m]B2F4z8|F8-F8[K:A]|
w: sing a tune now _
V: Ins
B2[K:F#m]C2z12|Z|
V: Vocal
C16|[K:Gm]Z2|"Gm"z2[K:F#m]z12z2|F16|]
V: Ins
[K:A]C16|[K:Gm]Z2|z2[K:F#m]z12z2|F16|]
"""
    path.write_text(text)
    score = rd.read(path, base)
    bars = score["bars"]
    assert [b["key"] for b in bars] == [-2, 3, 3, -2, -2, -2, 3]
    assert [b["minor"] for b in bars] == [True, True, False, True, True, True, True]
    assert len(score["ties"]) == 1
    sung = [n for n in score["notes"] if not n["staff"]]
    lead = [n for n in score["notes"] if n["staff"]]
    assert [n["at"] for n in sung[:3]] == [0, 480, 960]
    assert [n["alter"] for n in sung] == [1, 0, 1, 1, 1, 1, 1]
    assert [n["alter"] for n in lead] == [-1, 1, 1, 1]
    assert [n.get("lyric") for n in sung[:4]] == ["sing", "a", "tune", "now"]
    assert [m["text"] for m in score["marks"]] == ["Gm", "Gm"]
    assert sm.end_time(score) == 7 * 4 * sm.PPQ
    check_excerpt(base, path, score)
    # Editing before and after the key change must offer different F pitches.
    model = sm.Score(copy.deepcopy(score))
    for offset, alter in [(0, 0), (480, 1)]:
        assert model.add(bars[5]["at"] + offset, 240, 38, 0)
        assert model.events()[0]["alter"] == alter
    ex.midi(score, base / "Changes.mid")
    track = mido.MidiFile(base / "Changes.mid").tracks[0]
    tick, keys = 0, []
    for event in track:
        tick += event.time
        if event.type == "key_signature":
            keys.append((tick, event.key))
    assert keys == [
        (0, "Gm"), (480, "F#m"), (7680, "A"), (11520, "Gm"), (19680, "F#m")
    ]
    ex.musicxml(score, base / "Changes.musicxml")
    restored = rd.xml(base / "Changes.musicxml")
    assert notes(restored["notes"]) == notes(score["notes"])
    for before, after in zip(bars, restored["bars"], strict=True):
        for field in ("at", "dur", "key", "minor", "key_changes"):
            assert before.get(field) == after.get(field)
    # A note added across a change stays one sounding note, tied in print.
    held = sm.Score(copy.deepcopy(score))
    assert held.add(bars[5]["at"], 960, 38, 0)
    ex.musicxml(held.snapshot(), base / "Held.musicxml")
    restored = rd.xml(base / "Held.musicxml")
    assert len(restored["ties"]) == len(score["ties"]) + 1
    assert list(ex.audible(restored)) == list(ex.audible(held.snapshot()))
    for field in ("[K:]", "[K:H]", "[K:F#m", "[U:F]"):
        path.write_text(text.replace("[K:F#m]", field, 1))
        try:
            rd.read(path, base)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Unrecognized notation was silently discarded: {field}")


def check_partial_export(base, xml):
    """A failed performance preview cannot publish a truncated piano file."""
    import sheet_worker
    import sheet_performance

    path = base / "Piano.musicxml"
    path.write_bytes(xml.read_bytes())
    score = rd.read(path, base)
    mido.MidiFile().save(base / "Performance.mid")
    job = dict(action="export", source=str(path), session=str(base), score=score)

    def ordinary(data, folder, original):
        (folder / "Score.pdf").write_bytes(b"score")

    def played(data, updated, midi, folder):
        (folder / "Edited performance.mid").write_bytes(b"partial")
        (folder / "Edited performance.flac").write_bytes(b"truncated")
        raise RuntimeError("Simulated preview failure")

    with (
        patch.object(ex, "render", ordinary),
        patch.object(sheet_performance, "render", played),
    ):
        reply = sheet_worker.handle(job)
    folder = Path(reply["export"])
    assert sorted(p.name for p in folder.iterdir()) == [
        "Performance changes.json",
        "Score.pdf",
    ]
    assert "Simulated preview failure" in reply["performance"]["error"]
    assert path.read_bytes() == xml.read_bytes()


def check():
    with tempfile.TemporaryDirectory() as work:
        base = Path(work)
        check_key_changes(base)
        path = base / "Lead sheet.abc"
        path.write_text(ABC)
        beats = [0, 0.47, 1.05, 1.53, 2.01, 2.5, 3.04] + [
            3.59 + 0.53 * i for i in range(13)
        ]
        (base / "Song review.json").write_text(json.dumps({"beat_seconds": beats}))
        score = rd.read(path, base)
        assert score["bars"][4]["meter"] == [3, 4]
        assert score["notes"][3]["alter"] == -1 and score["notes"][5]["alter"] == 0
        assert len(score["ties"]) == 1
        assert score["notes"][0]["lyric"] == "One"
        sample = copy.deepcopy(score)
        a, b = sample["notes"][:2]
        a["lyric"] = "See sun-"
        b["lyric"] = "set,"
        cue = sm.seconds(sample, a["at"])
        change = dict(old="sunset,", new="winter,", start=cue)
        lyrics = sm.Score(copy.deepcopy(sample))
        edits, number = sw.map_changes(sample, lyrics.notes, [change])
        assert number == 1 and edits == {a["id"]: "See win-", b["id"]: "ter,"}
        assert sw.whole_word(sample, a["id"]) is None
        group = sw.whole_word(sample, b["id"])
        assert group["key"] == "sunset" and sw.spell(group, "winter") == edits
        take = base / "Generated"
        take.mkdir()
        (take / "Words.json").write_text(
            json.dumps(
                [
                    dict(word="See", start=cue, line=0),
                    dict(word="sunset,", start=cue + 0.05, line=0),
                    dict(word="sing", start=cue + 2, line=1, backing=True),
                ]
            )
        )
        (take / "Lyrics.lrc").write_text("[00:00.01]See sunset,\n[00:02.03](sing)\n")
        assert lyrics.lyrics(edits)
        converted, first, n, skipped = sw.to_vocals(sample, lyrics.notes, take)
        assert (first, n, skipped) == (
            0,
            1,
            0,
        ) and converted == "[00:00.01]See winter,\n[00:02.03](sing)\n"
        assert (take / "Lyrics.lrc").read_text().startswith("[00:00.01]See sunset,")
        # Only the second note of the same word moves, in the same slot.
        lyrics.selection = {b["id"]}
        lyrics.transpose(2)
        plus = sw.to_vocals(sample, lyrics.notes, take, include_pitch=True)
        assert plus[:4] == (converted, 0, 1, 0) and len(plus[4]) == 1
        pitch = plus[4][0]
        assert pitch["index"] == 1 and pitch["token"] == "sunset"
        assert (
            pitch["steps"][0] == [0.0, 0]
            and pitch["steps"][1][1] == 2
            and 0 < pitch["steps"][1][0] < 1
        )
        # Horizontal changes are opt-in. The second syllable lengthens
        # only this word, independently of transposition and new spelling.
        longer = copy.deepcopy(lyrics.notes)
        prior = longer[b["id"]]["dur"]
        longer[b["id"]]["dur"] += sm.PPQ // 4
        unchanged = sw.to_vocals(sample, longer, take, include_pitch=True)
        assert unchanged == plus
        both = sw.to_vocals(
            sample, longer, take, include_timing=True, include_pitch=True
        )
        timing = both[4][0]
        length = round(
            1000
            * (
                sm.seconds(sample, b["at"] + prior + sm.PPQ // 4)
                - sm.seconds(sample, b["at"] + prior)
            )
        )
        assert length > 0 and timing["rhythm_ms"] == [0, length]
        assert timing["steps"] == pitch["steps"] and both[:4] == plus[:4]
        late = copy.deepcopy(lyrics.notes)
        late[b["id"]]["dur"] += sm.PPQ * 2
        try:
            sw.to_vocals(sample, late, take, include_timing=True)
        except ValueError as exc:
            assert "400 ms" in str(exc)
        else:
            raise AssertionError("Oversized vocal timing edit was accepted.")
        lyrics.undo()
        assert sw.map_changes(sample, lyrics.notes, [change]) == ({}, 0)
        lyrics.undo()
        assert lyrics.notes[a["id"]]["lyric"] == "See sun-"
        assert sw.map_changes(sample, lyrics.notes, [dict(change, start=cue + 5)]) == (
            {},
            0,
        )
        assert sw.map_changes(
            sample, lyrics.notes, [dict(change, new="clear sky")]
        ) == ({}, 0)
        lyrics.lyrics({a["id"]: "Keep this."})
        assert sw.map_changes(sample, lyrics.notes, [change]) == ({}, 0)
        lyrics.undo()
        edits, number = sw.map_changes(sample, lyrics.notes, [dict(change, new="sky")])
        assert number == 1 and lyrics.lyrics(edits)
        assert (
            lyrics.notes[a["id"]]["lyric"] == "See sky,"
            and "lyric" not in lyrics.notes[b["id"]]
        )
        assert sw.to_vocals(sample, lyrics.notes, take)[0].startswith(
            "[00:00.01]See sky,"
        )
        lyrics.undo()
        try:
            sw.to_vocals(sample, lyrics.notes, take)
        except ValueError:
            pass
        else:
            raise AssertionError("An unmodified sheet has no changed words to send.")
        assert abs(sm.seconds(score, 960) - 0.47) < 0.0001
        for t in range(0, sm.end_time(score), 59):
            assert sm.ticks(score, sm.seconds(score, t)) == t
        d = sm.Score(copy.deepcopy(score))
        assert not d.history
        assert d.add(960, 480, 37, 0)
        first = next(iter(d.selection))
        assert not d.add(960, 960, 37, 0)
        assert d.add(1440, 480, 37, 0)
        second = next(iter(d.selection))
        d.selection = {first, second}
        d.connect("ties")
        d.connect("beams")
        d.connect("slurs")
        assert [first, second] in d.data["ties"] and [first, second] in d.data["beams"]
        d.articulation("accent")
        assert "accent" in d.notes[first]["marks"]
        d.transpose(1)
        assert sm.pitch(d.notes[first]["step"], d.notes[first]["alter"]) == 65
        assert [first, second] in d.data["ties"]
        d.commit("move", d.moved(-5000, 1))
        assert d.notes[first]["at"] == 0 and d.notes[second]["at"] == 480
        d.selection = {first}
        d.duration(240)
        assert [first, second] not in d.data["ties"]
        d.undo()
        assert [first, second] in d.data["ties"]
        d.remove({first})
        assert first not in d.notes and [first, second] not in d.data["slurs"]
        d.undo()
        assert first in d.notes and [first, second] in d.data["slurs"]
        d.redo()
        assert first not in d.notes
        d.undo()
        d.add(3360, 1920, 41, 0)
        d.add(sm.end_time(score) - 240, 960, 39, 1)
        assert d.events()[0]["dur"] == 240
        d.commit("move", d.moved(3000, 0))
        assert d.events()[0]["at"] == sm.end_time(score) - 240
        changed = d.snapshot()
        sm.validate(changed)
        assert d.reset(score)
        assert d.snapshot()["notes"] == sorted(score["notes"], key=sm.note_order)
        d.undo()
        assert d.snapshot() == changed
        folder = sm.directory(base, path)
        draft = sm.edit_file(base, path, score["hash"])
        sm.atomic(draft, changed)
        assert sm.Score(json.loads(draft.read_text())).snapshot() == changed
        assert path.read_text() == ABC and draft.parent == folder
        for width in [419, 580, 812, 1470]:
            grid = ly.Layout(d, width)
            for i, m in enumerate(grid.measures):
                b = score["bars"][i]
                for t in range(b["at"], b["at"] + b["dur"], 240):
                    for staff, top in enumerate(m.lines):
                        found = grid.locate(m.point(t), top + 25, 240)
                        assert (
                            found.tick == t
                            and found.staff == staff
                            and found.index == i
                        )
                        assert found.step == m.bottom[staff] + 3
                for h in grid.heads[i]:
                    assert grid.hit(h.x, h.y).note["id"] == h.note["id"]
            assert grid.locate(-960, -300, 240) is None
            assert grid.locate(-960, -300, 240, True).tick == 0
            assert len(grid.group(0, 0, width, grid.height)) == len(d.notes)
        ex.musicxml(changed, folder / "Score.musicxml")
        loaded = rd.xml(folder / "Score.musicxml")
        assert notes(n for i, n in sm.segments(changed, changed["notes"])) == notes(
            loaded["notes"]
        )
        assert len(loaded["ties"]) == len(changed["ties"]) + 1
        assert len(loaded["slurs"]) == len(changed["slurs"])
        ex.midi(changed, folder / "Score.mid")
        ex.midi(changed, folder / "Preview.mid", preview=True)
        for f in ("Score.mid", "Preview.mid"):
            mid = mido.MidiFile(folder / f)
            assert mid.length > 0
            assert sum(e.type == "note_on" for e in mid) == len(
                list(ex.audible(changed))
            )
        assert abs(mido.MidiFile(folder / "Preview.mid").length - beats[-1]) < 0.001
        event = ex.events(changed, score)
        assert sum(n["state"] == "added" for n in event["notes"]) == 4
        assert path.read_text() == ABC
        check_partial_export(base, folder / "Score.musicxml")
        print(
            "Sheet actions, time grid, pitch spelling, safe drafts, MusicXML and MIDI passed."
        )


if __name__ == "__main__":
    check()
