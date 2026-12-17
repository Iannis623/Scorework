"""Instrument notes, transposing staves, drum assignments and a sparse A/B mix."""

from pathlib import Path
import sys
import tempfile
import xml.etree.ElementTree as ET

import mido
import numpy as np
import soundfile as sf

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / ("app" if (root / "app").exists() else "Scorework")))
import mixer
import sheet_band as sb
import sheet_band_audio as ba
import sheet_model as sm
import sheet_export as se
import sheet_read
import stem_audio as st

RATE = ba.RATE


def tone(p, t):
    return np.sin((440 * 2 ** ((p - 69) / 12)) * 2 * np.pi * t)


def level(x, p):
    n = len(x)
    t = np.arange(n) / RATE
    return abs((x[:, 0] * np.exp(-2j * np.pi * 440 * 2 ** ((p - 69) / 12) * t)).mean())


def test_mask():
    # Two notes a semitone apart. Keep the unedited one and both stereo channels.
    t = np.arange(2 * RATE) / RATE
    s = np.array([0.1, 0.07], dtype="f")
    left, right = (tone(p, t)[:, None].astype("f") * s for p in (57, 58))
    event = [0.25, 1.75, 57, 90]
    close = [("q", event), ("w", [0.25, 1.75, 58, 90])]
    y = ba.part_mask("guitar", "q", event, iter(close), {}, left + right, 0)
    mid = slice(RATE // 2, RATE * 3 // 2)
    assert np.max(abs(y[:1000])) == np.max(abs(y[-1000:])) == 0
    assert np.max(abs(y[:, 0] * 0.7 - y[:, 1])) < 1e-6
    assert np.linalg.norm((y - left)[mid]) < 0.044 * np.linalg.norm(left[mid])
    remaining = (left + right - y)[mid]
    assert abs(level(remaining, 58) / level(right[mid], 58) - 1) < 0.02
    assert level(remaining, 57) < 0.04 * level(left[mid], 57)
    # An edit must never turn down the existing tracks to make room.
    master = np.full((2048, 2), 0.84, "f")
    delta = {"bass": np.full_like(master, 0.56)}
    before = master.copy()
    gain = ba.guard(master, delta, {"bass": 0.1 * master}, 1.0)
    assert 0 <= gain < 1 and np.array_equal(before, master)
    assert np.max(master + delta["bass"]) <= 1


def fixture(folder):
    g = folder / "Generated (2)"
    g.mkdir()
    e = folder / "Lyric edit 003"
    e.mkdir()
    f = g / "Arrangement.json"
    events = dict(
        guitar=[[0.513, 1.771, 57, 90], [0.513, 1.771, 58, 85]],
        bass=[[0.1, 0.88, 40, 63], [1.81, 2.1, 43, 86]],
        other=[],
        piano=[[2.83, 3.55, 67, 84]],
        drums=[[0.5, 0.57, 36, 90], [0.521, 0.58, 42, 66], [2.5, 2.64, 38, 86]],
        vocals=[[1.03, 1.36, 74, 60]],
    )
    raw = dict(
        sample_rate=RATE,
        frames=4 * RATE,
        bpm=120,
        notes=events,
        articulations=[
            dict(kind="lead", bend=[[0.6, 0.0], [1.4, 0.0]]),
            dict(kind="lead", bend=[]),
        ],
    )
    sm.atomic(f, raw)
    sm.atomic(g / "Performance.json", dict(master_gain=1.0))
    t = np.arange(raw["frames"]) / RATE

    def stereo(y):
        return y[:, None] * np.array([0.051, 0.039])

    def save(path, y):
        sf.write(path, y, RATE, subtype="PCM_24")

    source = folder / "Excerpt.flac"
    save(source, stereo(tone(51, t)))
    save(g / "Backing.flac", stereo(tone(73, t)))
    tracks = st.generated_files(g)
    before = []
    after = []
    for j, path in enumerate(tracks):
        wave = stereo(tone(41 + j * 4, t))
        if path.stem == "Guitar":
            wave = stereo(((t > 0.513) & (t < 1.771)) * (tone(57, t) + tone(58, t)))
        save(path, wave)
        before.append(wave)
        if path.stem in ("Singing", "Backing"):
            wave = wave * -0.6
            save(e / path.name, wave)
        after.append(wave)
    save(g / st.GENERATED_MIX, sum(before))
    save(e.with_suffix(".flac"), sum(after))
    sm.atomic(
        e.with_suffix(".json"),
        dict(
            base=g.name,
            master_gain=1.0,
            original_recording=False,
            changes=[dict(start=1.02, end=1.36, old="cat", new="dog")],
        ),
    )
    return source, f, e.name, raw


def test_session(folder):
    source, f, vocals, raw = fixture(folder)
    assert list(sb.vocals(folder, f)) == [vocals]
    base = sheet_read.read(f, folder)
    assert base["band"] and len(base["staffs"]) == 5
    m = sm.Score(base)
    assert sb.project(base, m.snapshot(), raw) == []
    for k in sb.NAMES:
        for uid, event in sb.items(raw, k):
            assert sm.sounding(base, m.notes[uid]) == event[2]
    m.selection = {"drums:0"}
    try:
        m.transpose(2)
        raise AssertionError("A drum turned into a pitched note")
    except ValueError:
        pass
    m.drum(sm.KIT_POSITION[38])
    assert sb.project(base, m.snapshot(), raw)[0]["after"][0][3] == 38
    m.undo()
    m.selection = {"guitar:0"}
    try:
        m.transpose(1)
        raise AssertionError("Two notes on the same pitch")
    except ValueError:
        pass
    m.transpose(4)
    snap = m.snapshot()
    changes = sb.project(base, snap, raw)
    assert len(changes) == 1 and changes[0]["after"] == [
        ["guitar", 0.513, 1.771, 61, 90]
    ]
    tagged = sb.apply_events(raw, changes)
    assert tagged["notes"]["vocals"] == raw["notes"]["vocals"]
    assert tagged["notes"]["drums"] == raw["notes"]["drums"]
    assert sorted(e[2] for e in tagged["notes"]["guitar"]) == [58, 61]
    m.duration(480)
    timed = sb.apply_events(raw, sb.project(base, m.snapshot(), raw))
    for event, art in zip(timed["notes"]["guitar"], timed["articulations"]):
        if event[2] == 61:
            assert len(art["bend"]) == 2 and all(
                event[0] <= t <= event[1] for t, v in art["bend"]
            )
            break
    else:
        raise AssertionError()
    m.undo()
    se.musicxml(snap, folder / "Band.musicxml")
    se.midi(snap, folder / "Preview.mid", preview=True)
    doc = ET.parse(folder / "Band.musicxml")
    assert len(doc.findall("./part")) == 5
    assert doc.find(".//unpitched") is not None
    assert doc.find('.//clef/sign[.="percussion"]') is not None
    notes = {
        (e.channel, e.note)
        for e in mido.MidiFile(folder / "Preview.mid")
        if e.type == "note_on" and e.velocity
    }
    assert (9, 36) in notes and (0, 61) in notes and (3, 40) in notes, notes
    path = folder / "cache"
    path.mkdir()
    sm.atomic(folder / "current-sheet.json", dict(score=snap, vocals=vocals))
    files, info = mixer.prepare_band(source, folder, path)
    assert info["band"]["edits"] == 1 and info["band"]["vocals"] == vocals
    assert len(info["before_parts"]) == len(info["band_layers"]) == 1
    assert info["duration"] == 4 and len(info["markers"]) == 1
    assert mixer.prepare_band(source, folder, path)[1] == info
    monitor = mixer.Mix(files, info)
    assert monitor.rate == RATE
    try:
        gains = np.linspace(0.24, 0.91, 7).tolist()
        prepared = [sf.read(file, dtype="float32")[0] for file in files[1:]]
        p = info["parts"].index("Guitar")
        for sec in (0.82, 0.218, 2.44, 1.22):
            offset = round(sec * RATE)
            length = round(0.18 * RATE)
            old = (
                sum(x[offset : offset + length] * g for x, g in zip(prepared, gains))
                * info["levels"][1]
            )
            for prior in (False, True):
                monitor.command(dict(seek=sec, blend=1.0, before=prior, faders=gains))
                block = monitor.block(length)
                if prior or sec < 0.3 or sec > 2:
                    np.testing.assert_allclose(block, old, atol=2e-7)
                else:
                    delta = block - old
                    assert ba.rms(delta) > 0.001
                    solo = [0.0] * 7
                    solo[p] = gains[p]
                    monitor.command(
                        dict(seek=sec, blend=1.0, before=False, faders=solo)
                    )
                    new = monitor.block(length)
                    monitor.command(dict(seek=sec, blend=1.0, before=True, faders=solo))
                    diff = new - monitor.block(length)
                    np.testing.assert_allclose(delta, diff, atol=2e-7)
    finally:
        monitor.close()
    audio, info, _ = ba.prepare(f, base, snap, folder / "listen", vocals)
    mixed = []
    guitar = []
    for master, parts in ba.render_clip(audio, info, folder / "listen", 0, 4 * RATE):
        mixed.append(master)
        guitar.append(parts["guitar"])
    master = np.concatenate(mixed)
    part = np.concatenate(guitar)
    prior = sf.read(audio.master, dtype="float32")[0]
    base_guitar = sf.read(audio.files["guitar"], dtype="float32")[0]
    np.testing.assert_allclose(master - prior, part - base_guitar, atol=2e-7)
    assert np.array_equal(master[2 * RATE :], prior[2 * RATE :])
    body = slice(round(0.68 * RATE), round(1.63 * RATE))
    assert level(part[body], 61) > level(part[body], 57) * 6
    assert 0.94 < level(part[body], 58) / level(base_guitar[body], 58) < 1.07
    m.undo()
    assert not sb.project(base, m.snapshot(), raw)
    print("Band editing and sparse mixer checks passed")


if __name__ == "__main__":
    test_mask()
    with tempfile.TemporaryDirectory() as temp:
        test_session(Path(temp))
