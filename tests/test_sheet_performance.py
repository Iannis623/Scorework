"""Preserve pedal, velocities and off-grid timing through piano sheet edits."""

import copy
from pathlib import Path
import sys
import mido

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import sheet_performance as p
import sheet_model as sm


def item(i, at, key, length=960, marks=None):
    step, alter = sm.spelling(key, 0)
    return sm.make_note(str(i), at, length, step, alter, 0, marks=marks or [])


def midi():
    file = mido.MidiFile(ticks_per_beat=480)
    meta = mido.MidiTrack()
    meta.extend(
        [
            mido.MetaMessage("set_tempo", tempo=500000),
            mido.MetaMessage("set_tempo", tempo=600000, time=960),
        ]
    )
    file.tracks.append(meta)
    keys = mido.MidiTrack()
    keys.append(mido.Message("program_change", program=0))
    keys.append(mido.Message("control_change", control=64, value=110, time=12))
    t = 12
    for pitch, at, dt, velocity in [
        (60, 19, 413, 73),
        (60, 495, 372, 59),
        (64, 957, 415, 78),
        (67, 1448, 332, 58),
    ]:
        keys.append(mido.Message("note_on", note=pitch, velocity=velocity, time=at - t))
        keys.append(mido.Message("note_on", note=pitch, velocity=0, time=dt))
        t = at + dt
    keys.append(mido.Message("control_change", control=64, value=0, time=1920 - t))
    keys.append(mido.MetaMessage("end_of_track"))
    file.tracks.append(keys)
    return file


def controls(file):
    ticks = 0
    rows = []
    for event in mido.merge_tracks(file.tracks):
        ticks += event.time
        if event.type not in ("note_on", "note_off", "end_of_track"):
            rows.append((ticks, event.copy(time=0)))
    return rows


def check():
    data = dict(
        hash="fixture",
        notes=[item(i, 960 * i, v) for i, v in enumerate([60, 60, 64, 67])],
        bars=[dict(at=0, dur=3840, number="1", key=0)],
        times=dict(audio=[[0, 0.0], [1920, 1.0], [3840, 2.2]]),
        ties=[],
        beams=[],
        slurs=[],
    )

    def run(changed):
        source = midi()
        result = p.project(data, changed, source)
        assert result["matched"] == 4 and result["written"] == 4
        assert controls(source) == controls(midi())
        return result, [
            (n.on.note, n.start, n.stop, n.on.velocity) for n in p.notes(source)
        ]

    original, events = run(data)
    assert original["changed"] == 0
    assert [e[1] for e in events] == [19, 495, 957, 1448]
    move = copy.deepcopy(data)
    move["notes"][2] = item(2, 1920, 66)
    changes, after = run(move)
    assert after[2] == (66, 957, 1372, 78) and changes["changed"] == 1
    assert after[:2] + after[3:] == events[:2] + events[3:]
    move["notes"][2] = item(2, 2160, 65, 480, ["staccato", "accent"])
    _, after = run(move)
    assert after[2][0] == 65 and abs(after[2][1] - 1077) <= 1 and after[2][3] == 95
    assert 120 < after[2][2] - after[2][1] < 128
    joined = dict(data, ties=[["0", "1"]])
    result, after = run(joined)
    assert len(after) == 3 and result["changed"] == 2
    assert after[0][1] == 19 and after[0][2] > 880 and after[1:] == events[2:]
    changed = dict(data, notes=[*data["notes"][1:], item("u1", 288, 68, 240)])
    _, after = run(changed)
    assert after[0][0] == 68 and after[0][1] == 144 and after[1:] == events[1:]
    changed = dict(data, notes=[*data["notes"], item("u1", 1100, 64, 960)])
    report, after = run(changed)
    assert report["clamped"] == 1 and after[2][2] == events[2][1]
    for invalid in [
        dict(data, notes=[*data["notes"], item("u1", 1270, 60)]),
        dict(data, hash="other"),
    ]:
        try:
            run(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid performance overlay accepted")
    bad = copy.deepcopy(data)
    bad["notes"][2] = item(2, 1920, 70)
    try:
        p.project(bad, data, midi())
    except ValueError as exc:
        assert "No close key press" in str(exc)
    else:
        raise AssertionError("Unmatched score note was overwritten")
    print("Piano edits preserve attack, release, velocity, pedal and control ticks")


if __name__ == "__main__":
    check()
