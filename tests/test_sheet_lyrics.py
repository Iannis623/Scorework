"""Lead lyrics, draft protection and notation exports without synthesis."""

import copy
import json
from pathlib import Path
import sys
import tempfile
import xml.etree.ElementTree as ET

import mido

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Scorework"))
import sheet_export as ex
import sheet_layout
import sheet_lyrics as sync
import sheet_model as sm
import sheet_read
import sheet_words


ABC = """X:1
T:Repeated chorus
M:4/4
L:1/4
Q:1/4=120
V: Vocal clef=treble name="Voice"
V: Ins clef=treble name="Lead"
K:C
V: Vocal
"C"CDEF|Z|GABc|Z|D-D E F|
w: Sun- set is blue! Sun- set is blue! go _ * home
V: Ins
C4|C4|C4|C4|C4|
"""
LRC = (
    "[ar:Example]\n[00:00.00]Sunset is blue!\n[00:02.30](Answer)\n"
    "[00:02.90]Echo\n[00:04.00]Sunset is blue!\n[00:06.00]\n"
    "[00:08.00]go home\n"
)


def fixture(base):
    source = base / "Lead sheet.abc"
    source.write_text(ABC, encoding="utf-8")
    (base / "Lyrics.lrc").write_text(LRC, encoding="utf-8")
    words = [
        dict(start=t, end=t + 0.3, word=word, backing=word == "Answer")
        for t, word in zip(
            (0, 1, 1.5, 2.3, 2.9, 4, 5, 5.5, 8, 9.5),
            "Sunset is blue! Answer Echo Sunset is blue! go home".split(),
        )
    ]
    (base / "Words.json").write_text(json.dumps(words))
    return source, sheet_read.read(source, base)


def music(score):
    return [
        {k: v for k, v in n.items() if k not in ("lyric", "cue_lyric")}
        for n in sorted(score["notes"], key=sm.note_order)
    ]


def lyrics(score):
    return [w["key"] for w in sheet_words.words(score)]


def check(base):
    source, original = fixture(base)
    score = sm.Score(sm.draft_data(original))
    score.selection = {"5"}
    score.transpose(2)
    score.articulation("accent")
    before = score.snapshot()
    edited = LRC.replace("04.00]Sunset is blue!", "04.00]Winter is green?")
    assert sync.apply(original, score, base, edited) == (True, 0)
    after = score.snapshot()
    assert music(before) == music(after)
    assert after["ties"] == before["ties"] and score.selection == {"5"}
    assert lyrics(after) == "sunset is blue winter is green go home".split()
    assert score.notes["5"]["lyric"] == "Win-" and score.notes["6"]["lyric"] == "ter"
    assert score.notes["8"]["lyric"] == "green?"
    assert "lyric" not in score.notes["10"]
    cues = [m for m in after["marks"] if m["kind"] == "lyric"]
    assert len(cues) == 1 and cues[0]["text"] == "Echo" and cues[0]["staff"] == 0
    assert abs(sm.seconds(after, cues[0]["at"]) - 2.9) < 0.01
    assert sm.changed_bars(before, after) == [1, 2]
    layout = sheet_layout.Layout(score, 800)
    assert layout.has_lyrics and cues[0] in layout.marks[1]
    assert sync.apply(original, score, base, edited) == (False, 0)
    assert score.undo() == "Update sheet lyrics" and score.snapshot() == before
    assert score.redo() and score.snapshot() == after

    ex.musicxml(after, base / "Updated.musicxml")
    xml = ET.parse(base / "Updated.musicxml")
    assert "green?" in [n.text for n in xml.findall(".//lyric/text")]
    assert xml.findtext(".//direction[@placement='below']/direction-type/words") == "Echo"
    assert [el.text for el in xml.findall(".//midi-program")] == ["54", "1"]
    for note in xml.findall(".//note[pitch]"):
        assert note.find("instrument").get("id") == "P1-I" + note.findtext("staff", "1")
    restored = sheet_read.xml(base / "Updated.musicxml")
    assert [s["program"] for s in restored["staffs"]] == [53, 0]
    assert [s["name"] for s in restored["staffs"]] == [s["name"] for s in after["staffs"]]
    assert [(m["kind"], m["at"], m["text"]) for m in restored["marks"]
            if m["kind"] in ("lyric", "chord")] == [("chord", 0, "C"), ("lyric", cues[0]["at"], "Echo")]
    # Older Scorework exports still have timed cue IDs but no instruments.
    for node in xml.iter():
        for child in list(node):
            if child.tag in ("score-instrument", "midi-instrument", "instrument"):
                node.remove(child)
    xml.write(base / "Earlier.musicxml", encoding="utf-8")
    earlier = sheet_read.xml(base / "Earlier.musicxml")
    assert [s["program"] for s in earlier["staffs"]] == [53, 0]
    xml.find("identification/encoding/software").text = "Other editor"
    xml.write(base / "Other.musicxml", encoding="utf-8")
    third_party = sheet_read.xml(base / "Other.musicxml")
    assert not any(s["program"] == 53 for s in third_party["staffs"])
    assert not any(m["kind"] == "lyric" for m in third_party["marks"])
    assert sync.lines("[00:00.00]Lead (soft (echo)) words\n[00:02.30](Answer)") == [(0, ["Lead", "words"])]
    for preview in (True, False):
        ex.midi(after, base / "Updated.mid", preview=preview)
        mid = mido.MidiFile(base / "Updated.mid", charset="utf-8")
        captions = [e.text for e in mid if e.type == "lyrics"]
        assert captions == ([] if preview else "Sun- set is blue! Echo Win- ter is green? go home".split())

    # Manual syllables protect the whole word on later saves, not the chorus.
    score.lyrics({"6": "dows"})
    new = edited.replace("Winter is green?", "Summer is yellow.").replace("Echo", "Hush")
    changed, skipped = sync.apply(original, score, base, new)
    assert changed and skipped == 2 and score.notes["5"]["lyric"] == "Win-"
    assert score.notes["6"]["lyric"] == "dows" and score.notes["8"]["lyric"] == "yellow."
    assert [m["text"] for m in score.data["marks"] if m["kind"] == "lyric"] == ["Hush"]
    score.remove({"8"})
    assert sync.apply(original, score, base, edited)[1] == 3 and "8" not in score.notes
    score.reset(original)
    assert not any(m["kind"] == "lyric" for m in score.data["marks"])
    assert score.undo()

    # The closed sheet uses the same identity and writes only the draft.
    path = sm.edit_file(base, source, original["hash"])
    assert sync.update_draft(base, source, edited) == (True, 0)
    raw = path.read_bytes()
    assert sync.update_draft(base, source, edited) == (False, 0)
    assert path.read_bytes() == raw
    reopened = sm.draft_data(original, json.loads(raw))
    assert lyrics(reopened) == lyrics(after) and reopened["marks"] == after["marks"]
    assert music(reopened) == music(original)
    assert source.read_text() == ABC and (base / "Lyrics.lrc").read_text() == LRC
    # An insert, a deletion, a merge, an empty line and a changed spelling.
    revised = (
        "[00:00.00]Sunset is bright blue!\n[00:02.90]\n"
        "[00:04.00]Winter calls\n[00:08.00]go σπίτι\n"
    )
    assert sync.update_draft(base, source, revised) == (True, 0)
    result = sm.draft_data(original, json.loads(path.read_bytes()))
    assert lyrics(result) == "sunset is bright blue winter calls go σπίτι".split()
    assert result["marks"] == original["marks"]
    assert music(result) == music(original)
    assert sync.update_draft(base, source, LRC) == (True, 0)
    assert json.loads(path.read_bytes())["notes"] == sorted(original["notes"], key=sm.note_order)
    merged = LRC.replace("[00:02.90]Echo\n[00:04.00]Sunset", "[00:02.90]Echo Sunset")
    assert sync.update_draft(base, source, merged) == (False, 0)
    # Mismatched drafts and malformed input must never be replaced.
    path.write_text('{"hash": "unrelated"}')
    try:
        sync.update_draft(base, source, edited)
    except ValueError:
        pass
    else:
        raise AssertionError("Replaced a draft from a different source")
    assert path.read_text() == '{"hash": "unrelated"}'

    # Older saved projects can show their words without creating a draft.
    saved = base / "Vocal cues.lrc"
    saved.write_text(edited)
    view = sm.Score(sm.draft_data(original))
    assert sync.saved_view(base, source, original, view)
    assert lyrics(view.snapshot()) == lyrics(after)
    assert path.read_text() == '{"hash": "unrelated"}'
    assert view.undo() and lyrics(view.snapshot()) == lyrics(original)


def no_words(base):
    source = base / "Lead sheet.abc"
    source.write_text(ABC.replace("w: Sun- set is blue! Sun- set is blue! go _ * home", ""))
    # Nonuniform clocks are supplied by the song analysis.
    beats = [0.6 * i for i in range(21)]
    (base / "Song review.json").write_text(json.dumps({"beat_seconds": beats}))
    original = sheet_read.read(source, base)
    score = sm.Score(copy.deepcopy(original))
    assert sync.apply(original, score, base, "[00:04.80]Again\n")[0]
    assert score.notes["5"]["lyric"] == "Again"
    assert sync.apply(original, score, base, "[00:05.40]Again\n")[0]
    assert "lyric" not in score.notes["5"] and score.notes["6"]["lyric"] == "Again"
    assert sync.apply(original, score, base, "[00:10.20]Tied\n")[0]
    assert "lyric" not in score.notes["10"]
    assert music(score.snapshot()) == music(original)
    assert sync.apply(original, score, base, "[00:03.00]Quiet words\n")[0]
    copy_for_pdf = ex.musicxml(score.snapshot(), None)
    assert len(copy_for_pdf.findall(".//direction[@placement='below']")) == 2
    ex.print_lyrics(copy_for_pdf)
    assert copy_for_pdf.findtext(".//direction[@placement='below']/direction-type/words") == "Quiet words"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
    with tempfile.TemporaryDirectory() as tmp:
        no_words(Path(tmp))
    print("Lyrics follow repeated notes, edits, rests, timing, undo and exports")
